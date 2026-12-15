"""Unit tests for sparse product_daily_facts aggregation and shadow OP-05/06/09 + FEED-GTIN."""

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


def test_shadow_rules_op05_op06_op09_and_feed_gtin_with_explainable_impact():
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
        # Promoted product with media (>= 20 clicks) -> provides similar-product conversion baseline
        {
            "source_product_id": "p-baseline",
            "units_sold": 20,
            "revenue_v2": 10000.0,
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
    variance_diag = {
        "client_id": "lk-sneakers",
        "days": 7,
        "compare_mode": "previous_period",
        "periods": {"baseline": {"start": "2026-12-01", "end": "2026-12-07"}, "current": {"start": "2026-12-08", "end": "2026-12-14"}},
        "decomposition": {"ok": True, "delta_pct": -18.5, "delta_brl": -12500.0, "dominant_driver": "conversion_rate"},
        "commercial_calendar_warning": None,
        "hypotheses": [{"title": "Queda na taxa de conversão"}],
    }

    # With economics margin configured -> OP-05 has explainable numeric impact
    findings = evaluate_shadow_rules_from_facts(
        client_uuid="cid-1",
        parent_facts_30d=parent_facts,
        variant_facts_30d=variant_facts,
        total_online_catalog_count=100,
        benchmark_covered_count=25,
        catalog_conflict_flags=conflicts,
        product_titles={"p-winner": "Tenis Winner"},
        avg_margin_pct=25.0,
        variance_diagnosis=variance_diag,
    )
    by_rule = {f["rule_code"]: f for f in findings}
    assert set(by_rule.keys()) == {"OP-05", "OP-06", "OP-09", "FEED-GTIN"}
    # OP-05: median_promoted_clicks=2000, median_promoted_cvr=20/2000=0.01 -> 20 inc units * 500 ticket * 0.25 margin = 2500
    assert by_rule["OP-05"]["estimated_impact_brl"] == 2500.0
    assert by_rule["OP-05"]["evidence"]["impact_status"] == "estimado"
    assert by_rule["OP-09"]["estimated_impact_brl"] == 12500.0
    assert by_rule["FEED-GTIN"]["estimated_impact_brl"] is None
    assert by_rule["FEED-GTIN"]["evidence"]["impact_status"] == "impacto não estimado"

    # Without economics margin -> OP-05 must show "impacto não estimado"
    findings_no_margin = evaluate_shadow_rules_from_facts(
        client_uuid="cid-1",
        parent_facts_30d=parent_facts,
        variant_facts_30d=variant_facts,
        total_online_catalog_count=100,
        benchmark_covered_count=10,
        catalog_conflict_flags=conflicts,
        avg_margin_pct=None,
    )
    op05_no_margin = [f for f in findings_no_margin if f["rule_code"] == "OP-05"][0]
    assert op05_no_margin["estimated_impact_brl"] is None
    assert op05_no_margin["evidence"]["impact_status"] == "impacto não estimado"
