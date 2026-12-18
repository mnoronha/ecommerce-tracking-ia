from __future__ import annotations

import importlib
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agency_api.v1 import auth as agency_auth

agency_router_mod = importlib.import_module("app.agency_api.v1.router")

_REQUIRED_ENVELOPE = {"source", "synced_at", "currency", "attribution_model", "conversion_date_basis"}
_FORBIDDEN_KEYS = {"access_token", "refresh_token", "shopify_access_token", "meta_access_token", "email", "phone"}


_ENUTRI_UUID = "f7731f1b-d132-4a81-ab9d-1bd37c52b8e5"
_CDS_VALID_COLS = {
    "id", "client_id", "source_key", "source_system", "semantic_domain",
    "source_state", "last_attempt_at", "last_data_at", "last_validated_at",
    "last_reconciled_at", "reconciliation_state", "last_error",
    "created_at", "updated_at", "health_state", "sla_hours",
    "completeness_30d", "missing_days_30d",
}


class _FakeTbl:
    def __init__(self, name: str):
        self.name = name
        self._selected: str = "*"
        self._eq_filters: list[tuple[str, object]] = []

    def select(self, cols="*", *_a, **_k):
        self._selected = str(cols)
        if self.name == "core_data_sources" and self._selected != "*":
            requested = {c.strip() for c in self._selected.split(",") if c.strip()}
            invalid = requested - _CDS_VALID_COLS
            if invalid:
                raise AssertionError(f"Invalid core_data_sources columns selected: {invalid}")
        return self

    def eq(self, col, val, *_a, **_k):
        self._eq_filters.append((col, val))
        return self

    def in_(self, *_a, **_k): return self
    def or_(self, *_a, **_k): return self
    def gte(self, *_a, **_k): return self
    def lte(self, *_a, **_k): return self
    def order(self, *_a, **_k): return self
    def range(self, *_a, **_k): return self
    def limit(self, *_a, **_k): return self

    def execute(self):
        if self.name == "clients":
            rows = [{
                "id": _ENUTRI_UUID,
                "client_id": "enutri",
                "pixel_id": "enutri-4sph",
                "name": "Enutri",
                "business_model": "ecommerce",
                "timezone": "America/Sao_Paulo",
                "currency": "BRL",
                "country": "BR",
                "shopify_domain": "enutri.myshopify.com",
                "google_ads_customer_id": "282-551-4468",
                "meta_ad_account_id": None,
                "ga4_property_id": None,
                "merchant_center_id": "113495131",
                "search_console_site_url": "https://enutri.com.br/",
                "tracking_enabled": True,
            }]
            for col, val in self._eq_filters:
                rows = [r for r in rows if r.get(col) == val]
            return SimpleNamespace(data=rows)
        if self.name == "core_data_sources":
            return SimpleNamespace(data=[
                {
                    "source_key": "shopify:enutri",
                    "source_system": "shopify",
                    "health_state": "HEALTHY",
                    "source_state": "READY",
                    "last_data_at": "2026-12-18T12:00:00Z",
                    "last_attempt_at": "2026-12-18T12:00:00Z",
                },
                {
                    "source_key": "google_ads:2825514468",
                    "source_system": "google_ads",
                    "health_state": "HEALTHY",
                    "source_state": "READY",
                    "last_data_at": "2026-12-18T07:15:44Z",
                    "last_attempt_at": "2026-12-18T07:15:44Z",
                },
            ])
        if self.name == "core_budget_config":
            return SimpleNamespace(data=[{"platform": "google", "monthly_budget": 20000, "currency": "BRL"}])
        if self.name == "ad_spend":
            return SimpleNamespace(data=[{"channel": "google_ads", "spend": 10000, "date": "2026-12-17"}])
        if self.name == "meta_ad_window_metrics":
            return SimpleNamespace(data=[{
                "window_days": 7, "snapshot_date": "2026-12-17",
                "campaign_id": "c1", "campaign_name": "Camp 1",
                "adset_id": "as1", "adset_name": "Adset 1",
                "ad_id": "ad1", "ad_name": "Ad 1",
                "spend": 500, "impressions": 10000, "reach": 5000, "frequency": 2.0, "clicks": 200, "ctr": 2.0,
            }])
        if self.name == "core_daily_reconciliation":
            return SimpleNamespace(data=[{
                "date": "2026-12-16", "channel_scope": "online",
                "orders_count": 33, "cancelled_orders_count": 1,
                "net_merchandise_revenue_v2": 11013.56,
                "ad_spend_total": 721.91, "ad_spend_google": 721.91, "ad_spend_meta": 0.0,
                "mer_v2": 15.26, "computed_at": "2026-12-17T06:00:00Z",
            }])
        return SimpleNamespace(data=[])


class _FakeSB:
    def table(self, name: str):
        return _FakeTbl(name)


