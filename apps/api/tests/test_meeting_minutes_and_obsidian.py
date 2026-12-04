"""
Isolated Unit & Integration Tests — Delivery 3:
  1. CLIENT_SAFE vs INTERNAL_ONLY separation in meeting_analysis & HTML renderer
  2. Human-gated approval & idempotent email delivery (`POST /meetings/{id}/approve-and-send`)
  3. Canonical per-client learnings repository (`GET/POST /clients/{id}/learnings` + auto-extraction)
  4. Obsidian Markdown exporter (`GET /obsidian/export`) & local CLI sync (`scripts/sync_obsidian_vault.py`)

Zero external calls. Zero production DB writes.

Run from apps/api/:
    pytest tests/test_meeting_minutes_and_obsidian.py -v
"""
from __future__ import annotations

import importlib.util
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parents[1]))

from app.agency_api.v1.auth import SCOPE_PLATFORM_WRITE, SCOPE_READ_ANY, AuthContext
from app.agency_api.v1.router import _summary_row_to_out, router as agency_router
from app.core.client_learnings import (
    create_client_learning,
    extract_learnings_from_meeting,
    extract_learnings_from_report,
    list_client_learnings,
)
from app.core.meeting_analysis import (
    _normalize,
    build_client_safe_minutes,
    to_process_payload,
)
from app.core.meeting_minutes_renderer import (
    MinutesApprovalError,
    approve_and_send_meeting_minutes,
    render_meeting_minutes_html,
)
from app.core.obsidian_export import export_obsidian_vault
from app.core.report_email_transport import INTERNAL_TEST_RECIPIENT

# ── Shared Fixtures & In-Memory DB ────────────────────────────────────────────

_NOW_ISO = "2026-12-03T15:00:00+00:00"
_MEETING_ID = str(uuid.uuid4())
_SUMMARY_ID = str(uuid.uuid4())
_CLIENT_UUID = str(uuid.uuid4())
_CLIENT_SLUG = "dipua"

_INTERNAL_RISK_CANARY = "CHURN_SIGNAL_SECRET_DO_NOT_LEAK_991"
_INTERNAL_NOTE_CANARY = "AGENCY_INTERNAL_BILLING_OBJECTION_772"

_SAMPLE_MEETING: dict[str, Any] = {
    "id":                _MEETING_ID,
    "client_id":         _CLIENT_SLUG,
    "provider":          "google_meet",
    "external_id":       "ff-meeting-101",
    "title":             "Alinhamento Semanal Dipua",
    "started_at":        _NOW_ISO,
    "ended_at":          "2026-12-03T16:00:00+00:00",
    "participants":      [
        {"name": "Maico Noronha", "email": "maico@norolabs.com", "role": "agency"},
        {"name": "Clara Dipua",   "email": "clara@dipua.com.br", "role": "client"},
    ],
    "recording_url":     None,
    "transcript_status": "ready",
    "processing_status": "done",
    "created_at":        _NOW_ISO,
    "updated_at":        _NOW_ISO,
}

_SAMPLE_SUMMARY: dict[str, Any] = {
    "id":             _SUMMARY_ID,
    "meeting_id":     _MEETING_ID,
    "summary":        "Alinhamos a escala do catálogo Meta e o cronograma de novos criativos de dezembro.",
    "client_summary": "Alinhamos a escala do catálogo Meta e o cronograma de novos criativos de dezembro.",
    "decisions": [
        {"decision": "Escalar orçamento da campanha Catálogo em +20%", "rationale": "ROAS acima de 5x", "owner": "Maico"},
    ],
    "commitments": [
        {"who": "Maico", "what": "Subir 3 novos vídeos UGC no Meta Ads", "due_date": "2026-12-06"},
    ],
    "follow_ups": [
        {"action": "Validar banner de Natal na home", "owner": "Clara", "due_date": "2026-12-08"},
    ],
    "open_questions": [
        "Confirmar estoque dos kits promocionais até sexta-feira",
    ],
    "risks": [
        {"risk": _INTERNAL_RISK_CANARY, "severity": "HIGH", "mitigation_suggested": "Reunião executiva interna"},
    ],
    "internal_risks": [
        {"risk": _INTERNAL_RISK_CANARY, "severity": "HIGH", "mitigation_suggested": "Reunião executiva interna"},
    ],
    "internal_agency_notes": [
        _INTERNAL_NOTE_CANARY,
        "Pendência técnica interna de atribuição no servidor — resolver antes da próxima call",
    ],
    "tasks_created":  [],
    "minutes_status": "DRAFT",
    "approved_by":    None,
    "approved_at":    None,
    "sent_at":        None,
    "sent_to":        [],
    "delivery_idempotency_key": None,
    "processor":      "claude",
    "created_at":     _NOW_ISO,
}


