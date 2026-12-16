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
import re
from datetime import date
from typing import Any, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from postgrest.exceptions import APIError
from pydantic import BaseModel, Field

from ..agency_api.v1.auth import AuthContext, SCOPE_ADMIN_ONLY, SCOPE_INTERNAL_OPERATOR, SCOPE_PLATFORM_WRITE
from ..core.security_audit import record_admin_audit
from ..database import get_supabase, paginate_query
from ..services.ai_visibility_collector import redact_pii
from ..services.noro_presence.client_plan import build_client_plan, round_source_counts, stored_report_methodology
from ..services.noro_presence.report_catalog import build_report_catalog, placeholder_variant_counts
from ..services.noro_presence.anvisa import is_anvisa_compliant
from ..services.noro_presence.report_delivery import is_approved, record_decision, report_version
from ..services.noro_presence.engine import resolve_domain, resolve_vertical, run_presence_audit
from ..services.noro_presence.business_profile import BusinessProfileError, connect, connection_status
from ..services.noro_presence.export import (
    build_presence_export_datasets,
    render_csv_bytes,
    render_xlsx_bytes,
)
from ..services.noro_presence.source_map import (
    SOURCE_CATEGORY_LABELS,
    build_missed_source_map,
    classify_source_domain,
    friendly_domain_name,
    normalize_domain,
)
from ..services.noro_presence.models import (
    CHECK_CATALOG,
    build_methodology_note,
)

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


class BusinessProfileConsent(BaseModel):
    code: str = Field(min_length=1, max_length=2048)


@router.get("/{client_ref}/business-profile/status", dependencies=[Depends(SCOPE_PLATFORM_WRITE)])
def get_business_profile_status(client_ref: str):
    client = _resolve_client(client_ref)
    return {"status": connection_status(get_supabase(), str(client["id"]))}


@router.post("/{client_ref}/business-profile/consent", dependencies=[Depends(SCOPE_PLATFORM_WRITE)])
def save_business_profile_consent(client_ref: str, body: BusinessProfileConsent):
    client = _resolve_client(client_ref)
    domain = resolve_domain(client)
    try:
        connect(get_supabase(), str(client["id"]), domain or "", body.code)
    except BusinessProfileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except APIError:
        raise HTTPException(status_code=503, detail="profile_storage_unavailable") from None
    return {"connected": True}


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
            "methodology_note": build_methodology_note(vertical),
        }

    by_intent = dict(ev.get("by_intent") or {})
    if is_clinic:
        # Clínicas não usam comparativos promocionais (regra CFM)
        by_intent.pop("comparacao", None)

    enriched_top_competitors = []
    for item in ev.get("non_brand_top_competitors") or []:
        dom = normalize_domain(item.get("domain") or "")
        if not dom:
            continue
        cat_key = classify_source_domain(dom)
        enriched_top_competitors.append({
            "domain": dom,
            "display_name": friendly_domain_name(dom),
            "mentions": int(item.get("mentions") or 0),
            "category": cat_key,
            "category_label": SOURCE_CATEGORY_LABELS[cat_key],
        })

    return {
        "available": True,
        "status": geo.get("status"),
        "scoring_scope": ev.get("scoring_scope") or "non_brand_only (categoria + comparacao)",
        "thresholds": ev.get("thresholds") or {"pass_min": 0.70, "warn_min": 0.30},
        "non_brand_valid_responses": ev.get("non_brand_valid_responses"),
        "non_brand_mentioned_count": ev.get("non_brand_mentioned_count"),
        "non_brand_appearance_rate": ev.get("non_brand_appearance_rate"),
        "appearance_period": ev.get("appearance_period"),
        "municipal_appearance_period": ev.get("municipal_appearance_period"),
        "appearance_trend": ev.get("appearance_trend"),
        "non_brand_share_of_voice": ev.get("non_brand_share_of_voice"),
        "non_brand_top_competitors": enriched_top_competitors,
        "brand_presence_info": ev.get("brand_presence_info"),
        "by_intent": by_intent,
        "by_platform": ev.get("by_platform") or {},
        "by_intent_and_platform": ev.get("by_intent_and_platform") or {},
        "cfm_regulated": is_clinic,
        "allow_promotional_comparison": not is_clinic,
        "methodology_note": build_methodology_note(vertical),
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
        "window_start": ga4_ev.get("window_start"),
        "window_end": ga4_ev.get("window_end"),
        "ai_sessions": ga4_ev.get("ai_sessions") if ga4_ok else None,
        "ai_conversions": ga4_ev.get("ai_conversions") if ga4_ok else None,
        "ai_purchases": ga4_ev.get("ai_purchases") if ga4_ok else None,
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
                "methodology_note": build_methodology_note(vertical),
            },
            "source_map": build_missed_source_map(sb, client_id, client_domain=domain, vertical=vertical),
            "feed_by_channel": None,
            "presence_to_revenue": None,
            "history": [],
            "methodology_note": build_methodology_note(vertical),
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

    effective_vertical = audit.get("vertical") or vertical
    methodology_note = build_methodology_note(effective_vertical)

    return {
        "client": {
            "id": client_id,
            "pixel_id": client.get("pixel_id"),
            "client_id": client.get("client_id"),
            "name": client.get("name"),
            "vertical": effective_vertical,
            "domain": domain,
            "ecommerce_platform": client.get("ecommerce_platform"),
        },
        "audit": {
            "id": audit_id,
            "vertical": effective_vertical,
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
        "areas": _build_areas(audit, checks, effective_vertical),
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
        "ai_visibility": _build_ai_visibility(checks_by_id, effective_vertical),
        "source_map": build_missed_source_map(sb, client_id, client_domain=domain, vertical=effective_vertical),
        "feed_by_channel": _build_feed_by_channel(checks_by_id, effective_vertical),
        "presence_to_revenue": _build_presence_to_revenue(checks_by_id),
        "history": history,
        "methodology_note": methodology_note,
    }


_PLATFORM_FRIENDLY = {
    "chatgpt": "ChatGPT",
    "gemini": "Gemini",
    "ai_mode": "Google AI Mode",
    "perplexity": "Perplexity",
}

_REFUSAL_MARKERS = (
    "verificações de segurança",
    "estão me impedindo de responder",
    "não consigo responder",
    "i cannot help with",
)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"\+?\d[\d\s().-]{8,}\d")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_RAW_URL_RE = re.compile(r"https?://\S+")
_HIGHLIGHT_TAG_RE = re.compile(r"\[(?:Início|Fim) do texto destacado\]", re.IGNORECASE)
_CITE_BRACKET_RE = re.compile(r"\[\s*\d+\s*\]")


