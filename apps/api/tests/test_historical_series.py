from __future__ import annotations

import importlib
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agency_api.v1 import auth as agency_auth
from app.core.historical_series import _is_fixed_value_conversion, build_consent_summary

router_mod = importlib.import_module("app.agency_api.v1.router")
_ENUTRI_UUID = "f7731f1b-d132-4a81-ab9d-1bd37c52b8e5"


class _FakeTbl:
    def __init__(self, name: str):
        self.name = name

    def select(self, *_a, **_k): return self
    def eq(self, *_a, **_k): return self
    def in_(self, *_a, **_k): return self
    def or_(self, *_a, **_k): return self
    def is_(self, *_a, **_k): return self
    def neq(self, *_a, **_k): return self
    def gte(self, *_a, **_k): return self
    def lt(self, *_a, **_k): return self
    def lte(self, *_a, **_k): return self
    def order(self, *_a, **_k): return self
    def range(self, *_a, **_k): return self
    def limit(self, *_a, **_k): return self

    def execute(self):
        if self.name == "clients":
            return SimpleNamespace(data=[{
                "id": _ENUTRI_UUID, "client_id": "enutri", "pixel_id": "enutri-4sph",
                "name": "Enutri", "currency": "BRL",
            }])
        if self.name == "daily_inventory_snapshots":
            return SimpleNamespace(data=[{
                "snapshot_date": "2026-12-18",
                "catalog_active_products": 200, "catalog_out_of_stock": 40, "catalog_out_of_stock_pct": 20.0,
                "merchant_total_offers": 436, "merchant_out_of_stock": 0, "merchant_out_of_stock_pct": 0.0,
                "synced_at": "2026-12-18T07:35:00+00:00",
            }])
        if self.name == "pixel_hourly_health":
            return SimpleNamespace(data=[{
                "pixel_id": "enutri-4sph", "hour_utc": "2026-12-18T18:00:00+00:00",
                "events_count": 350, "last_event_at": "2026-12-18T18:55:00+00:00",
                "hours_since_last_event": 0.08, "store_orders_24h": 31,
                "alert_pixel_stopped_24h": False, "synced_at": "2026-12-18T19:05:00+00:00",
            }])
        if self.name == "daily_conversion_composition":
            return SimpleNamespace(data=[{
                "date": "2026-12-17", "platform": "google_ads",
                "campaign_id": "123", "campaign_name": "[NL].Pmax.loja-fisica",
                "conversion_action_name": "Store visits",
                "conversions": 26.0, "conversion_value": 26.0,
                "is_fixed_value": True, "is_physical_store": True,
                "synced_at": "2026-12-18T07:45:00+00:00",
            }])
        if self.name == "tracking_order_matches":
            return SimpleNamespace(data=[
                {"shadow_ga4": {"consent_analytics": True}, "ga4_send_result": "sent", "order_created_at": "2026-12-17T10:00:00+00:00"},
                {"shadow_ga4": {"consent_analytics": False}, "ga4_send_result": "skipped:analytics_consent_not_granted", "order_created_at": "2026-12-17T11:00:00+00:00"},
                {"shadow_ga4": {}, "ga4_send_result": None, "order_created_at": "2026-12-17T12:00:00+00:00"},
            ])
        return SimpleNamespace(data=[])


class _FakeSB:
    def table(self, name: str):
        return _FakeTbl(name)


def test_fixed_value_detection():
    assert _is_fixed_value_conversion(26.0, 26.0, "Página de Produto") is True
    assert _is_fixed_value_conversion(11.0, 18771.58, "Simprosys GSF Purchase") is False


def test_canonical_consent_summary_separates_granted_denied_unknown():
    res = build_consent_summary(_FakeSB(), _ENUTRI_UUID, "enutri", days=30)
    oc = res["orders_consent"]
    assert oc["total_matched_orders"] == 3
    assert oc["analytics_granted"] == 1
    assert oc["analytics_denied"] == 1
    assert oc["analytics_unknown"] == 1
    assert oc["ga4_dispatch_blocked_no_consent"] == 1
    assert oc["ga4_dispatch_sent"] == 1
    assert res["synced_at"] == "2026-12-17T12:00:00+00:00"


def test_hermes_historical_series_endpoints_require_auth_and_return_synced_at(monkeypatch):
    monkeypatch.setattr(agency_auth.settings, "AGENCY_API_HERMES_KEY", "hermes-secret")
    monkeypatch.setattr(router_mod, "_get_db", lambda: _FakeSB())
    app = FastAPI()
    app.include_router(router_mod.router)
    client = TestClient(app)

    paths = [
        "/agency/v1/clients/enutri-4sph/inventory/daily?days=30",
        "/agency/v1/clients/enutri-4sph/pixel/hourly-health?hours=48",
        "/agency/v1/clients/enutri-4sph/conversions/daily-composition?days=30",
        "/agency/v1/clients/enutri-4sph/consent/summary?days=30",
    ]
    for p in paths:
        assert client.get(p).status_code == 401, p
        r = client.get(p, headers={"Authorization": "Bearer hermes-secret"})
        assert r.status_code == 200, (p, r.text)
        body = r.json()
        assert body.get("synced_at") is not None, p
        assert body.get("source") is not None, p