class InMemoryDelivery3DB:
    """In-memory Supabase table double for Delivery 3 tests."""

    def __init__(self, *, with_recipients: bool = True):
        self.tables: dict[str, list[dict[str, Any]]] = {
            "clients": [
                {
                    "id": _CLIENT_UUID,
                    "client_id": _CLIENT_SLUG,
                    "pixel_id": "dipua-qe5p",
                    "name": "Dipua",
                    "is_active": True,
                }
            ],
            "core_meetings": [dict(_SAMPLE_MEETING)],
            "core_meeting_summaries": [dict(_SAMPLE_SUMMARY)],
            "core_report_delivery_settings": [
                {
                    "client_id": _CLIENT_SLUG,
                    "recipients": [
                        {"name": "Clara Dipua",  "email": "clara@dipua.com.br",  "active": True},
                        {"name": "Pedro Dipua",  "email": "pedro@dipua.com.br",  "active": True},
                        {"name": "Inativo User", "email": "old@dipua.com.br",    "active": False},
                    ] if with_recipients else [],
                }
            ],
            "core_change_log": [
                {
                    "id": str(uuid.uuid4()),
                    "client_id": _CLIENT_SLUG,
                    "occurred_at": _NOW_ISO,
                    "channel": "meta",
                    "change_type": "BUDGET",
                    "entity_name_at_time": "Catálogo",
                    "description": "Subimos orçamento de Catálogo +20% e pausamos criativo 04",
                    "reason": "Fadiga do criativo 04",
                    "reported_by": "@maico",
                    "source": "MANUAL",
                }
            ],
            "core_client_learnings": [],
            "core_agency_knowledge": [],
            "core_canonical_report_records": [
                {
                    "entity_key": f"report:{uuid.uuid4()}:v1",
                    "updated_at": _NOW_ISO,
                    "document": {
                        "report_id": "rep-weekly-001",
                        "client_id": _CLIENT_SLUG,
                        "report_type": "weekly",
                        "version": 1,
                        "status": "PUBLISHED",
                        "period_start": "2026-11-24",
                        "period_end": "2026-11-30",
                        "generated_at": "2026-12-01T08:00:00+00:00",
                        "content": {
                            "executive_summary": {
                                "headline": "Receita cresceu +18% WoW com ROAS estável em 4.8x",
                                "key_takeaways": [
                                    "Campanhas de catálogo dinâmico entregaram CPA 22% menor que prospecção aberta",
                                ],
                            },
                            "facts": [
                                {"label": "Receita", "value": 84500, "currency": "BRL"},
                            ],
                            "recommendations": [
                                {"title": "Renovar criativos de topo de funil", "rationale": "Frequência acima de 3.2"},
                            ],
                        },
                        "internal_agency_notes": [
                            {"message": _INTERNAL_NOTE_CANARY},
                        ],
                    },
                }
            ],
        }

    def table(self, name: str):
        return _Query(self, name)


