"""Isolated unit tests for Meta healthcheck alignment and log/URL secret hardening."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from app.core.collectors import campaign_period
from app.services import integrations_health, meta_ads, meta_token_health, spend_sync


class _FakeClientsTable:
    def __init__(self, rows: list[dict]):
        self._rows = rows
        self.updates: list[tuple[str, dict]] = []
        self._pending_update: dict | None = None
        self._pending_id: str | None = None

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, col, val):
        if col == "id":
            self._pending_id = val
        return self

    @property
    def not_(self):
        return self

    def is_(self, *_args, **_kwargs):
        return self

    def update(self, payload: dict):
        self._pending_update = dict(payload)
        return self

    def execute(self):
        if self._pending_update is not None:
            self.updates.append((self._pending_id or "", self._pending_update))
            self._pending_update = None
            self._pending_id = None
            return SimpleNamespace(data=[])
        return SimpleNamespace(data=list(self._rows))


class _FakeSB:
    def __init__(self, rows: list[dict]):
        self.clients = _FakeClientsTable(rows)

    def table(self, name: str):
        assert name == "clients"
        return self.clients


# ── 1. meta_token_health: /me primary + optional /debug_token ────────────────


def test_me_200_and_debug_token_400_deleted_app_stays_healthy_no_telegram(
    monkeypatch, caplog
):
    """When /me returns 200 and /debug_token fails with 400 (deleted app code 190),
    token must stay healthy, log WARNING, NOT fire META_TOKEN_EXPIRED, and clear
    stale past expires_at."""
    calls: list[dict] = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        if url.endswith("/me"):
            return httpx.Response(200, json={"id": "122135019980354385"})
        if url.endswith("/debug_token"):
            return httpx.Response(
                400,
                json={
                    "error": {
                        "message": "Error validating application. Application has been deleted.",
                        "type": "OAuthException",
                        "code": 190,
                    }
                },
            )
        raise AssertionError(f"Unexpected URL: {url}")

    fake_sb = _FakeSB(
        [
            {
                "id": "uuid-dipua",
                "client_id": "dipua",
                "pixel_id": "dipua-qe5p",
                "meta_access_token": "FAKE_META_TOKEN_123",
                "meta_token_expires_at": "2026-10-30T12:30:13+00:00",
                "meta_token_health": "healthy",
                "alert_email": None,
                "slack_webhook_url": None,
            }
        ]
    )
    notify_mock = MagicMock()

    monkeypatch.setattr(meta_token_health.httpx, "get", fake_get)
    monkeypatch.setattr(meta_token_health, "get_supabase", lambda: fake_sb)
    monkeypatch.setattr(meta_token_health, "_notify_degraded", notify_mock)
    monkeypatch.setattr(meta_token_health.settings, "META_APP_ID", "deleted-app-id")
    monkeypatch.setattr(meta_token_health.settings, "META_APP_SECRET", "deleted-app-secret")

    with caplog.at_level(logging.WARNING, logger="app.services.meta_token_health"):
        meta_token_health.run_token_health_check()

    assert len(calls) == 2
    assert calls[0]["url"].endswith("/me")
    assert calls[0]["headers"] == {"Authorization": "Bearer FAKE_META_TOKEN_123"}
    assert "access_token" not in calls[0]["params"]
    assert calls[1]["url"].endswith("/debug_token")
    assert calls[1]["headers"] == {"Authorization": "Bearer deleted-app-id|deleted-app-secret"}
    assert "access_token" not in calls[1]["params"]

    assert fake_sb.clients.updates == [
        ("uuid-dipua", {"meta_token_health": "healthy", "meta_token_expires_at": None})
    ]
    notify_mock.assert_not_called()
    assert any("optional /debug_token HTTP 400" in rec.message for rec in caplog.records)
    assert all("FAKE_META_TOKEN_123" not in rec.message for rec in caplog.records)
    assert all("deleted-app-secret" not in rec.message for rec in caplog.records)


def test_real_expired_token_me_401_marks_expired_and_notifies(monkeypatch):
    """When /me itself fails with OAuthException 401/400, token is marked expired
    and degradation notification is dispatched."""
    calls: list[dict] = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        return httpx.Response(
            401,
            json={
                "error": {
                    "message": "Error validating access token: Session has expired.",
                    "type": "OAuthException",
                    "code": 190,
                }
            },
        )

    fake_sb = _FakeSB(
        [
            {
                "id": "uuid-dipua",
                "client_id": "dipua",
                "pixel_id": "dipua-qe5p",
                "meta_access_token": "EXPIRED_FAKE_TOKEN",
                "meta_token_expires_at": None,
                "meta_token_health": "healthy",
                "alert_email": None,
                "slack_webhook_url": None,
            }
        ]
    )
    notify_mock = MagicMock()

    monkeypatch.setattr(meta_token_health.httpx, "get", fake_get)
    monkeypatch.setattr(meta_token_health, "get_supabase", lambda: fake_sb)
    monkeypatch.setattr(meta_token_health, "_notify_degraded", notify_mock)
    monkeypatch.setattr(meta_token_health.settings, "META_APP_ID", "")
    monkeypatch.setattr(meta_token_health.settings, "META_APP_SECRET", "")

    meta_token_health.run_token_health_check()

    # Stops after /me fails; never calls /debug_token
    assert len(calls) == 1
    assert calls[0]["url"].endswith("/me")
    assert "access_token" not in calls[0]["params"]
    assert fake_sb.clients.updates == [("uuid-dipua", {"meta_token_health": "expired"})]
    notify_mock.assert_called_once()
    assert notify_mock.call_args.args[1] == "expired"


def test_system_user_permanent_token_keeps_expires_at_null(monkeypatch):
    """System User Token (/debug_token expires_at=0) clears stale expires_at to NULL."""

    def fake_get(url, params=None, headers=None, timeout=None):
        if url.endswith("/me"):
            return httpx.Response(200, json={"id": "122135019980354385"})
        return httpx.Response(200, json={"data": {"is_valid": True, "expires_at": 0, "scopes": ["ads_read"]}})

    fake_sb = _FakeSB(
        [
            {
                "id": "uuid-zipper",
                "client_id": "zipper-galeria",
                "pixel_id": "zipper-galeria-bvlu",
                "meta_access_token": "PERMANENT_SYS_TOKEN",
                "meta_token_expires_at": "2026-11-02T17:27:00+00:00",
                "meta_token_health": "healthy",
                "alert_email": None,
                "slack_webhook_url": None,
            }
        ]
    )
    monkeypatch.setattr(meta_token_health.httpx, "get", fake_get)
    monkeypatch.setattr(meta_token_health, "get_supabase", lambda: fake_sb)
    monkeypatch.setattr(meta_token_health.settings, "META_APP_ID", "valid-app")
    monkeypatch.setattr(meta_token_health.settings, "META_APP_SECRET", "valid-secret")

    meta_token_health.run_token_health_check()

    assert fake_sb.clients.updates == [
        ("uuid-zipper", {"meta_token_health": "healthy", "meta_token_expires_at": None})
    ]


def test_expiring_soon_token_sets_status_and_future_expiry(monkeypatch):
    soon_ts = int((datetime.now(timezone.utc) + timedelta(days=3)).timestamp())

    def fake_get(url, params=None, headers=None, timeout=None):
        if url.endswith("/me"):
            return httpx.Response(200, json={"id": "123"})
        return httpx.Response(200, json={"data": {"is_valid": True, "expires_at": soon_ts}})

    fake_sb = _FakeSB(
        [
            {
                "id": "uuid-soon",
                "client_id": "test-client",
                "pixel_id": "test-px",
                "meta_access_token": "SOON_TOKEN",
                "meta_token_expires_at": None,
                "meta_token_health": "healthy",
                "alert_email": None,
                "slack_webhook_url": None,
            }
        ]
    )
    notify_mock = MagicMock()
    monkeypatch.setattr(meta_token_health.httpx, "get", fake_get)
    monkeypatch.setattr(meta_token_health, "get_supabase", lambda: fake_sb)
    monkeypatch.setattr(meta_token_health, "_notify_degraded", notify_mock)
    monkeypatch.setattr(meta_token_health.settings, "META_APP_ID", "valid-app")
    monkeypatch.setattr(meta_token_health.settings, "META_APP_SECRET", "valid-secret")

    meta_token_health.run_token_health_check()

    assert len(fake_sb.clients.updates) == 1
    _, upd = fake_sb.clients.updates[0]
    assert upd["meta_token_health"] == "expiring_soon"
    assert upd["meta_token_expires_at"] == datetime.fromtimestamp(soon_ts, tz=timezone.utc).isoformat()
    notify_mock.assert_called_once()
    assert notify_mock.call_args.args[1] == "expiring_soon"


# ── 2. integrations_health.check_meta ────────────────────────────────────────


def test_integrations_health_check_meta_uses_bearer_and_ignores_deleted_app_debug_token(
    monkeypatch, caplog
):
    calls: list[dict] = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        if url.endswith("/me"):
            return httpx.Response(200, json={"id": "122135019980354385"})
        return httpx.Response(
            400,
            json={"error": {"message": "Application has been deleted.", "code": 190}},
        )

    monkeypatch.setattr(integrations_health.httpx, "get", fake_get)
    monkeypatch.setattr(integrations_health.settings, "META_APP_ID", "app-id")
    monkeypatch.setattr(integrations_health.settings, "META_APP_SECRET", "app-secret")

    with caplog.at_level(logging.WARNING, logger="app.services.integrations_health"):
        out = integrations_health.check_meta("SECRET_META_TOK")

    assert out == {"status": "healthy", "expires_at": None}
    assert calls[0]["headers"] == {"Authorization": "Bearer SECRET_META_TOK"}
    assert "access_token" not in calls[0]["params"]
    assert calls[1]["headers"] == {"Authorization": "Bearer app-id|app-secret"}
    assert "access_token" not in calls[1]["params"]
    assert any("optional /debug_token HTTP 400" in rec.message for rec in caplog.records)


# ── 3. Zero access_token in URL query strings across all Meta callers ────────


def test_no_access_token_in_query_params_across_meta_callers(monkeypatch):
    """Ensure meta_ads, spend_sync, and campaign_period send Bearer headers
    and NEVER put access_token in query params or URL strings."""
    recorded: list[dict] = []

    def fake_get(url, params=None, headers=None, timeout=None):
        recorded.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        req = httpx.Request("GET", url, params=params, headers=headers)
        if url.endswith("/act_12345"):
            return httpx.Response(200, json={"balance": "10000", "currency": "BRL"}, request=req)
        return httpx.Response(200, json={"data": []}, request=req)

    monkeypatch.setattr(meta_ads.httpx, "get", fake_get)
    monkeypatch.setattr(spend_sync.httpx, "get", fake_get)
    monkeypatch.setattr(campaign_period.httpx, "get", fake_get)

    tok = "SUPER_SECRET_TEST_TOKEN"
    meta_ads.fetch_campaign_insights("act_12345", tok, "2026-12-01", "2026-12-07")
    meta_ads.fetch_campaign_breakdowns("act_12345", tok, "2026-12-01", "2026-12-07", "age")
    meta_ads.fetch_account_balance("act_12345", tok)
    spend_sync._fetch_meta_spend("act_12345", tok, date(2026, 12, 7))
    spend_sync.fetch_meta_spend_monthly("act_12345", tok, date(2026, 11, 1), date(2026, 12, 1))
    campaign_period.fetch_meta(
        {"meta_ad_account_id": "act_12345", "meta_access_token": tok},
        date(2026, 12, 1),
        date(2026, 12, 7),
    )

    assert len(recorded) == 7  # 3 meta_ads + 2 spend_sync + 2 campaign_period (/insights + /campaigns)
    for call in recorded:
        assert "access_token" not in call["params"], f"access_token leaked in params: {call['url']}"
        assert tok not in call["url"], f"token leaked in URL: {call['url']}"
        assert call["headers"].get("Authorization") == f"Bearer {tok}"


# ── 4. Bootstrap logging silences httpx / httpcore INFO URL logs ─────────────


def test_bootstrap_silences_httpx_and_httpcore_loggers():
    import app.main  # noqa: F401

    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING
