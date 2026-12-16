from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.core.opportunity_results import (
    build_weekly_value_from_results,
    compute_control_comparison,
    compute_delta_value_brl,
    detect_window_commercial_overlap,
    extract_product_ids,
    register_task_execution_results,
    run_pending_opportunity_measurements,
)


def test_extract_product_ids_and_commercial_overlap():
    pids = extract_product_ids([
        "shopify_product:111",
        "outside_feed:222",
        "shopify_product:111",
        "other:333",
    ])
    assert pids == ["111", "222"]

    # Overlaps Black Friday 2026 (27/11/2026)
    overlap, events = detect_window_commercial_overlap(
        date(2026, 11, 20), date(2026, 12, 3),
        date(2026, 12, 4), date(2026, 12, 17),
    )
    assert overlap is True
    assert any("Black Friday" in e["name"] for e in events)


def test_compute_delta_value_brl_by_group():
    assert compute_delta_value_brl(
        "pmax_bestsellers",
        {"revenue_v2": 1000.0, "spend": 100.0},
        {"revenue_v2": 1500.0, "spend": 150.0},
    ) == 500.0

    # OP-01/OP-02 uses net (revenue - spend)
    assert compute_delta_value_brl(
        "op01_op02_review",
        {"revenue_v2": 500.0, "spend": 400.0},
        {"revenue_v2": 500.0, "spend": 100.0},
    ) == 300.0

    assert compute_delta_value_brl("ga4_exclude_pagbrasil", {}, {}) is None


def test_register_task_execution_results_creates_14d_pending_and_30d_pending():
    db = MagicMock()
    db.table.return_value.insert.return_value.execute.return_value = SimpleNamespace(data=[{}])
    db.table.return_value.upsert.return_value.execute.side_effect = lambda: SimpleNamespace(
        data=[{"id": "res-1"}]
    )

    with patch(
        "app.core.opportunity_results.paginate_query",
        return_value=[
            {"source_product_id": "111", "units_sold": 10, "revenue_v2": 3000.0, "ads_cost": 300.0, "ads_clicks": 50, "ads_impressions": 1000}
        ],
    ):
        rows = register_task_execution_results(
            db,
            "client-uuid",
            "lk-sneakers",
            {"id": "exec-1", "group_key": "pmax_bestsellers", "completed_date": "2026-12-10", "completed_by": "maicon"},
            ["shopify_product:111"],
            today=date(2026, 12, 16),
        )

    assert len(rows) == 2
    assert db.table.return_value.upsert.call_count == 2


def test_run_pending_opportunity_measurements_updates_due_rows():
    db = MagicMock()
    pending_row = {
        "id": "res-14",
        "client_id": "client-uuid",
        "execution_id": "exec-1",
        "group_key": "pmax_bestsellers",
        "action_key": "group:pmax_bestsellers",
        "window_days": 14,
        "after_start": "2026-11-25",
        "after_end": "2026-12-08",
        "before_metrics": {"units": 5, "revenue_v2": 1000.0, "spend": 100.0, "roas": 10.0},
    }
    db.table.return_value.select.return_value.in_.return_value.execute.return_value = SimpleNamespace(
        data=[{"id": "exec-1", "item_keys": ["shopify_product:111"]}]
    )

    with patch(
        "app.core.opportunity_results.paginate_query",
        side_effect=[
            [pending_row],
            [{"source_product_id": "111", "units_sold": 8, "revenue_v2": 1800.0, "ads_cost": 150.0, "ads_clicks": 40, "ads_impressions": 800}],
        ],
    ):
        out = run_pending_opportunity_measurements(sb=db, today=date(2026, 12, 16))

    assert out == {"checked": 1, "measured": 1, "errors": 0}
    update_call = db.table.return_value.update.call_args[0][0]
    assert update_call["status"] == "MEASURED"
    assert update_call["delta_value_brl"] == 800.0


def test_compute_control_comparison_and_weekly_value_copy():
    cmp = compute_control_comparison(
        {"revenue_v2": 1000.0},
        {"revenue_v2": 1300.0},  # +30%
        {"revenue_v2": 10000.0},
        {"revenue_v2": 11000.0},  # +10%
    )
    assert cmp["task_variation_pct"] == 30.0
    assert cmp["control_variation_pct"] == 10.0
    assert cmp["delta_vs_control_pct"] == 20.0
    assert cmp["delta_vs_control_brl"] == 200.0


def test_build_weekly_value_from_results_aggregates_measured():
    db = MagicMock()
    measured = [
        {
            "group_key": "pmax_bestsellers",
            "window_days": 14,
            "delta_value_brl": 1200.5,
            "after_metrics": {"control": {"delta_vs_control_brl": 850.0}},
            "commercial_calendar_overlap": False,
        },
        {
            "group_key": "op01_op02_review",
            "window_days": 14,
            "delta_value_brl": 350.0,
            "after_metrics": {"control": {"delta_vs_control_brl": 200.0}},
            "commercial_calendar_overlap": False,
        },
    ]
    executed = [{"group_key": "pmax_bestsellers", "completed_date": "2026-12-10", "items_count": 14}]
    db.table.return_value.select.return_value.eq.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value = SimpleNamespace(
        data=measured
    )
    db.table.return_value.select.return_value.eq.return_value.gte.return_value.lte.return_value.order.return_value.execute.return_value = SimpleNamespace(
        data=executed
    )

    block = build_weekly_value_from_results(db, "client-uuid", date(2026, 12, 7), date(2026, 12, 13))
    assert block is not None
    assert block["observed_variation_brl"] == 1550.5
    assert block["delta_vs_control_brl"] == 1050.0
    assert "Variação observada" in block["summary"]
    assert "variação acima do restante da conta" in block["summary"]
    assert "ganho" not in block["summary"].lower()
    assert len(block["measured_results"]) == 2
    assert len(block["executed_in_week"]) == 1
