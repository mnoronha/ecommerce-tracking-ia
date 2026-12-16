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
            "ads_conversions": 2.0,
            "ga4_views": 200,
            "price": 550.0,
            "benchmark_price": 450.0,
            "price_diff_pct": 22.2,
        },
        # Promoted product with media (>= 20 clicks) -> provides Ads conversion baseline
        {
            "source_product_id": "p-baseline",
            "units_sold": 20,
            "revenue_v2": 10000.0,
            "ads_cost": 2000.0,
            "ads_clicks": 2000,
            "ads_conversions": 20.0,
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
    # OP-05: 20% cap (402) / CPC (0.20) = 2010 clicks * 4% Ads CVR = 80.4 -> capped at 1x monthly units (10) -> 10 * 500 * 0.25 = 1250
    assert by_rule["OP-05"]["estimated_impact_brl"] == 1250.0
    assert by_rule["OP-05"]["evidence"]["impact_status"] == "estimado"
    assert by_rule["OP-09"]["estimated_impact_brl"] == 12500.0
    assert by_rule["FEED-GTIN"]["estimated_impact_brl"] is None
    assert by_rule["FEED-GTIN"]["evidence"]["impact_status"] == "impacto não estimado"

    # Without economics margin -> OP-05 computes gross potential revenue (receita potencial sem margem)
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
    assert op05_no_margin["estimated_impact_brl"] == 5000.0
    assert op05_no_margin["evidence"]["impact_status"] == "receita potencial (sem margem)"
    assert op05_no_margin["evidence"]["impact_scope"] == "receita_potencial_sem_margem"


def test_promote_shadow_deduplicates_by_parent_and_includes_op05_actions():
    from app.core.product_daily_facts import OP05_SUGGESTED_ACTIONS, promote_shadow_to_action_queue

    class _FakeQ:
        def __init__(self, rows, table_name, store):
            self._rows = list(rows)
            self._t = table_name
            self._s = store
            self._upsert_rows = None

        def select(self, *_a, **_k): return self
        def eq(self, *_a, **_k): return self
        def in_(self, *_a, **_k): return self
        def order(self, *_a, **_k): return self
        def range(self, a, b):
            self._rows = self._rows[a : b + 1]
            return self
        def upsert(self, rows, **_k):
            self._upsert_rows = rows
            return self
        def execute(self):
            if self._upsert_rows is not None:
                self._s.setdefault(self._t, []).extend(self._upsert_rows)
                return type("R", (), {"data": self._upsert_rows})()
            return type("R", (), {"data": self._rows})()

    class _FakeSB:
        def __init__(self, tables):
            self.tables = tables
            self.upserted = {}

        def table(self, name):
            return _FakeQ(self.tables.get(name, []), name, self.upserted)

    sb = _FakeSB({
        "shadow_opportunities": [
            {
                "rule_code": "OP-05",
                "subject_type": "shopify_parent_product",
                "subject_id": "prod-1",
                "title": "Produto 1",
                "estimated_impact_brl": None,
                "evidence": {"units_sold_30d": 10, "revenue_v2_30d": 2000.0, "ads_cost_30d": 5.0, "ads_cost_share_pct": 0.1, "ads_clicks_30d": 10},
            },
            {
                "rule_code": "FEED-GTIN",
                "subject_type": "shopify_variant",
                "subject_id": "var-1a",
                "title": "Produto 1 - 40",
                "estimated_impact_brl": None,
                "evidence": {"quality_flags": ["gtin_conflict"], "units_sold_30d": 2, "revenue_v2_30d": 400.0},
            },
        ],
        "catalog_variants": [
            {"source_variant_id": "var-1a", "source_product_id": "prod-1", "title": "Produto 1 - 40"},
        ],
        "internal_action_queue": [
            {
                "action_key": "shopify_product:prod-1",
                "subject_type": "shopify_product",
                "subject_id": "prod-1",
                "state": "APPROVED",
                "evidence": {"rules": {"OP-01": {"produto": "Produto 1", "estimativa_mensal": 100.0}}},
            }
        ],
    })

    res = promote_shadow_to_action_queue("cid-1", "lk-sneakers", sb=sb)
    assert res["merged_with_existing"] == 1
    assert res["inserted_new"] == 0
    up = sb.upserted["internal_action_queue"][0]
    assert up["state"] == "APPROVED"
    assert set(up["evidence"]["rules"].keys()) == {"OP-01", "OP-05", "FEED-GTIN"}
    assert up["evidence"]["rules"]["OP-05"]["actions_suggested"] == list(OP05_SUGGESTED_ACTIONS)
    assert up["evidence"]["rules"]["OP-05"]["ads_write"] is False
