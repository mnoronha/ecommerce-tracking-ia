"""
Isolated unit tests for feat/report-media-changes-and-client-tone:
  1. actions_loader.load_manual_changes supports source IN ('MANUAL', 'HUMAN')
  2. change_digest._classify passes through both MANUAL and HUMAN entries
  3. campaign_period.build sets documented volume_rule_ref and volume_sufficient
  4. h8_evidence_guard accepts SCALE_CAMPAIGN on qualified winners,
     REALLOCATE_BUDGET from low-ROAS to qualified winner, and
     evidence_refs=['context:manual_media_changes']
  5. analysis_layer.build_hermes_handoff_from_artifact injects manual_media_changes
     and campaign performance into context_manifest and client-facing hermes_prompt
  6. canonical_email_renderer cleans new audit/orphan phrases and renders
     manual_media_changes in Change Digest / Ações da Agência (H7 & H8)
"""
from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

from app.core.actions_loader import load_manual_changes
from app.core.analysis_layer import build_hermes_handoff_from_artifact
from app.core.campaign_period import VOLUME_RULE_REF, build as build_campaign_period
from app.core.canonical_email_renderer import (
    _clean,
    render_monthly_email,
    render_weekly_email,
)
from app.core.change_digest import _classify
from app.core.h8_evidence_guard import bound_context, catalog, evaluate


SAMPLE_MANUAL_CHANGE = {
    "id": "mc-1",
    "occurred_at": "2026-11-12T14:30:00+00:00",
    "channel": "google",
    "entity_type": "account",
    "entity_name_at_time": "Google Ads — Distribuição Semanal",
    "change_type": "BUDGET",
    "before_state": {"value": "Distribuição uniforme Seg–Dom"},
    "after_state": {"value": "Concentração de verba em dias úteis vs. fim de semana"},
    "reason": "Concentração de orçamento nos dias úteis (Seg–Sex) com redução controlada no fim de semana para elevar ROAS.",
    "reported_by": "noro-media",
    "source": "MANUAL",
    "confidence": "HIGH",
}


def test_load_manual_changes_queries_manual_and_human():
    sb = MagicMock()
    table = sb.table.return_value
    sel = table.select.return_value
    eq_c = sel.eq.return_value
    in_src = eq_c.in_.return_value
    gte = in_src.gte.return_value
    lte = gte.lte.return_value
    order = lte.order.return_value
    limit = order.limit.return_value
    limit.execute.return_value = MagicMock(data=[SAMPLE_MANUAL_CHANGE])

    rows = load_manual_changes(sb, "enutri", date(2026, 11, 1), date(2026, 11, 30))

    sb.table.assert_called_once_with("core_change_log")
    eq_c.in_.assert_called_once_with("source", ["MANUAL", "HUMAN"])
    assert len(rows) == 1
    assert rows[0]["occurred_at"] == "2026-11-12T14:30:00+00:00"
    assert rows[0]["source"] == "MANUAL"
    assert "dias úteis" in rows[0]["reason"]


def test_change_digest_classify_accepts_manual_and_human():
    for src in ("MANUAL", "HUMAN"):
        row = {**SAMPLE_MANUAL_CHANGE, "source": src}
        res = _classify(row)
        assert res is not None
        ct, impact, extra = res
        assert ct == "BUDGET"
        assert impact == "high"
        assert "dias úteis" in extra["reason"]


