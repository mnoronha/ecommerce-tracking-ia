"""
noro_presence engine — orchestrates audits, persists presence_audits / presence_checks /
presence_findings, and maintains fingerprint lifecycle (OPEN / RESOLVED / REGRESSED).
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlsplit
from uuid import UUID

from ...database import get_supabase
from .anvisa import apply_anvisa_guard, is_anvisa_regulated_client
from .cfm import apply_cfm_guard
from .checks import run_all_checks
from .models import (
    AUDIT_VERSION,
    CHECKS_VERSION,
    GEO_METHODOLOGY_NOTE,
    SCORING_VERSION,
    STATUS_SCORE,
    CheckResult,
    FindingSpec,
)
from .scoring import compute_scores

logger = logging.getLogger(__name__)

_BATCH_SIZE = 5
_INTER_CLIENT_SLEEP_SEC = 1.0


def resolve_vertical(client: dict) -> str:
    """Resolve PRD vertical ('ecommerce' | 'clinica') from client metadata."""
    client_type = (client.get("client_type") or "").lower()
    business_model = (client.get("business_model") or "").lower()
    slug = (client.get("client_id") or client.get("pixel_id") or "").lower()
    if client_type == "leads" or business_model == "lead_generation" or "clinica" in slug:
        return "clinica"
    return "ecommerce"


def resolve_domain(client: dict, domain_override: Optional[str] = None) -> Optional[str]:
    """Resolve public hostname across Shopify, VNDA, and WordPress (deprioritizing *.myshopify.com)."""
    candidates = (
        domain_override,
        client.get("woo_store_url"),
        client.get("search_console_site_url"),
        client.get("shopify_store_domain"),
        client.get("shopify_domain"),
    )
    fallback_myshopify: Optional[str] = None
    for candidate in candidates:
        if not candidate:
            continue
        raw = str(candidate).strip().removeprefix("sc-domain:").strip()
        if not raw:
            continue
        parsed = urlsplit(raw if "://" in raw else f"https://{raw}")
        host = (parsed.hostname or "").lower()
        if not host:
            continue
        if host.endswith(".myshopify.com"):
            if not fallback_myshopify:
                fallback_myshopify = host
            continue
        return host
    return fallback_myshopify


def _resolve_client_row(sb, client_ref: str) -> dict:
    cols = (
        "id,name,pixel_id,client_id,client_type,business_model,ecommerce_platform,"
        "woo_store_url,search_console_site_url,shopify_store_domain,shopify_domain,"
        "merchant_center_id,ga4_property_id,ga4_reporting_enabled,google_ads_refresh_token"
    )
    is_uuid = False
    try:
        UUID(str(client_ref))
        is_uuid = True
    except ValueError:
        is_uuid = False

    if is_uuid:
        rows = sb.table("clients").select(cols).eq("id", str(client_ref)).limit(1).execute().data or []
        if rows:
            return rows[0]

    for col in ("client_id", "pixel_id"):
        rows = sb.table("clients").select(cols).eq(col, str(client_ref)).limit(1).execute().data or []
        if rows:
            return rows[0]

    raise ValueError(f"Client not found: {client_ref}")


def _extract_check_id_from_finding(row: dict) -> Optional[str]:
    ev = row.get("evidence") or {}
    if isinstance(ev, dict) and ev.get("check_id"):
        return str(ev["check_id"])
    fp = row.get("fingerprint") or ""
    parts = fp.split(":")
    if len(parts) >= 3:
        return parts[1]
    return None


def reconcile_findings(
    sb,
    *,
    client_id: str,
    client_slug: str,
    vertical: str,
    check_results: list[CheckResult],
    check_run_ids: dict[str, str],
    now_iso: str,
    is_anvisa_regulated: bool = False,
) -> dict[str, Any]:
    """
    Reconcile emitted findings against existing `presence_findings` for `client_id`.

    Lifecycle invariants:
    - New fingerprint -> INSERT with lifecycle='OPEN'.
    - Existing OPEN or REGRESSED fingerprint -> UPDATE in place (NEVER duplicates,
      preserves first_seen_at and lifecycle).
    - Existing RESOLVED fingerprint that reappears -> UPDATE to lifecycle='REGRESSED',
      resolved_at=None.
    - Existing OPEN/REGRESSED fingerprint NOT emitted in this run -> transition to
      lifecycle='RESOLVED' ONLY if its parent check was evaluated with a valid status
      (PASS/WARN/FAIL). UNKNOWN / ERROR / NOT_TESTED checks NEVER close existing findings.
    """
    existing_rows = (
        sb.table("presence_findings")
        .select("id,fingerprint,lifecycle,evidence,first_seen_at,regulatory_review")
        .eq("client_id", client_id)
        .execute()
    ).data or []
    existing_by_fp: dict[str, dict] = {r["fingerprint"]: r for r in existing_rows}

    check_status_by_id = {r.check_id: r.status for r in check_results}

    emitted_by_fp: dict[str, tuple[FindingSpec, str]] = {}
    for res in check_results:
        run_id = check_run_ids[res.check_id]
        for raw_finding in res.findings:
            guarded = apply_cfm_guard(raw_finding, vertical)
            guarded = apply_anvisa_guard(guarded, is_anvisa_regulated=is_anvisa_regulated)
            fp = guarded.fingerprint_for(client_slug)
            emitted_by_fp[fp] = (guarded, run_id)

    counts = {"opened": 0, "updated": 0, "regressed": 0, "resolved": 0}
    active_findings: list[dict[str, Any]] = []

    for fp, (finding, run_id) in emitted_by_fp.items():
        prev = existing_by_fp.get(fp)
        ev_payload = {"check_id": finding.check_id, **(finding.evidence or {})}

        if prev is None:
            row = {
                "check_run_id": run_id,
                "client_id": client_id,
                "fingerprint": fp,
                "lifecycle": "OPEN",
                "severity": finding.severity,
                "confidence": finding.confidence,
                "owner": finding.owner,
                "summary": finding.summary,
                "evidence": ev_payload,
                "recommendation": finding.recommendation,
                "regulatory_review": finding.regulatory_review,
                "first_seen_at": now_iso,
                "last_seen_at": now_iso,
                "resolved_at": None,
                "updated_at": now_iso,
            }
            sb.table("presence_findings").insert(row).execute()
            counts["opened"] += 1
            active_findings.append(row)
        else:
            prev_lc = prev.get("lifecycle")
            new_lc = "REGRESSED" if prev_lc == "RESOLVED" else prev_lc
            update_payload = {
                "check_run_id": run_id,
                "lifecycle": new_lc,
                "severity": finding.severity,
                "confidence": finding.confidence,
                "owner": finding.owner,
                "summary": finding.summary,
                "evidence": ev_payload,
                "recommendation": finding.recommendation,
                "regulatory_review": finding.regulatory_review,
                "last_seen_at": now_iso,
                "resolved_at": None,
                "updated_at": now_iso,
            }
            sb.table("presence_findings").update(update_payload).eq("id", prev["id"]).execute()
            if new_lc == "REGRESSED" and prev_lc == "RESOLVED":
                counts["regressed"] += 1
            else:
                counts["updated"] += 1
            active_findings.append({"fingerprint": fp, **update_payload})

    # Resolve previously open/regressed findings whose check was validly evaluated and no longer emits them
    for fp, prev in existing_by_fp.items():
        if fp in emitted_by_fp:
            continue
        if prev.get("lifecycle") not in ("OPEN", "REGRESSED"):
            continue
        parent_check_id = _extract_check_id_from_finding(prev)
        parent_status = check_status_by_id.get(parent_check_id or "")
        # Only resolve if the check actually ran and produced a valid scored outcome
        if parent_status in STATUS_SCORE:
            sb.table("presence_findings").update({
                "lifecycle": "RESOLVED",
                "resolved_at": now_iso,
                "last_seen_at": now_iso,
                "updated_at": now_iso,
            }).eq("id", prev["id"]).execute()
            counts["resolved"] += 1

    by_severity: dict[str, int] = {}
    for f in active_findings:
        sev = f["severity"]
        by_severity[sev] = by_severity.get(sev, 0) + 1

    return {
        "counts": counts,
        "active_total": len(active_findings),
        "by_severity": by_severity,
        "active_findings": active_findings,
    }


def run_presence_audit(
    client_ref: str,
    *,
    audit_type: str = "connected",
    domain_override: Optional[str] = None,
    today: Optional[date] = None,
    run_cwv_live: bool = True,
) -> dict[str, Any]:
    """
    Run a full AI Presence audit for one client and persist:
      1. `presence_audits` (running -> done | error)
      2. `presence_checks` (all applicable + NOT_APPLICABLE checks with evidence_snapshot)
      3. `presence_findings` (idempotent by (client_id, fingerprint) with OPEN/RESOLVED/REGRESSED)
    """
    sb = get_supabase()
    client = _resolve_client_row(sb, client_ref)
    client_id = str(client["id"])
    client_slug = client.get("client_id") or client.get("pixel_id") or client_id
    vertical = resolve_vertical(client)
    domain = resolve_domain(client, domain_override=domain_override)

    ref_date = today or datetime.now(timezone.utc).date()
    started_iso = datetime.now(timezone.utc).isoformat()

    audit_insert = (
        sb.table("presence_audits")
        .insert({
            "client_id": client_id,
            "vertical": vertical,
            "audit_type": audit_type,
            "status": "running",
            "audit_version": AUDIT_VERSION,
            "scoring_version": SCORING_VERSION,
            "checks_version": CHECKS_VERSION,
            "baseline_period_start": (ref_date - timedelta(days=28)).isoformat(),
            "baseline_period_end": (ref_date - timedelta(days=1)).isoformat(),
            "started_at": started_iso,
        })
        .execute()
    ).data
    audit_id = audit_insert[0]["id"]

    try:
        results = run_all_checks(
            sb,
            client,
            vertical=vertical,
            domain=domain,
            today=ref_date,
            run_cwv_live=run_cwv_live,
        )

        fetched_iso = datetime.now(timezone.utc).isoformat()
        check_run_ids: dict[str, str] = {}
        for r in results:
            if r.check_id == "geo.appearance" and "methodology_note" not in r.evidence_snapshot:
                r.evidence_snapshot["methodology_note"] = GEO_METHODOLOGY_NOTE
            row = (
                sb.table("presence_checks")
                .upsert(
                    {
                        "audit_id": audit_id,
                        "client_id": client_id,
                        "check_id": r.check_id,
                        "check_version": r.check_version,
                        "methodology_version": r.methodology_version,
                        "status": r.status,
                        "weight": r.weight,
                        "sample_coverage": r.sample_coverage,
                        "confidence": r.confidence,
                        "evidence_snapshot": r.evidence_snapshot,
                        "fetched_at": fetched_iso,
                    },
                    on_conflict="audit_id,check_id",
                )
                .execute()
            ).data
            check_run_ids[r.check_id] = row[0]["id"]

        anvisa_regulated = is_anvisa_regulated_client(client)
        if not anvisa_regulated:
            try:
                ob_rows = (
                    sb.table("client_onboarding")
                    .select("vertical")
                    .eq("client_id", client_id)
                    .limit(1)
                    .execute()
                ).data or []
                if ob_rows:
                    anvisa_regulated = is_anvisa_regulated_client(
                        client, onboarding_vertical=ob_rows[0].get("vertical")
                    )
            except Exception:
                pass

        finding_summary = reconcile_findings(
            sb,
            client_id=client_id,
            client_slug=client_slug,
            vertical=vertical,
            check_results=results,
            check_run_ids=check_run_ids,
            now_iso=fetched_iso,
            is_anvisa_regulated=anvisa_regulated,
        )

        scores = compute_scores(results)
        finished_iso = datetime.now(timezone.utc).isoformat()

        sb.table("presence_audits").update({
            "status": "done",
            "score_total": scores["score_total"],
            "score_ai": scores["score_ai"],
            "score_google": scores["score_google"],
            "score_seo": scores["score_seo"],
            "score_local": scores["score_local"],
            "score_measurement": scores["score_measurement"],
            "audit_coverage": scores["audit_coverage"],
            "confidence": scores["confidence"],
            "score_is_provisional": scores["score_is_provisional"],
            "finished_at": finished_iso,
        }).eq("id", audit_id).execute()

        logger.info(
            "noro_presence: audit done client=%s audit_id=%s score=%s coverage=%s active_findings=%d",
            client_slug,
            audit_id,
            scores["score_total"],
            scores["audit_coverage"],
            finding_summary["active_total"],
        )

        return {
            "audit_id": audit_id,
            "client_id": client_id,
            "client_slug": client_slug,
            "vertical": vertical,
            "domain": domain,
            "scores": scores,
            "checks": [
                {
                    "check_id": r.check_id,
                    "area": r.area,
                    "status": r.status,
                    "weight": r.weight,
                    "confidence": r.confidence,
                    "evidence": r.evidence_snapshot,
                }
                for r in results
            ],
            "findings": finding_summary,
        }

    except Exception as exc:
        logger.error("noro_presence: audit failed for %s: %s", client_slug, exc)
        sb.table("presence_audits").update({
            "status": "error",
            "finished_at": datetime.now(timezone.utc).isoformat(),
        }).eq("id", audit_id).execute()
        raise


def run_weekly_presence_audits() -> dict[str, Any]:
    """
    Scheduled overnight batch runner (Monday 04:15 BRT, tracked in `core_job_runs`).
    Processes only active clients explicitly enabled in `dataforseo_configs`
    (`is_enabled = true`) in small batches with light pacing.
    """
    sb = get_supabase()
    try:
        enabled_rows = (
            sb.table("dataforseo_configs")
            .select("client_id")
            .eq("is_enabled", True)
            .execute()
        ).data or []
        enabled_ids = {str(r["client_id"]) for r in enabled_rows if r.get("client_id")}
        if not enabled_ids:
            logger.info("noro_presence weekly: no enabled AI Presence clients, skipping scheduled run")
            return {"clients": 0, "rows": 0, "errors": []}

        all_active = (
            sb.table("clients")
            .select("id,client_id,pixel_id")
            .eq("is_active", True)
            .execute()
        ).data or []
        clients = [c for c in all_active if str(c.get("id")) in enabled_ids]
    except Exception as exc:
        logger.error("noro_presence weekly: failed to list enabled active clients: %s", exc)
        return {"clients": 0, "rows": 0, "error": f"{type(exc).__name__}: {exc}"}

    total_checks = 0
    errors: list[str] = []
    for idx in range(0, len(clients), _BATCH_SIZE):
        batch = clients[idx : idx + _BATCH_SIZE]
        for c in batch:
            slug = c.get("client_id") or c.get("pixel_id") or str(c["id"])
            try:
                out = run_presence_audit(str(c["id"]), run_cwv_live=True)
                total_checks += len(out.get("checks") or [])
            except Exception as exc:
                errors.append(f"{slug}: {type(exc).__name__}")
                logger.error("noro_presence weekly: failed for %s: %s", slug, exc)
            time.sleep(_INTER_CLIENT_SLEEP_SEC)

    return {"clients": len(clients), "rows": total_checks, "errors": errors}
