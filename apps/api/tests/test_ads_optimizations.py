"""Unit tests for read-only Google Ads & Meta Ads optimization evaluators (Phases 1 & 2)."""

from __future__ import annotations

from datetime import date

from app.core.ads_optimizations import (
    evaluate_ad_assets_and_sitelinks,
    evaluate_budget_lost_opportunities,
    evaluate_january_promotions_check,
    evaluate_meta_creative_fatigue,
    evaluate_pmax_cross_campaign_themes,
    evaluate_search_term_optimizations,
)


def test_search_terms_never_negatives_brand_and_excludes_pmax_phase1():
    rows = [
        {
            "source_type": "search_term_view",
            "campaign_id": "c1",
            "campaign_name": "Search Institucional",
            "search_term": "lk sneakers loja",
            "term_status": "NONE",
            "impressions": 500,
            "clicks": 100,
            "cost": 300.0,
            "conversions": 0.0,
            "conversions_value": 0.0,
        },
        {
            "source_type": "search_term_view",
            "campaign_id": "c2",
            "campaign_name": "Search Generico",
            "search_term": "tenis barato promocao",
            "term_status": "NONE",
            "impressions": 800,
            "clicks": 90,
            "cost": 180.0,
            "conversions": 0.0,
            "conversions_value": 0.0,
        },
        {
            "source_type": "pmax_category",
            "campaign_id": "pmax1",
            "campaign_name": "PMax Mais Vendidos",
            "search_term": "salomon xt-6",
            "term_status": "",
            "impressions": 2000,
            "clicks": 120,
            "cost": 200.0,
            "conversions": 4.0,
            "conversions_value": 6000.0,
        },
        {
            "source_type": "search_term_view",
            "campaign_id": "c2",
            "campaign_name": "Search Generico",
            "search_term": "onitsuka mexico 66",
            "term_status": "NONE",
            "impressions": 900,
            "clicks": 60,
            "cost": 120.0,
            "conversions": 3.0,
            "conversions_value": 4500.0,
        },
    ]
    res = evaluate_search_term_optimizations(rows, client_id="lk-sneakers", account_avg_cpa_30d=100.0)
    assert res["brand_excluded_from_negatives"] == 1
    assert [n["search_term"] for n in res["negative_terms"]] == ["tenis barato promocao"]
    winners = {w["search_term"]: w for w in res["winning_terms"]}
    assert "salomon xt-6" not in winners
    assert winners["onitsuka mexico 66"]["action_type"] == "add_search_keyword"


def test_meta_creative_fatigue_compares_7d_vs_7d_prior():
    rows = [
        {
            "snapshot_date": "2026-12-23",
            "window_days": 7,
            "ad_id": "ad1",
            "ad_name": "Video Salomon XT-6",
            "campaign_name": "Catalogo Meta",
            "impressions": 15000,
            "reach": 4000,
            "frequency": 3.75,
            "clicks": 120,
            "ctr": 0.80,
            "spend": 250.0,
        },
        {
            "snapshot_date": "2026-12-16",
            "window_days": 7,
            "ad_id": "ad1",
            "ad_name": "Video Salomon XT-6",
            "campaign_name": "Catalogo Meta",
            "impressions": 12000,
            "reach": 4800,
            "frequency": 2.50,
            "clicks": 144,
            "ctr": 1.20,
            "spend": 220.0,
        },
    ]
    fatigue = evaluate_meta_creative_fatigue(rows)
    assert len(fatigue) == 1
    assert fatigue[0]["ad_id"] == "ad1"
    assert fatigue[0]["frequency_change_pct"] == 50.0
    assert fatigue[0]["ctr_change_pct"] == -33.3


def test_phase2_january_promotions_budget_assets_and_pmax_themes():
    promo = evaluate_january_promotions_check([], [], today_date=date(2026, 12, 17))
    assert promo["has_active_promotion"] is False
    assert promo["next_commercial_event"]["name"] == "Liquidação de Janeiro"
    assert promo["finding"] is not None

    budget = evaluate_budget_lost_opportunities(
        [
            {"campaign_id": "1", "campaign_name": "NL Shopping", "spend": 1000.0, "roas": 4.5, "search_budget_lost_is": 0.32},
            {"campaign_id": "2", "campaign_name": "[NL].Pmax.loja-fisica", "spend": 1000.0, "roas": 0.1, "all_conversions": 120.0, "search_budget_lost_is": 0.40},
        ],
        break_even_roas=2.5,
    )
    by_b = {b["campaign_name"]: b for b in budget}
    assert set(by_b.keys()) == {"NL Shopping", "[NL].Pmax.loja-fisica"}
    assert by_b["[NL].Pmax.loja-fisica"]["campaign_scope"] == "Loja física"
    assert by_b["[NL].Pmax.loja-fisica"]["metric_focus"] == "visitas_e_acoes_locais"
    assert by_b["[NL].Pmax.loja-fisica"]["roas_30d"] is None
    assert "[Loja física]" in by_b["[NL].Pmax.loja-fisica"]["suggestion"]

    assets = evaluate_ad_assets_and_sitelinks(
        {
            "rsa_ads": [{"campaign_id": "1", "campaign_name": "Search", "ad_group_name": "Tenis", "ad_strength": "POOR"}],
            "pmax_asset_groups": [{"campaign_id": "3", "campaign_name": "PMax", "asset_group_name": "Salomon", "counts": {"HEADLINE": 3, "MARKETING_IMAGE": 2}}],
            "campaign_extensions": [{"campaign_id": "1", "campaign_name": "Search", "field_type": "SITELINK", "link_text": "Ofertas", "final_urls": ["https://lk.com/404"]}],
        },
        broken_urls={"https://lk.com/404"},
        active_campaign_names={"1": "Search", "4": "NL Shopping Sneakers", "5": "[NL] Demand Gen"},
        campaign_channel_types={"1": "SEARCH", "4": "SHOPPING", "5": "DEMAND_GEN"},
    )
    assert len(assets["weak_rsa"]) == 1
    assert "sem vídeo (YouTube)" in assets["incomplete_pmax_groups"][0]["gaps"]
    assert len(assets["broken_sitelinks"]) == 1
    assert [m["campaign_id"] for m in assets["missing_extensions"]] == ["1"]
    assert assets["missing_extensions"][0]["missing_types"] == ["CALLOUT", "STRUCTURED_SNIPPET"]

    themes = evaluate_pmax_cross_campaign_themes(
        [
            {"source_type": "pmax_category", "campaign_id": "p1", "campaign_name": "PMax Marcas", "search_term": "salomon brasil", "conversions": 3.0, "conversions_value": 9000.0},
            {"source_type": "pmax_category", "campaign_id": "p2", "campaign_name": "[NL].Pmax.loja-fisica", "search_term": "shopping bras", "conversions": 10.0, "conversions_value": 10.0},
        ],
        [{"campaign_id": "p1", "campaign_name": "PMax Marcas", "search_theme": "salomon brasil"}],
    )
    # 'salomon brasil' already covered in p1; 'shopping bras' is tagged Loja física (not excluded!) with local metric
    assert len(themes) == 1
    assert themes[0]["campaign_scope"] == "Loja física"
    assert themes[0]["conversions_value"] is None