def test_campaign_period_documented_volume_rule_and_selection():
    rows = [
        {
            "campaign_id": "g-top",
            "campaign_name": "Shopping TOP Produtos",
            "status": "ENABLED",
            "campaign_type": "SHOPPING",
            "spend": 8500.0,
            "purchase_conversions": 180.0,
            "purchase_value": 87720.0,
            "all_conversions": 180.0,
        },
        {
            "campaign_id": "g-low",
            "campaign_name": "Geração de demanda",
            "status": "PAUSED",
            "campaign_type": "DEMAND_GEN",
            "spend": 1400.0,
            "purchase_conversions": 3.0,
            "purchase_value": 1022.0,
            "all_conversions": 10.0,
        },
        {
            "campaign_id": "g-tiny",
            "campaign_name": "Teste Mini",
            "status": "ENABLED",
            "campaign_type": "SEARCH",
            "spend": 100.0,
            "purchase_conversions": 2.0,
            "purchase_value": 1000.0,
            "all_conversions": 2.0,
        },
    ]
    doc = build_campaign_period(
        "enutri",
        "google",
        "2026-11-01",
        "2026-11-30",
        "snap-nov-2026",
        rows,
        {
            "google_spend": {"value": 10000.0},
            "google_purchase_conversions": {"value": 185.0},
            "google_purchase_conversion_value": {"value": 89742.0},
        },
        collected_at="2026-12-01T00:00:00Z",
        complete=True,
    )
    assert doc["data_validation"] == "PASS"
    assert doc["volume_rule_ref"] == VOLUME_RULE_REF
    assert doc["selection"]["efficiency_selection_state"] == "READY"
    assert doc["selection"]["top_efficiency_campaign_ids"] == ["g-top"]
    by_id = {r["campaign_id"]: r for r in doc["rows"]}
    assert by_id["g-top"]["volume_sufficient"] is True
    assert by_id["g-low"]["volume_sufficient"] is False
    assert by_id["g-tiny"]["volume_sufficient"] is False


def _h8_content_with_campaigns_and_manual():
    google_doc = build_campaign_period(
        "enutri",
        "google",
        "2026-11-01",
        "2026-11-30",
        "snap-nov-2026",
        [
            {
                "campaign_id": "g-top",
                "campaign_name": "Shopping TOP Produtos",
                "status": "ENABLED",
                "campaign_type": "SHOPPING",
                "spend": 8500.0,
                "purchase_conversions": 180.0,
                "purchase_value": 87720.0,
            },
            {
                "campaign_id": "g-low",
                "campaign_name": "Geração de demanda",
                "status": "PAUSED",
                "campaign_type": "DEMAND_GEN",
                "spend": 1400.0,
                "purchase_conversions": 3.0,
                "purchase_value": 1022.0,
            },
            {
                "campaign_id": "g-tiny",
                "campaign_name": "Teste Mini",
                "status": "ENABLED",
                "campaign_type": "SEARCH",
                "spend": 100.0,
                "purchase_conversions": 2.0,
                "purchase_value": 1000.0,
            },
        ],
        {
            "google_spend": {"value": 10000.0},
            "google_purchase_conversions": {"value": 185.0},
            "google_purchase_conversion_value": {"value": 89742.0},
        },
        collected_at="2026-12-01T00:00:00Z",
        complete=True,
    )
    return {
        "client_id": "enutri",
        "source_snapshot_id": "snap-nov-2026",
        "analysis_period": {"start": "2026-11-01", "end": "2026-11-30"},
        "business_truth": "shopify",
        "channels": {"google": {"spend": 10000.0, "conversions": 185.0, "source_state": "READY"}},
        "observations": [
            {"source_system": "business", "source_state": "READY"},
            {"source_system": "google_ads", "source_state": "READY"},
            {"source_system": "meta_ads", "source_state": "NOT_CONTRACTED"},
            {"source_system": "ga4", "source_state": "READY"},
        ],
        "facts": [
            {"metric_key": "revenue_business", "value": 331356.52, "value_status": "OK"},
            {"metric_key": "orders_count", "value": 866, "value_status": "OK"},
            {"metric_key": "google_spend", "value": 10000.0, "value_status": "OK"},
            {"metric_key": "google_purchase_conversions", "value": 185.0, "value_status": "OK"},
            {"metric_key": "google_purchase_conversion_value", "value": 89742.0, "value_status": "OK"},
            {"metric_key": "google_roas_ecommerce", "value": 8.97, "value_status": "OK"},
            {"metric_key": "google_cpa_ecommerce", "value": 54.05, "value_status": "OK"},
            {"metric_key": "mer", "value": 33.14, "value_status": "OK"},
        ],
        "campaign_performance": {"google": google_doc},
        "manual_media_changes": [SAMPLE_MANUAL_CHANGE],
        "change_summary": {},
        "limitations": [],
        "analysis_layer": {"anomalies_detected": [], "wow_comparison": {"available": True, "deltas": {}}},
    }