class _Query:
    def __init__(self, db: InMemoryDelivery3DB, name: str):
        self._db = db
        self._name = name
        self._filters: list[tuple[str, str, Any]] = []
        self._insert: dict[str, Any] | None = None
        self._update: dict[str, Any] | None = None
        self._single = False
        self._limit: int | None = None
        self.not_ = self

    def select(self, *_a, **_kw):
        return self

    def eq(self, col: str, val: Any):
        self._filters.append(("eq", col, val))
        return self

    def in_(self, col: str, vals: list[Any]):
        self._filters.append(("in", col, set(vals)))
        return self

    def like(self, col: str, pattern: str):
        self._filters.append(("like", col, pattern))
        return self

    def gte(self, col: str, val: Any):
        self._filters.append(("gte", col, val))
        return self

    def is_(self, col: str, val: Any):
        if val == "null":
            self._filters.append(("not_null", col, None))
        return self

    def order(self, *_a, **_kw):
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def maybe_single(self):
        self._single = True
        return self

    def insert(self, payload: dict[str, Any]):
        self._insert = dict(payload)
        return self

    def update(self, payload: dict[str, Any]):
        self._update = dict(payload)
        return self

    def _matches(self, row: dict[str, Any]) -> bool:
        for op, col, val in self._filters:
            v = row.get(col)
            if op == "eq" and v != val:
                return False
            if op == "in" and v not in val:
                return False
            if op == "not_null" and v is None:
                return False
            if op == "gte" and str(v or "") < str(val):
                return False
            if op == "like":
                prefix = str(val).rstrip("%")
                if not str(v or "").startswith(prefix):
                    return False
        return True

    def execute(self):
        rows = self._db.tables.setdefault(self._name, [])
        if self._insert is not None:
            new_row = {"id": str(uuid.uuid4()), **self._insert}
            rows.append(new_row)
            return MagicMock(data=[new_row])
        if self._update is not None:
            updated = []
            for r in rows:
                if self._matches(r):
                    r.update(self._update)
                    updated.append(r)
            return MagicMock(data=updated)

        matched = [r for r in rows if self._matches(r)]
        if self._limit is not None:
            matched = matched[:self._limit]
        if self._single:
            return MagicMock(data=matched[0] if matched else None)
        return MagicMock(data=matched)


# ── 1. CLIENT_SAFE vs INTERNAL_ONLY Separation Tests ──────────────────────────

class TestClientSafeMinutesSeparation:
    def test_normalize_and_process_payload_separate_internal_fields(self):
        raw_claude = {
            "client_summary": "Resumo executivo consultivo para o cliente.",
            "decisions": [{"decision": "Subir orçamento +20%", "rationale": "ROAS 5x", "owner": "Maico"}],
            "action_items": [{"task": "Enviar criativos UGC", "owner": "Clara", "due_date": "2026-12-10"}],
            "open_questions": ["Definir data da campanha de Natal"],
            "follow_ups": [],
            "internal_risks": [{"risk": _INTERNAL_RISK_CANARY, "severity": "HIGH", "mitigation_suggested": "Alinhar internamente"}],
            "internal_agency_notes": [_INTERNAL_NOTE_CANARY],
            "learnings": [{"title": "UGC converte melhor", "insight": "Vídeos UGC superam estáticos", "category": "criativos"}],
        }
        norm = _normalize(raw_claude)
        payload = to_process_payload(norm)

        assert payload["client_summary"] == "Resumo executivo consultivo para o cliente."
        assert payload["summary"] == payload["client_summary"]
        assert payload["internal_risks"][0]["risk"] == _INTERNAL_RISK_CANARY
        assert payload["internal_agency_notes"] == [_INTERNAL_NOTE_CANARY]
        assert len(payload["learnings"]) == 1

    def test_client_safe_projection_whitelists_only_safe_fields(self):
        safe = build_client_safe_minutes(_SAMPLE_SUMMARY)
        assert set(safe.keys()) == {"client_summary", "decisions", "commitments", "follow_ups", "open_questions"}
        serialized = str(safe)
        assert _INTERNAL_RISK_CANARY not in serialized
        assert _INTERNAL_NOTE_CANARY not in serialized

    def test_rendered_html_never_leaks_internal_risks_or_agency_notes(self):
        html_out = render_meeting_minutes_html(
            _SAMPLE_MEETING,
            _SAMPLE_SUMMARY,
            client_name="Dipua",
            test_mode=False,
        )
        # CLIENT_SAFE sections MUST be present
        assert "Alinhamento Semanal Dipua" in html_out
        assert "Alinhamos a escala do catálogo Meta" in html_out
        assert "Escalar orçamento da campanha Catálogo em +20%" in html_out
        assert "Subir 3 novos vídeos UGC no Meta Ads" in html_out
        assert "Confirmar estoque dos kits promocionais" in html_out
        # INTERNAL_ONLY sections MUST NEVER leak
        assert _INTERNAL_RISK_CANARY not in html_out
        assert _INTERNAL_NOTE_CANARY not in html_out
        assert "Reunião executiva interna" not in html_out
        assert "Pendência técnica interna" not in html_out
        assert "INTERNAL_ONLY" not in html_out

    def test_client_viewer_summary_projection_strips_internal_fields(self):
        agency_out = _summary_row_to_out(_SAMPLE_SUMMARY, client_safe_only=False)
        client_out = _summary_row_to_out(_SAMPLE_SUMMARY, client_safe_only=True)

        assert len(agency_out.internal_risks) == 1
        assert len(agency_out.internal_agency_notes) == 2

        assert client_out.client_summary == _SAMPLE_SUMMARY["client_summary"]
        assert client_out.risks == []
        assert client_out.internal_risks == []
        assert client_out.internal_agency_notes == []
        assert client_out.sent_to == []


