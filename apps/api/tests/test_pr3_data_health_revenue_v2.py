"""Isolated unit tests for PR 3: Revenue v2 (excluding partially_paid), daily reconciliation, and DH-01/TR-01/RV-01."""
from __future__ import annotations

from datetime import date

from app.core.collectors.business import (
    MER_ONLINE_INCLUDES_PHYSICAL_NOTE,
    REVENUE_DEFINITION_NOTE_V2,
    compute_order_net_merchandise_v2,
)
from app.core.daily_reconciliation import (
    build_daily_reconciliation_rows,
    evaluate_data_health_rules_pure,
)


def test_revenue_v2_excludes_shipping_discounts_refunds_and_partially_paid():
    # Normal paid online order with shipping & discount
    o_paid = {
        "id": "o1",
        "financial_status": "paid",
        "cancelled_at": None,
        "order_source_name": "web",
        "paid_at": "2026-12-08T15:00:00Z",
        "total_price": 420.00,           # subtotal 400 + shipping 20
        "subtotal_price": 400.00,
        "total_discounts": 50.00,
        "total_shipping": 20.00,
        "total_tax": 0.00,
        "current_subtotal_price": 400.00,
    }
    assert compute_order_net_merchandise_v2(o_paid, 0.0) == 400.00
    assert compute_order_net_merchandise_v2(o_paid, 0.0) <= o_paid["total_price"]

    # Partially refunded order where Shopify dropped current_subtotal AND refund table has amount
    o_pref = {
        "id": "o2",
        "financial_status": "partially_refunded",
        "cancelled_at": None,
        "order_source_name": "web",
        "paid_at": "2026-12-08T16:00:00Z",
        "total_price": 1000.00,
        "subtotal_price": 1000.00,
        "total_discounts": 0.00,
        "total_shipping": 0.00,
        "total_tax": 0.00,
        "current_subtotal_price": 600.00,
    }
    # MIN(600, 1000 - 400) = 600 (never double-deducted!)
    assert compute_order_net_merchandise_v2(o_pref, 400.0) == 600.00

    # Partially paid order — MUST be excluded from v2 revenue and reported separately as "pendente de pagamento"
    o_pp = {
        "id": "o3",
        "financial_status": "partially_paid",
        "cancelled_at": None,
        "order_source_name": "web",
        "paid_at": "2026-12-08T17:00:00Z",
        "total_price": 2500.00,
        "subtotal_price": 2500.00,
        "current_subtotal_price": 1500.00,
    }
    # POS paid order (triggers online + pos + all scopes + LK MER note)
    o_pos = {
        "id": "o4",
        "financial_status": "paid",
        "cancelled_at": None,
        "order_source_name": "pos",
        "paid_at": "2026-12-08T18:00:00Z",
        "total_price": 800.00,
        "subtotal_price": 800.00,
        "total_discounts": 0.00,
        "total_shipping": 0.00,
        "total_tax": 0.00,
        "current_subtotal_price": 800.00,
    }
    # Cancelled order — excluded from revenue, counted in cancelled_orders_count
    o_canc = {
        "id": "o5",
        "financial_status": "refunded",
        "cancelled_at": "2026-12-08T19:00:00Z",
        "order_source_name": "web",
        "paid_at": "2026-12-08T14:00:00Z",
        "total_price": 500.00,
        "subtotal_price": 500.00,
        "current_subtotal_price": 0.00,
    }

    rows = build_daily_reconciliation_rows(
        client_uuid="lk-uuid",
        target_dates=[date(2026, 12, 8)],
        orders=[o_paid, o_pref, o_pp, o_pos, o_canc],
        refunds_by_order={"o2": 400.0},
        spend_rows=[
            {"channel": "google_ads", "date": "2026-12-08", "spend": 100.0, "conversions": 2, "conversion_value": 800.0},
            {"channel": "meta_ads", "date": "2026-12-08", "spend": 100.0, "conversions": 1, "conversion_value": 400.0},
        ],
        webhook_rows=[],
        expected_spend_channels={"google_ads", "meta_ads"},
    )

    by_scope = {r["channel_scope"]: r for r in rows}
    assert set(by_scope.keys()) == {"online", "pos", "all"}

    online = by_scope["online"]
    assert online["revenue_metric_version"] == "v2"
    assert online["orders_count"] == 2                 # o1 + o2 only (o3 partially_paid excluded!)
    assert online["cancelled_orders_count"] == 1       # o5
    assert online["net_merchandise_revenue_v2"] == 1000.00  # 400 + 600
    assert online["legacy_revenue_v1"] == 420.00       # o1 only (v1 dropped partially_refunded & kept shipping)
    assert online["mer_v2"] == 5.0                     # 1000 / 200
    assert online["notes"]["partially_paid_orders_count"] == 1
    assert online["notes"]["partially_paid_amount"] == 1500.00
    assert online["notes"]["partially_paid_label"] == "pendente de pagamento"
    assert online["notes"]["revenue_definition_note"] == REVENUE_DEFINITION_NOTE_V2
    assert online["notes"]["mer_scope_note"] == MER_ONLINE_INCLUDES_PHYSICAL_NOTE

    pos = by_scope["pos"]
    assert pos["orders_count"] == 1
    assert pos["net_merchandise_revenue_v2"] == 800.00
    assert pos["mer_v2"] is None  # POS alone never receives media spend MER

    all_scope = by_scope["all"]
    assert all_scope["orders_count"] == 3
    assert all_scope["net_merchandise_revenue_v2"] == 1800.00
    assert all_scope["mer_v2"] == 9.0  # 1800 / 200