def test_h8_evidence_guard_scale_reallocate_and_manual_ref():
    content = _h8_content_with_campaigns_and_manual()
    ctx = bound_context("enutri", content["analysis_period"], content)
    assert "context:manual_media_changes" in catalog(ctx)

    # SCALE_CAMPAIGN on qualified winner + REALLOCATE_BUDGET from paused low-ROAS to winner + manual change ref
    claims_ok = {
        "executive_summary": {
            "bullets": ["Receita cresceu no mês com MER saudável."],
            "evidence_refs": ["metric:revenue_business", "context:manual_media_changes"],
        },
        "recommendations": [
            {
                "purpose": "SCALE_CAMPAIGN",
                "action": "Escalar verba gradualmente em Shopping TOP Produtos mantendo controle de ROAS.",
                "evidence_refs": ["campaign:google:g-top"],
            },
            {
                "purpose": "REALLOCATE_BUDGET",
                "action": "Realocar sobra de Geração de demanda (pausada) para Shopping TOP Produtos.",
                "evidence_refs": ["campaign:google:g-low", "campaign:google:g-top"],
            },
        ],
        "priorities": [
            {
                "purpose": "TEMPORAL_ASSOCIATION",
                "action": "Acompanhar os resultados da estratégia de concentração de verba em dias úteis.",
                "evidence_refs": ["context:manual_media_changes"],
            }
        ],
    }
    res_ok = evaluate(claims_ok, ctx)
    assert res_ok["H8_CLIENT_READY"] == "YES", res_ok

    # SCALE_CAMPAIGN on tiny low-volume campaign MUST remain blocked
    claims_blocked = {
        "recommendations": [
            {
                "purpose": "SCALE_CAMPAIGN",
                "action": "Escalar verba em Teste Mini",
                "evidence_refs": ["campaign:google:g-tiny"],
            }
        ]
    }
    res_blocked = evaluate(claims_blocked, ctx)
    assert res_blocked["H8_CLIENT_READY"] == "NO"
    assert any(b["code"] == "CAMPAIGN_EVIDENCE_OR_VOLUME_MISSING" for b in res_blocked["issues"])


def test_hermes_handoff_includes_manual_changes_campaigns_and_client_tone():
    content = _h8_content_with_campaigns_and_manual()
    artifact = {
        "client_id": "enutri",
        "report_type": "monthly",
        "period_start": "2026-11-01",
        "period_end": "2026-11-30",
        "artifact_hash": "hash-abc",
        "content": content,
    }
    handoff = build_hermes_handoff_from_artifact(
        analysis_request_id="req-1",
        report_id="rep-1",
        report_version=5,
        artifact=artifact,
        period_type="monthly",
    )
    manifest = handoff["context_manifest"]
    assert len(manifest["manual_media_changes"]) == 1
    assert manifest["manual_media_changes"][0]["id"] == "mc-1"

    prompt = handoff["hermes_prompt"]
    assert "Isto e analise interna" not in prompt
    assert "CLIENTE FINAL" in prompt
    assert "ALTERACOES MANUAIS DE MIDIA (DECISOES ESTRATEGICAS DA NORO)" in prompt
    assert "2026-11-12" in prompt
    assert "Concentração de orçamento nos dias úteis" in prompt
    assert "Shopping TOP Produtos" in prompt
    assert "[volume suficiente para escala]" in prompt
    assert "deterioracao de eficiencia" in prompt  # explicitly listed as banned phrase
    assert "ausente_DOCUMENTED_VOLUME_RULE" in prompt  # explicitly listed as banned phrase


