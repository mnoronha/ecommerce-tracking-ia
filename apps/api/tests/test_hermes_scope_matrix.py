"""Tests for hermes_service least-privilege write matrix, restricted POST /tasks,
SCOPE_WRITE_ANY removal, and mandatory HermesAuditMiddleware logging.
"""
from __future__ import annotations

import importlib
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.agency_api.v1 import auth as auth_mod
from app.agency_api.v1 import canonical_reports as canonical_mod
from app.agency_api.v1 import hermes_audit as audit_mod
from app.main import app

router_mod = importlib.import_module("app.agency_api.v1.router")

HERMES_TOKEN = "test-hermes-matrix-token"
PLATFORM_TOKEN = "test-platform-matrix-token"
NOW_ISO = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc).isoformat()
UUID_1 = "11111111-1111-4111-8111-111111111111"
UUID_2 = "22222222-2222-4222-8222-222222222222"
UUID_CLIENT = "33333333-3333-4333-8333-333333333333"


class _FakeTable:
    def __init__(self, rows: list[dict] | None = None, inserted: list[dict] | None = None):
        self._rows = list(rows or [])
        self._inserted = inserted if inserted is not None else []
        self._pending_insert: dict | None = None

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def or_(self, *_args, **_kwargs):
        return self

    def like(self, *_args, **_kwargs):
        return self

    def contains(self, *_args, **_kwargs):
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def insert(self, payload):
        self._pending_insert = dict(payload)
        return self

    def execute(self):
        if self._pending_insert is not None:
            row = dict(self._pending_insert)
            row.setdefault("id", UUID_2)
            row.setdefault("created_at", NOW_ISO)
            row.setdefault("updated_at", NOW_ISO)
            self._inserted.append(row)
            self._pending_insert = None
            return SimpleNamespace(data=[row])
        return SimpleNamespace(data=list(self._rows))


class _FakeDB:
    def __init__(self, tables: dict[str, _FakeTable]):
        self._tables = tables

    def table(self, name: str):
        return self._tables.get(name, _FakeTable())


@pytest.fixture(autouse=True)
def _env_tokens(monkeypatch):
    monkeypatch.setattr(auth_mod.settings, "AGENCY_API_HERMES_KEY", HERMES_TOKEN)
    monkeypatch.setattr(auth_mod.settings, "AGENCY_API_PLATFORM_KEY", PLATFORM_TOKEN)
    # Prevent background audit middleware from hitting real Supabase in scope tests
    monkeypatch.setattr(audit_mod, "_persist_hermes_audit", lambda **_kw: None)


def _hermes_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {HERMES_TOKEN}"}


def test_scope_write_any_is_extinguished():
    assert not hasattr(auth_mod, "SCOPE_WRITE_ANY")
    assert hasattr(auth_mod, "SCOPE_HERMES_PROPOSAL_WRITE")
    assert hasattr(auth_mod, "SCOPE_ANALYSIS_QUEUE")


@pytest.mark.parametrize(
    "method,path,payload",
    [
        (
            "POST",
            "/agency/v1/changes",
            {
                "client_id": "enutri",
                "occurred_at": NOW_ISO,
                "channel": "google_ads",
                "entity_type": "campaign",
                "entity_name_at_time": "Camp A",
                "change_type": "BUDGET_CHANGE",
                "confidence": "HIGH",
                "source": "HUMAN",
            },
        ),
        (
            "POST",
            "/agency/v1/report-narratives",
            {
                "report_contract_id": UUID_1,
                "blocks": [],
                "visibility_scope": "AGENCY_ONLY",
            },
        ),
        (
            "POST",
            "/agency/v1/alert-feedback",
            {
                "alert_id": UUID_1,
                "feedback": "USEFUL",
                "actor": "hermes",
            },
        ),
        (
            "POST",
            f"/agency/v1/report-narratives/{UUID_1}/transitions",
            {
                "to_status": "READY_FOR_REVIEW",
                "actor": "hermes",
            },
        ),
        (
            "POST",
            f"/agency/v1/alert-rule-suggestions/{UUID_1}/decision",
            {
                "decision": "APPROVED",
                "actor": "hermes",
            },
        ),
        (
            "POST",
            "/agency/v1/canonical-reports/versions",
            {
                "client_id": "enutri",
                "report_type": "WEEKLY_REVIEW",
                "period_start": "2026-12-07",
                "period_end": "2026-12-13",
            },
        ),
        (
            "POST",
            "/agency/v1/change-digest/generate",
            {
                "client_id": "enutri",
                "period_start": "2026-12-07",
                "period_end": "2026-12-13",
            },
        ),
    ],
)
def test_hermes_removed_routes_return_403(method: str, path: str, payload: dict):
    client = TestClient(app)
    resp = client.request(method, path, json=payload, headers=_hermes_headers())
    assert resp.status_code == 403, f"Expected 403 on {method} {path}, got {resp.status_code}: {resp.text}"


