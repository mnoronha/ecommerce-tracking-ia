from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from app.core.ads_optimizations import split_google_campaign_summary
from app.services import spend_sync


def test_lk_13_and_16_dec_online_split_excludes_physical_and_fixed_1_0():
    rows_13 = [
        {"campaign_name": "[NL].Pmax.loja-fisica", "spend": 426.02, "conversions": 113.0, "revenue": 113.0},
        {"campaign_name": "[NL] PMax | Roupas | Streetwear & Athleisure", "spend": 780.46, "conversions": 4.0, "revenue": 2696.64},
        {"campaign_name": "NL [Pmax - Marcas Top]", "spend": 1404.18, "conversions": 3.0, "revenue": 8789.95},
        {"campaign_name": "NL Shopping Sneakers", "spend": 1187.05, "conversions": 3.0, "revenue": 5034.99},
        {"campaign_name": "[NL] [MEIO] | Demand Gen | Tráfego", "spend": 566.52, "conversions": 1.0, "revenue": 2250.00},
        {"campaign_name": "[NL] Brasil | Search - Marca", "spend": 6.70, "conversions": 0.0, "revenue": 0.0},
    ]
    s13 = split_google_campaign_summary(rows_13)
    assert s13["online_purchases"] == 11.0
    assert s13["online_revenue"] == 18771.58
    assert s13["local_conversions"] == 113.0

    rows_16 = [
        {"campaign_name": "[NL].Pmax.loja-fisica", "spend": 423.65, "conversions": 125.0, "revenue": 125.0},
        {"campaign_name": "[NL] PMax | Roupas | Streetwear & Athleisure", "spend": 767.19, "conversions": 5.0, "revenue": 4657.49},
        {"campaign_name": "NL [Pmax - Marcas Top]", "spend": 1359.00, "conversions": 4.0, "revenue": 16188.22},
        {"campaign_name": "NL Shopping Sneakers", "spend": 1193.21, "conversions": 4.0, "revenue": 6889.97},
        {"campaign_name": "[NL] [MEIO] | Demand Gen | Tráfego", "spend": 562.87, "conversions": 0.0, "revenue": 0.0},
        {"campaign_name": "[NL] Brasil | Search - Marca", "spend": 3.41, "conversions": 0.0, "revenue": 0.0},
    ]
    s16 = split_google_campaign_summary(rows_16)
    assert s16["online_purchases"] == 13.0
    assert s16["online_revenue"] == 27735.68
    assert s16["local_conversions"] == 125.0


def test_fetch_google_spend_separates_local_and_fixed_1_0(monkeypatch):
    monkeypatch.setattr(spend_sync, "_get_google_token", lambda _rt: "tok")
    monkeypatch.setattr(spend_sync.settings, "GOOGLE_ADS_DEVELOPER_TOKEN", "dev")
    monkeypatch.setattr(spend_sync.settings, "GOOGLE_ADS_OAUTH_CLIENT_ID", "cid")
    monkeypatch.setattr(spend_sync.settings, "GOOGLE_ADS_OAUTH_CLIENT_SECRET", "sec")

    def fake_post(_url, json=None, **_kwargs):
        q = json["query"]
        if "conversion_action_category" in q:
            return SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "results": [
                        {"campaign": {"name": "[NL].Pmax.loja-fisica"}, "segments": {"conversionActionCategory": "STORE_VISIT"}, "metrics": {"conversions": 113, "conversionsValue": 113}},
                        {"campaign": {"name": "NL Shopping Sneakers"}, "segments": {"conversionActionCategory": "PAGE_VIEW"}, "metrics": {"conversions": 26, "conversionsValue": 26}},
                        {"campaign": {"name": "NL Shopping Sneakers"}, "segments": {"conversionActionCategory": "PURCHASE"}, "metrics": {"conversions": 11, "conversionsValue": 18771.58}},
                    ]
                },
            )
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "results": [
                    {"campaign": {"name": "[NL].Pmax.loja-fisica"}, "metrics": {"costMicros": 426020000, "impressions": 1000, "clicks": 50}},
                    {"campaign": {"name": "NL Shopping Sneakers"}, "metrics": {"costMicros": 1187050000, "impressions": 5000, "clicks": 200}},
                ]
            },
        )

    monkeypatch.setattr(spend_sync.httpx, "post", fake_post)
    out = spend_sync._fetch_google_spend("162-897-1213", "rtok", date(2026, 12, 13))
    assert out["spend"] == 1613.07
    assert out["conversions"] == 11.0
    assert out["conversion_value"] == 18771.58
    assert out["local_conversions"] == 113.0


def test_d01_lk_true_daily_13_and_16_dec_from_daily_composition():
    # True single-day Google Ads values (13/12 and 16/12) vs 7d rolling snapshot above:
    # 13/12: 0 online purchases / R$ 0.00 (26 local directions R$ 26.00 on physical store)
    daily_13 = [
        {"campaign_name": "[NL].Pmax.loja-fisica", "spend": 60.0, "conversions": 26.0, "revenue": 26.0},
        {"campaign_name": "NL Shopping Sneakers", "spend": 250.0, "conversions": 0.0, "revenue": 0.0},
    ]
    s13_daily = split_google_campaign_summary(daily_13)
    assert s13_daily["online_purchases"] == 0.0
    assert s13_daily["online_revenue"] == 0.0
    assert s13_daily["local_conversions"] == 26.0

    # 16/12: 2 online purchases / R$ 4.680,00 (17 local directions R$ 17.00 on physical store)
    daily_16 = [
        {"campaign_name": "[NL].Pmax.loja-fisica", "spend": 60.0, "conversions": 17.0, "revenue": 17.0},
        {"campaign_name": "NL Shopping Sneakers", "spend": 280.0, "conversions": 1.0, "revenue": 2340.00},
        {"campaign_name": "[NL] [MEIO] | Demand Gen | Tráfego", "spend": 120.0, "conversions": 1.0, "revenue": 2340.00},
    ]
    s16_daily = split_google_campaign_summary(daily_16)
    assert s16_daily["online_purchases"] == 2.0
    assert s16_daily["online_revenue"] == 4680.00
    assert s16_daily["local_conversions"] == 17.0


def test_d01_campaign_waste_uses_only_latest_snapshot_never_sums_days():
    from datetime import datetime, timezone
    from app.services.ai_auto_insights import _check_campaign_waste

    class _Tbl:
        def select(self, *_a, **_k): return self
        def eq(self, *_a, **_k): return self
        def gte(self, *_a, **_k): return self
        def order(self, *_a, **_k): return self
        def range(self, *_a, **_k): return self
        def execute(self):
            return SimpleNamespace(data=[
                {"campaign_name": "Camp X", "platform": "google", "spend": 400.0, "conversions": 0, "date": "2026-12-17"},
                {"campaign_name": "Camp X", "platform": "google", "spend": 380.0, "conversions": 0, "date": "2026-12-16"},
                {"campaign_name": "Camp X", "platform": "google", "spend": 350.0, "conversions": 0, "date": "2026-12-15"},
            ])

    class _SB:
        def table(self, _n): return _Tbl()

    res = _check_campaign_waste(_SB(), "uuid-1", datetime(2026, 12, 18, tzinfo=timezone.utc))
    assert res is not None
    # Must report ONLY latest snapshot (400.0), NEVER sum 400+380+350=1130.0
    assert res["data"]["total_waste"] == 400.0
