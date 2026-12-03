"""
Global pytest configuration and Production Write/Network Guard (AGENTS.md §7).

By default, EVERY pytest run is strictly isolated from real Supabase, direct
PostgreSQL connections, and external outbound HTTP APIs (Meta, Google Ads, GA4,
Shopify, Telegram, Resend, Notion, etc.) — even when a developer's local `.env`
contains production credentials.

To explicitly opt in to real-DB integration tests (never against production):
    ALLOW_REAL_PROD_TESTS=1 pytest apps/api/tests/test_h4_integration.py -v
"""
from __future__ import annotations

import os
from urllib.parse import urlparse

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "testserver"})


def _real_prod_tests_allowed() -> bool:
    return os.environ.get("ALLOW_REAL_PROD_TESTS", "").strip().lower() in ("1", "true", "yes")


def _guard_error(surface: str, detail: str = "") -> RuntimeError:
    suffix = f" ({detail})" if detail else ""
    return RuntimeError(
        f"PYTEST PRODUCTION GUARD: blocked real external/production access via {surface}{suffix}. "
        "Mock get_supabase()/external HTTP in your test, or set ALLOW_REAL_PROD_TESTS=1 explicitly."
    )


def _is_local_host(host: str | None) -> bool:
    return (host or "").strip().lower() in _LOCAL_HOSTS


def _is_allowed_httpx_request(client: object, request: httpx.Request) -> bool:
    if _is_local_host(request.url.host):
        return True
    transport = getattr(client, "_transport", None)
    if transport is None:
        return False
    # Only httpx.HTTPTransport / httpx.AsyncHTTPTransport open real outbound sockets.
    # In-memory transports (MockTransport, ASGITransport, Starlette _TestClientTransport,
    # and custom BaseTransport test doubles) perform zero network I/O.
    return not isinstance(transport, (httpx.HTTPTransport, httpx.AsyncHTTPTransport))


@pytest.fixture(autouse=True)
def _block_real_production_io(monkeypatch):
    """Block unmocked Supabase, direct Postgres, and external HTTP in all unit tests."""
    if _real_prod_tests_allowed():
        yield
        return

    # 1. Block Supabase client construction and clear any cached thread-local client
    import supabase
    import app.database as _db_mod

    _db_mod._cache_clear()

    def _blocked_create_client(*args, **kwargs):
        raise _guard_error("supabase.create_client")

    def _blocked_new_client(*args, **kwargs):
        raise _guard_error("app.database._new_client")

    def _blocked_get_supabase(*args, **kwargs):
        raise _guard_error("app.database.get_supabase")

    _blocked_get_supabase.cache_clear = _db_mod._cache_clear  # type: ignore[attr-defined]

    def _blocked_pg_connect(*args, **kwargs):
        raise _guard_error("app.database.create_worker_pg_connection")

    monkeypatch.setattr(supabase, "create_client", _blocked_create_client)
    monkeypatch.setattr(_db_mod, "create_client", _blocked_create_client)
    monkeypatch.setattr(_db_mod, "_new_client", _blocked_new_client)
    monkeypatch.setattr(_db_mod, "get_supabase", _blocked_get_supabase)
    monkeypatch.setattr(_db_mod, "create_worker_pg_connection", _blocked_pg_connect)

    # 2. Block outbound httpx (while preserving TestClient / ASGI / MockTransport / localhost)
    _orig_httpx_send = httpx.Client.send
    _orig_httpx_async_send = httpx.AsyncClient.send

    def _guarded_httpx_send(self, request, *args, **kwargs):
        if not _is_allowed_httpx_request(self, request):
            raise _guard_error("httpx.Client.send", str(request.url))
        return _orig_httpx_send(self, request, *args, **kwargs)

    async def _guarded_httpx_async_send(self, request, *args, **kwargs):
        if not _is_allowed_httpx_request(self, request):
            raise _guard_error("httpx.AsyncClient.send", str(request.url))
        return await _orig_httpx_async_send(self, request, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "send", _guarded_httpx_send)
    monkeypatch.setattr(httpx.AsyncClient, "send", _guarded_httpx_async_send)

    # 3. Block outbound requests.Session (used by Google Ads, Meta, Telegram, Resend syncs)
    try:
        import requests

        _orig_requests_send = requests.sessions.Session.send

        def _guarded_requests_send(self, request, *args, **kwargs):
            parsed = urlparse(getattr(request, "url", "") or "")
            if not _is_local_host(parsed.hostname):
                raise _guard_error("requests.Session.send", getattr(request, "url", ""))
            return _orig_requests_send(self, request, *args, **kwargs)

        monkeypatch.setattr(requests.sessions.Session, "send", _guarded_requests_send)
    except ImportError:
        pass

    # 4. Block outbound urllib.request
    import urllib.request

    _orig_urllib_open = urllib.request.OpenerDirector.open

    def _guarded_urllib_open(self, fullurl, *args, **kwargs):
        raw_url = fullurl.full_url if hasattr(fullurl, "full_url") else str(fullurl)
        parsed = urlparse(raw_url)
        if parsed.scheme in ("http", "https") and not _is_local_host(parsed.hostname):
            raise _guard_error("urllib.request.urlopen", raw_url)
        return _orig_urllib_open(self, fullurl, *args, **kwargs)

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", _guarded_urllib_open)

    yield

    _db_mod._cache_clear()


@pytest.fixture(scope="session")
def supabase_service():
    """Real Supabase service-role client. Skips unless explicitly opted in."""
    if not _real_prod_tests_allowed():
        pytest.skip(
            "Real-DB tests blocked by PYTEST PRODUCTION GUARD "
            "(set ALLOW_REAL_PROD_TESTS=1 to opt in)"
        )
    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_SERVICE_KEY")
    if not url or not key:
        pytest.skip("SUPABASE_URL / SUPABASE_SERVICE_KEY not set — skipping real-DB tests")
    from supabase import create_client
    return create_client(url, key)


@pytest.fixture(scope="session")
def app_real_db(supabase_service):
    """FastAPI TestClient wired to the real Supabase client."""
    from app.agency_api.v1.router import router as agency_router
    from app.agency_api.v1.auth import (
        SCOPE_ADMIN_ONLY, SCOPE_ANY_AUTH, SCOPE_HERMES_WRITE,
        SCOPE_PLATFORM_WRITE, SCOPE_READ_ANY, SCOPE_WRITE_ANY,
        AuthContext,
    )

    _auth = AuthContext(scope="agency_admin")

    application = FastAPI()
    application.include_router(agency_router)
    application.dependency_overrides[SCOPE_READ_ANY]       = lambda: _auth
    application.dependency_overrides[SCOPE_WRITE_ANY]      = lambda: _auth
    application.dependency_overrides[SCOPE_ADMIN_ONLY]     = lambda: _auth
    application.dependency_overrides[SCOPE_HERMES_WRITE]   = lambda: _auth
    application.dependency_overrides[SCOPE_PLATFORM_WRITE] = lambda: _auth

    # Patch _get_db to return the real supabase client for the duration of the session
    import app.agency_api.v1.router as _router_mod
    original_get_db = _router_mod._get_db

    def _real_db():
        return supabase_service

    _router_mod._get_db = _real_db
    yield TestClient(application)
    _router_mod._get_db = original_get_db
