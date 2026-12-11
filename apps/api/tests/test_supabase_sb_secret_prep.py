"""Isolated unit tests for Supabase sb_secret_* migration readiness (PR 1)."""

import asyncio
import importlib.metadata
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from supabase import create_client

from app.agency_api.v1 import auth as v1_auth
from app.database import supabase_service_headers
from app.routers import portal_users


_SYNTHETIC_SECRET_KEY = "sb_secret_" + "unit_test_dummy_key_not_real"


def test_supabase_sdk_version_supports_sb_secret_without_jwt_regex_crash():
    ver = importlib.metadata.version("supabase")
    major, minor, *_ = (int(x) for x in ver.split("."))
    assert (major, minor) >= (2, 28), f"Expected supabase>=2.28, got {ver}"

    # Must NOT raise SupabaseException('Invalid API key') on opaque sb_secret_* key
    client = create_client(
        "https://example.supabase.co",
        _SYNTHETIC_SECRET_KEY,
    )
    assert client.supabase_key.startswith("sb_secret_")


def test_supabase_service_headers_omits_bearer_for_sb_secret_and_keeps_for_legacy_jwt():
    secret_key = _SYNTHETIC_SECRET_KEY
    hdr_secret = supabase_service_headers(secret_key, content_type="application/json")
    assert hdr_secret == {
        "apikey": secret_key,
        "Content-Type": "application/json",
    }
    assert "Authorization" not in hdr_secret

    legacy_jwt = "eyJtestheader.eyJtestpayload.testsig"
    hdr_legacy = supabase_service_headers(legacy_jwt)
    assert hdr_legacy == {
        "apikey": legacy_jwt,
        "Authorization": f"Bearer {legacy_jwt}",
    }


def test_auth_and_portal_users_use_apikey_only_under_sb_secret():
    secret_key = _SYNTHETIC_SECRET_KEY

    with patch.object(portal_users.settings, "SUPABASE_SERVICE_KEY", secret_key):
        hdrs = portal_users._auth_headers()
        assert hdrs["apikey"] == secret_key
        assert "Authorization" not in hdrs
        assert hdrs["Content-Type"] == "application/json"

    captured = []

    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return [{"pixel_id": "lk-sneakers", "role": "owner"}]

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None, params=None):
            captured.append({"url": url, "headers": dict(headers or {}), "params": params})
            return _FakeResp()

    with patch.object(v1_auth.settings, "SUPABASE_URL", "https://example.supabase.co"), \
         patch.object(v1_auth.settings, "SUPABASE_SERVICE_KEY", secret_key), \
         patch.object(v1_auth.httpx, "AsyncClient", _FakeAsyncClient):
        pixels = asyncio.run(v1_auth._fetch_pixel_ids_for_email("client@example.com"))
        role = asyncio.run(v1_auth._fetch_agency_member_role("user-uuid-1"))

    assert pixels == ["lk-sneakers"]
    assert role == "owner"
    assert len(captured) == 2
    for call in captured:
        assert call["headers"] == {"apikey": secret_key}
        assert "Authorization" not in call["headers"]