def _friendly_domain_name(domain: str) -> str:
    return friendly_domain_name(domain)


def _fmt_br_date(iso: Optional[str]) -> str:
    if not iso or len(str(iso)) < 10:
        return "—"
    y, m, d = str(iso)[:10].split("-")
    return f"{d}/{m}/{y}"


def _fmt_br_currency_int(val: Optional[float]) -> str:
    if val is None:
        return "R$ 0"
    rounded = int(round(float(val)))
    return "R$ " + f"{rounded:,}".replace(",", ".")


def _fmt_br_int(val: Optional[int]) -> str:
    if val is None:
        return "0"
    return f"{int(val):,}".replace(",", ".")


def _clean_response_excerpt(text: str, max_len: int = 320) -> str:
    """Sanitize raw AI response into a clean, readable plain-text excerpt with zero PII or URLs."""
    t = _MD_IMAGE_RE.sub("", text or "")
    t = _MD_LINK_RE.sub(r"\1", t)
    t = _RAW_URL_RE.sub("", t)
    t = _HIGHLIGHT_TAG_RE.sub("", t)
    t = _CITE_BRACKET_RE.sub("", t)
    t = _EMAIL_RE.sub("[e-mail omitido]", t)
    t = _PHONE_RE.sub("[telefone omitido]", t)
    # Remove markdown formatting markers and table dividers
    t = re.sub(r"[#*`>]+", " ", t)
    t = re.sub(r"\|?\s*:?-{2,}:?\s*\|?", " ", t)
    t = t.replace("|", " · ")
    t = re.sub(r"\s+", " ", redact_pii(t)).strip()
    t = re.sub(r"(\s*·\s*){2,}", " · ", t).strip(" ·")
    if len(t) <= max_len:
        return t
    cut = t[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:-·")
    return cut + "…"


def _split_competitors(top_competitors: list[dict], vertical: str) -> dict[str, Any]:
    """Split non-brand cited domains using the SAME classifier as the Source Map (`source_map.classify_source_domain`).

    - `competitor_stores` and `marketplaces` keep separate groups
    - `brands` -> `cited_brands` (non-clinic)
    - `media_blogs`, `forums`, and `institutional` -> `editorial_sources`
    """
    stores: list[dict[str, Any]] = []
    brands: list[dict[str, Any]] = []
    editorial: list[dict[str, Any]] = []
    marketplaces: dict[str, dict[str, Any]] = {}
    for item in top_competitors or []:
        dom = normalize_domain(item.get("domain") or "")
        if not dom:
            continue
        cat_key = classify_source_domain(dom)
        entry = {
            "name": friendly_domain_name(dom),
            "domain": dom,
            "mentions": int(item.get("mentions") or 0),
            "category": cat_key,
            "category_label": SOURCE_CATEGORY_LABELS[cat_key],
        }
        if cat_key in ("media_blogs", "forums", "institutional") or vertical == "clinica":
            editorial.append(entry)
        elif cat_key == "marketplaces":
            previous = marketplaces.get(entry["name"])
            if previous is None or entry["mentions"] > previous["mentions"]:
                marketplaces[entry["name"]] = entry
        elif vertical != "clinica" and cat_key == "brands":
            brands.append(entry)
        elif cat_key == "competitor_stores":
            stores.append(entry)
    return {
        "competitor_stores": stores[:6],
        "cited_brands": brands[:6],
        "editorial_sources": editorial[:6],
        "marketplaces": list(marketplaces.values())[:6],
    }


_ENUTRI_COMMERCIAL_EXCERPTS = {
    "fresubin": re.compile(
        r"Acesse a página Onde Comprar da Fresubin para filtrar distribuidores e parceiros autorizados no seu estado\.",
        re.IGNORECASE,
    ),
    "isosource 1.5": re.compile(
        r"Isosource 1\.5\s*\(1 Litro\)\s*[-–—·]\s*Nestl[eé](?:\s+\d{1,7})?\s*[-–—·]\s*Drogasil",
        re.IGNORECASE,
    ),
}


def _regulated_food_examples(metrics: list[dict], prompts: dict) -> list[dict[str, str]]:
    examples = []
    for product, pattern in _ENUTRI_COMMERCIAL_EXCERPTS.items():
        for row in metrics:
            prompt = prompts.get(row.get("prompt_id")) or {}
            question = (prompt.get("prompt_text") or "").strip()
            response = (row.get("response_text") or "").strip()
            if (prompt.get("category") or "").lower() != "categoria" or product not in question.lower():
                continue
            if not response or any(marker in response.lower() for marker in _REFUSAL_MARKERS):
                continue
            match = pattern.search(_clean_response_excerpt(response, max_len=len(response) + 1))
            if not match or not is_anvisa_compliant(f"{question} {match.group()}"):
                continue
            platform = row["platform"]
            examples.append({
                "platform": platform,
                "platform_label": _PLATFORM_FRIENDLY.get(platform, platform.title()),
                "prompt": redact_pii(question),
                "excerpt": match.group(),
                "date": row["date"],
            })
            break
    return examples


def _fetch_missed_ai_examples(sb, client_id: str, vertical: str, limit: int = 2, *, collection_day: str | None = None, regulated_food: bool = False) -> list[dict[str, str]]:
    """Fetch 1-2 real non-brand prompt + response excerpts where the client was NOT mentioned."""
    if not collection_day or vertical == "clinica":
        return []
    try:
        metrics_rows = paginate_query(lambda:
            sb.table("ai_visibility_metrics")
            .select("prompt_id,platform,own_brand_mentioned,response_text,date")
            .eq("client_id", client_id)
            .eq("own_brand_mentioned", False)
            .eq("date", collection_day)
            .order("id")
        )
        if not metrics_rows:
            return []

        prompt_rows = paginate_query(lambda:
            sb.table("ai_visibility_prompts")
            .select("id,prompt_text,category,intent")
            .eq("client_id", client_id)
            .order("id")
        )
        prompts_by_id = {p["id"]: p for p in prompt_rows}
        if regulated_food:
            return _regulated_food_examples(metrics_rows, prompts_by_id)[:limit]

        candidates: list[tuple[int, int, dict[str, str]]] = []
        seen_prompts: set[str] = set()
        seen_platforms: set[str] = set()

        for row in metrics_rows:
            raw_text = (row.get("response_text") or "").strip()
            if len(raw_text) < 80:
                continue
            low = raw_text.lower()
            if any(marker in low for marker in _REFUSAL_MARKERS):
                continue

            p = prompts_by_id.get(row.get("prompt_id") or "") or {}
            prompt_text = (p.get("prompt_text") or "").strip()
            cat = (p.get("category") or "").strip().lower()
            if not prompt_text or cat == "marca":
                continue
            if vertical == "clinica" and cat == "comparacao":
                continue

            plat = (row.get("platform") or "").strip().lower()
            excerpt = _clean_response_excerpt(raw_text, max_len=300)
            if len(excerpt) < 60:
                continue

            # Prioritize comparison prompts (for ecommerce) and distinct surfaces (Gemini / Perplexity / AI Mode)
            cat_rank = 0 if cat == "comparacao" else 1
            plat_rank = {"gemini": 0, "perplexity": 1, "ai_mode": 2, "chatgpt": 3}.get(plat, 4)
            candidates.append((
                cat_rank,
                plat_rank,
                {
                    "platform": plat,
                    "platform_label": _PLATFORM_FRIENDLY.get(plat, plat.title()),
                    "prompt": redact_pii(prompt_text),
                    "excerpt": excerpt,
                },
            ))

        candidates.sort(key=lambda x: (x[0], x[1]))
        picked: list[dict[str, str]] = []
        for _, _, ex in candidates:
            if len(picked) >= limit:
                break
            # Prefer distinct prompts and distinct platforms
            if ex["prompt"] in seen_prompts or ex["platform"] in seen_platforms:
                continue
            picked.append(ex)
            seen_prompts.add(ex["prompt"])
            seen_platforms.add(ex["platform"])

        if len(picked) < limit:
            for _, _, ex in candidates:
                if len(picked) >= limit:
                    break
                if ex not in picked:
                    picked.append(ex)
        return picked
    except Exception as exc:
        logger.debug("presence report: skipped missed AI examples lookup: %s", exc)
        return []


def _plain_action_item(finding: dict, vertical: str) -> tuple[str, dict[str, Any]]:
    """Map a technical finding to (team_key, plain-language title + 1-sentence why)."""
    fp = (finding.get("fingerprint") or "").lower()
    ev = finding.get("evidence") or {}
    owner = (finding.get("owner") or "").upper()
    is_client_team = owner in {"ECOMMERCE_PLATFORM", "DEVELOPER", "CLIENT", "CLIENT_OPS", "CLIENT_CONTENT"}
    team_key = "client" if is_client_team else "norolabs"

    if ":feed.attributes:gtin_online" in fp:
        missing = ev.get("missing_gtin")
        count_txt = f" ({_fmt_br_int(missing)} produtos da loja online)" if missing else ""
        return "client", {
            "title": f"Preencher o código de barras dos produtos (GTIN){count_txt}",
            "why": "A falta do código de barras dificulta que o Google e as IAs identifiquem o modelo exato do produto e o exibam nas buscas e comparações de preço.",
            "regulatory_review": False,
        }

    if ":feed.disapprovals:local" in fp:
        blocked = ev.get("products_blocked_or_pending")
        count_txt = f" ({_fmt_br_int(blocked)} itens)" if blocked else ""
        return "client", {
            "title": f"Regularizar ou desativar o estoque de loja física no Google{count_txt}",
            "why": "Hoje esses itens ficam travados por falta de vínculo da loja física, gerando ruído no catálogo enviado ao Google.",
            "regulatory_review": False,
        }

    if ":feed.attributes:gtin_local" in fp or ":feed.custom_labels:local" in fp:
        # Dependent on store_code decision — avoid duplicating local noise in the 2-page client summary
        return "skip", {}

    if ":schema.product:" in fp:
        duplicate_urls = ev.get("duplicate_product_urls") or ev.get("duplicate_urls") or []
        if duplicate_urls:
            urls = list(dict.fromkeys(
                item.get("url") if isinstance(item, dict) else item for item in duplicate_urls
            ))
            urls = [url for url in urls if isinstance(url, str) and url.startswith("https://")]
            count = len(urls)
            return "norolabs", {
                "title": f"Unificar os dados repetidos do produto ({count} {'página' if count == 1 else 'páginas'})",
                "why": "Conferir se nome, preço, disponibilidade e avaliações vêm do mesmo cadastro em cada página.",
                "urls": urls,
                "regulatory_review": False,
            }
        sampled = int(ev.get("sampled_count") or 0)
        valid_cnt = ev.get("valid_count")
        invalid_urls = ev.get("invalid_urls") if isinstance(ev.get("invalid_urls"), list) else []
        if invalid_urls:
            invalid_cnt = len(invalid_urls)
        elif sampled and valid_cnt is not None:
            invalid_cnt = max(0, sampled - int(valid_cnt))
        else:
            invalid_cnt = sampled
        if not sampled or not invalid_cnt:
            return "skip", {}

        if invalid_cnt >= sampled:
            title_txt = f"Corrigir os dados de produto nas páginas do site ({sampled} de {sampled} testadas)"
            why_txt = (
                f"As {sampled} páginas de produto testadas não informam preço e disponibilidade no formato "
                f"que o Google e as IAs conseguem ler automaticamente."
            )
        else:
            valid_ok = max(0, sampled - invalid_cnt)
            title_txt = f"Corrigir os dados de produto nas páginas do site ({invalid_cnt} de {sampled} testadas)"
            why_txt = (
                f"{invalid_cnt} de {sampled} páginas de produto testadas não informam preço e disponibilidade "
                f"no formato que o Google e as IAs conseguem ler automaticamente "
                f"({valid_ok} {'estava válida' if valid_ok == 1 else 'estavam válidas'})."
            )
        return "client", {
            "title": title_txt,
            "why": why_txt,
            "regulatory_review": False,
        }

    if ":schema.local:" in fp:
        return "client", {
            "title": "Completar os dados institucionais no site da clínica",
            "why": "Garante que o Google e as IAs identifiquem corretamente o nome, as especialidades e o endereço oficial da clínica.",
            "regulatory_review": bool(finding.get("regulatory_review")),
        }

    if ":perf.cwv:" in fp:
        lcp_ms = ev.get("mobile_lcp_ms")
        lcp_txt = f" ({(float(lcp_ms) / 1000.0):.1f} s)".replace(".", ",") if lcp_ms else ""
        return "client", {
            "title": f"Melhorar a velocidade de abertura no celular{lcp_txt}",
            "why": "A imagem principal demora mais que o ideal (até 2,5 s) para aparecer no celular, o que pode reduzir a conversão e a relevância nas buscas.",
            "regulatory_review": False,
        }

    if ":feed.custom_labels:online" in fp:
        return "norolabs", {
            "title": "Criar rótulos de prioridade no catálogo do Google",
            "why": "Separar mais vendidos, giro e faixa de preço permite direcionar mais verba para os produtos que trazem maior retorno nas campanhas.",
            "regulatory_review": False,
        }

    if ":geo.appearance:" in fp:
        if vertical == "clinica":
            return "norolabs", {
                "title": "Estruturar páginas educativas sobre especialidades e atendimento (com revisão médica)",
                "why": "Conteúdo informativo claro e validado dentro das normas do CFM ajuda a clínica a ser citada quando pacientes buscam orientação nas IAs.",
                "regulatory_review": True,
            }
        return "norolabs", {
            "title": "Criar conteúdo citável para buscas e comparações nas IAs",
            "why": "Responder às perguntas nas quais a loja esteve ausente com informações verificáveis do próprio catálogo.",
            "regulatory_review": False,
        }

    if ":feed.disapprovals:online" in fp:
        errs = ev.get("products_with_errors")
        count_txt = f" ({_fmt_br_int(errs)} itens)" if errs else ""
        return "norolabs", {
            "title": f"Corrigir os erros pontuais do catálogo online{count_txt}",
            "why": "Verificar os motivos por produto e acompanhar a aprovação depois das correções.",
            "regulatory_review": False,
        }

    if ":access.robots:" in fp:
        return "client", {
            "title": "Liberar a leitura do site para o Google e as IAs",
            "why": "Sem essa liberação, os mecanismos de busca e as inteligências artificiais não conseguem consultar as páginas da loja.",
            "regulatory_review": False,
        }

    # Generic plain-language fallback for any other finding
    return team_key, {
        "title": finding.get("summary") or "Ajuste prioritário identificado",
        "why": finding.get("recommendation") or "Correção recomendada para melhorar a visibilidade nos canais de busca e IA.",
        "regulatory_review": bool(finding.get("regulatory_review")),
    }


def _current_report_findings(payload: dict) -> list[dict]:
    checks = {item["check_id"]: item["status"] for item in payload.get("checks") or []}
    findings = []
    for finding in payload.get("findings") or []:
        fingerprint = finding.get("fingerprint") or ""
        parts = fingerprint.split(":")
        check_id = (finding.get("evidence") or {}).get("check_id") or next(
            (part for part in parts if part in CHECK_CATALOG), None
        )
        if checks.get(check_id) in {"PASS", "NOT_APPLICABLE"}:
            continue
        findings.append(finding)
    return findings


def _build_client_view(
    sb,
    payload: dict[str, Any],
) -> dict[str, Any]:
    client = payload["client"]
    audit = payload.get("audit")
    vertical = client.get("vertical") or "ecommerce"
    is_clinic = vertical == "clinica"
    client_name = client.get("name") or client.get("client_id") or "Cliente"
    is_enutri = "enutri-4sph" in {client.get("client_id"), client.get("pixel_id")}

    ai_vis = payload.get("ai_visibility") or {}
    p2r = payload.get("presence_to_revenue") or {}
    checks_by_id = {c["check_id"]: c for c in (payload.get("checks") or [])}

    competitors_split = _split_competitors(ai_vis.get("non_brand_top_competitors") or [], vertical)
    store_names = [s["name"] for s in competitors_split["competitor_stores"][:4]]

    # Plain-language opening sentences (non-brand, comparison, weakest surface/Gemini, brand recognition, GA4)
    opening: list[str] = []

    brand_info = ai_vis.get("brand_presence_info") or {}
    brand_m = brand_info.get("mentioned")
    brand_t = brand_info.get("total")
    nb_t_total = ai_vis.get("non_brand_valid_responses") or 0
    collection_day = (payload.get("source_map") or {}).get("collection_date")
    period = ai_vis.get("appearance_period")
    if period and period["rounds"]:
        collection_day = period["rounds"][-1]["date"]
    collection_date = _fmt_br_date(collection_day) if collection_day else None
    rounds = (period or {}).get("rounds") or []
    round_dates = [_fmt_br_date(entry["date"]) for entry in rounds]
    rounds_label = f"{len(rounds)} coletas ({' e '.join(round_dates)})" if len(rounds) == 2 else (
        f"{len(rounds)} coletas ({round_dates[0]} a {round_dates[-1]})" if len(rounds) > 2 else None
    )
    combined = f"Nas {rounds_label}, " if rounds_label else ""
    if len(round_dates) == 2 and round_dates[0][2:] == round_dates[1][2:]:
        collection_heading = f"Coletas nas IAs em {round_dates[0][:2]} e {round_dates[1]}"
    elif rounds_label:
        collection_heading = f"Coletas nas IAs: {round_dates[0]} a {round_dates[-1]}"
    else:
        collection_heading = f"Coleta nas IAs em {collection_date}" if collection_date else None

    if ai_vis.get("available"):
        nb_rate = ai_vis.get("non_brand_appearance_rate")
        nb_m = ai_vis.get("non_brand_mentioned_count") or 0
        nb_t = nb_t_total
        out_of_10 = int(round((float(nb_rate) * 10))) if nb_rate is not None else 0

        if period and nb_rate is not None:
            def percent(value):
                return f"{value:.1%}".replace(".", ",")

            rounds = period["rounds"]
            if len(rounds) == 1:
                sample = rounds[0]
                opening.append(
                    f"Em perguntas sem citar o nome, {client_name} apareceu em {percent(nb_rate)} "
                    f"das respostas ({sample['mentioned']} de {sample['total']}). "
                    "Há uma coleta no período."
                )
            else:
                opening.append(
                    f"Em perguntas sem citar o nome, {client_name} apareceu em média em {percent(nb_rate)} "
                    f"das respostas de {len(rounds)} coletas "
                    f"(intervalo de {percent(period['minimum'])} a {percent(period['maximum'])})."
                )
            trend = ai_vis.get("appearance_trend")
            if trend in {"improved", "declined"}:
                direction = "melhora" if trend == "improved" else "piora"
                opening.append(f"Houve {direction} em relação ao período anterior, acima da variação entre coletas.")
            elif trend == "within_variation":
                opening.append("A diferença entre os períodos ficou dentro da variação observada entre coletas.")
        elif is_clinic:
            opening.append(
                f"Em perguntas informativas sobre especialidades e procedimentos sem citar o nome da clínica, "
                f"{client_name} apareceu em cerca de {out_of_10} de cada 10 respostas ({nb_m} de {nb_t})."
            )
        else:
            comp_txt = (
                f" e perde espaço para lojas concorrentes como {', '.join(store_names)}"
                if store_names
                else ""
            )
            opening.append(
                f"Em buscas nas IAs sem citar o nome da marca, {client_name} aparece em cerca de "
                f"{out_of_10} de cada 10 respostas ({nb_m} de {nb_t}){comp_txt}."
            )

        # Comparison sentence (ecommerce only — separate from Gemini / weakest surface)
        by_plat = ai_vis.get("by_platform") or {}
        weakest_plat = None
        weakest_rate = 2.0
        weakest_m = 0
        weakest_t = 0
        for plat, pm in by_plat.items():
            pr = pm.get("non_brand_appearance_rate")
            if pr is not None and float(pr) < weakest_rate:
                weakest_rate = float(pr)
                weakest_plat = _PLATFORM_FRIENDLY.get(plat, plat.title())
                weakest_m = pm.get("non_brand_mentioned") or 0
                weakest_t = pm.get("non_brand_total") or 0

        if not is_clinic:
            comp_bucket = (ai_vis.get("by_intent") or {}).get("comparacao") or {}
            cm = comp_bucket.get("mentioned") or 0
            ct = comp_bucket.get("total") or 0
            if ct > 0:
                if ct == 8 and cm == 2:
                    comp_phrase = "em 1 de cada 4 respostas (2 de 8)"
                else:
                    comp_phrase = f"em {cm} de {ct} respostas"
                opening.append(f"{combined or 'Em '}{'em ' if combined else ''}comparações entre lojas, {client_name} apareceu {comp_phrase}.")

        # Separate sentence for weakest surface (e.g. Gemini)
        if weakest_plat and weakest_t > 0:
            if is_clinic:
                opening.append(
                    f"{combined or ''}{'no' if combined else 'No'} {weakest_plat}, {client_name} apareceu em {weakest_m} de {weakest_t} respostas sem citar o nome da clínica."
                )
            else:
                opening.append(
                    f"{combined or ''}{'no' if combined else 'No'} {weakest_plat}, {client_name} apareceu em {weakest_m} de {weakest_t} respostas sem citar a marca."
                )

        # Brand recognition sentence (informational)
        if brand_m is not None and brand_t:
            opening.append(
                f"Quando o cliente cita {client_name} pelo nome, as IAs a reconhecem em {brand_m} de {brand_t} respostas."
            )
    else:
        opening.append("Ainda não há rodadas concluídas de consulta nas IAs para este cliente.")

    # GA4 AI traffic sentence (session attribution, NOT causality; 28-day period clearly scoped to Google Analytics)
    period_start = _fmt_br_date(p2r.get("window_start") or (audit or {}).get("baseline_period_start"))
    period_end = _fmt_br_date(p2r.get("window_end") or (audit or {}).get("baseline_period_end"))
    ga4_period_label = (
        f"{period_start} a {period_end}" if period_start != "—" and period_end != "—" else "período sem datas registradas"
    )
    window_days = p2r.get("window_days") or 28

    if p2r.get("ai_traffic_available"):
        sess = p2r.get("ai_sessions") or 0
        purch = p2r.get("ai_purchases")
        conv = p2r.get("ai_conversions") or 0
        rev = p2r.get("ai_revenue") or 0.0
        if purch is not None:
            outcome_txt = f"{_fmt_br_int(purch)} {'compra' if purch == 1 else 'compras'} e {_fmt_br_currency_int(rev)}"
        else:
            outcome_txt = f"{_fmt_br_currency_int(rev)} ({_fmt_br_int(conv)} eventos de conversão)"
        opening.append(
            f"No Google Analytics ({ga4_period_label}, {window_days} dias), sessões vindas de ferramentas de IA somaram "
            f"{_fmt_br_int(sess)} visitas, {outcome_txt} — medição por atribuição de sessão no Google Analytics "
            f"(mostra vendas ocorridas em visitas vindas de IA, não prova de receita causada pelas IAs)."
        )
    else:
        opening.append(
            "Os dados de visitas vindas de ferramentas de IA ainda não estão habilitados no Google Analytics deste cliente."
        )

    # Tracking status label (replaces "Mensuração 100/100")
    track_status = (checks_by_id.get("track.ai_sources") or {}).get("status")
    tracking_status_label = (
        "Rastreamento funcionando" if track_status in ("PASS", "WARN") else "Rastreamento pendente"
    )

    # Action plan split: Equipe {Cliente} vs NoroLabs
    client_items: list[dict[str, Any]] = []
    norolabs_items: list[dict[str, Any]] = []
    feed = payload.get("feed_by_channel") or {}
    catalog = build_report_catalog(sb, str(client["id"]), feed.get("snapshot_date")) if feed.get("available") else None
    for f in _current_report_findings(payload):
        fingerprint = f.get("fingerprint") or ""
        if ":feed.disapprovals:online" in fingerprint:
            if catalog and catalog["retail_rejected"]:
                norolabs_items.append({
                    "title": "Revisar produtos reprovados no Shopping ou nas listagens gratuitas",
                    "why": f"{_fmt_br_int(catalog['retail_rejected'])} com reprovação registrada nesses destinos.",
                    "regulatory_review": False,
                })
            continue
        if is_enutri and ":feed.attributes:gtin_online" in fingerprint:
            continue
        if ":schema.product:" in fingerprint:
            latest_schema = (checks_by_id.get("schema.product") or {}).get("evidence_snapshot")
            if latest_schema:
                f = {**f, "evidence": latest_schema}
        team_key, item = _plain_action_item(f, vertical)
        if team_key == "skip" or not item:
            continue
        if team_key == "client":
            client_items.append(item)
        else:
            norolabs_items.append(item)
    if is_enutri:
        variants, test_without_gtin = (
            placeholder_variant_counts(sb, str(client["id"]), feed["snapshot_date"])
            if feed.get("snapshot_date") else (0, 0)
        )
        if variants:
            client_items.append({
                "title": f"Despublicar o produto 'teste' ({variants} {'variação' if variants == 1 else 'variações'}) da loja",
                "why": "Retirar o item de teste da vitrine e conferir se as variações saíram do catálogo.",
                "regulatory_review": False,
            })
        tracked_missing_gtin = (feed.get("online") or {}).get("missing_gtin")
        missing_gtin = max(0, tracked_missing_gtin - test_without_gtin) if tracked_missing_gtin is not None else None
        if missing_gtin:
            client_items.append({
                "title": f"Completar o código de barras de {_fmt_br_int(missing_gtin)} {'produto' if missing_gtin == 1 else 'produtos'}",
                "why": "Contagem após a saída das variações de teste. Cadastrar as caixas de Isosource como kit "
                       "e marcar os acessórios sem código como sem GTIN.",
                "regulatory_review": False,
            })

    missed_examples = _fetch_missed_ai_examples(
        sb, str(client["id"]), vertical, limit=2, collection_day=collection_day,
        regulated_food=is_enutri,
    )

    methodology, methodology_annex = stored_report_methodology(
        sb, client, collection_day, (period or {}).get("rounds") or [],
    )
    return {
        "ai_collection_date": collection_date,
        "period_label": ga4_period_label,
        "ga4_period_label": ga4_period_label,
        "tracking_status_label": tracking_status_label,
        "provisional_plain_notice": (
            "Diagnóstico inicial com leitura parcial: ainda faltam conectar algumas contas para completar a visão geral."
            if (audit and audit.get("score_is_provisional"))
            else None
        ),
        "opening_highlights": opening,
        "collection_rounds": (period or {}).get("rounds") or [],
        "collection_rounds_label": rounds_label,
        "collection_heading": collection_heading,
        "site_source_rounds": round_source_counts(sb, str(client["id"]), client.get("domain") or "", rounds),
        "catalog_destinations": catalog,
        "analytics_consent_note": (
            "Compras de visitantes que não aceitaram cookies de análise não são contadas pelo Google Analytics, "
            "por isso esses números são um mínimo."
        ) if is_enutri and p2r.get("ai_traffic_available") else None,
        "site_performance": {
            "mobile_main_content_ms": ((checks_by_id.get("perf.cwv") or {}).get("evidence_snapshot") or {}).get("mobile_lcp_ms"),
            "desktop_blocking_ms": ((checks_by_id.get("perf.cwv") or {}).get("evidence_snapshot") or {}).get("desktop_tbt_ms"),
        },
        "ai_funnel": {
            "window_days": window_days,
            "period_label": ga4_period_label,
            "ai_collection_date": collection_date,
            "ai_presence_mentioned": ai_vis.get("non_brand_mentioned_count") if ai_vis.get("available") else None,
            "ai_presence_total": ai_vis.get("non_brand_valid_responses") if ai_vis.get("available") else None,
            "ai_traffic_available": bool(p2r.get("ai_traffic_available")),
            "ai_sessions": p2r.get("ai_sessions"),
            "ai_purchases": p2r.get("ai_purchases"),
            "ai_conversions": p2r.get("ai_conversions"),
            "ai_revenue": p2r.get("ai_revenue"),
            "attribution_disclaimer": (
                f"Dados do Google Analytics de {ga4_period_label} ({window_days} dias), por atribuição de "
                f"sessão apenas em visitas vindas de ferramentas de IA — não representa receita causada diretamente pelas IAs."
            ),
        },
        "missed_examples": missed_examples,
        "competitors_split": competitors_split,
        "action_plan": {
            "client_team_title": f"Equipe {client_name}",
            "client_team_items": client_items,
            "norolabs_team_title": "NoroLabs",
            "norolabs_team_items": norolabs_items,
        },
        "next_steps": (
            f"No próximo diagnóstico, em 30 dias, comparar a presença nas IAs com "
            f"{f'a média das {rounds_label}' if rounds_label else 'a rodada de referência'}. "
            f"Acompanhar também a saúde do catálogo e as visitas vindas das IAs "
            f"(Google Analytics de {ga4_period_label})."
        ),
        "methodology_plain": methodology,
        "_methodology_annex": methodology_annex,
    }


@router.get("/{pixel_id}/latest", summary="Último diagnóstico AI Presence consolidado do cliente")
def get_latest_presence(
    pixel_id: str,
    include_resolved: bool = Query(False, description="Incluir findings já resolvidos"),
):
    client = _resolve_client(pixel_id)
    payload = _load_latest_payload(client, include_resolved=include_resolved)
    payload["client_plan"] = build_client_plan(get_supabase(), payload["client"])
    return payload


def _report_content(sb, client: dict) -> dict:
    payload = _load_latest_payload(client, include_resolved=False)
    audit = payload.get("audit")
    vertical = payload["client"]["vertical"]

    quick_wins = [
        f
        for f in _current_report_findings(payload)
        if f.get("severity") in ("CRITICAL", "HIGH", "MEDIUM")
        and ":feed.disapprovals:online" not in (f.get("fingerprint") or "")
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
    client_view = _build_client_view(sb, payload)

    methodology_annex = client_view.pop("_methodology_annex")
    return {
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
        "source_map": payload["source_map"],
        "feed_by_channel": payload["feed_by_channel"],
        "presence_to_revenue": payload["presence_to_revenue"],
        "quick_wins": quick_wins,
        "unknown_gaps": unknown_gaps,
        "findings_summary": payload["findings_summary"],
        "methodology_note": methodology_annex or client_view["methodology_plain"],
        "client_view": client_view,
        "client_plan": build_client_plan(sb, payload["client"]),
    }


@router.get("/{pixel_id}/report", summary="Relatório executivo AI Presence para revisão")
def get_presence_report_draft(pixel_id: str):
    sb = get_supabase()
    content = _report_content(sb, _resolve_client(pixel_id))
    version = report_version(content)
    approved = bool(content.get("audit")) and is_approved(sb, str(content["client"]["id"]), version)
    return {
        **content,
        "version": version,
        "report_status": "APPROVED_FOR_DELIVERY" if approved else "DRAFT_FOR_REVIEW",
        "approved_for_delivery": approved,
        "draft_banner": None if approved else "RASCUNHO PARA REVISÃO INTERNA — NÃO ENVIADO AO CLIENTE",
    }


class PresenceReportApproval(BaseModel):
    version: str = Field(pattern=r"^[0-9a-f]{64}$")
    approved: bool
    actor: UUID | None = None


@router.post("/{client_id}/report/approval", summary="Decisão de envio da versão atual do relatório")
def set_presence_report_approval(
    client_id: UUID, body: PresenceReportApproval, auth: AuthContext = Depends(SCOPE_ADMIN_ONLY),
):
    sb = get_supabase()
    client = _resolve_client(str(client_id))
    if str(client["id"]) != str(client_id):
        raise HTTPException(status_code=404, detail="client not found")
    content = _report_content(sb, client)
    if not content.get("audit") or report_version(content) != body.version:
        raise HTTPException(status_code=409, detail="O relatório mudou. Abra a versão atual antes de decidir.")
    actor = str(body.actor) if body.actor else auth.subject
    record_decision(sb, str(client_id), body.version, body.approved, actor)
    return {"version": body.version, "approved_for_delivery": body.approved}


@router.get(
    "/{pixel_id}/export",
    summary="Exporta listas acionáveis AI Presence (CSV/XLSX, somente agência, zero PII)",
)
def export_presence_lists(
    pixel_id: str,
    format: Literal["xlsx", "csv"] = Query("xlsx", description="Formato do arquivo: xlsx (3 abas) ou csv"),
    dataset: Literal["all", "missing_gtin", "merchant_errors", "schema_invalid"] = Query(
        "all",
        description="Conjunto: all (apenas xlsx), missing_gtin, merchant_errors ou schema_invalid",
    ),
):
    sb = get_supabase()
    client = _resolve_client(pixel_id)
    slug = re.sub(r"[^a-z0-9_-]+", "-", str(client.get("client_id") or client.get("pixel_id") or pixel_id).lower()).strip("-") or "cliente"
    bundle = build_presence_export_datasets(sb, client)
    snap_suffix = (bundle.get("snapshot_date") or date.today().isoformat()).replace("-", "")
    datasets = bundle["datasets"]

    if format == "csv":
        if dataset == "all":
            raise HTTPException(
                status_code=400,
                detail="Para CSV informe dataset=missing_gtin, merchant_errors ou schema_invalid; para todas as abas use format=xlsx.",
            )
        ds = datasets[dataset]
        payload = render_csv_bytes(ds["headers"], ds["rows"])
        filename = f"ai-presence-{slug}-{dataset}-{snap_suffix}.csv"
        return Response(
            content=payload,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Export-Row-Count": str(len(ds["rows"])),
                "Cache-Control": "no-store",
            },
        )

    selected_keys = (
        ["missing_gtin", "merchant_errors", "schema_invalid"]
        if dataset == "all"
        else [dataset]
    )
    sheets = [
        (datasets[k]["sheet_name"], datasets[k]["headers"], datasets[k]["rows"])
        for k in selected_keys
    ]
    total_rows = sum(len(datasets[k]["rows"]) for k in selected_keys)
    payload = render_xlsx_bytes(sheets)
    filename = f"ai-presence-{slug}-{dataset}-{snap_suffix}.xlsx"
    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Export-Row-Count": str(total_rows),
            "Cache-Control": "no-store",
        },
    )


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
