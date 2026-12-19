"""Tests for Enutri empty campaign-performance fix and lead-gen metrics per platform (Clinica/Zipper/Spiti)."""
from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

from app.core.campaign_period import read_with_fallback
from app.core.hermes_read_api import build_leads_summary_by_platform
from app.services.spend_sync import (
    _fetch_google_spend,
    _fetch_meta_spend,
    is_lead_gen_client,
)


def test_enutri_campaign_performance_falls_back_to_latest_ad_campaigns_snapshot():
    class _Tbl:
        def __init__(self, name):
            self.name = name
            self._date_eq = None

        def select(self, *_a, **_kw): return self
        def eq(self, col, val):
            if col == "date":
                self._date_eq = val
            return self
        def is_(self, *_a, **_kw): return self
        def gte(self, *_a, **_kw): return self
        def lte(self, *_a, **_kw): return self
        def like(self, *_a, **_kw): return self
        def order(self, *_a, **_kw): return self
        def limit(self, *_a, **_kw): return self

        def execute(self):
            class _R:
                def __init__(self, data): self.data = data
            if self.name == "core_canonical_report_records":
                return _R([])
            if self.name == "ad_campaigns":
                if self._date_eq is None:
                    return _R([{"date": "2026-12-18"}])
                return _R([
                    {
                        "campaign_id": "2001",
                        "campaign_name": "PMax Todos os Produtos",
                        "spend": 2400.0,
                        "conversions": 48.0,
                        "revenue": 28800.0,
                        "date": "2026-12-18",
                    }
                ])
            return _R([])

    class _DB:
        def table(self, name): return _Tbl(name)

    doc = read_with_fallback(
        _DB(),
        "f7731f1b-d132-4a81-ab9d-1bd37c52b8e5",
        "enutri",
        "google",
        date(2026, 12, 11),
        date(2026, 12, 18),
        None,
    )
    assert doc["source_state"] == "PROVISIONAL"
    assert doc["data_validation"] == "PASS"
    assert len(doc["rows"]) == 1
    assert doc["rows"][0]["campaign_name"] == "PMax Todos os Produtos"
    assert doc["rows"][0]["ecommerce_roas"] == 12.0
    assert "FALLBACK_LATEST_AD_CAMPAIGNS_SNAPSHOT_NO_EXACT_PERIOD_ROLLUP" in doc["limitations"]


def test_lead_gen_client_detection_and_meta_google_lead_extraction():
    assert is_lead_gen_client({"ecommerce_platform": "wordpress"}) is True
    assert is_lead_gen_client({"ecommerce_platform": None}) is True
    assert is_lead_gen_client({"ecommerce_platform": "shopify"}) is False
    assert is_lead_gen_client({"ecommerce_platform": "vnda"}) is False

    # Meta lead-gen extracts lead / messaging actions; e-commerce stays purchase-only
    meta_resp = MagicMock(status_code=200)
    meta_resp.json.return_value = {
        "data": [{
            "spend": "120.50",
            "impressions": "4500",
            "clicks": "95",
            "actions": [
                {"action_type": "onsite_conversion.messaging_conversation_started_7d", "value": "14"},
                {"action_type": "link_click", "value": "95"},
            ],
            "action_values": [],
        }]
    }
    with patch("app.services.spend_sync.httpx.get", return_value=meta_resp):
        lead_m = _fetch_meta_spend("act_123", "tok", date(2026, 12, 18), is_lead_gen=True)
        ecom_m = _fetch_meta_spend("act_123", "tok", date(2026, 12, 18), is_lead_gen=False)
    assert lead_m["conversions"] == 14.0
    assert ecom_m["conversions"] == 0.0

    # Google lead-gen extracts SUBMIT_LEAD_FORM / CONTACT; e-commerce ignores them
    g_spend_resp = MagicMock(status_code=200)
    g_spend_resp.json.return_value = {"results": [{"metrics": {"costMicros": "100000000", "impressions": "1000", "clicks": "50"}}]}
    g_conv_resp = MagicMock(status_code=200)
    g_conv_resp.json.return_value = {
        "results": [
            {
                "campaign": {"name": "Search Leads Clinica"},
                "segments": {"conversionActionCategory": "SUBMIT_LEAD_FORM"},
                "metrics": {"conversions": "8", "conversionsValue": "8"},
            }
        ]
    }
    with patch("app.services.spend_sync.settings") as st, \
         patch("app.services.spend_sync._get_google_token", return_value="tok"), \
         patch("app.services.spend_sync.httpx.post", side_effect=[g_spend_resp, g_conv_resp, g_spend_resp, g_conv_resp]):
        st.GOOGLE_ADS_DEVELOPER_TOKEN = "dev"
        st.GOOGLE_ADS_OAUTH_CLIENT_ID = "cid"
        st.GOOGLE_ADS_OAUTH_CLIENT_SECRET = "sec"
        lead_g = _fetch_google_spend("123", "rtok", date(2026, 12, 18), is_lead_gen=True)
        ecom_g = _fetch_google_spend("123", "rtok", date(2026, 12, 18), is_lead_gen=False)
    assert lead_g["conversions"] == 8.0
    assert lead_g["conversion_value"] == 0.0  # fixed-1.0 guard still applies
    assert ecom_g["conversions"] == 0.0


def test_build_leads_summary_by_platform():
    class _Tbl:
        def select(self, *_a, **_kw): return self
        def eq(self, *_a, **_kw): return self
        def gte(self, *_a, **_kw): return self
        def order(self, *_a, **_kw): return self
        def range(self, *_a, **_kw): return self
        def execute(self):
            class _R:
                data = [
                    {"channel": "meta_ads", "date": "2026-12-18", "spend": 200.0, "impressions": 4000, "clicks": 100, "conversions": 10.0, "updated_at": "2026-12-19T06:00:00+00:00"},
                    {"channel": "google_ads", "date": "2026-12-18", "spend": 150.0, "impressions": 2000, "clicks": 80, "conversions": 5.0, "updated_at": "2026-12-19T06:00:00+00:00"},
                ]
            return _R()

    class _DB:
        def table(self, _name): return _Tbl()

    out = build_leads_summary_by_platform(_DB(), "c-clinica", "clinica-tarcio-caetano", days=30)
    assert out["total_spend_brl"] == 350.0
    assert out["total_leads"] == 15.0
    assert out["blended_cpl_brl"] == 23.33
    assert out["source"] == "ad_spend"
    assert len(out["platforms"]) == 2