def test_hermes_read_endpoints_allow_hermes_and_reject_anon(monkeypatch):
    monkeypatch.setattr(agency_auth.settings, "AGENCY_API_HERMES_KEY", "hermes-secret-key")
    monkeypatch.setattr(agency_router_mod, "_get_db", lambda: _FakeSB())

    app = FastAPI()
    app.include_router(agency_router_mod.router)
    client = TestClient(app)

    for cid in ("enutri", "enutri-4sph", _ENUTRI_UUID):
        paths = [
            f"/agency/v1/clients/{cid}/client-context",
            f"/agency/v1/clients/{cid}/pacing/forecast?month=2026-12",
            f"/agency/v1/clients/{cid}/meta/performance?window_days=7",
            f"/agency/v1/clients/{cid}/revenue-v2-daily?date_from=2026-12-10&date_to=2026-12-16",
            f"/agency/v1/clients/{cid}/ga4/sources?days=28",
        ]

        for p in paths:
            # Unauthenticated / publishable key -> 401
            r_anon = client.get(p)
            assert r_anon.status_code == 401, p
            r_pub = client.get(p, headers={"Authorization": "Bearer sb_publishable_fake"})
            assert r_pub.status_code == 401, p

            # hermes_service -> 200 with mandatory envelope and zero secrets/PII
            r_ok = client.get(p, headers={"Authorization": "Bearer hermes-secret-key"})
            assert r_ok.status_code == 200, (p, r_ok.text)
            body = r_ok.json()
            assert _REQUIRED_ENVELOPE.issubset(body.keys()), (p, body.keys())
            if p.endswith("/client-context"):
                assert body["client_id"] == "enutri"
                assert body["client_uuid"] == _ENUTRI_UUID
                assert body["synced_at_by_source"].get("shopify") == "2026-12-18T12:00:00Z"
                assert body["health_by_source"].get("google_ads") == "HEALTHY"
            raw_txt = str(body)
            for forbidden in _FORBIDDEN_KEYS:
                assert forbidden not in raw_txt, (p, forbidden)


def test_ga4_sources_reads_synced_table_first():
    from app.core.hermes_read_api import build_ga4_sources

    class _SyncedTbl(_FakeTbl):
        def execute(self):
            if self.name == "ga4_daily_sources":
                return SimpleNamespace(data=[
                    {
                        "session_source": "google", "session_medium": "cpc",
                        "sessions": 120, "purchases": 8, "revenue": 2400.50,
                        "synced_at": "2026-12-18T06:30:00+00:00",
                    },
                    {
                        "session_source": "google", "session_medium": "cpc",
                        "sessions": 80, "purchases": 4, "revenue": 1100.00,
                        "synced_at": "2026-12-18T06:31:00+00:00",
                    },
                ])
            return super().execute()

    class _SyncedSB:
        def table(self, name: str):
            return _SyncedTbl(name)

    res = build_ga4_sources(_SyncedSB(), _ENUTRI_UUID, "enutri", days=7)
    assert res["source"] == "ga4_daily_sources"
    assert res["synced_at"] == "2026-12-18T06:31:00+00:00"
    assert len(res["sources"]) == 1
    assert res["sources"][0]["session_source"] == "google"
    assert res["sources"][0]["sessions"] == 200
    assert res["sources"][0]["purchases"] == 12
    assert res["sources"][0]["revenue"] == 3500.50


def test_ga4_sources_live_fallback_uses_1h_cache(monkeypatch):
    from app.core import hermes_read_api as hra

    hra._GA4_LIVE_CACHE.clear()
    calls = {"n": 0}

    def _fake_fetch(**_kw):
        calls["n"] += 1
        return {
            "rows": [{
                "date": "2026-12-17",
                "session_source": "google",
                "session_medium": "organic",
                "sessions": 55,
                "purchases": 3,
                "revenue": 900.0,
            }]
        }

    monkeypatch.setattr("app.services.crypto.decrypt_secret", lambda v: v)
    monkeypatch.setattr("app.services.ga4_reporting.fetch_daily_sources", _fake_fetch)

    class _LiveTbl(_FakeTbl):
        def execute(self):
            if self.name == "clients":
                return SimpleNamespace(data=[{
                    "id": _ENUTRI_UUID,
                    "ga4_property_id": "433812549",
                    "ga4_reporting_enabled": True,
                    "google_ads_refresh_token": "tok-fake",
                    "currency": "BRL",
                }])
            if self.name == "ga4_daily_sources":
                return SimpleNamespace(data=[])
            return super().execute()

    class _LiveSB:
        def table(self, name: str):
            return _LiveTbl(name)

    r1 = hra.build_ga4_sources(_LiveSB(), _ENUTRI_UUID, "enutri", days=7)
    r2 = hra.build_ga4_sources(_LiveSB(), _ENUTRI_UUID, "enutri", days=7)
    assert calls["n"] == 1
    assert r1["source"] == "ga4_reporting_live_fallback"
    assert r2["source"] == "ga4_reporting_live_fallback"
    assert r1["synced_at"] == r2["synced_at"]
    assert r1["sources"][0]["sessions"] == 55
