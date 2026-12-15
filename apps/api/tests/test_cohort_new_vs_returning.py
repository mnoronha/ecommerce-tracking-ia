"""Unit tests for New vs. Returning Customers cohort (email_hash, Receita v2, 30/60/90d)."""

from __future__ import annotations

from datetime import date

from app.core.cohort_new_vs_returning import compute_new_vs_returning_from_rows


def test_new_vs_returning_classifies_first_order_and_repeat_across_windows():
    orders = [
        # Customer A bought 120 days ago -> returning when buying again in last 30d
        {
            "id": "o1",
            "email_hash": "hash_a",
            "financial_status": "paid",
            "cancelled_at": None,
            "subtotal_price": 100.0,
            "current_subtotal_price": 100.0,
            "total_price": 115.0,
            "paid_at": "2026-08-01T15:00:00+00:00",
            "created_at": "2026-08-01T15:00:00+00:00",
            "order_source_name": "pos",
        },
        # Customer A repeat online within 30d
        {
            "id": "o2",
            "email_hash": "hash_a",
            "financial_status": "paid",
            "cancelled_at": None,
            "subtotal_price": 200.0,
            "current_subtotal_price": 200.0,
            "total_price": 220.0,
            "paid_at": "2026-12-10T15:00:00+00:00",
            "created_at": "2026-12-10T15:00:00+00:00",
            "order_source_name": "web",
        },
        # Customer B first purchase 45d ago (new in 60d/90d, absent in 30d) + repeat in 30d (returning in 30d)
        {
            "id": "o3",
            "email_hash": "hash_b",
            "financial_status": "paid",
            "cancelled_at": None,
            "subtotal_price": 150.0,
            "current_subtotal_price": 150.0,
            "total_price": 150.0,
            "paid_at": "2026-10-30T15:00:00+00:00",
            "created_at": "2026-10-30T15:00:00+00:00",
            "order_source_name": "web",
        },
        {
            "id": "o4",
            "email_hash": "hash_b",
            "financial_status": "partially_refunded",
            "cancelled_at": None,
            "subtotal_price": 300.0,
            "current_subtotal_price": 250.0,
            "total_price": 300.0,
            "paid_at": "2026-12-12T15:00:00+00:00",
            "created_at": "2026-12-12T15:00:00+00:00",
            "order_source_name": "web",
        },
        # Customer C first purchase in 30d
        {
            "id": "o5",
            "email_hash": "hash_c",
            "financial_status": "paid",
            "cancelled_at": None,
            "subtotal_price": 500.0,
            "current_subtotal_price": 500.0,
            "total_price": 530.0,
            "paid_at": "2026-12-13T15:00:00+00:00",
            "created_at": "2026-12-13T15:00:00+00:00",
            "order_source_name": "web",
        },
        # Unidentified (null email_hash)
        {
            "id": "o6",
            "email_hash": None,
            "financial_status": "paid",
            "cancelled_at": None,
            "subtotal_price": 100.0,
            "current_subtotal_price": 100.0,
            "total_price": 100.0,
            "paid_at": "2026-12-14T15:00:00+00:00",
            "created_at": "2026-12-14T15:00:00+00:00",
            "order_source_name": "web",
        },
        # Cancelled or pending -> excluded
        {
            "id": "o7",
            "email_hash": "hash_d",
            "financial_status": "paid",
            "cancelled_at": "2026-12-14T16:00:00+00:00",
            "subtotal_price": 999.0,
            "current_subtotal_price": 999.0,
            "total_price": 999.0,
            "paid_at": "2026-12-14T15:00:00+00:00",
            "created_at": "2026-12-14T15:00:00+00:00",
            "order_source_name": "web",
        },
        {
            "id": "o8",
            "email_hash": "hash_e",
            "financial_status": "partially_paid",
            "cancelled_at": None,
            "subtotal_price": 999.0,
            "current_subtotal_price": 999.0,
            "total_price": 999.0,
            "paid_at": "2026-12-14T15:00:00+00:00",
            "created_at": "2026-12-14T15:00:00+00:00",
            "order_source_name": "web",
        },
    ]

    res = compute_new_vs_returning_from_rows(
        orders,
        refunds_by_order={"o4": 50.0},
        end_date=date(2026, 12, 14),
    )

    assert res["has_pos_orders"] is True
    assert res["history_earliest_date"] == "2026-08-01"
    assert res["is_history_under_12m"] is True

    w30 = res["scopes"]["online"]["30d"]
    assert w30["total_orders"] == 4
    assert w30["total_revenue_v2"] == 1050.0  # 200 + 250 + 500 + 100
    assert w30["email_hash_coverage_pct"] == 75.0
    assert w30["new"]["orders_count"] == 1
    assert w30["new"]["customers_count"] == 1
    assert w30["new"]["revenue_v2"] == 500.0
    assert w30["returning"]["orders_count"] == 2
    assert w30["returning"]["customers_count"] == 2
    assert w30["returning"]["revenue_v2"] == 450.0
    assert w30["unidentified"]["orders_count"] == 1
    assert w30["unidentified"]["customers_count"] is None
    assert w30["unidentified"]["revenue_v2"] == 100.0

    # 60d includes o3 (Customer B's first purchase = 150) as NEW
    w60 = res["scopes"]["online"]["60d"]
    assert w60["new"]["orders_count"] == 2
    assert w60["new"]["revenue_v2"] == 650.0
    assert w60["returning"]["orders_count"] == 2
    assert w60["returning"]["revenue_v2"] == 450.0


def test_new_vs_returning_empty_returns_null_shares():
    res = compute_new_vs_returning_from_rows([], {}, end_date=date(2026, 12, 14))
    w30 = res["scopes"]["online"]["30d"]
    assert w30["total_orders"] == 0
    assert w30["total_revenue_v2"] == 0.0
    assert w30["email_hash_coverage_pct"] is None
    assert w30["new"]["aov"] is None
    assert w30["new"]["share_of_revenue_pct"] is None
