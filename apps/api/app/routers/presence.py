"""
AI Presence Core API router — authenticated read endpoints & admin audit trigger.

  GET  /presence/{pixel_id}/latest      — latest audit, 5 area cards, intent/SoV, feed by channel, findings, history
  GET  /presence/{pixel_id}/report      — structured executive draft report (DRAFT_FOR_REVIEW)
  POST /presence/{pixel_id}/audits/run  — trigger a fresh noro_presence audit (SCOPE_ADMIN_ONLY)

Security & Architecture invariants (AGENTS.md §§ 2-3, 5-6):
  - All routes require SCOPE_INTERNAL_OPERATOR (and SCOPE_ADMIN_ONLY for mutations).
  - Resolves canonical clients.id UUID server-side; zero cross-client comparisons.
  - Sync `def` handlers so blocking Supabase/HTTP calls run in FastAPI threadpool.
  - Never fabricates metrics or converts null/UNKNOWN into zero or PASS.
"""

from __future__ import annotations

import logging
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from ..agency_api.v1.auth import AuthContext, SCOPE_ADMIN_ONLY, SCOPE_INTERNAL_OPERATOR
from ..core.security_audit import record_admin_audit
from ..database import get_supabase
from ..services.noro_presence.engine import resolve_domain, resolve_vertical, run_presence_audit
from ..services.noro_presence.models import CHECK_CATALOG, GEO_METHODOLOGY_NOTE

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/presence",
    tags=["ai-presence"],
    dependencies=[Depends(SCOPE_INTERNAL_OPERATOR)],
)

_SEVERITY_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
_CHECK_ORDER = {cid: idx for idx, cid in enumerate(CHECK_CATALOG.keys())}

_AREA_META = (
    ("ai", "AI Visibility", "score_ai"),
    ("google", "Google Commerce", "score_google"),
    ("seo", "SEO Técnico & GEO", "score_seo"),
    ("local", "Local & Reputação", "score_local"),
    ("measurement", "Mensuração & Receita", "score_measurement"),
)


def _resolve_client(client_ref: str) -> dict:
    sb = get_supabase()
    cols = (
        "id,name,pixel_id,client_id,client_type,business_model,ecommerce_platform,"
        "woo_store_url,search_console_site_url,shopify_store_domain,shopify_domain,"
        "merchant_center_id,ga4_property_id,ga4_reporting_enabled"
    )
    is_uuid = False
    try:
        UUID(str(client_ref))
        is_uuid = True
    except ValueError:
        pass

    if is_uuid:
        rows = sb.table("clients").select(cols).eq("id", str(client_ref)).limit(1).execute().data or []
        if rows:
            return rows[0]

    for col in ("pixel_id", "client_id"):
        rows = sb.table("clients").select(cols).eq(col, str(client_ref)).limit(1).execute().data or []
        if rows:
            return rows[0]

    raise HTTPException(status_code=404, detail="client not found")


def _build_areas(audit: dict, checks: list[dict], vertical: str) -> list[dict[str, Any]]:
    areas: list[dict[str, Any]] = []
    for key, label, score_col in _AREA_META:
        area_checks = [c for c in checks if CHECK_CATALOG.get(c["check_id"], ("", 1))[0] == key]
        applicable = [c for c in area_checks if c["status"] != "NOT_APPLICABLE"]
        unknown_cnt = sum(1 for c in applicable if c["status"] == "UNKNOWN")
        fail_cnt = sum(1 for c in applicable if c["status"] == "FAIL")
        warn_cnt = sum(1 for c in applicable if c["status"] == "WARN")
        pass_cnt = sum(1 for c in applicable if c["status"] == "PASS")
        raw_score = audit.get(score_col)
        score = float(raw_score) if raw_score is not None else None

        if not applicable:
            state = "not_applicable"
            status_label = "Não se aplica"
        elif score is None:
            state = "insufficient_data"
            status_label = "Dados insuficientes"
        elif score >= 70.0:
            state = "good"
            status_label = "Bom"
        elif score >= 40.0:
            state = "attention"
            status_label = "Atenção"
        else:
            state = "critical"
            status_label = "Crítico"

        areas.append({
            "key": key,
            "label": label,
            "score": score,
            "state": state,
            "status_label": status_label,
            "applicable_checks": len(applicable),
            "pass_count": pass_cnt,
            "warn_count": warn_cnt,
            "fail_count": fail_cnt,
            "unknown_count": unknown_cnt,
        })
    return areas


