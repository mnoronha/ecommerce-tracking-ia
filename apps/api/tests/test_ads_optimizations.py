"""Unit tests for read-only Google Ads & Meta Ads optimization evaluators (Phase 1)."""

from __future__ import annotations

from app.core.ads_optimizations import (
    evaluate_meta_creative_fatigue,
    evaluate_search_term_optimizations,
)


def test_search_terms_never_negatives_brand_and_uses_1_5x_cpa():
    rows = [
        # Brand term with 0 conversions and high cost -> NEVER suggest negativizing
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
        # Non-brand term with 0 conversions and cost >= 1.5x CPA (CPA=100 -> 1.5x=150)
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
        # Non-brand term below 1.5x CPA -> not flagged
        {
            "source_type": "search_term_view",
            "campaign_id": "c2",
            "campaign_name": "Search Generico",
            "search_term": "tenis corrida",
            "term_status": "NONE",
            "impressions": 200,
            "clicks": 20,
            "cost": 80.0,
            "conversions": 0.0,
            "conversions_value": 0.0,
        },
        # Winning PMax category -> search theme (never "adicionar keyword")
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
        # Winning Search term not yet added -> add keyword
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
    assert winners["salomon xt-6"]["action_type"] == "pmax_search_theme"
    assert "tema de pesquisa" in winners["salomon xt-6"]["suggestion"].lower()
    assert "keyword" not in winners["salomon xt-6"]["suggestion"].lower()
    assert winners["onitsuka mexico 66"]["action_type"] == "add_search_keyword"


def test_meta_creative_fatigue_detects_rising_freq_and_falling_ctr():
    rows = [
        {
            "snapshot_date": "2026-12-16",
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
            "window_days": 30,
            "ad_id": "ad1",
            "ad_name": "Video Salomon XT-6",
            "campaign_name": "Catalogo Meta",
            "impressions": 50000,
            "reach": 20000,
            "frequency": 2.50,
            "clicks": 600,
            "ctr": 1.20,
            "spend": 900.0,
        },
    ]
    fatigue = evaluate_meta_creative_fatigue(rows)
    assert len(fatigue) == 1
    assert fatigue[0]["ad_id"] == "ad1"
    assert fatigue[0]["frequency_change_pct"] == 50.0
    assert fatigue[0]["ctr_change_pct"] == -33.3