def test_mer_is_not_certified_when_expected_spend_channel_is_missing():
    rows = build_daily_reconciliation_rows(
        client_uuid="lk-uuid",
        target_dates=[date(2026, 12, 7)],
        orders=[
            {
                "id": "o1", "financial_status": "paid", "cancelled_at": None,
                "order_source_name": "web", "paid_at": "2026-12-07T15:00:00Z",
                "total_price": 500.0, "subtotal_price": 500.0, "current_subtotal_price": 500.0,
            }
        ],
        refunds_by_order={},
        spend_rows=[{"channel": "google_ads", "date": "2026-12-07", "spend": 100.0}],  # meta_ads missing!
        webhook_rows=[],
        expected_spend_channels={"google_ads", "meta_ads"},
    )
    online = rows[0]
    assert online["mer_v2"] is None
    assert online["reconciliation_status"] == "WARN"
    assert online["notes"]["mer_certified"] is False
    assert online["notes"]["missing_spend_channels"] == ["meta_ads"]


def test_rules_dh01_tr01_rv01_distinguish_lgpd_consent_from_failures_and_block_mer_on_gap():
    expected_7d = [f"2026-12-0{d}" for d in range(4, 10)] + ["2026-12-10"]

    # Case 1: Enutri LGPD consent skips (~33%) must NOT trigger TR-01 when technical capture on consented orders is >= 65%
    recon_lgpd_ok = [
        {
            "date": "2026-12-09",
            "channel_scope": "online",
            "orders_count": 100,
            "ga4_purchases": 62,  # 62% raw, but 35 refused LGPD -> 62/65 = 95.4% tech ratio!
            "webhooks_received": 100,
            "webhooks_rejected": 0,
            "notes": {"ga4_dispatch_no_consent": 35},
        }
    ]
    alerts_ok = evaluate_data_health_rules_pure(
        client_uuid="enutri-uuid",
        client_id="enutri",
        data_sources=[{"source_key": "google_ads:1", "health_state": "HEALTHY"}],
        expected_spend_channels={"google_ads"},
        spend_dates_by_channel={"google_ads": set(expected_7d)},
        expected_7d_dates=expected_7d,
        reconciliation_7d=recon_lgpd_ok,
        phantom_orders_count=0,
    )
    assert alerts_ok == []

    # Case 2: 1-day spend gap triggers DH-01 + RV-01 MER certification block; phantom order triggers RV-01 HIGH
    alerts_bad = evaluate_data_health_rules_pure(
        client_uuid="lk-uuid",
        client_id="lk-sneakers",
        data_sources=[{"source_key": "meta_ads:1", "health_state": "FAILED", "last_error": "HTTP 403"}],
        expected_spend_channels={"meta_ads", "google_ads"},
        spend_dates_by_channel={"meta_ads": set(expected_7d) - {"2026-12-07"}, "google_ads": set(expected_7d)},
        expected_7d_dates=expected_7d,
        reconciliation_7d=[
            {
                "date": "2026-12-09",
                "channel_scope": "online",
                "orders_count": 50,
                "ga4_purchases": 20,  # 40% tech capture with 0 LGPD skips -> TR-01 HIGH
                "webhooks_received": 100,
                "webhooks_rejected": 10,  # 10% rejected -> TR-01 HIGH
                "notes": {"ga4_dispatch_no_consent": 0},
            }
        ],
        phantom_orders_count=2,
        refund_rate_7d=0.20,
        refund_rate_30d=0.05,
        refunds_count_7d=4,
    )
    fps = {a["fingerprint"] for a in alerts_bad}
    assert "DH-01:lk-uuid:meta_ads:1" in fps
    assert "DH-01:lk-uuid:ad_spend_gap:meta_ads" in fps
    assert "TR-01:lk-uuid:ga4_capture_ratio" in fps
    assert "TR-01:lk-uuid:webhook_rejection_rate" in fps
    assert "RV-01:lk-uuid:phantom_null_orders" in fps
    assert "RV-01:lk-uuid:refund_spike" in fps
    assert "RV-01:lk-uuid:mer_uncertified_spend_gap" in fps