def _build_feed_by_channel(checks_by_id: dict[str, dict], vertical: str) -> Optional[dict[str, Any]]:
    if vertical != "ecommerce":
        return None
    dis = checks_by_id.get("feed.disapprovals") or {}
    attr = checks_by_id.get("feed.attributes") or {}
    lbl = checks_by_id.get("feed.custom_labels") or {}

    dis_ev = dis.get("evidence_snapshot") or {}
    attr_ev = attr.get("evidence_snapshot") or {}
    lbl_ev = lbl.get("evidence_snapshot") or {}

    if dis.get("status") == "UNKNOWN" and attr.get("status") == "UNKNOWN":
        return {
            "available": False,
            "reason": dis_ev.get("reason") or attr_ev.get("reason") or "Merchant Center não conectado.",
            "online": None,
            "local": None,
            "overall_gtin": None,
        }

    on_dis = dis_ev.get("online") or {}
    loc_dis = dis_ev.get("local")
    on_attr = attr_ev.get("online") or {}
    loc_attr = attr_ev.get("local")
    on_lbl = lbl_ev.get("online") or {}
    loc_lbl = lbl_ev.get("local")

    online_block = {
        "total_products": on_dis.get("total_products") or on_attr.get("sampled_products"),
        "approved_only": on_dis.get("approved_only"),
        "disapproved_products": on_dis.get("disapproved_products"),
        "products_with_errors": on_dis.get("products_with_errors"),
        "error_rate": on_dis.get("error_rate"),
        "missing_gtin": on_attr.get("missing_gtin"),
        "missing_gtin_pct": on_attr.get("missing_gtin_pct"),
        "share_of_total_missing_gtin": on_attr.get("share_of_total_missing_gtin"),
        "custom_labels_pct": on_lbl.get("custom_labels_pct"),
        "products_with_custom_labels": on_lbl.get("products_with_custom_labels"),
        "top_error_codes": on_dis.get("top_error_codes") or {},
    }

    local_block = None
    if loc_dis or loc_attr or loc_lbl:
        ld = loc_dis or {}
        la = loc_attr or {}
        ll = loc_lbl or {}
        local_block = {
            "total_products": ld.get("total_products") or la.get("sampled_products"),
            "approved_only": ld.get("approved_only"),
            "pending_only": ld.get("pending_only"),
            "products_with_errors": ld.get("products_with_errors"),
            "products_blocked_or_pending": ld.get("products_blocked_or_pending"),
            "error_rate": ld.get("error_rate"),
            "root_cause": ld.get("root_cause") or "store_code / inventário local não verificado",
            "top_error_codes": ld.get("top_error_codes") or {},
            "missing_gtin": la.get("missing_gtin"),
            "missing_gtin_pct": la.get("missing_gtin_pct"),
            "share_of_total_missing_gtin": la.get("share_of_total_missing_gtin"),
            "custom_labels_pct": ll.get("custom_labels_pct"),
            "products_with_custom_labels": ll.get("products_with_custom_labels"),
        }

    return {
        "available": True,
        "snapshot_date": dis_ev.get("snapshot_date") or attr_ev.get("snapshot_date"),
        "scoring_channel": "online",
        "overall_gtin": attr_ev.get("overall"),
        "online": online_block,
        "local": local_block,
    }