def test_hermes_kept_routes_return_200_or_201(monkeypatch):
    inserted_diag: list[dict] = []
    inserted_rec: list[dict] = []
    inserted_lc: list[dict] = []
    inserted_ae: list[dict] = []
    inserted_tasks: list[dict] = []

    fake_db = _FakeDB({
        "alerts": _FakeTable(rows=[{
            "id": UUID_1,
            "client_id": UUID_CLIENT,
            "metric": "roas",
            "status": "OPEN",
        }]),
        "core_diagnoses": _FakeTable(
            rows=[{"id": UUID_1, "client_id": UUID_CLIENT, "alert_id": UUID_1}],
            inserted=inserted_diag,
        ),
        "core_recommendations": _FakeTable(inserted=inserted_rec),
        "core_learning_candidates": _FakeTable(inserted=inserted_lc),
        "core_action_events": _FakeTable(inserted=inserted_ae),
        "core_tasks": _FakeTable(inserted=inserted_tasks),
        "core_canonical_report_records": _FakeTable(rows=[]),
        "clients": _FakeTable(rows=[{"id": UUID_CLIENT, "client_id": "enutri", "pixel_id": "enutri-4sph"}]),
    })
    monkeypatch.setattr(router_mod, "_get_db", lambda: fake_db)
    monkeypatch.setattr(router_mod, "_load_client_meta", lambda _cid: {
        "id": UUID_CLIENT,
        "client_id": "enutri",
        "pixel_id": "enutri-4sph",
    })
    monkeypatch.setattr(router_mod, "_fetch_slug_map", lambda _rows: {UUID_CLIENT: "enutri"})
    monkeypatch.setattr("app.database.get_supabase", lambda: fake_db)

    # Mock canonical report service for POST /canonical-reports/{id}/analysis
    fake_canon_svc = MagicMock()
    fake_canon_svc.get.return_value = {
        "report_id": UUID_1,
        "client_id": "enutri",
        "version": 1,
        "content": {"analysis_layer": {"status": "WAITING_FOR_HERMES_ANALYSIS"}},
    }
    fake_canon_svc.apply_analysis.return_value = {
        "report_id": UUID_1,
        "version": 1,
        "status": "READY_FOR_REVIEW",
        "content": {},
    }
    monkeypatch.setattr(canonical_mod, "service", lambda: fake_canon_svc)
    monkeypatch.setattr("app.core.analysis_layer.validate_hermes_response", lambda _d: None)

    client = TestClient(app)

    # 1. POST /alerts/{id}/diagnoses
    r1 = client.post(
        f"/agency/v1/alerts/{UUID_1}/diagnoses",
        json={
            "summary": "CPC subiu 25% em 3 dias.",
            "root_cause_hypotheses": [],
            "confidence": "HIGH",
        },
        headers=_hermes_headers(),
    )
    assert r1.status_code == 201, r1.text

    # 2. POST /diagnoses/{id}/recommendations
    r2 = client.post(
        f"/agency/v1/diagnoses/{UUID_1}/recommendations",
        json={
            "title": "Revisar lances",
            "action": "Ajustar tROAS em -5%",
            "rationale": "ROAS abaixo do alvo",
            "priority": "HIGH",
            "risk": "LOW",
            "expected_impact": "Estabilizar CPA",
            "requires_human_approval": True,
        },
        headers=_hermes_headers(),
    )
    assert r2.status_code == 201, r2.text

    # 3. POST /learning-candidates
    r3 = client.post(
        "/agency/v1/learning-candidates",
        json={
            "statement": "Queda recorrente aos sábados em PMax.",
            "scope": "CLIENT",
            "evidence_level": "WEAK",
            "client_id": "enutri",
            "evidence_refs": [],
        },
        headers=_hermes_headers(),
    )
    assert r3.status_code == 201, r3.text

    # 4. POST /canonical-reports/{id}/analysis
    r4 = client.post(
        f"/agency/v1/canonical-reports/{UUID_1}/analysis",
        json={
            "analysis_request_id": UUID_2,
            "report_version": 1,
            "executive_summary": {"headline": "Resumo da semana."},
            "channel_analysis": {"google_ads": "Estável"},
            "diagnosis": [],
            "recommendations": [],
            "priorities": [],
        },
        headers=_hermes_headers(),
    )
    assert r4.status_code == 200, r4.text

    # 5. POST /action-events (SCOPE_HERMES_PROPOSAL_WRITE)
    r5 = client.post(
        "/agency/v1/action-events",
        json={
            "recommendation_id": UUID_1,
            "event_type": "APPROVED",
            "actor": "hermes",
            "note": "Registrado no decision log.",
        },
        headers=_hermes_headers(),
    )
    assert r5.status_code == 201, r5.text

    # 6. POST /clients/{id}/tasks (restricted pending proposal)
    r6 = client.post(
        "/agency/v1/clients/enutri/tasks",
        json={
            "title": "Proposta Hermes: revisar termos negativos",
            "description": "Termos sem conversão em 30d.",
            "priority": "MEDIUM",
        },
        headers=_hermes_headers(),
    )
    assert r6.status_code == 201, r6.text
    assert inserted_tasks[0]["status"] == "OPEN"
    assert inserted_tasks[0]["owner"] is None
    assert inserted_tasks[0]["due_date"] is None
    assert inserted_tasks[0]["visibility_scope"] == "AGENCY_ONLY"

    # 7. GET /canonical-reports/analysis-requests/pending (SCOPE_ANALYSIS_QUEUE)
    r7 = client.get(
        "/agency/v1/canonical-reports/analysis-requests/pending",
        headers=_hermes_headers(),
    )
    assert r7.status_code == 200, r7.text