# ── 2. Human Approval & Idempotent Email Delivery Tests ───────────────────────

class TestMinutesApprovalAndIdempotentDelivery:
    def test_blocks_non_human_actors(self):
        db = InMemoryDelivery3DB()
        sent_calls: list[tuple] = []

        def fake_send(*args):
            sent_calls.append(args)
            return True, "msg-1", None

        for bad_actor in ("", "hermes", "hermes_service", "system", "scheduler", "agency_admin"):
            with pytest.raises(MinutesApprovalError) as exc_info:
                approve_and_send_meeting_minutes(
                    db, _MEETING_ID, approved_by=bad_actor, send_fn=fake_send
                )
            assert exc_info.value.code == "HUMAN_ACTOR_REQUIRED"
        assert sent_calls == []

    def test_test_mode_sends_only_to_internal_allowlist_and_keeps_draft(self):
        db = InMemoryDelivery3DB()
        sent_calls: list[tuple] = []

        def fake_send(to, subject, html_body, from_name):
            sent_calls.append((to, subject, html_body))
            return True, "resend-test-1", None

        receipt = approve_and_send_meeting_minutes(
            db,
            _MEETING_ID,
            approved_by="maico@norolabs.com",
            test_mode=True,
            send_fn=fake_send,
        )
        assert receipt["test_mode"] is True
        assert receipt["sent_count"] == 1
        assert len(sent_calls) == 1
        assert sent_calls[0][0] == INTERNAL_TEST_RECIPIENT
        assert "[TESTE INTERNO]" in sent_calls[0][1]
        assert _INTERNAL_RISK_CANARY not in sent_calls[0][2]
        assert _INTERNAL_NOTE_CANARY not in sent_calls[0][2]
        # Must remain DRAFT so real client send is still possible
        assert db.tables["core_meeting_summaries"][0]["minutes_status"] == "DRAFT"

    def test_live_approve_and_send_is_strictly_idempotent_and_safe(self):
        db = InMemoryDelivery3DB()
        sent_calls: list[tuple] = []

        def fake_send(to, subject, html_body, from_name):
            sent_calls.append((to, subject, html_body))
            return True, f"resend-{len(sent_calls)}", None

        r1 = approve_and_send_meeting_minutes(
            db,
            _MEETING_ID,
            approved_by="maico@norolabs.com",
            send_fn=fake_send,
        )
        # Only the 2 ACTIVE recipients receive the email (inactive skipped)
        assert r1["minutes_status"] == "SENT"
        assert r1["replayed"] is False
        assert r1["sent_count"] == 2
        assert r1["failed_count"] == 0
        assert [c[0] for c in sent_calls] == ["clara@dipua.com.br", "pedro@dipua.com.br"]
        for _to, _subj, body in sent_calls:
            assert _INTERNAL_RISK_CANARY not in body
            assert _INTERNAL_NOTE_CANARY not in body
        # Audit metadata stores masked + hashed emails (never raw plaintext)
        for d in r1["deliveries"]:
            assert "***@" in d["masked_email"]
            assert len(d["recipient_hash"]) == 64

        # Second call MUST replay idempotently without sending any additional email
        r2 = approve_and_send_meeting_minutes(
            db,
            _MEETING_ID,
            approved_by="maico@norolabs.com",
            send_fn=fake_send,
        )
        assert r2["replayed"] is True
        assert r2["sent_count"] == 0
        assert r2["minutes_status"] == "SENT"
        assert len(sent_calls) == 2

    def test_api_endpoint_approve_and_send_and_auth_guard(self):
        db = InMemoryDelivery3DB()
        sent_calls: list[str] = []

        def fake_send(to, subject, html_body, from_name):
            sent_calls.append(to)
            return True, f"msg-{len(sent_calls)}", None

        app = FastAPI()
        app.include_router(agency_router)
        app.dependency_overrides[SCOPE_PLATFORM_WRITE] = lambda: AuthContext(scope="platform_web")
        app.dependency_overrides[SCOPE_READ_ANY] = lambda: AuthContext(scope="platform_web")

        with patch("app.agency_api.v1.router._get_db", return_value=db), \
             patch("app.agency_api.v1.router._load_client_meta", return_value=db.tables["clients"][0]), \
             patch("app.core.meeting_minutes_renderer.resend_service.send_email_tracked", side_effect=fake_send):
            with TestClient(app) as client:
                prev = client.get(f"/agency/v1/meetings/{_MEETING_ID}/minutes-preview")
                assert prev.status_code == 200
                prev_data = prev.json()
                assert _INTERNAL_RISK_CANARY not in prev_data["html"]
                assert _INTERNAL_NOTE_CANARY not in prev_data["html"]

                r1 = client.post(
                    f"/agency/v1/meetings/{_MEETING_ID}/approve-and-send",
                    json={"actor": "maico@norolabs.com"},
                )
                r2 = client.post(
                    f"/agency/v1/meetings/{_MEETING_ID}/approve-and-send",
                    json={"actor": "maico@norolabs.com"},
                )

        assert r1.status_code == 201
        assert r1.json()["sent_count"] == 2
        assert r2.status_code == 200
        assert r2.json()["replayed"] is True
        assert len(sent_calls) == 2