def _build_ai_visibility(checks_by_id: dict[str, dict], vertical: str) -> dict[str, Any]:
    geo = checks_by_id.get("geo.appearance") or {}
    ev = geo.get("evidence_snapshot") or {}
    is_clinic = vertical == "clinica"

    if geo.get("status") == "UNKNOWN" or not ev:
        return {
            "available": False,
            "status": geo.get("status") or "UNKNOWN",
            "reason": ev.get("reason") or "Sem coleta DataForSEO / AI Visibility.",
            "cfm_regulated": is_clinic,
            "allow_promotional_comparison": not is_clinic,
            "methodology_note": ev.get("methodology_note") or GEO_METHODOLOGY_NOTE,
        }

    by_intent = dict(ev.get("by_intent") or {})
    if is_clinic:
        # Clínicas não usam comparativos promocionais (regra CFM)
        by_intent.pop("comparacao", None)

    return {
        "available": True,
        "status": geo.get("status"),
        "scoring_scope": ev.get("scoring_scope") or "non_brand_only (categoria + comparacao)",
        "thresholds": ev.get("thresholds") or {"pass_min": 0.70, "warn_min": 0.30},
        "non_brand_valid_responses": ev.get("non_brand_valid_responses"),
        "non_brand_mentioned_count": ev.get("non_brand_mentioned_count"),
        "non_brand_appearance_rate": ev.get("non_brand_appearance_rate"),
        "non_brand_share_of_voice": ev.get("non_brand_share_of_voice"),
        "non_brand_top_competitors": ev.get("non_brand_top_competitors") or [],
        "brand_presence_info": ev.get("brand_presence_info"),
        "by_intent": by_intent,
        "by_platform": ev.get("by_platform") or {},
        "by_intent_and_platform": ev.get("by_intent_and_platform") or {},
        "cfm_regulated": is_clinic,
        "allow_promotional_comparison": not is_clinic,
        "methodology_note": ev.get("methodology_note") or GEO_METHODOLOGY_NOTE,
    }


def _build_presence_to_revenue(checks_by_id: dict[str, dict]) -> dict[str, Any]:
    ga4_chk = checks_by_id.get("track.ai_sources") or {}
    gsc_chk = checks_by_id.get("search_console.health") or {}
    ga4_ev = ga4_chk.get("evidence_snapshot") or {}
    gsc_ev = gsc_chk.get("evidence_snapshot") or {}

    ga4_ok = ga4_chk.get("status") in ("PASS", "WARN", "FAIL")
    gsc_ok = gsc_chk.get("status") in ("PASS", "WARN", "FAIL")

    return {
        "ai_traffic_available": ga4_ok,
        "ai_traffic_reason": None if ga4_ok else ga4_ev.get("reason") or "Sem dados de GA4 disponíveis.",
        "window_days": ga4_ev.get("window_days", 28),
        "ai_sessions": ga4_ev.get("ai_sessions") if ga4_ok else None,
        "ai_conversions": ga4_ev.get("ai_conversions") if ga4_ok else None,
        "ai_revenue": ga4_ev.get("ai_revenue") if ga4_ok else None,
        "gsc_available": gsc_ok,
        "gsc_reason": None if gsc_ok else gsc_ev.get("reason") or "Search Console não conectado.",
        "gsc_latest_date": gsc_ev.get("latest_snapshot_date") if gsc_ok else None,
        "gsc_impressions": gsc_ev.get("total_impressions") if gsc_ok else None,
        "gsc_clicks": gsc_ev.get("total_clicks") if gsc_ok else None,
    }


