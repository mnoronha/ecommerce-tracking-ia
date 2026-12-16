from unittest.mock import Mock

from app.routers.presence import _current_report_findings
from app.services.noro_presence import client_plan


def test_passed_check_does_not_create_client_action():
    passed = {"fingerprint": "enutri-4sph:access.robots:site"}
    failed = {"fingerprint": "enutri-4sph:schema.product:sample"}
    payload = {
        "checks": [{"check_id": "access.robots", "status": "PASS"},
                   {"check_id": "schema.product", "status": "WARN"}],
        "findings": [passed, failed],
    }
    assert _current_report_findings(payload) == [failed]


def test_plan_flag_tenant_bound_targets_and_rolling_evidence(monkeypatch):
    db = Mock()
    client = {"id": "enutri-id", "client_id": "enutri-4sph", "vertical": "ecommerce", "domain": "enutri.com.br"}
    monkeypatch.delenv("AI_PRESENCE_CLIENT_PLAN_ENABLED", raising=False)
    assert client_plan.build_client_plan(db, client) is None
    db.table.assert_not_called()

    monkeypatch.setenv("AI_PRESENCE_CLIENT_PLAN_ENABLED", "true")
    seed = client_plan._pilot_plans()["enutri-4sph"]
    known = [item for item in seed["questions"]]
    monkeypatch.setattr(client_plan, "_prompts", lambda _, cid: [
        {"id": item["prompt_id"], "prompt_text": item["question"]} for item in known
    ] if cid == client["id"] else [])
    pid = known[0]["prompt_id"]
    row = {"prompt_id": pid, "date": "2026-12-28", "platform": "gemini",
           "collection_location_code": 1001773, "own_brand_mentioned": False,
           "response_text": "Drogasil tem o produto", "cited_sources": ["https://enutri.com.br/"]}
    rejected = {**row, "platform": "ai_mode", "response_text": "Não consigo responder"}
    monkeypatch.setattr(client_plan, "_metrics", lambda _, cid, **kw: [row, rejected] if cid == client["id"] else [])
    monkeypatch.setattr(client_plan, "list_memory", lambda *_: [])
    assert client_plan.build_client_plan(db, {**client, "client_id": "other-client"}) is None
    plan = client_plan.build_client_plan(db, client)
    assert len(plan["actions"]) == 3
    question = plan["questions"][0]
    assert question["rounds"][0]["total"] == 1
    assert question["rounds"][0]["own_source"] == 1
    assert question["missed"][0]["mentions"] == ["Drogasil"]
    assert question["mean"] == 0

    monkeypatch.setattr(client_plan, "list_memory", lambda *_: [
        {"claim_status": "blocked", "text": plan["actions"][0]["title"]}
    ])
    assert len(client_plan.build_client_plan(db, client)["actions"]) == 2