# ── 3. Client Learnings Repository Tests ──────────────────────────────────────

class TestClientLearningsRepository:
    def test_manual_create_is_idempotent_and_listed(self):
        db = InMemoryDelivery3DB()
        row1, dedup1 = create_client_learning(
            db,
            _CLIENT_SLUG,
            title="Vídeos UGC superam catálogo estático",
            insight="Vídeos curtos com depoimento real geraram ROAS 5.4x vs 2.9x",
            category="criativos",
            evidence="Teste A/B Novembro",
            actionable_rule="Subir 2 UGC novos a cada 15 dias",
            confidence="HIGH",
            created_by="maico@norolabs.com",
        )
        row2, dedup2 = create_client_learning(
            db,
            _CLIENT_SLUG,
            title="Vídeos UGC superam catálogo estático",
            insight="Vídeos curtos com depoimento real geraram ROAS 5.4x vs 2.9x",
            category="criativos",
            created_by="maico@norolabs.com",
        )
        assert dedup1 is False
        assert dedup2 is True
        assert row2["id"] == row1["id"]
        assert len(list_client_learnings(db, _CLIENT_SLUG)) == 1

    def test_extracts_learnings_from_meeting_and_report_idempotently(self):
        db = InMemoryDelivery3DB()
        m_saved = extract_learnings_from_meeting(
            db,
            _CLIENT_SLUG,
            _MEETING_ID,
            {
                "learnings": [
                    {"title": "Frete grátis acima de R$ 299 eleva AOV", "insight": "Ticket médio subiu 14%", "category": "oferta"}
                ]
            },
        )
        assert len(m_saved) == 1
        # Re-running extraction is idempotent
        extract_learnings_from_meeting(
            db,
            _CLIENT_SLUG,
            _MEETING_ID,
            {
                "learnings": [
                    {"title": "Frete grátis acima de R$ 299 eleva AOV", "insight": "Ticket médio subiu 14%", "category": "oferta"}
                ]
            },
        )
        assert len(db.tables["core_client_learnings"]) == 1

        report_doc = db.tables["core_canonical_report_records"][0]["document"]
        r_saved = extract_learnings_from_report(db, _CLIENT_SLUG, report_doc)
        assert len(r_saved) == 1
        assert db.tables["core_client_learnings"][-1]["source_type"] == "weekly_report"


# ── 4. Obsidian Markdown Export & Local Sync CLI Tests ────────────────────────