def _load_latest_payload(client: dict, *, include_resolved: bool = False) -> dict[str, Any]:
    sb = get_supabase()
    client_id = str(client["id"])
    vertical = resolve_vertical(client)
    domain = resolve_domain(client)

    audits = (
        sb.table("presence_audits")
        .select("*")
        .eq("client_id", client_id)
        .eq("status", "done")
        .order("finished_at", desc=True)
        .limit(1)
        .execute()
    ).data or []

    if not audits:
        return {
            "client": {
                "id": client_id,
                "pixel_id": client.get("pixel_id"),
                "client_id": client.get("client_id"),
                "name": client.get("name"),
                "vertical": vertical,
                "domain": domain,
                "ecommerce_platform": client.get("ecommerce_platform"),
            },
            "audit": None,
            "areas": [],
            "checks": [],
            "findings": [],
            "findings_summary": {"total": 0, "by_severity": {}, "cfm_count": 0},
            "ai_visibility": {
                "available": False,
                "status": "UNKNOWN",
                "reason": "Nenhum diagnóstico AI Presence concluído para este cliente.",
                "cfm_regulated": vertical == "clinica",
                "allow_promotional_comparison": vertical != "clinica",
                "methodology_note": GEO_METHODOLOGY_NOTE,
            },
            "feed_by_channel": None,
            "presence_to_revenue": None,
            "history": [],
            "methodology_note": GEO_METHODOLOGY_NOTE,
        }

    audit = audits[0]
    audit_id = audit["id"]

    checks = (
        sb.table("presence_checks")
        .select("id,check_id,check_version,methodology_version,status,weight,sample_coverage,confidence,evidence_snapshot,fetched_at")
        .eq("audit_id", audit_id)
        .execute()
    ).data or []
    checks.sort(key=lambda c: _CHECK_ORDER.get(c["check_id"], 99))
    checks_by_id = {c["check_id"]: c for c in checks}

    fq = (
        sb.table("presence_findings")
        .select(
            "id,fingerprint,lifecycle,severity,confidence,owner,summary,recommendation,"
            "evidence,regulatory_review,regulatory_reviewed_at,first_seen_at,last_seen_at,resolved_at"
        )
        .eq("client_id", client_id)
    )
    if not include_resolved:
        fq = fq.in_("lifecycle", ["OPEN", "REGRESSED"])
    findings = fq.execute().data or []
    findings.sort(
        key=lambda f: (
            0 if f.get("lifecycle") in ("OPEN", "REGRESSED") else 1,
            _SEVERITY_ORDER.get(f.get("severity", "LOW"), 9),
            f.get("fingerprint", ""),
        )
    )

    by_severity: dict[str, int] = {}
    cfm_count = 0
    for f in findings:
        if f.get("lifecycle") in ("OPEN", "REGRESSED"):
            sev = f.get("severity") or "LOW"
            by_severity[sev] = by_severity.get(sev, 0) + 1
            if f.get("regulatory_review"):
                cfm_count += 1

    history = (
        sb.table("v_presence_score")
        .select("month,audit_id,score_total,score_ai,score_google,score_seo,score_local,score_measurement,audit_coverage,confidence,score_is_provisional,finished_at")
        .eq("client_id", client_id)
        .order("month", desc=True)
        .limit(12)
        .execute()
    ).data or []

    geo_note = (checks_by_id.get("geo.appearance") or {}).get("evidence_snapshot", {}).get("methodology_note")
    methodology_note = geo_note or GEO_METHODOLOGY_NOTE

    return {
        "client": {
            "id": client_id,
            "pixel_id": client.get("pixel_id"),
            "client_id": client.get("client_id"),
            "name": client.get("name"),
            "vertical": audit.get("vertical") or vertical,
            "domain": domain,
            "ecommerce_platform": client.get("ecommerce_platform"),
        },
        "audit": {
            "id": audit_id,
            "vertical": audit.get("vertical") or vertical,
            "audit_type": audit.get("audit_type"),
            "status": audit.get("status"),
            "score_total": float(audit["score_total"]) if audit.get("score_total") is not None else None,
            "audit_coverage": float(audit["audit_coverage"]) if audit.get("audit_coverage") is not None else None,
            "confidence": audit.get("confidence"),
            "score_is_provisional": bool(audit.get("score_is_provisional")),
            "audit_version": audit.get("audit_version"),
            "scoring_version": audit.get("scoring_version"),
            "checks_version": audit.get("checks_version"),
            "baseline_period_start": audit.get("baseline_period_start"),
            "baseline_period_end": audit.get("baseline_period_end"),
            "started_at": audit.get("started_at"),
            "finished_at": audit.get("finished_at"),
        },
        "areas": _build_areas(audit, checks, audit.get("vertical") or vertical),
        "checks": [
            {
                "id": c["id"],
                "check_id": c["check_id"],
                "area": CHECK_CATALOG.get(c["check_id"], ("other", 1))[0],
                "status": c["status"],
                "weight": c["weight"],
                "confidence": c.get("confidence"),
                "sample_coverage": float(c["sample_coverage"]) if c.get("sample_coverage") is not None else None,
                "reason": (c.get("evidence_snapshot") or {}).get("reason"),
                "evidence_snapshot": c.get("evidence_snapshot") or {},
                "fetched_at": c.get("fetched_at"),
            }
            for c in checks
        ],
        "findings": findings,
        "findings_summary": {
            "total": sum(by_severity.values()),
            "by_severity": by_severity,
            "cfm_count": cfm_count,
        },
        "ai_visibility": _build_ai_visibility(checks_by_id, audit.get("vertical") or vertical),
        "feed_by_channel": _build_feed_by_channel(checks_by_id, audit.get("vertical") or vertical),
        "presence_to_revenue": _build_presence_to_revenue(checks_by_id),
        "history": history,
        "methodology_note": methodology_note,
    }