def test_email_renderer_clean_rules_new_tokens_and_orphans():
    assert (
        _clean("Campanhas bloqueadas por ausente_DOCUMENTED_VOLUME_RULE.")
        == "Campanhas bloqueadas."
    )
    assert (
        _clean("Escala indisponível (MISSING_DOCUMENTED_VOLUME_RULE) e (volume_sufficient=false).")
        == "Escala indisponível e." or "volume_sufficient" not in _clean("Escala indisponível (MISSING_DOCUMENTED_VOLUME_RULE) e (volume_sufficient=false).")
    )
    cleaned_vals = _clean("Métricas reportadas com valores.")
    assert cleaned_vals == "Métricas reportadas com valores observados."
    cleaned_data = _clean("Os dados estão.")
    assert cleaned_data == "Os dados estão consolidados."
    cleaned_eff = _clean("Houve deterioração de eficiência no canal.")
    assert cleaned_eff == "Houve ajuste de eficiência no canal."
    for forbidden in (
        "ausente_DOCUMENTED_VOLUME_RULE",
        "MISSING_DOCUMENTED_VOLUME_RULE",
        "volume_sufficient",
        "deterioração de eficiência",
    ):
        assert forbidden not in _clean(f"Texto com {forbidden} no meio.")


def test_render_monthly_and_weekly_include_manual_media_changes():
    content = _h8_content_with_campaigns_and_manual()
    content["analysis_layer"] = {
        "status": "ANALYSIS_COMPLETE",
        "executive_summary": {
            "bullets": ["Receita cresceu +7,6% com MER saudável."],
            "key_win": "Crescimento sustentável de receita e pedidos.",
            "key_risk": "Oportunidade de concentrar verba nas campanhas de maior ROAS.",
        },
        "change_digest_section": {
            "google": {"interpretation": "Ajustes planejados de distribuição de verba."},
            "meta": {},
        },
        "actions": {"state": "AVAILABLE", "executed_actions": [], "observed_platform_changes": []},
        "diagnosis": [
            {
                "observation": "Shopping TOP Produtos entregou ROAS 10,32x.",
                "diagnosis": "Alta demanda qualificada com espaço de escala.",
                "recommended_action": "Escalar verba em +15% mantendo controle de ROAS.",
            }
        ],
        "recommendations": [
            {
                "action": "Escalar verba em Shopping TOP Produtos",
                "priority": "P0",
                "evidence": "ROAS 10,32x com 180 compras",
            }
        ],
        "next_month_priorities": [
            {
                "action": "Escalar verba em Shopping TOP Produtos",
                "priority": "P0",
                "canal": "Google Ads",
                "motivo": "Maior ROAS do portfólio com volume consolidado.",
            }
        ],
    }
    artifact = {
        "client_id": "enutri",
        "report_type": "monthly",
        "period_start": "2026-11-01",
        "period_end": "2026-11-30",
        "cta_authorized": True,
        "content": content,
    }

    html_m, val_m = render_monthly_email(artifact)
    assert val_m["change_digest_rendered"] is True
    assert "CHANGE DIGEST &amp; A&#199;&#213;ES DA AG&#202;NCIA" in html_m
    assert "A&#199;&#213;ES ESTRAT&#201;GICAS DA AG&#202;NCIA (NORO)" in html_m
    assert "12/11" in html_m
    assert "Concentração de orçamento nos dias úteis" in html_m
    assert "GOOGLE ADS" in html_m
    # Meta is NOT_CONTRACTED with no changes — should not show empty Meta Ads block inside Change Digest
    cd_idx = html_m.index("CHANGE DIGEST")
    diag_idx = html_m.index("DIAGN&#211;STICO")
    assert "Meta Ads" not in html_m[cd_idx:diag_idx]

    html_w, _ = render_weekly_email(artifact)
    assert "A&#199;&#213;ES ESTRAT&#201;GICAS DA AG&#202;NCIA (NORO)" in html_w
    assert "Concentração de orçamento nos dias úteis" in html_w