def test_portal_revenue_v2_and_data_health_flag_defaults_off_and_is_per_client():
    import importlib
    from unittest.mock import patch
    import pytest
    from fastapi import HTTPException
    v1_router = importlib.import_module("app.agency_api.v1.router")
    from app.core.daily_reconciliation import (
        PORTAL_REVENUE_V2_DATA_HEALTH_FLAG,
        apply_portal_revenue_audience_filter,
        is_portal_revenue_v2_data_health_enabled,
    )

    # Flag strictly defaults to False when missing, None, False, or non-bool
    assert is_portal_revenue_v2_data_health_enabled(None) is False
    assert is_portal_revenue_v2_data_health_enabled({}) is False
    assert is_portal_revenue_v2_data_health_enabled({PORTAL_REVENUE_V2_DATA_HEALTH_FLAG: False}) is False
    assert is_portal_revenue_v2_data_health_enabled({PORTAL_REVENUE_V2_DATA_HEALTH_FLAG: "true"}) is False
    assert is_portal_revenue_v2_data_health_enabled({PORTAL_REVENUE_V2_DATA_HEALTH_FLAG: True}) is True

    raw_metrics = [
        {"metric_key": "revenue_business", "value": 900.0, "unit": "BRL", "value_status": "OK"},
        {"metric_key": "revenue_business_v1", "value": 1000.0, "unit": "BRL", "value_status": "OK"},
        {"metric_key": "total_spend", "value": 200.0, "unit": "BRL", "value_status": "OK"},
        {"metric_key": "mer", "value": 4.5, "unit": "x", "value_status": "OK"},
    ]

    # Agency ALWAYS sees v2 (900 / 200 = 4.5)
    ag_metrics = apply_portal_revenue_audience_filter(raw_metrics, audience="agency", portal_flag_enabled=False)
    ag_by_k = {m["metric_key"]: m["value"] for m in ag_metrics}
    assert ag_by_k["revenue_business"] == 900.0
    assert ag_by_k["mer"] == 4.5

    # Portal with flag OFF (default) stays on legacy v1 (1000 / 200 = 5.0) and hides v1/v2 aux keys
    portal_off = apply_portal_revenue_audience_filter(raw_metrics, audience="portal", portal_flag_enabled=False)
    off_by_k = {m["metric_key"]: m["value"] for m in portal_off}
    assert off_by_k["revenue_business"] == 1000.0
    assert off_by_k["mer"] == 5.0
    assert "revenue_business_v1" not in off_by_k

    # Portal with per-client flag ON receives v2 (900 / 200 = 4.5)
    portal_on = apply_portal_revenue_audience_filter(raw_metrics, audience="portal", portal_flag_enabled=True)
    on_by_k = {m["metric_key"]: m["value"] for m in portal_on}
    assert on_by_k["revenue_business"] == 900.0
    assert on_by_k["mer"] == 4.5

    # Endpoint /data-health: 403 for portal when flag OFF, 200 for agency, 200 for portal when flag ON
    fake_meta = {"id": "00000000-0000-0000-0000-000000000001", "client_id": "lk-sneakers"}
    fake_payload = {"client_id": "lk-sneakers", "revenue_metric_version": "v2", "sources": [], "daily_reconciliation": []}

    with patch.object(v1_router, "_load_client_meta", return_value=fake_meta), \
         patch.object(v1_router, "_load_latest_client_truth", return_value={}), \
         patch.object(v1_router, "_get_db", return_value=None), \
         patch("app.core.daily_reconciliation.load_client_data_health_view", return_value=fake_payload):
        # Portal blocked by default
        with pytest.raises(HTTPException) as exc_info:
            v1_router.get_client_data_health("lk-sneakers", days=30, channel_scope="online", audience="portal")
        assert exc_info.value.status_code == 403
        assert exc_info.value.detail == "data_health_portal_disabled"

        # Agency allowed even with portal flag OFF
        res_ag = v1_router.get_client_data_health("lk-sneakers", days=30, channel_scope="online", audience="agency")
        assert res_ag["revenue_metric_version"] == "v2"

    # When agency turns flag ON for this client, portal gets 200
    with patch.object(v1_router, "_load_client_meta", return_value=fake_meta), \
         patch.object(v1_router, "_load_latest_client_truth", return_value={PORTAL_REVENUE_V2_DATA_HEALTH_FLAG: True}), \
         patch.object(v1_router, "_get_db", return_value=None), \
         patch("app.core.daily_reconciliation.load_client_data_health_view", return_value=fake_payload):
        res_portal_on = v1_router.get_client_data_health("lk-sneakers", days=30, channel_scope="online", audience="portal")
        assert res_portal_on["revenue_metric_version"] == "v2"