@router.get("/{pixel_id}/latest", summary="Último diagnóstico AI Presence consolidado do cliente")
def get_latest_presence(
    pixel_id: str,
    include_resolved: bool = Query(False, description="Incluir findings já resolvidos"),
):
    client = _resolve_client(pixel_id)
    return _load_latest_payload(client, include_resolved=include_resolved)


@router.get("/{pixel_id}/report", summary="Rascunho de relatório executivo AI Presence para revisão")
def get_presence_report_draft(pixel_id: str):
    client = _resolve_client(pixel_id)
    payload = _load_latest_payload(client, include_resolved=False)
    audit = payload.get("audit")
    vertical = payload["client"]["vertical"]

    quick_wins = [
        f
        for f in payload.get("findings") or []
        if f.get("severity") in ("CRITICAL", "HIGH", "MEDIUM")
    ][:6]

    unknown_gaps = [
        {
            "check_id": c["check_id"],
            "area": c["area"],
            "reason": c.get("reason") or "Sem acesso ou integração pendente.",
        }
        for c in payload.get("checks") or []
        if c["status"] == "UNKNOWN"
    ]

    return {
        "report_status": "DRAFT_FOR_REVIEW",
        "approved_for_delivery": False,
        "draft_banner": "RASCUNHO PARA REVISÃO INTERNA — NÃO ENVIADO AO CLIENTE",
        "cfm_notice": (
            "Vertical clínica (CFM): todo conteúdo e recomendação listados abaixo têm caráter "
            "estritamente informativo, sem comparativos promocionais, e exigem revisão humana "
            "antes de qualquer publicação ou envio."
            if vertical == "clinica"
            else None
        ),
        "provisional_notice": (
            "Score provisório: cobertura ponderada abaixo de 60%. Conectar as fontes listadas "
            "em 'Lacunas de Acesso (UNKNOWN)' antes de usar como linha de base definitiva."
            if (audit and audit.get("score_is_provisional"))
            else None
        ),
        "client": payload["client"],
        "audit": audit,
        "areas": payload["areas"],
        "ai_visibility": payload["ai_visibility"],
        "feed_by_channel": payload["feed_by_channel"],
        "presence_to_revenue": payload["presence_to_revenue"],
        "quick_wins": quick_wins,
        "unknown_gaps": unknown_gaps,
        "findings_summary": payload["findings_summary"],
        "methodology_note": payload["methodology_note"],
    }


@router.post(
    "/{pixel_id}/audits/run",
    summary="Dispara nova auditoria AI Presence para o cliente",
    dependencies=[Depends(SCOPE_ADMIN_ONLY)],
)
def trigger_presence_audit(
    pixel_id: str,
    auth: AuthContext = Depends(SCOPE_ADMIN_ONLY),
):
    client = _resolve_client(pixel_id)
    record_admin_audit("PRESENCE_AUDIT_RUN", pixel_id, auth=auth, details={"client_id": str(client["id"])})
    try:
        return run_presence_audit(str(client["id"]), run_cwv_live=True)
    except Exception as exc:
        logger.error("presence audit run failed for %s: %s", pixel_id, exc)
        raise HTTPException(status_code=500, detail=f"audit_failed: {type(exc).__name__}")
