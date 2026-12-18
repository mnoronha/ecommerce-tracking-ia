"""Isolated unit tests for ai_auto_insights (_online_orders & 4 order-based rules)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.services import ai_auto_insights


def _mock_sb_orders(rows_sequence: list[list[dict]]):
    """Build a mock Supabase client capturing the selected columns on `orders`."""
    sb = MagicMock()
    selected_cols: list[str] = []
    call_idx = {"i": 0}

    def _table(name: str):
        t = MagicMock()
        if name == "orders":
            def _select(cols: str):
                selected_cols.append(cols)
                q = MagicMock()
                q.eq.return_value = q
                q.gt.return_value = q
                q.gte.return_value = q
                q.lt.return_value = q

                def _exec():
                    idx = min(call_idx["i"], len(rows_sequence) - 1)
                    call_idx["i"] += 1
                    return SimpleNamespace(data=rows_sequence[idx])

                q.execute.side_effect = _exec
                return q

            t.select.side_effect = _select
        return t

    sb.table.side_effect = _table
    return sb, selected_cols


def test_online_orders_uses_order_source_name_and_excludes_offline_and_cancelled():
    rows = [
        {"total_price": 100.0, "order_source_name": "web", "cancelled_at": None},
        {"total_price": 200.0, "order_source_name": None, "cancelled_at": None},
        {"total_price": 300.0, "order_source_name": "pos", "cancelled_at": None},
        {"total_price": 400.0, "order_source_name": "shopify_draft_order", "cancelled_at": None},
        {"total_price": 500.0, "order_source_name": "web", "cancelled_at": "2026-12-10T12:00:00Z"},
    ]
    sb, selected_cols = _mock_sb_orders([rows])

    out = ai_auto_insights._online_orders(sb, "client-1", "2026-12-01T00:00:00+00:00")

    assert len(selected_cols) == 1
    assert "order_source_name" in selected_cols[0]
    assert ", source_name" not in selected_cols[0]
    assert [r["total_price"] for r in out] == [100.0, 200.0]


def test_all_four_order_based_rule_checks_execute_cleanly():
    now = datetime(2026, 12, 11, 7, 30, 0, tzinfo=timezone.utc)
    # 1. Revenue anomaly: yesterday = 100, prev 4 days = 1000 each -> drop 90%
    yday_rows = [{"total_price": 100.0, "order_source_name": "web", "cancelled_at": None, "created_at": "2026-12-10T10:00:00Z"}]
    week_rows = [
        {"total_price": 1000.0, "order_source_name": "web", "cancelled_at": None, "created_at": f"2026-12-0{d}T10:00:00Z"}
        for d in (6, 7, 8, 9)
    ]
    sb_rev, cols_rev = _mock_sb_orders([yday_rows, week_rows])
    ins_rev = ai_auto_insights._check_revenue_anomaly(sb_rev, "c1", now)
    assert ins_rev is not None and ins_rev["data"]["rule_key"] == "revenue_anomaly"
    assert all("order_source_name" in c for c in cols_rev)

    # 2. CAPI coverage: 2/6 sent = 33% -> critical
    capi_rows = [
        {"total_price": 100.0, "order_source_name": "web", "cancelled_at": None, "capi_sent": i < 2}
        for i in range(6)
    ]
    sb_capi, _ = _mock_sb_orders([capi_rows])
    ins_capi = ai_auto_insights._check_capi_coverage(sb_capi, "c1", now)
    assert ins_capi is not None and ins_capi["data"]["rule_key"] == "capi_coverage"

    # 3. GCLID coverage: 1/6 google orders with gclid = 17% -> warning
    gclid_rows = [
        {
            "total_price": 100.0,
            "order_source_name": "web",
            "cancelled_at": None,
            "utm_source": "google",
            "google_match_type": "gclid" if i == 0 else "enhanced_only",
        }
        for i in range(6)
    ]
    sb_gclid, _ = _mock_sb_orders([gclid_rows])
    ins_gclid = ai_auto_insights._check_gclid_coverage(sb_gclid, "c1", now)
    assert ins_gclid is not None and ins_gclid["data"]["rule_key"] == "gclid_coverage"

    # 4. Retention: 0/12 returning -> critical
    ret_rows = [
        {"total_price": 100.0, "order_source_name": "web", "cancelled_at": None, "is_first_purchase": True}
        for _ in range(12)
    ]
    sb_ret, _ = _mock_sb_orders([ret_rows])
    ins_ret = ai_auto_insights._check_retention(sb_ret, "c1", now)
    assert ins_ret is not None and ins_ret["data"]["rule_key"] == "retention_low"


def test_capi_and_gclid_coverage_suppressed_when_conversion_sends_disabled(monkeypatch):
    monkeypatch.setenv("CONVERSION_SENDS_DISABLED", "*")
    monkeypatch.delenv("CONVERSION_SENDS_ALLOW", raising=False)

    now = datetime(2026, 12, 11, 7, 30, 0, tzinfo=timezone.utc)
    orders_rows = [
        {
            "total_price": 100.0,
            "order_source_name": "web",
            "cancelled_at": None,
            "capi_sent": False,
            "utm_source": "google",
            "google_match_type": None,
        }
        for _ in range(10)
    ]
    sb, selected_cols = _mock_sb_orders([orders_rows])

    assert ai_auto_insights._check_capi_coverage(sb, "c1", now) is None
    assert ai_auto_insights._check_gclid_coverage(sb, "c1", now) is None
    # Suppressed before hitting the database
    assert selected_cols == []


def test_check_campaign_waste_queries_ad_campaigns_not_ad_spend():
    now = datetime(2026, 12, 11, 7, 30, 0, tzinfo=timezone.utc)
    sb = MagicMock()
    queried_tables: list[str] = []
    selected_cols: list[str] = []

    def _table(name: str):
        queried_tables.append(name)
        t = MagicMock()

        def _select(cols: str):
            selected_cols.append(cols)
            q = MagicMock()
            q.eq.return_value = q
            q.gte.return_value = q
            q.order.return_value = q
            q.range.return_value = q
            q.execute.return_value = SimpleNamespace(
                data=[
                    {"campaign_name": "PMax Teste", "platform": "google", "spend": 380.0, "conversions": 0, "date": "2026-12-10"},
                    {"campaign_name": "PMax Teste", "platform": "google", "spend": 350.0, "conversions": 0, "date": "2026-12-09"},
                    {"campaign_name": "Search Marca", "platform": "google", "spend": 500.0, "conversions": 12, "date": "2026-12-10"},
                ]
            )
            return q

        t.select.side_effect = _select
        return t

    sb.table.side_effect = _table
    ins = ai_auto_insights._check_campaign_waste(sb, "c1", now)

    assert queried_tables == ["ad_campaigns"]
    assert selected_cols == ["campaign_name, platform, spend, conversions, date"]
    assert ins is not None
    assert ins["data"]["rule_key"] == "campaign_waste"
    assert ins["data"]["total_waste"] == 380.0
    assert ins["data"]["campaigns"][0]["name"] == "PMax Teste"
    assert ins["data"]["campaigns"][0]["channel"] == "google"