class TestObsidianExportAndLocalSync:
    def test_export_generates_expected_markdown_folder_structure(self):
        db = InMemoryDelivery3DB()
        create_client_learning(
            db,
            _CLIENT_SLUG,
            title="Catálogo dinâmico tem menor CPA",
            insight="CPA 22% menor em público aberto",
            category="meta",
            created_by="maico@norolabs.com",
        )

        exported = export_obsidian_vault(db, client_id=_CLIENT_SLUG, include_internal=True)
        paths = {f["path"]: f["content"] for f in exported["files"]}

        assert exported["clients_exported"] == [_CLIENT_SLUG]
        assert "Clientes/Dipua/Atas/2026-12-03-alinhamento-semanal-dipua.md" in paths
        assert "Clientes/Dipua/Otimizacoes.md" in paths
        assert "Clientes/Dipua/Aprendizados.md" in paths
        assert "Clientes/Dipua/Relatorios/2026-11-30-weekly-v1.md" in paths

        ata_md = paths["Clientes/Dipua/Atas/2026-12-03-alinhamento-semanal-dipua.md"]
        assert "## Resumo Executivo (CLIENT_SAFE)" in ata_md
        assert "## Notas Internas da Agência (INTERNAL_ONLY)" in ata_md
        assert _INTERNAL_RISK_CANARY in ata_md

        opt_md = paths["Clientes/Dipua/Otimizacoes.md"]
        assert "Subimos orçamento de Catálogo +20%" in opt_md

        learn_md = paths["Clientes/Dipua/Aprendizados.md"]
        assert "Catálogo dinâmico tem menor CPA" in learn_md

        # When include_internal=False, INTERNAL_ONLY notes MUST NOT appear
        safe_export = export_obsidian_vault(db, client_id=_CLIENT_SLUG, include_internal=False)
        for f in safe_export["files"]:
            assert _INTERNAL_RISK_CANARY not in f["content"]
            assert _INTERNAL_NOTE_CANARY not in f["content"]

    def test_api_endpoints_learnings_and_obsidian_export(self):
        db = InMemoryDelivery3DB()
        app = FastAPI()
        app.include_router(agency_router)
        app.dependency_overrides[SCOPE_PLATFORM_WRITE] = lambda: AuthContext(scope="agency_admin")
        app.dependency_overrides[SCOPE_READ_ANY] = lambda: AuthContext(scope="agency_admin")

        with patch("app.agency_api.v1.router._get_db", return_value=db), \
             patch("app.agency_api.v1.router._load_client_meta", return_value=db.tables["clients"][0]):
            with TestClient(app) as client:
                r_post = client.post(
                    f"/agency/v1/clients/{_CLIENT_SLUG}/learnings",
                    json={
                        "title": "UGC converte mais em prospecção",
                        "insight": "CTR 2.1x maior vs estático",
                        "category": "criativos",
                        "confidence": "HIGH",
                    },
                )
                r_dup = client.post(
                    f"/agency/v1/clients/{_CLIENT_SLUG}/learnings",
                    json={
                        "title": "UGC converte mais em prospecção",
                        "insight": "CTR 2.1x maior vs estático",
                        "category": "criativos",
                    },
                )
                r_list = client.get(f"/agency/v1/clients/{_CLIENT_SLUG}/learnings")
                r_exp = client.get(f"/agency/v1/obsidian/export?client_id={_CLIENT_SLUG}")

        assert r_post.status_code == 201
        assert r_dup.status_code == 200
        assert r_dup.json()["deduplicated"] is True
        assert r_list.status_code == 200
        assert len(r_list.json()) == 1
        assert r_exp.status_code == 200
        exp_data = r_exp.json()
        assert exp_data["file_count"] == 4
        assert any(f["path"] == "Clientes/Dipua/Aprendizados.md" for f in exp_data["files"])

    def test_local_sync_cli_incremental_and_blocks_path_traversal(self):
        import tempfile

        script_path = Path(__file__).parents[3] / "scripts" / "sync_obsidian_vault.py"
        spec = importlib.util.spec_from_file_location("sync_obsidian_vault", script_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        db = InMemoryDelivery3DB()
        exported = export_obsidian_vault(db, client_id=_CLIENT_SLUG, include_internal=True)

        with tempfile.TemporaryDirectory(dir=str(Path(__file__).parent)) as tmp_dir:
            vault_dir = Path(tmp_dir) / "vault"

            c1 = mod.sync_files_to_vault(vault_dir, exported["files"])
            assert c1["created"] == len(exported["files"])
            assert c1["updated"] == 0
            assert (vault_dir / "Clientes" / "Dipua" / "Otimizacoes.md").exists()

            # Re-sync with same content → all unchanged
            c2 = mod.sync_files_to_vault(vault_dir, exported["files"])
            assert c2["created"] == 0
            assert c2["updated"] == 0
            assert c2["unchanged"] == len(exported["files"])

            # Path traversal guard
            with pytest.raises(ValueError):
                mod.sync_files_to_vault(vault_dir, [{"path": "../../escape.md", "content": "bad"}])