@pytest.mark.parametrize(
    "bad_fields,expected_status",
    [
        ({"status": "IN_PROGRESS"}, 422),
        ({"status": "DONE"}, 422),
        ({"owner": "maicon"}, 403),
        ({"due_date": "2026-12-31"}, 403),
        ({"visibility_scope": "CLIENT_VISIBLE"}, 403),
    ],
)
def test_hermes_post_tasks_rejects_disallowed_fields(bad_fields: dict, expected_status: int, monkeypatch):
    monkeypatch.setattr(router_mod, "_load_client_meta", lambda _cid: {
        "id": UUID_CLIENT,
        "client_id": "enutri",
        "pixel_id": "enutri-4sph",
    })
    client = TestClient(app)
    payload = {
        "title": "Tarefa fora da politica",
        "priority": "MEDIUM",
        **bad_fields,
    }
    resp = client.post("/agency/v1/clients/enutri/tasks", json=payload, headers=_hermes_headers())
    assert resp.status_code == expected_status, resp.text


def test_hermes_audit_middleware_records_only_hermes_without_pii(monkeypatch):
    recorded: list[dict] = []

    def _capture(**kwargs):
        recorded.append(kwargs)

    monkeypatch.setattr(audit_mod, "_persist_hermes_audit", _capture)
    monkeypatch.setattr("app.database.get_supabase", lambda: _FakeDB({
        "core_canonical_report_records": _FakeTable(rows=[]),
    }))

    client = TestClient(app)

    # Non-hermes request should NOT be audited by HermesAuditMiddleware
    r_plat = client.get(
        "/agency/v1/canonical-reports/analysis-requests/pending",
        headers={"Authorization": f"Bearer {PLATFORM_TOKEN}"},
    )
    assert r_plat.status_code == 403
    assert recorded == []

    # Hermes request MUST be audited with method, path, status, duration, no body/PII
    r_hermes = client.post(
        "/agency/v1/clients/enutri/tasks",
        json={"title": "Teste", "owner": "cliente@email.com"},
        headers=_hermes_headers(),
    )
    assert r_hermes.status_code == 403
    assert len(recorded) == 1
    entry = recorded[0]
    assert entry["method"] == "POST"
    assert entry["path"] == "/agency/v1/clients/enutri/tasks"
    assert entry["client_ref"] == "enutri"
    assert entry["status_code"] == 403
    assert isinstance(entry["duration_ms"], int) and entry["duration_ms"] >= 0
    assert "cliente@email.com" not in str(entry)
