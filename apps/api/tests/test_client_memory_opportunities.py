"""Unit tests connecting client_memory to opportunity/action queue suppression & priority."""

from __future__ import annotations

from app.core.command_center import (
    apply_client_memory_to_queue,
    normalize_action_queue_item,
    sort_action_queue,
)


def test_client_memory_suppresses_matching_rule_and_sinks_it_in_sort():
    items = [
        normalize_action_queue_item(
            {
                "action_key": "shopify_product:sku-1",
                "subject_type": "shopify_product",
                "subject_id": "sku-1",
                "state": "PENDING_REVIEW",
                "evidence": {
                    "rules": {
                        "OP-01": {
                            "produto": "Tenis X",
                            "estimativa_mensal": 900.0,
                        }
                    }
                },
            }
        ),
        normalize_action_queue_item(
            {
                "action_key": "shopify_product:sku-2",
                "subject_type": "shopify_product",
                "subject_id": "sku-2",
                "state": "PENDING_REVIEW",
                "evidence": {
                    "rules": {
                        "OP-02": {
                            "product_title": "Tenis Y",
                            "estimated_impact_brl": 350.0,
                        }
                    }
                },
            }
        ),
    ]
    memories = [
        {
            "id": "mem-1",
            "type": "restriction",
            "scope": "product",
            "scope_key": "sku-1",
            "text": "Nao pausar Tenis X durante campanha de lancamento",
            "reason": "Acordo comercial com fornecedor",
            "valid_until": "2026-12-31",
        }
    ]

    enriched = sort_action_queue(apply_client_memory_to_queue(items, memories, client_id="lk-sneakers"))
    assert enriched[0]["action_key"] == "shopify_product:sku-2"
    assert enriched[0]["memory_suppressed"] is False
    assert enriched[1]["action_key"] == "shopify_product:sku-1"
    assert enriched[1]["memory_suppressed"] is True
    assert enriched[1]["suppressed_by"][0]["id"] == "mem-1"


def test_client_memory_prioritizes_matching_seasonality_or_decision():
    items = [
        normalize_action_queue_item(
            {
                "action_key": "shopify_product:high-brl",
                "subject_type": "shopify_product",
                "subject_id": "high-brl",
                "state": "PENDING_REVIEW",
                "evidence": {"rules": {"OP-01": {"produto": "Produto A", "estimativa_mensal": 800.0}}},
            }
        ),
        normalize_action_queue_item(
            {
                "action_key": "shopify_product:boosted",
                "subject_type": "shopify_product",
                "subject_id": "boosted",
                "state": "PENDING_REVIEW",
                "evidence": {"rules": {"OP-02": {"product_title": "Produto B", "estimated_impact_brl": 200.0}}},
            }
        ),
    ]
    memories = [
        {
            "id": "mem-2",
            "type": "seasonality",
            "scope": "rule",
            "scope_key": "OP-02",
            "text": "Priorizar revisao de ROAS na quinzena de Natal",
            "reason": "Margem apertada em dezembro",
            "valid_until": "2026-12-25",
        }
    ]

    enriched = sort_action_queue(apply_client_memory_to_queue(items, memories, client_id="lk-sneakers"))
    assert enriched[0]["action_key"] == "shopify_product:boosted"
    assert enriched[0]["memory_prioritized"] is True
    assert len(enriched[0]["memory_context"]) == 1
