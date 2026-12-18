"""Phase 4 unit tests for N-01 (marginal ROAS), N-04 (broken URLs + GTIN), and N-05 (search term classification)."""
from __future__ import annotations

from app.core.ads_optimizations import (
    classify_search_term,
    evaluate_broken_urls_and_gtin_conflicts,
    evaluate_budget_lost_opportunities,
    evaluate_search_term_optimizations,
)


def test_n01_budget_lost_uses_observed_marginal_roas_and_blocks_saturated_campaign():
    rows = [
        # High blended ROAS (6.0x), but spend grew +R$ 500 with only +R$ 500 revenue -> marginal ROAS 1.0x <= 3.0x -> BLOCKED
        {
            "campaign_id": "c-sat",
            "campaign_name": "NL Shopping Saturada",
            "spend": 2500.0,
            "revenue": 15000.0,
            "roas": 6.0,
            "prev_spend": 2000.0,
            "prev_revenue": 14500.0,
            "search_budget_lost_is": 0.45,
        },
        # High blended ROAS (10.0x) AND observed marginal ROAS = (24000-18000)/(2400-1800) = 10.0x > 3.0x -> APPROVED
        {
            "campaign_id": "c-win",
            "campaign_name": "NL Shopping Sneakers",
            "spend": 2400.0,
            "revenue": 24000.0,
            "roas": 10.0,
            "prev_spend": 1800.0,
            "prev_revenue": 18000.0,
            "search_budget_lost_is": 0.60,
        },
        # No previous window: conservative 70% marginal estimate -> 4.0 * 0.70 = 2.8x <= 3.0x -> BLOCKED
        {
            "campaign_id": "c-est-low",
            "campaign_name": "NL PMax Limiar",
            "spend": 1000.0,
            "roas": 4.0,
            "search_budget_lost_is": 0.30,
        },
    ]
    out = evaluate_budget_lost_opportunities(rows, break_even_roas=3.0)
    assert [c["campaign_id"] for c in out] == ["c-win"]
    assert out[0]["marginal_roas"] == 10.0
    assert out[0]["marginal_roas_basis"] == "observed_delta"
    assert out[0]["metric_focus"] == "roas_marginal_online"
    assert out[0]["ads_write"] is False


def test_n04_broken_urls_and_swapped_gtin_monitor():
    urls = [
        {"source_type": "sitelink", "url": "https://lksneakers.com.br/collections/yeezy", "http_status": 404, "label": "Yezzy", "campaign_name": "PMax"},
        {"source_type": "ad_final_url", "url": "https://lksneakers.com.br/products/xt6", "http_status": 200, "campaign_name": "Shopping"},
    ]
    variants = [
        {"variant_id": "v1", "sku": "XT6-40", "gtin": "7891234567890", "title": "Salomon XT-6 40", "is_active": True},
        {"variant_id": "v2", "sku": "XT6-41", "gtin": "7891234567890", "title": "Salomon XT-6 41", "is_active": True},
        {"variant_id": "v3", "sku": "XT6-42", "gtin": "7891234567890", "title": "Salomon XT-6 42", "is_active": True},
        {"variant_id": "v4", "sku": "OK-39", "gtin": "7890000000001", "title": "Unique GTIN", "is_active": True},
    ]
    res = evaluate_broken_urls_and_gtin_conflicts(urls, variants)
    assert res["broken_urls_count"] == 1
    assert res["broken_urls"][0]["http_status"] == 404
    assert res["gtin_conflicts_count"] == 1
    assert res["gtin_conflicts"][0]["variants_count"] == 3
    assert res["gtin_conflicts"][0]["severity"] == "HIGH"


def test_n05_search_terms_classified_before_negative_suggestion():
    rows = [
        {"source_type": "search_term_view", "campaign_id": "1", "campaign_name": "Search", "search_term": "lk sneakers cupom", "clicks": 30, "cost": 200.0, "conversions": 0.0},
        {"source_type": "search_term_view", "campaign_id": "1", "campaign_name": "Search", "search_term": "tenis salomon xt6 replica", "clicks": 40, "cost": 180.0, "conversions": 0.0},
        {"source_type": "search_term_view", "campaign_id": "1", "campaign_name": "Search", "search_term": "salomon xt6 branco", "clicks": 25, "cost": 190.0, "conversions": 0.0},
        {"source_type": "search_term_view", "campaign_id": "1", "campaign_name": "Search", "search_term": "artwalk tenis", "clicks": 20, "cost": 160.0, "conversions": 0.0},
        {"source_type": "search_term_view", "campaign_id": "1", "campaign_name": "Search", "search_term": "calcado esportivo masculino", "clicks": 35, "cost": 170.0, "conversions": 0.0},
    ]
    out = evaluate_search_term_optimizations(
        rows,
        client_id="lk-sneakers",
        account_avg_cpa_30d=100.0,  # threshold 1.5x = R$ 150
        catalog_tokens={"salomon", "xt6", "onitsuka"},
        competitor_terms=["artwalk"],
    )
    assert out["brand_excluded_from_negatives"] == 1
    # product_match ('salomon xt6 branco') goes to review_terms, NOT negative_terms
    assert [r["search_term"] for r in out["review_terms"]] == ["salomon xt6 branco"]
    assert out["review_terms"][0]["term_class"] == "product_match"
    assert out["review_terms"][0]["action_type"] == "review_landing_or_bid"

    # negative_terms has irrelevant_intent FIRST (HIGH), then generic_unconverted & competitor (MEDIUM)
    neg_by_term = {n["search_term"]: n for n in out["negative_terms"]}
    assert "lk sneakers cupom" not in neg_by_term
    assert "salomon xt6 branco" not in neg_by_term
    assert out["negative_terms"][0]["search_term"] == "tenis salomon xt6 replica"
    assert out["negative_terms"][0]["term_class"] == "irrelevant_intent"
    assert out["negative_terms"][0]["priority"] == "HIGH"
    assert neg_by_term["artwalk tenis"]["term_class"] == "competitor"
    assert neg_by_term["artwalk tenis"]["action_type"] == "review_competitor_negative"
    assert neg_by_term["calcado esportivo masculino"]["term_class"] == "generic_unconverted"
