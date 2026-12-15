"""Unit tests for Notion -> client_memory read-only mapping and blocked claims guard."""

from __future__ import annotations

from app.services.client_memory import check_text_against_blocked_claims
from app.services.notion_memory_sync import map_notion_pages_to_memory_rows


def test_map_notion_pages_preserves_page_id_and_blocked_claims():
    client_page_to_slug = {"np-enutri": "enutri"}
    slug_to_uuid = {"enutri": "uuid-enutri"}

    facts = [
        {
            "id": "fact-page-1",
            "properties": {
                "Fact": {"type": "title", "title": [{"plain_text": "Canal principal"}]},
                "value": {"type": "rich_text", "rich_text": [{"plain_text": "E-commerce D2C"}]},
                "client": {"type": "relation", "relation": [{"id": "np-enutri"}]},
                "as_of": {"type": "date", "date": {"start": "2026-12-01"}},
            },
        }
    ]
    claims = [
        {
            "id": "claim-page-1",
            "properties": {
                "Claim": {"type": "title", "title": [{"plain_text": "cura diabetes"}]},
                "claim_status": {"type": "select", "select": {"name": "Bloqueada"}},
                "blocked_reason": {"type": "rich_text", "rich_text": [{"plain_text": "Proibido pela Anvisa"}]},
                "client_id": {"type": "rich_text", "rich_text": [{"plain_text": "enutri"}]},
            },
        }
    ]
    targets = [
        {
            "id": "target-page-1",
            "properties": {
                "Name": {"type": "title", "title": [{"plain_text": "Meta Dezembro"}]},
                "revenue_target": {"type": "number", "number": 400000},
                "roas_target": {"type": "number", "number": 6.5},
                "client": {"type": "relation", "relation": [{"id": "np-enutri"}]},
                "period": {"type": "date", "date": {"start": "2026-12-01"}},
                "valid_to": {"type": "date", "date": {"start": "2026-12-31"}},
            },
        }
    ]

    rows = map_notion_pages_to_memory_rows(
        client_page_to_slug=client_page_to_slug,
        slug_to_uuid=slug_to_uuid,
        facts_pages=facts,
        claims_pages=claims,
        targets_pages=targets,
        today_iso="2026-12-15",
    )
    assert len(rows) == 3
    assert {r["notion_page_id"] for r in rows} == {"fact-page-1", "claim-page-1", "target-page-1"}
    claim_row = [r for r in rows if r["notion_page_id"] == "claim-page-1"][0]
    assert claim_row["claim_status"] == "blocked"
    assert claim_row["type"] == "restriction"

    hits = check_text_against_blocked_claims("Suplemento que cura diabetes rapido", rows)
    assert len(hits) == 1
    assert hits[0]["notion_page_id"] == "claim-page-1"
