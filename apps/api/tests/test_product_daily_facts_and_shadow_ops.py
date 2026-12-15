"""Unit tests for sparse product_daily_facts aggregation and shadow OP-05/06/09."""

from __future__ import annotations

from app.core.product_daily_facts import (
    aggregate_parent_daily_facts,
    evaluate_shadow_rules_from_facts,
)


def test_aggregate_parent_daily_facts_sums_variants_by_parent_and_date():
    variant_rows = [
        {
            "client_id": "cid-1",
            "fact_date": "2026-12-14",
            "source_variant_id": "v1",
            "source_product_id": "p1",
            "ads_impressions": 100,
            "ads_clicks": 10,
            "ads_cost": 15.0,
            "units_sold": 2,
            "revenue_v2": 1000.0,
            "price": 500.0,
            "benchmark_price": 420.0,
            "price_diff_pct": 19.0,
        },
        {
            "client_id": "cid-1",
            "fact_date": "2026-12-14",
            "source_variant_id": "v2",
            "source_product_id": "p1",
            "ads_impressions": 50,
            "ads_clicks": 5,
            "ads_cost": 5.0,
            "units_sold": 3,
            "revenue_v2": 1500.0,
        },
    ]
    parents = aggregate_parent_daily_facts(variant_rows)
    assert len(parents) == 1
    assert parents[0]["source_product_id"] == "p1"
    assert parents[0]["units_sold"] == 5
    assert parents[0]["revenue_v2"] == 2500.0
    assert parents[0]["ads_cost"] == 20.0
    assert parents[0]["price_diff_pct"] == 19.0


def test_shadow_rules_detect_op05_op06_and_op09_with_benchmark_gate():
    parent_facts = [
        # OP-05 hidden winner + OP-06 overpriced (> 10% above benchmark)
        {
            "source_product_id": "p-winner",
            "units_sold": 10,
            "revenue_v2": 5000.0,
            "ads_cost": 10.0,
            "ads_clicks": 50,
            "ga4_views": 200,
            "price": 550.0,
            "benchmark_price": 450.0,
            "price_diff_pct": 22.2,
        },
        # High spend baseline product to make p-winner < 2% of account ads_cost
        {
            "source_product_id": "p-baseline",
            "units_sold": 4,
            "revenue_v2": 2000.0,
            "ads_cost": 2000.0,
            "ads_clicks": 2000,
            "ga4_views": 5000,
        },
    ]
    variant_facts = [
        {"source_variant_id": "v-conflict", "units_sold": 3, "revenue_v2": 1500.0},
    ]
    conflicts = [
        {
            "source_variant_id": "v-conflict",
            "source_product_id": "p-winner",
            "title": "Tenis Conflito GTIN",
            "quality_flags": {"gtin_conflict": True},
        }
    ]

    findings = evaluate_shadow_rules_from_facts(
        client_uuid="cid-1",
        parent_facts_30d=parent_facts,
        variant_facts_30d=variant_facts,
        total_online_catalog_count=100,
        benchmark_covered_count=25,  # 25% >= 20% gate
        catalog_conflict_flags=conflicts,
        product_titles={"p-winner": "Tenis Winner"},
    )
    rules = {f["rule_code"] for f in findings}
    assert rules == {"OP-05", "OP-06", "OP-09"}

    # Below 20% benchmark coverage gate -> OP-06 must NOT fire
    findings_low_cov = evaluate_shadow_rules_from_facts(
        client_uuid="cid-1",
        parent_facts_30d=parent_facts,
        variant_facts_30d=variant_facts,
        total_online_catalog_count=100,
        benchmark_covered_count=10,  # 10% < 20%
        catalog_conflict_flags=conflicts,
    )
    assert "OP-06" not in {f["rule_code"] for f in findings_low_cov}
