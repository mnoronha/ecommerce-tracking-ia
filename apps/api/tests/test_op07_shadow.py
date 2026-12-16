from datetime import date

from app.core.command_center import apply_client_memory_to_queue
from app.core.product_daily_facts import evaluate_op07_unanswered_demand
from app.services.client_memory import ClientMemoryInput


def test_client_memory_accepts_concorrente_and_never_suppresses():
    entry = ClientMemoryInput(
        type="concorrente",
        scope="account",
        scope_key=None,
        text="Artwalk",
        reason="Concorrente direto confirmado pela equipe",
        valid_from=date(2026, 12, 16),
        valid_until=None,
        source="team",
    )
    assert entry.type == "concorrente"

    queue = [
        {"action_key": "shopify_product:1", "subject_type": "shopify_product", "subject_id": "1", "rules": ["OP-05"], "title": "Salomon XT-6"}
    ]
    enriched = apply_client_memory_to_queue(
        queue,
        [{"id": "c1", "type": "concorrente", "scope": "account", "scope_key": None, "text": "Artwalk", "reason": "Concorrente"}],
        client_id="lk-sneakers",
    )
    assert enriched[0]["memory_suppressed"] is False
    assert len(enriched[0]["memory_context"]) == 1


def test_evaluate_op07_consumes_v11_contract_and_gsc():
    evidence = {
        "version": 1,
        "version_minor": 1,
        "client_id": "lk-uuid",
        "collection_date": "2026-12-10",
        "observations": [
            {
                "observation_id": "obs-1",
                "prompt_id": "prompt-1",
                "question": "Onde comprar Salomon XT-6 original no Brasil?",
                "intent": "categoria",
                "surface": "chatgpt",
                "sources": [{"domain": "artwalk.com.br", "url": "https://artwalk.com.br/salomon"}],
                "competitor_mentions": ["artwalk"],
                "category_key": "sneakers",
                "product_key": None,
            },
            {
                "observation_id": "obs-2",
                "prompt_id": "prompt-1",
                "question": "Onde comprar Salomon XT-6 original no Brasil?",
                "intent": "categoria",
                "surface": "gemini",
                "sources": [{"domain": "maze.com.br", "url": "https://maze.com.br/salomon"}],
                "competitor_mentions": ["maze"],
                "category_key": "sneakers",
                "product_key": None,
            },
        ],
    }
    rows = evaluate_op07_unanswered_demand(
        "lk-uuid",
        evidence,
        gsc_low_ctr_queries=[{"query": "tenis salomon xt 6", "impressions": 1200, "ctr": 0.005}],
    )
    assert len(rows) == 2
    by_type = {r["subject_type"]: r for r in rows}
    ai_row = by_type["ai_presence_prompt"]
    assert ai_row["rule_code"] == "OP-07"
    assert ai_row["evidence"]["competitor_mentions"] == ["artwalk", "maze"]
    assert ai_row["evidence"]["surfaces_absent"] == ["chatgpt", "gemini"]
    assert "search_console_query" in by_type
