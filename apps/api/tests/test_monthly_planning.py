from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from app.core.monthly_planning import (
    compute_daily_tracking,
    compute_monthly_baseline,
    simulate_monthly_plan,
    upsert_monthly_plan,
)


def test_simulate_monthly_plan_applies_fees_and_shipping():
    out = simulate_monthly_plan({
        "scope_mode": "blended",
        "direction": "inverse",
        "revenue_base": "paid",
        "target_revenue": "20000",
        "cps": "2.00",
        "conversion_rate": "0.02",
        "average_ticket": "301.97",
        "approval_rate_value": "1",
        "approval_rate_orders": "1",
        "reversal_rate": "0",
        "payment_fee_pct": "4.0",
        "avg_shipping_brl": "25.00",
        "margin_pct": "40",
    })
    assert out["status"] == "OK"
    assert out["investment"] == 6623.17
    assert out["payment_fee_cost_brl"] == 800.0
    assert out["net_revenue_after_fees_brl"] < 20000.0
    assert out["margin_status"] == "OK"
    assert out["margin_note"] is None
    assert out["break_even_roas"] == 2.5


def test_simulate_monthly_plan_without_margin_returns_unknown_and_no_profit_or_breakeven():
    out = simulate_monthly_plan({
        "scope_mode": "blended",
        "direction": "inverse",
        "revenue_base": "paid",
        "target_revenue": "20000",
        "cps": "2.00",
        "conversion_rate": "0.02",
        "average_ticket": "301.97",
        "approval_rate_value": "1",
        "approval_rate_orders": "1",
        "reversal_rate": "0",
        "payment_fee_pct": "4.0",
        "avg_shipping_brl": "25.00",
        "margin_pct": None,
    })
    assert out["status"] == "OK"
    assert out["margin_status"] == "UNKNOWN"
    assert out["margin_note"] == "Margem não informada"
    assert out["break_even_roas"] is None
    assert out["estimated_contribution_brl"] is None


def test_baseline_and_daily_tracking_with_mock_db():
    class _FakeTbl:
        def __init__(self, name: str, store: dict):
            self.name = name
            self.store = store
            self._upsert = None
        def select(self, *_a, **_k): return self
        def eq(self, *_a, **_k): return self
        def gte(self, *_a, **_k): return self
        def lte(self, *_a, **_k): return self
        def order(self, *_a, **_k): return self
        def range(self, *_a, **_k): return self
        def limit(self, *_a, **_k): return self
        def upsert(self, rows, **_k):
            self._upsert = rows
            return self
        def execute(self):
            if self._upsert is not None:
                self.store["plans"] = list(self._upsert)
                return SimpleNamespace(data=self._upsert)
            if self.name == "core_daily_reconciliation":
                return SimpleNamespace(data=[
                    {"date": "2026-12-01", "channel_scope": "online", "orders_count": 10, "cancelled_orders_count": 1, "net_merchandise_revenue_v2": 10000, "shipping_total": 300, "ad_spend_total": 1000},
                    {"date": "2026-12-02", "channel_scope": "online", "orders_count": 20, "cancelled_orders_count": 2, "net_merchandise_revenue_v2": 20000, "shipping_total": 600, "ad_spend_total": 2000},
                ])
            if self.name == "core_client_truth":
                return SimpleNamespace(data=[{"client_truth": {"economics_avg_margin_pct": 45.0}}])
            return SimpleNamespace(data=[])

    class _FakeSB:
        def __init__(self):
            self.store = {"plans": []}
        def table(self, name):
            return _FakeTbl(name, self.store)

    sb = _FakeSB()
    base = compute_monthly_baseline(sb, "uuid-lk", "lk-sneakers", today_brt=date(2026, 12, 17))
    assert base["orders_paid_30d"] == 30
    assert base["revenue_v2_online_30d"] == 30000.0
    assert base["margin_pct"] == 45.0

    saved = upsert_monthly_plan(
        "uuid-lk",
        "lk-sneakers",
        "2026-12",
        {"target_revenue_brl": 310000, "planned_spend_brl": 31000, "payment_fee_pct": 3.5},
        sb=sb,
    )
    assert saved["plan"]["month_ref"] == "2026-12"

    daily = compute_daily_tracking(sb, "uuid-lk", "2026-12", saved["plan"], today_brt=date(2026, 12, 3))
    assert daily["days_in_month"] == 31
    assert daily["closed_days"] == 2
    assert daily["mtd_realized_revenue_brl"] == 30000.0
    assert daily["mtd_planned_revenue_brl"] == 20000.0
    assert daily["revenue_pacing_pct"] == 150.0