def test_d02_command_center_tracking_card_uses_canonical_consent_summary(monkeypatch):
    from app.core import command_center as cc_mod

    res = cc_mod.load_command_center_view(_ENUTRI_UUID, "enutri", days=30, sb=_FakeSB())
    trk = res.get("tracking_status") or {}
    assert trk["ga4_dispatch_sent_7d"] == 1
    assert trk["lgpd_no_consent_7d"] == 1


def test_daily_conversion_composition_persists_primary_and_all_conversions_with_role():
    from unittest.mock import patch
    from app.core.historical_series import collect_daily_conversion_composition

    written: list[dict] = []

    class _FakeUpsertTbl:
        def __init__(self, name):
            self.name = name

        def select(self, *_a, **_kw): return self
        def eq(self, *_a, **_kw): return self
        def upsert(self, rows, **_kw):
            written.extend(rows)
            return self

        def execute(self):
            class _R:
                def __init__(self, data): self.data = data
            if self.name == "clients":
                return _R([{"id": "c-lk", "client_id": "lk-sneakers", "google_ads_customer_id": "123", "google_ads_refresh_token": "tok"}])
            return _R(written)

    class _FakeDB:
        def table(self, name): return _FakeUpsertTbl(name)

    def _fake_gaql(_cid, _tok, query, **_kw):
        if "FROM conversion_action" in query:
            return [
                {"conversionAction": {"name": "Google Shopping App Purchase", "primaryForGoal": True}},
                {"conversionAction": {"name": "Add to Cart", "primaryForGoal": False}},
            ]
        return [
            {
                "segments": {"date": "2026-12-16", "conversionActionName": "Google Shopping App Purchase"},
                "campaign": {"id": "10", "name": "NL Shopping Sneakers"},
                "metrics": {"conversions": 1.0, "conversionsValue": 2340.0, "allConversions": 1.0, "allConversionsValue": 2340.0},
            },
            {
                "segments": {"date": "2026-12-16", "conversionActionName": "Add to Cart"},
                "campaign": {"id": "10", "name": "NL Shopping Sneakers"},
                "metrics": {"conversions": 0.0, "conversionsValue": 0.0, "allConversions": 45.0, "allConversionsValue": 0.0},
            },
        ]

    with patch("app.services.crypto.decrypt_client_secrets", side_effect=lambda x: x), \
         patch("app.services.google_ads._gaql_search_stream", side_effect=_fake_gaql):
        res = collect_daily_conversion_composition(_FakeDB(), days=2)

    assert res["rows_written"] == 2
    by_act = {r["conversion_action_name"]: r for r in written}
    assert by_act["Google Shopping App Purchase"]["conversion_role"] == "primary"
    assert by_act["Google Shopping App Purchase"]["conversions"] == 1.0
    assert by_act["Google Shopping App Purchase"]["all_conversions"] == 1.0
    assert by_act["Add to Cart"]["conversion_role"] == "secondary"
    assert by_act["Add to Cart"]["conversions"] == 0.0
    assert by_act["Add to Cart"]["all_conversions"] == 45.0


def test_daily_inventory_snapshots_computes_variant_denominator_alongside_products():
    from datetime import date
    from app.core.historical_series import collect_daily_inventory_snapshots

    written: list[dict] = []

    class _Tbl:
        def __init__(self, name):
            self.name = name

        def select(self, *_a, **_kw): return self
        def eq(self, *_a, **_kw): return self
        def order(self, *_a, **_kw): return self
        def limit(self, *_a, **_kw): return self
        def range(self, *_a, **_kw): return self
        def upsert(self, row, **_kw):
            written.append(row)
            return self

        def execute(self):
            class _R:
                def __init__(self, data): self.data = data
            if self.name == "clients":
                return _R([{"id": "c-lk", "client_id": "lk-sneakers"}])
            if self.name == "catalog_variants":
                # 2 parent products (p1 has 1 in-stock + 2 OOS variants -> parent in-stock; p2 has 2 OOS variants -> parent OOS)
                # Products: 2 active, 1 OOS (50.0%) | Variants: 5 active, 4 OOS (80.0%)
                return _R([
                    {"source_product_id": "p1", "is_active": True, "inventory_quantity": 3},
                    {"source_product_id": "p1", "is_active": True, "inventory_quantity": 0},
                    {"source_product_id": "p1", "is_active": True, "inventory_quantity": 0},
                    {"source_product_id": "p2", "is_active": True, "inventory_quantity": 0},
                    {"source_product_id": "p2", "is_active": True, "inventory_quantity": 0},
                ])
            return _R([])

    class _DB:
        def table(self, name): return _Tbl(name)

    res = collect_daily_inventory_snapshots(_DB(), snapshot_date=date(2026, 12, 19))
    assert res["written"] == 1
    row = written[0]
    assert row["catalog_active_products"] == 2
    assert row["catalog_out_of_stock"] == 1
    assert row["catalog_out_of_stock_pct"] == 50.0
    assert row["catalog_active_variants"] == 5
    assert row["catalog_out_of_stock_variants"] == 4
    assert row["catalog_out_of_stock_variants_pct"] == 80.0
