"""Isolated unit tests for CLIENT_SAFE vs INTERNAL_ONLY report guardrails."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import pytest

from app.core.analysis_layer import (
    _build_prompt,
    apply_hermes_analysis,
    build_hermes_handoff_from_artifact,
    extract_internal_agency_notes,
    normalize_internal_agency_notes,
    validate_hermes_response,
)
from app.core.canonical_email_renderer import (
    _clean,
    render_monthly_email,
    render_weekly_email,
    sanitize_client_safe_text,
)
from app.core.canonical_reports import Flags, Reports
from app.core.morning_briefing import build_morning_briefing_payload


FORBIDDEN_CLIENT_TOKENS = [
    "PERMISSION_DENIED",
    "token_refresh_failed",
    "SOURCE_ERROR",
    "NOT_CONTRACTED",
    "adapter_missing",
    "RENDER_ERROR",
    "RENDER_FAILED",
    "snapshot",
    "pipeline",
    "INTERNAL_ONLY",
    "internal_agency_notes",
]


def _base_weekly_artifact(*, internal_notes=None, leaky_text=False) -> dict:
    notes = internal_notes if internal_notes is not None else [
        {
            "severity": "CRITICAL",
            "category": "integration",
            "title": "Token OAuth Google Ads expirado (PERMISSION_DENIED)",
            "detail": "SENTINEL_INTERNAL_OAUTH_EXPIRED_CHURN_RISK — renovar credencial antes de avisar cliente.",
            "recommended_internal_action": "Reconectar OAuth do cliente no painel interno antes de aprovar.",
        }
    ]
    bullet_1 = (
        "Falha de pipeline por PERMISSION_DENIED e token_refresh_failed no snapshot com SOURCE_ERROR "
        "(NOT_CONTRACTED / adapter_missing / RENDER_ERROR)."
        if leaky_text
        else "Receita consolidada de R$ 187.484,99 com MER de 13,05x."
    )
    bullet_2 = (
        "Expiração de token no pipeline de dados bloqueou o snapshot diário."
        if leaky_text
        else "Google Ads atingiu ROAS de 10,63x e Meta Ads 11,91x."
    )
    return {
        "report_id": "rep-guardrail-1",
        "client_id": "lk-sneakers",
        "canonical_engine": "H7",
        "engine_version": "eng-v1",
        "version": 2,
        "generated_at": "2026-12-03T12:00:00+00:00",
        "period_start": "2026-11-23",
        "period_end": "2026-11-29",
        "report_type": "weekly",
        "status": "READY_FOR_REVIEW",
        "source_state": [
            {"source_system": "business", "source_state": "READY"},
            {"source_system": "meta_ads", "source_state": "READY"},
            {"source_system": "google_ads", "source_state": "READY"},
        ],
        "certification_status": [],
        "review_status": "COMPLETE",
        "evidence_refs": ["snap:1"],
        "quality_scores": {"data_quality": 100, "data_label": "COMPLETE"},
        "content": {
            "client_id": "lk-sneakers",
            "analysis_period": {"start": "2026-11-23", "end": "2026-11-29"},
            "facts": [
                {"metric_key": "revenue_business", "value": 187484.99, "state": "READY"},
                {"metric_key": "orders_count", "value": 124, "state": "READY"},
                {"metric_key": "total_spend", "value": 14367.44, "state": "READY"},
                {"metric_key": "mer", "value": 13.05, "state": "READY"},
                {"metric_key": "meta_spend", "value": 9484.95, "state": "READY"},
                {"metric_key": "meta_conversions", "value": 67, "state": "READY"},
                {"metric_key": "meta_conversion_value", "value": 113010.52, "state": "READY"},
                {"metric_key": "roas_meta", "value": 11.91, "state": "READY"},
                {"metric_key": "cpa_meta", "value": 141.57, "state": "READY"},
                {"metric_key": "google_spend", "value": 4882.49, "state": "READY"},
                {"metric_key": "google_purchase_conversions", "value": 41.12, "state": "READY"},
                {"metric_key": "google_purchase_conversion_value", "value": 51890.64, "state": "READY"},
                {"metric_key": "google_roas_ecommerce", "value": 10.63, "state": "READY"},
                {"metric_key": "google_cpa_ecommerce", "value": 118.74, "state": "READY"},
            ],
            "analysis_layer": {
                "status": "ANALYSIS_COMPLETE",
                "executive_summary": {
                    "bullets": [bullet_1, bullet_2],
                    "key_win": "ROAS acima de 10x nos dois canais." if not leaky_text else "Ganho apesar de SOURCE_ERROR no pipeline.",
                    "key_risk": "Calibrar alocação entre campanhas." if not leaky_text else "Risco de adapter_missing e PERMISSION_DENIED.",
                },
                "google_analysis": {
                    "spend_context": "Investimento de R$ 4.882,49." if not leaky_text else "Erro de pipeline e token_refresh_failed no snapshot.",
                    "efficiency_assessment": "ROAS ecommerce de 10,63x.",
                    "observations": ["Shopping Sneakers liderou retorno." if not leaky_text else "RENDER_ERROR detectado no pipeline."],
                },
                "meta_analysis": {
                    "spend_context": "Investimento de R$ 9.484,95." if not leaky_text else "NOT_CONTRACTED ou SOURCE_ERROR no snapshot.",
                    "efficiency_assessment": "ROAS de 11,91x com CPA estável.",
                    "observations": ["ADV+ e RMKT lideraram."],
                },
                "diagnosis": [
                    {
                        "observation": "Diferença entre campanhas." if not leaky_text else "PERMISSION_DENIED no pipeline.",
                        "diagnosis": "Concentração em campanhas de alta intenção." if not leaky_text else "adapter_missing causou falha de pipeline.",
                        "recommended_action": "Escalar verba em NL Shopping Sneakers.",
                        "impact": "high",
                    }
                ],
                "recommendations": [
                    {
                        "action": "Escalar NL Shopping Sneakers em 15%." if not leaky_text else "Corrigir token_refresh_failed e SOURCE_ERROR no pipeline.",
                        "evidence": "ROAS 18,45x na semana." if not leaky_text else "snapshot com RENDER_ERROR.",
                        "priority": "P0",
                    }
                ],
                "priorities_next_week": [
                    {
                        "action": "Revisar orçamento de campanhas top ROAS." if not leaky_text else "Verificar NOT_CONTRACTED e pipeline.",
                        "rationale": "Maximizar retorno." if not leaky_text else "Evitar PERMISSION_DENIED no snapshot.",
                    }
                ],
                "change_digest_section": {
                    "main_changes_narrative": "Ajustes de orçamento em Meta." if not leaky_text else "Falha de pipeline e RENDER_ERROR no snapshot.",
                },
                "internal_agency_notes": notes,
            },
        },
    }


# ── 1. Hermes prompt, handoff & schema ───────────────────────────────────────

class TestHermesClientSafeContract:
    def test_prompt_enforces_client_safe_vs_internal_only_and_includes_schema(self):
        prompt = _build_prompt(
            client_id="lk-sneakers",
            period_start="2026-11-23",
            period_end="2026-11-29",
            metrics_dict={"revenue_business": {"value": 187484.99}},
            channels={"meta": {"spend": 9484.95}},
            business_truth="Shopify",
            change_summary={},
            anomalies=[],
            wow={},
            period_type="weekly",
        )
        assert "CLIENT_SAFE" in prompt
        assert "INTERNAL_ONLY" in prompt
        assert "internal_agency_notes" in prompt
        assert "PERMISSION_DENIED" in prompt
        assert "token_refresh_failed" in prompt
        assert "SOURCE_ERROR" in prompt
        assert "adapter_missing" in prompt
        assert "RENDER_ERROR" in prompt

    def test_handoff_contains_audience_separation_metadata(self):
        art = _base_weekly_artifact()
        handoff = build_hermes_handoff_from_artifact(
            "req-1", art["report_id"], 1, art, period_type="weekly"
        )
        sep = handoff["audience_separation"]
        assert "executive_summary" in sep["client_safe_sections"]
        assert "channel_analysis" in sep["client_safe_sections"]
        assert sep["internal_only_sections"] == ["internal_agency_notes"]
        assert "internal_agency_notes" in handoff["hermes_prompt"]

    def test_apply_and_validate_hermes_internal_agency_notes(self):
        payload = {
            "executive_summary": {"bullets": ["Bullet 1", "Bullet 2"]},
            "channel_analysis": {"google": {"summary": "OK"}, "meta": {"summary": "OK"}},
            "diagnosis": [{"observation": "Obs", "diagnosis": "Diag", "recommended_action": "Act"}],
            "recommendations": [{"action": "Escalar Shopping em 20%", "evidence": "ROAS 18x"}],
            "priorities": [{"action": "Revisar Search"}],
            "internal_agency_notes": [
                {
                    "severity": "critical",
                    "category": "tracking",
                    "title": "Pixel disparando duplicado",
                    "detail": "Purchase duplicado no checkout Shopify.",
                    "recommended_internal_action": "Validar GTM antes de enviar.",
                },
                "Nota em string simples sobre risco de churn",
            ],
        }
        validate_hermes_response(payload)
        merged = apply_hermes_analysis({"anomalies_detected": [], "wow_comparison": {}}, payload)
        notes = merged["internal_agency_notes"]
        assert len(notes) == 2
        assert notes[0]["severity"] == "CRITICAL"
        assert notes[0]["audience"] == "INTERNAL_ONLY"
        assert notes[0]["title"] == "Pixel disparando duplicado"
        assert notes[1]["severity"] == "HIGH"
        assert "churn" in notes[1]["detail"]

    def test_validate_hermes_response_rejects_invalid_internal_notes_type(self):
        bad_payload = {
            "executive_summary": {"bullets": ["Bullet 1", "Bullet 2"]},
            "diagnosis": [{"observation": "Obs"}],
            "recommendations": [{"action": "Escalar Shopping em 20%"}],
            "internal_agency_notes": "not-a-list",
        }
        with pytest.raises(ValueError, match="internal_agency_notes must be a list"):
            validate_hermes_response(bad_payload)


# ── 2. Renderer isolation & defensive sanitization ───────────────────────────

class TestRendererClientSafeGuardrails:
    def test_weekly_html_never_renders_internal_agency_notes_and_does_not_mutate_artifact(self):
        art = _base_weekly_artifact()
        before = copy.deepcopy(art)
        html_out, validation = render_weekly_email(art)
        assert validation["ok"] is True
        assert art == before
        assert "SENTINEL_INTERNAL_OAUTH_EXPIRED_CHURN_RISK" not in html_out
        assert "Token OAuth Google Ads expirado" not in html_out
        assert "Reconectar OAuth do cliente" not in html_out
        assert "internal_agency_notes" not in html_out

    def test_monthly_html_never_renders_internal_agency_notes(self):
        art = _base_weekly_artifact()
        art["report_type"] = "monthly"
        art["canonical_engine"] = "H8"
        art["period_start"] = "2026-11-01"
        art["period_end"] = "2026-11-30"
        html_out, validation = render_monthly_email(art)
        assert validation["ok"] is True
        assert "SENTINEL_INTERNAL_OAUTH_EXPIRED_CHURN_RISK" not in html_out
        assert "Token OAuth Google Ads expirado" not in html_out
        assert "internal_agency_notes" not in html_out

    def test_weekly_html_scrubs_all_leaked_internal_technical_terms(self):
        art = _base_weekly_artifact(leaky_text=True)
        html_out, _ = render_weekly_email(art)
        lower_html = html_out.lower()
        for token in FORBIDDEN_CLIENT_TOKENS:
            assert token.lower() not in lower_html, f"Forbidden internal token leaked into client HTML: {token}"
        assert "expiração de token" not in lower_html
        assert "falha de pipeline" not in lower_html
        assert "SENTINEL_INTERNAL_OAUTH_EXPIRED_CHURN_RISK" not in html_out

    def test_sanitize_client_safe_text_handles_all_required_tokens(self):
        raw = (
            "PERMISSION_DENIED em token_refresh_failed com SOURCE_ERROR no snapshot do pipeline "
            "(NOT_CONTRACTED, adapter_missing, RENDER_ERROR)."
        )
        cleaned = _clean(raw)
        for token in FORBIDDEN_CLIENT_TOKENS:
            assert token.lower() not in cleaned.lower(), f"Token still present after _clean: {token}"
        assert "consolidação" in cleaned.lower()
        assert "processo de dados" in cleaned.lower()
        assert sanitize_client_safe_text("Falha de pipeline por expiração de token") == (
            "ajuste operacional em curso por ajuste de integração em curso"
        )


# ── 3. Action Center API exposure vs client_viewer redaction ─────────────────

class _MemStore:
    def __init__(self):
        self.rows = {}

    def get(self, key):
        return copy.deepcopy(self.rows.get(key))

    def cas(self, key, expected_revision, doc):
        cur = self.rows.get(key)
        rev = None if cur is None else cur["revision"]
        if rev != expected_revision:
            return False
        new_rev = 1 if rev is None else rev + 1
        self.rows[key] = {"entity_key": key, "revision": new_rev, "document": copy.deepcopy(doc)}
        return True


def test_action_center_api_exposes_internal_notes_to_agency_and_redacts_for_client_viewer(monkeypatch):
    from app.agency_api.v1 import canonical_reports as cr_router
    from app.agency_api.v1.auth import AuthContext
    import app.database as db_mod

    store = _MemStore()
    flags = Flags(
        CANONICAL_WEEKLY_REVIEW_ENABLED=True,
        CANONICAL_MONTHLY_REVIEW_ENABLED=True,
        REPORT_PUBLISH_ENABLED=False,
        REPORT_DELIVERY_ENABLED=False,
    )
    reports = Reports(store, flags=flags)

    # Create v1 DRAFT waiting for Hermes analysis, then apply Hermes callback with internal_agency_notes
    base_art = _base_weekly_artifact()
    base_art["version"] = 1
    base_art["content"]["analysis_layer"] = {
        "status": "WAITING_FOR_HERMES_ANALYSIS",
        "anomalies_detected": [],
        "wow_comparison": {},
    }
    draft = reports.generate({
        k: base_art[k]
        for k in (
            "client_id", "canonical_engine", "engine_version", "version",
            "generated_at", "period_start", "period_end", "source_state",
            "certification_status", "review_status", "content", "evidence_refs",
        )
    })

    monkeypatch.setattr(cr_router, "service", lambda: reports)
    monkeypatch.setattr(cr_router.Flags, "environment", classmethod(lambda cls: flags))

    hermes_body = cr_router.HermesAnalysis(
        analysis_request_id="req-hermes-1",
        report_version=1,
        executive_summary={"bullets": ["Receita sólida em R$ 187k.", "MER em 13,05x acima da meta."]},
        channel_analysis={"google": {"summary": "ROAS 10,63x."}, "meta": {"summary": "ROAS 11,91x."}},
        diagnosis=[{"observation": "Obs", "diagnosis": "Diag", "recommended_action": "Escalar Shopping"}],
        recommendations=[{"action": "Escalar NL Shopping Sneakers em 15%", "evidence": "ROAS 18,45x"}],
        priorities=[{"action": "Revisar distribuição semanal"}],
        internal_agency_notes=[
            {
                "severity": "CRITICAL",
                "category": "account_risk",
                "title": "Risco de bloqueio na BM Meta",
                "detail": "SENTINEL_BM_RESTRICTION_WARNING — resolver antes da call.",
                "recommended_internal_action": "Abrir chamado no suporte Meta.",
            }
        ],
    )
    cb_resp = cr_router.post_analysis(
        draft["report_id"], hermes_body, auth=AuthContext(scope="hermes_service")
    )
    assert cb_resp["version"] == 2
    assert cb_resp["internal_agency_notes_count"] == 1

    # 1) Agency/Action Center (platform_web) SEES internal_agency_notes on read() and get_artifact()
    v2_agency = cr_router.read(draft["report_id"], 2, auth=AuthContext(scope="platform_web"))
    assert len(v2_agency["internal_agency_notes"]) == 1
    assert v2_agency["internal_agency_notes"][0]["title"] == "Risco de bloqueio na BM Meta"

    art_agency = cr_router.get_artifact(draft["report_id"], 2, auth=AuthContext(scope="agency_admin"))
    assert art_agency["has_internal_agency_notes"] is True
    assert len(art_agency["internal_agency_notes"]) == 1

    # 2) External client_viewer NEVER sees internal_agency_notes (top-level or nested)
    v2_client = cr_router.read(
        draft["report_id"], 2, auth=AuthContext(scope="client_viewer", client_ids=["lk-sneakers"])
    )
    assert v2_client["internal_agency_notes"] == []
    assert "internal_agency_notes" not in v2_client["content"]["analysis_layer"]

    art_client = cr_router.get_artifact(
        draft["report_id"], 2, auth=AuthContext(scope="client_viewer", client_ids=["lk-sneakers"])
    )
    assert "internal_agency_notes" not in art_client
    assert "internal_agency_notes" not in art_client["report"]["content"]["analysis_layer"]

    # 3) /list endpoint exposes notes to platform_web and redacts for client_viewer
    class _ListSB:
        def table(self, name):
            self._t = name
            return self

        def select(self, *a, **kw):
            return self

        def like(self, *a, **kw):
            return self

        def contains(self, *a, **kw):
            return self

        def execute(self):
            class _R:
                data = [
                    {"entity_key": k, "document": v["document"]}
                    for k, v in store.rows.items()
                    if k.startswith("report:")
                ]
            return _R()

    monkeypatch.setattr(db_mod, "get_supabase", lambda: _ListSB())
    import importlib
    v1_router_mod = importlib.import_module("app.agency_api.v1.router")
    monkeypatch.setattr(v1_router_mod, "_resolve_slug", lambda s: s)

    list_agency = cr_router.list_canonical_reports(
        client_id="lk-sneakers", status="READY_FOR_REVIEW", report_type=None, limit=10,
        auth=AuthContext(scope="platform_web"),
    )
    assert len(list_agency) == 1
    assert list_agency[0]["has_internal_agency_notes"] is True
    assert list_agency[0]["internal_agency_notes_count"] == 1
    assert list_agency[0]["internal_agency_notes"][0]["title"] == "Risco de bloqueio na BM Meta"

    list_client = cr_router.list_canonical_reports(
        client_id="lk-sneakers", status="READY_FOR_REVIEW", report_type=None, limit=10,
        auth=AuthContext(scope="client_viewer", client_ids=["lk-sneakers"]),
    )
    assert len(list_client) == 1
    assert "internal_agency_notes" not in list_client[0]
    assert "internal_agency_notes" not in list_client[0]["content"]["analysis_layer"]


# ── 4. Morning Briefing critical internal notes indicator ────────────────────

class _BriefingSB:
    def __init__(self, report_docs: list[dict]):
        self._reports = report_docs

    def table(self, name):
        self._t = name
        return self

    def select(self, *a, **kw):
        return self

    def eq(self, *a, **kw):
        return self

    def is_(self, *a, **kw):
        return self

    def like(self, *a, **kw):
        return self

    def order(self, *a, **kw):
        return self

    def execute(self):
        t = self._t
        class _R:
            data = []
        r = _R()
        if t == "clients":
            r.data = [{"id": "uuid-lk", "client_id": "lk-sneakers", "name": "LK Sneakers", "is_active": True}]
        elif t == "core_metric_snapshots":
            r.data = []
        elif t == "core_canonical_report_records":
            r.data = [
                {"entity_key": f"report:{d['report_id']}:v{d['version']}", "document": d}
                for d in self._reports
            ]
        elif t in ("alerts", "core_recommendations", "core_learning_candidates"):
            r.data = []
        return r


def test_morning_briefing_flags_ready_for_review_reports_with_critical_internal_notes():
    report_with_notes = _base_weekly_artifact()
    sb = _BriefingSB([report_with_notes])
    payload = build_morning_briefing_payload(
        sb,
        now_utc=datetime(2026, 12, 3, 11, 0, tzinfo=timezone.utc),
    )
    assert payload["ready_reports_count"] == 1
    assert payload["internal_notes_reports_count"] == 1
    assert payload["internal_notes_total_count"] == 1
    assert "nota interna crítica" in payload["text"]
    assert "[INTERNO]" in payload["text"]
    assert "Token OAuth Google Ads expirado" in payload["text"]


def test_morning_briefing_has_no_internal_flag_when_report_has_no_notes():
    clean_report = _base_weekly_artifact(internal_notes=[])
    sb = _BriefingSB([clean_report])
    payload = build_morning_briefing_payload(
        sb,
        now_utc=datetime(2026, 12, 3, 11, 0, tzinfo=timezone.utc),
    )
    assert payload["ready_reports_count"] == 1
    assert payload["internal_notes_reports_count"] == 0
    assert payload["internal_notes_total_count"] == 0
    assert "nota interna" not in payload["text"]
    assert "[INTERNO]" not in payload["text"]
