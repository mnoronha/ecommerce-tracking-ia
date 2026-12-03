"""Tests verifying the global pytest production guard in tests/conftest.py."""
from __future__ import annotations

import asyncio
import urllib.request

import httpx
import pytest
import supabase
from fastapi.testclient import TestClient

from app import database
from app.main import app


def test_guard_blocks_supabase_and_postgres_connections():
    with pytest.raises(RuntimeError, match="PYTEST PRODUCTION GUARD"):
        database.get_supabase()

    with pytest.raises(RuntimeError, match="PYTEST PRODUCTION GUARD"):
        supabase.create_client("https://example.supabase.co", "fake-key")

    with pytest.raises(RuntimeError, match="PYTEST PRODUCTION GUARD"):
        database.create_worker_pg_connection("postgresql://user:pass@db.example.com:5432/postgres")


def test_guard_blocks_outbound_external_http_clients():
    with pytest.raises(RuntimeError, match="PYTEST PRODUCTION GUARD"):
        httpx.get("https://tucvziseomxiptkcremv.supabase.co/rest/v1/clients")

    async def _try_async_get():
        async with httpx.AsyncClient() as client:
            await client.get("https://graph.facebook.com/v20.0/me")

    with pytest.raises(RuntimeError, match="PYTEST PRODUCTION GUARD"):
        asyncio.run(_try_async_get())

    with pytest.raises(RuntimeError, match="PYTEST PRODUCTION GUARD"):
        urllib.request.urlopen("https://api.telegram.org/bot000/getMe", timeout=1)


def test_guard_allows_mock_transport_and_in_memory_testclient():
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True}))
    with httpx.Client(transport=transport) as client:
        resp = client.get("https://api.external.example/health")
        assert resp.status_code == 200
        assert resp.json() == {"ok": True}

    tc = TestClient(app, raise_server_exceptions=False)
    health = tc.get("/health")
    assert health.status_code == 200
