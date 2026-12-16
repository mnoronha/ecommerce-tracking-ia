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


def test_classify_source_domain_distinguishes_sources_and_unknown_domains():
    assert classify_source_domain("artwalk.com.br") == "competitor_stores"
    assert classify_source_domain("nutricaototal.com.br") == "competitor_stores"
    assert classify_source_domain("nestlehealthscience.com.br") == "brands"
    assert classify_source_domain("portal.cfm.org.br") == "institutional"
    assert classify_source_domain("unclassified.example") == "other"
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
        "institutional": 0,
        "other": 0,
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


def test_client_report_and_source_map_classify_domains_identically():
    from app.routers.presence import _split_competitors

    # Known stores stay `competitor_stores` even if cited via a /blogs/ URL
    assert classify_source_domain("thegamecollective.com.br", ["https://thegamecollective.com.br/blogs/news/post"]) == "competitor_stores"
    assert classify_source_domain("juicysneakers.com.br", ["https://juicysneakers.com.br/blogs/sneaker-news/x"]) == "competitor_stores"
    # Editorial & coupon portals are ALWAYS `media_blogs`, never competitor stores
    assert classify_source_domain("90sneakers.com") == "media_blogs"
    assert classify_source_domain("cupomonline.com.br") == "media_blogs"

    split = _split_competitors(
        [
            {"domain": "nike.com.br", "mentions": 7},
            {"domain": "palmtree48.com.br", "mentions": 7},
            {"domain": "juicysneakers.com.br", "mentions": 6},
            {"domain": "90sneakers.com", "mentions": 5},
            {"domain": "cupomonline.com.br", "mentions": 3},
            {"domain": "artwalk.com.br", "mentions": 5},
            {"domain": "thegamecollective.com.br", "mentions": 2},
        ],
        vertical="ecommerce",
    )
    store_doms = {s["domain"] for s in split["competitor_stores"]}
    brand_doms = {b["domain"] for b in split["cited_brands"]}
    editorial_doms = {e["domain"] for e in split["editorial_sources"]}

    assert "90sneakers.com" not in store_doms
    assert "cupomonline.com.br" not in store_doms
    assert editorial_doms == {"90sneakers.com", "cupomonline.com.br"}
    assert brand_doms == {"nike.com.br"}
    assert store_doms == {"palmtree48.com.br", "juicysneakers.com.br", "artwalk.com.br", "thegamecollective.com.br"}


def test_plain_action_item_schema_product_reports_exact_invalid_and_sampled_counts():
    from app.routers.presence import _plain_action_item

    team, item = _plain_action_item(
        {
            "fingerprint": "lk-sneakers:schema.product:sitemap_sample",
            "owner": "DEVELOPER",
            "evidence": {
                "sampled_count": 3,
                "valid_count": 1,
                "invalid_urls": [
                    "https://lksneakers.com.br/products/p1",
                    "https://lksneakers.com.br/products/p2",
                ],
            },
        },
        vertical="ecommerce",
    )
    assert team == "client"
    assert "2 de 3" in item["title"]
    assert "2 de 3 páginas de produto testadas" in item["why"]
    assert "1 estava válida" in item["why"]
