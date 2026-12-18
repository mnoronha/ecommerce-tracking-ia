from __future__ import annotations

import importlib
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agency_api.v1 import auth as agency_auth

agency_router_mod = importlib.import_module("app.agency_api.v1.router")

_REQUIRED_ENVELOPE = {"source", "synced_at", "currency", "attribution_model", "conversion_date_basis"}
_FORBIDDEN_KEYS = {"access_token", "refresh_token", "shopify_access_token", "meta_access_token", "email", "phone"}


class _FakeTbl:
    def __init__(self, name: str):
        self.name = name
    def select(self, *_a, **_k): return self
    def eq(self, *_a, **_k): return self
    def gte(self, *_a, **_k): return self
    def lte(self, *_a, **_k): return self
    def order(self, *_a, **_k): return self
    def range(self, *_a, **_k): return self
    def limit(self, *_a, **_k): return self
    def execute(self):
        if self.name == "clients":
            return SimpleNamespace(data=[{
                "id": "uuid-enutri",
                "client_id": "enutri",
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
            }])
        if self.name == "core_data_sources":
            return SimpleNamespace(data=[{"source_name": "shopify", "health_state": "HEALTHY", "last_success_at": "2026-12-18T12:00:00Z"}])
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

    paths = [
        "/agency/v1/clients/enutri/client-context",
        "/agency/v1/clients/enutri/pacing/forecast?month=2026-12",
        "/agency/v1/clients/enutri/meta/performance?window_days=7",
        "/agency/v1/clients/enutri/revenue-v2-daily?date_from=2026-12-10&date_to=2026-12-16",
        "/agency/v1/clients/enutri/ga4/sources?days=28",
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
        raw_txt = str(body)
        for forbidden in _FORBIDDEN_KEYS:
            assert forbidden not in raw_txt, (p, forbidden)
