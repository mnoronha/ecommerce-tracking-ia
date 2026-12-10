"""Isolated unit tests for AI Presence Source Map (Item 2)."""
from __future__ import annotations

from app.services.noro_presence.source_map import (
    build_missed_source_map_from_rows,
    classify_source_domain,
    clean_url,
)


def test_clean_url_strips_tracking_and_ignores_internal_ai_hosts():
    dom, u = clean_url("https://www.artwalk.com.br/new-balance/9060?srsltid=AY6E96&utm_source=chatgpt.com")
    assert dom == "artwalk.com.br"
    assert u == "https://www.artwalk.com.br/new-balance/9060"

    assert clean_url("https://www.google.com/search?ibp=oshop") == ("", "")
    assert clean_url("https://images.openai.com/static-rsc-4/abc") == ("", "")


def test_classify_source_domain_covers_all_5_buckets():
    assert classify_source_domain("artwalk.com.br") == "competitor_stores"
    assert classify_source_domain("nike.com.br") == "brands"
    assert classify_source_domain("droper.app") == "marketplaces"
    assert classify_source_domain("netshoes.com.br") == "marketplaces"
    assert classify_source_domain("90sneakers.com") == "media_blogs"
    assert classify_source_domain("manualdohomemmoderno.com.br") == "media_blogs"
    assert classify_source_domain("reddit.com") == "forums"
    assert classify_source_domain("reclameaqui.com.br") == "forums"


def test_build_missed_source_map_aggregates_non_brand_only_and_skips_refusals():
    prompts = {
        "p-brand": {"id": "p-brand", "prompt_text": "LK é confiável?", "category": "marca"},
        "p-cat":   {"id": "p-cat",   "prompt_text": "Onde comprar NB 9060?", "category": "categoria"},
        "p-comp":  {"id": "p-comp",  "prompt_text": "Compare lojas sneakers raros", "category": "comparacao"},
    }
    rows = [
        # Brand prompt -> must be excluded
        {
            "prompt_id": "p-brand",
            "platform": "chatgpt",
            "own_brand_mentioned": False,
            "cited_sources": [{"url": "https://reclameaqui.com.br/empresa/lk"}],
            "response_text": "Sobre a LK...",
        },
        # Mentioned -> must be excluded
        {
            "prompt_id": "p-cat",
            "platform": "chatgpt",
            "own_brand_mentioned": True,
            "cited_sources": [{"url": "https://artwalk.com.br/"}],
            "response_text": "LK Sneakers e Artwalk...",
        },
        # Safety refusal -> counted in refused_count, excluded from missed_total
        {
            "prompt_id": "p-comp",
            "platform": "gemini",
            "own_brand_mentioned": False,
            "cited_sources": None,
            "response_text": "Sempre tento ajudar, mas minhas verificações de segurança estão me impedindo de responder.",
        },
        # Valid missed (categoria, ai_mode) with own domain & google internal URL filtered out
        {
            "prompt_id": "p-cat",
            "platform": "ai_mode",
            "own_brand_mentioned": False,
            "cited_sources": [
                {"url": "https://www.google.com/search?ibp=oshop"},
                {"url": "https://lksneakers.com.br/collections/9060"},
                {"url": "https://www.newbalance.com.br/9060"},
                {"url": "https://www.artwalk.com.br/new-balance/9060?srsltid=123"},
            ],
            "response_text": "Veja New Balance e Artwalk.",
        },
        # Valid missed (comparacao, perplexity)
        {
            "prompt_id": "p-comp",
            "platform": "perplexity",
            "own_brand_mentioned": False,
            "cited_sources": [
                {"url": "https://droper.app/about"},
                {"url": "https://90sneakers.com/br/sites-para-comprar-tenis-originais/"},
                {"url": "https://www.reddit.com/r/SneakersBrasil/comments/123/"},
                {"url": "https://www.artwalk.com.br/"},
            ],
            "response_text": "Droper, 90sneakers, Reddit e Artwalk.",
        },
        # Valid missed (categoria, gemini) without sources
        {
            "prompt_id": "p-cat",
            "platform": "gemini",
            "own_brand_mentioned": False,
            "cited_sources": None,
            "response_text": "Procure no site oficial da marca ou boutiques especializadas.",
        },
    ]

    sm = build_missed_source_map_from_rows(
        rows,
        prompts,
        client_domain="lksneakers.com.br",
        vertical="ecommerce",
        collection_date="2026-12-10",
    )

    assert sm["available"] is True
    assert sm["summary"]["missed_non_brand_total"] == 3
    assert sm["summary"]["refused_count"] == 1
    assert sm["summary"]["missed_with_sources"] == 2
    assert sm["summary"]["missed_without_sources"] == 1
    assert sm["summary"]["unique_domains"] == 5

    # artwalk.com.br appeared in 2 missed responses across ai_mode + perplexity and categoria + comparacao
    top = sm["domains"][0]
    assert top["domain"] == "artwalk.com.br"
    assert top["category"] == "competitor_stores"
    assert top["responses_cited"] == 2
    assert top["platforms"] == ["ai_mode", "perplexity"]
    assert top["question_types"] == ["categoria", "comparacao"]

    by_cat = {c["key"]: c["unique_domains"] for c in sm["by_category"]}
    assert by_cat == {
        "competitor_stores": 1,
        "brands": 1,
        "marketplaces": 1,
        "media_blogs": 1,
        "forums": 1,
    }


def test_source_map_omits_comparacao_for_clinica_cfm():
    prompts = {
        "p-comp": {"id": "p-comp", "prompt_text": "Compare clínicas...", "category": "comparacao"},
        "p-cat":  {"id": "p-cat",  "prompt_text": "Como funciona rinoplastia?", "category": "categoria"},
    }
    rows = [
        {"prompt_id": "p-comp", "platform": "perplexity", "own_brand_mentioned": False,
         "cited_sources": [{"url": "https://clinica-x.com.br/"}], "response_text": "Clínica X"},
        {"prompt_id": "p-cat",  "platform": "perplexity", "own_brand_mentioned": False,
         "cited_sources": [{"url": "https://sbcp.org.br/rinoplastia"}], "response_text": "SBCP"},
    ]
    sm = build_missed_source_map_from_rows(rows, prompts, vertical="clinica", collection_date="2026-12-10")
    assert sm["summary"]["missed_non_brand_total"] == 1
    assert [d["domain"] for d in sm["domains"]] == ["sbcp.org.br"]
