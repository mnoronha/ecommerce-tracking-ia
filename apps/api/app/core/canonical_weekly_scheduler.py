"""
Canonical Weekly H7 Scheduler.

Replaces legacy ``weekly_review`` when CANONICAL_WEEKLY_REVIEW_ENABLED=true.
For every active client: read the most recent core_metric_snapshots row for the
last closed Mon-Sun week, build an H7 artifact, store it via canonical CAS, and
transition to READY_FOR_REVIEW.

No publish.  No delivery.  No email.  No media writes.

Period rule:
    period_end   = last Sunday (UTC date)
    period_start = period_end - 6 days
    (Same definition as weekly_review.py; scheduler fires Mon 08:00 UTC.)

Failure isolation:
    One client's failure never aborts the loop.  Each client gets its own
    core_job_runs record (RUNNING → SUCCEEDED | FAILED).

Idempotency:
    The CAS store uses UUID5(client_id, 'weekly', period_start, period_end)
    as report_id.  Re-running the scheduler for the same week returns the
    existing record if the artifact hash matches; raises IMMUTABLE_VERSION_CONFLICT
    if the underlying snapshot changed (correct — version 1 is locked once written).

Rollback:
    Set CANONICAL_WEEKLY_REVIEW_ENABLED=false and redeploy.
    main.py will register weekly_review again; this module is never called.
"""
from __future__ import annotations

import calendar
import logging
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

_SCHEDULE_GRACE_HOURS = 2  # fire within this many hours after target_hour to cover brief downtime
from hashlib import sha256
from pathlib import Path
from typing import Optional

from .canonical_reports import CoreStore, Flags, ReportError, Reports
from .analysis_layer import (
    build_analysis_layer,
    build_hermes_handoff_from_artifact,
    check_quality_gate,
    compute_attribution_comparison,
    compute_quality_scores,
    detect_anomalies,
    build_wow,
    FLAG_CANONICAL_ANALYSIS,
)

logger = logging.getLogger(__name__)

_JOB_TYPE    = "canonical_weekly_review"
_ENGINE      = "H7"
# Automated scheduler transitions to READY_FOR_REVIEW; human approval is
# required for the APPROVED step.  The string must not appear in the
# HUMAN_ACTOR_REQUIRED blocked set ('hermes','hermes_service','platform_web',
# 'agency_admin','system','scheduler').
_ACTOR       = "canonical_weekly_review"
_ERROR_TRUNC = 2000


# ── Helpers ────────────────────────────────────────────────────────────────────

def _engine_version() -> str:
    """SHA-256 of this file — changes when scheduler logic changes."""
    return sha256(Path(__file__).read_bytes()).hexdigest()


def _last_completed_week() -> tuple[date, date]:
    """Most recently completed Mon-Sun week from today's UTC date."""
    today        = date.today()
    period_end   = today - timedelta(days=today.weekday() + 1)
    period_start = period_end - timedelta(days=6)
    return period_start, period_end


def _get_db():
    from ..database import get_supabase
    return get_supabase()


def _load_active_clients(sb) -> list[dict]:
    try:
        res = (
            sb.table("clients")
            .select("id, client_id, name, business_model")
            .eq("is_active", True)
            .execute()
        )
        return [c for c in (res.data or []) if c.get("client_id")]
    except Exception as exc:
        logger.error("canonical_weekly: client list failed: %s", exc)
        return []


def _load_opted_in_clients(sb) -> list[dict]:
    """Return opted-in clients with per-client weekly timing settings attached."""
    try:
        rows = (
            sb.table("core_report_delivery_settings")
            .select("client_id,weekly_day_of_week,weekly_hour,report_timezone")
            .eq("weekly_enabled", True)
            .execute()
        ).data or []
        timing = {r["client_id"]: r for r in rows}
    except Exception as exc:
        logger.error("canonical_weekly: delivery_settings query failed: %s", exc)
        return []
    return [
        {**c, **timing[c["client_id"]]}
        for c in _load_active_clients(sb)
        if c.get("client_id") in timing
    ]


# ── Artifact builder ───────────────────────────────────────────────────────────

_DEGRADED_STATES = frozenset({"ERROR", "ACCESS_MISSING", "PERMISSION_DENIED", "MISSING", "STALE"})


def _build_change_summary(sb, client_id: str, period_start: date, period_end: date) -> dict:
    from .change_digest import build_report_change_summary

    return build_report_change_summary(sb, client_id, period_start.isoformat(), period_end.isoformat())


def _fetch_prev_week_snapshot(sb, client_id: str, period_start: date) -> Optional[dict]:
    """Fetch the previous week's 7-day snapshot ([period_start - 7d, period_start - 1d])."""
    prev_start = period_start - timedelta(days=7)
    prev_end   = period_start - timedelta(days=1)
    try:
        res = (
            sb.table("core_metric_snapshots")
            .select("metrics, health")
            .eq("client_id", client_id)
            .eq("period_start", prev_start.isoformat())
            .eq("period_end", prev_end.isoformat())
            .order("computed_at", desc=True)
            .limit(1)
            .execute()
        )
        return res.data[0] if res.data else None
    except Exception as exc:
        logger.warning("canonical_weekly: prev snapshot failed %s/%s: %s", client_id, prev_end, exc)
        return None


def materialize_closed_week(
    client_id: str,
    period_start: date,
    period_end: date,
    *,
    include_campaigns: bool = True,
    sb=None,
) -> Optional[str]:
    """Ensure the exact closed Mon–Sun week snapshot and campaign_period evidence exist.

    Reuses the existing snapshot and campaign-period records when already materialized
    with data_validation == PASS. Otherwise invokes `run_pipeline` with
    `persist_campaign_rows=False` and `capture_campaign_period=include_campaigns` so
    legacy rolling `ad_campaigns` rows are never overwritten.
    """
    from .campaign_period import read as read_campaign_period
    from .pipeline import run_pipeline

    db = sb or _get_db()
    existing = None
    try:
        res = (
            db.table("core_metric_snapshots")
            .select("id, metrics, health")
            .eq("client_id", client_id)
            .eq("period_start", period_start.isoformat())
            .eq("period_end", period_end.isoformat())
            .order("computed_at", desc=True)
            .limit(1)
            .execute()
        )
        existing = res.data[0] if res.data else None
    except Exception as exc:
        logger.debug("canonical_weekly: existing snapshot check failed %s: %s", client_id, exc)

    if existing:
        snap_id = str(existing["id"])
        if not include_campaigns:
            return snap_id
        health = existing.get("health") or {}
        contracted = [
            ch for ch, src in (("meta", "meta_ads"), ("google", "google_ads"))
            if str(health.get(src) or "").upper() not in ("NOT_CONTRACTED", "NOT_APPLICABLE")
        ]
        if not contracted:
            return snap_id
        try:
            store = CoreStore(db)
            campaigns_ready = all(
                read_campaign_period(store, client_id, ch, period_start, period_end, snap_id).get("data_validation") == "PASS"
                for ch in contracted
            )
            if campaigns_ready:
                return snap_id
        except Exception:
            pass

    result = run_pipeline(
        client_id,
        period_start,
        period_end,
        view="live",
        persist_campaign_rows=False,
        capture_campaign_period=include_campaigns,
    )
    return result.snapshot_id if result else None


def _load_context(sb, client_id: str, period_start: date, period_end: date) -> dict:
    """Load operational context: targets, alerts, executed actions, manual changes.
    Never raises — missing context is logged and excluded from the dict."""
    ctx: dict = {}

    # Target truth
    try:
        res = (
            sb.table("core_client_truth")
            .select("target_truth")
            .eq("client_id", client_id)
            .order("valid_from", desc=True)
            .limit(1)
            .execute()
        )
        if res.data:
            tt = res.data[0].get("target_truth") or {}
            ctx["targets"] = {
                k: {"target": v.get("target"), "unit": v.get("unit")}
                for k, v in (tt if isinstance(tt, dict) else {}).items()
                if isinstance(v, dict) and "target" in v
            }
    except Exception as exc:
        logger.debug("canonical_weekly: target_truth failed %s: %s", client_id, exc)

    # Client UUID → needed for alerts + actions (which use UUID FK)
    client_uuid: Optional[str] = None
    try:
        res = (
            sb.table("clients")
            .select("id")
            .eq("client_id", client_id)
            .limit(1)
            .execute()
        )
        if res.data:
            client_uuid = str(res.data[0]["id"])
    except Exception as exc:
        logger.debug("canonical_weekly: client UUID lookup failed %s: %s", client_id, exc)

    if client_uuid:
        try:
            q = (
                sb.table("alerts")
                .select("severity, title, message, status, resolved_at")
                .eq("client_id", client_uuid)
                .eq("status", "OPEN")
            )
            if hasattr(q, "is_"):
                q = q.is_("resolved_at", "null")
            res = q.order("created_at", desc=False).limit(10).execute()
            ctx["active_alerts"] = [
                {"severity": r.get("severity"), "title": r.get("title"), "message": r.get("message")}
                for r in (res.data or [])
                if r.get("resolved_at") is None
                and str(r.get("status") or "OPEN").upper() in ("OPEN", "ACTIVE")
            ]
        except Exception as exc:
            logger.debug("canonical_weekly: alerts failed %s: %s", client_id, exc)

        try:
            from .actions_loader import load_executed_actions, load_open_recommendations, load_manual_changes
            ctx["executed_actions"]     = load_executed_actions(sb, client_uuid, period_start, period_end)
            ctx["open_recommendations"] = load_open_recommendations(sb, client_uuid)
            ctx["manual_changes"]       = load_manual_changes(sb, client_id, period_start, period_end)
        except Exception as exc:
            logger.debug("canonical_weekly: actions/changes failed %s: %s", client_id, exc)

    return ctx


def _load_weekly_value(sb, client_id: str, period_start: date, period_end: date) -> dict | None:
    """Only attach curated evidence when the exact client explicitly opts in."""
    try:
        settings_rows = (
            sb.table("client_weekly_value_settings").select("enabled")
            .eq("client_id", client_id).limit(1).execute()
        ).data or []
        if not settings_rows or settings_rows[0].get("enabled") is not True:
            return None
        inputs = (
            sb.table("weekly_value_inputs").select("block")
            .eq("client_id", client_id)
            .eq("period_start", period_start.isoformat())
            .eq("period_end", period_end.isoformat())
            .limit(1).execute()
        ).data or []
        block = inputs[0].get("block") if inputs else None
        if isinstance(block, dict) and block:
            return block
        from .opportunity_results import build_weekly_value_from_results

        return build_weekly_value_from_results(sb, client_id, period_start, period_end)
    except Exception as exc:
        logger.warning("canonical_weekly: value block unavailable (%s)", type(exc).__name__)
        return None


def _build_artifact(client_id: str, period_start: date, period_end: date, sb, version: int = 1) -> dict:
    """
    Build an H7 canonical artifact from core_metric_snapshots.
    Absence of data is represented explicitly — never converted to zero.
    """
    try:
        snap_res = (
            sb.table("core_metric_snapshots")
            .select("metrics, health, id")
            .eq("client_id", client_id)
            .eq("period_start", period_start.isoformat())
            .eq("period_end", period_end.isoformat())
            .order("computed_at", desc=True)
            .limit(1)
            .execute()
        )
        snapshot = snap_res.data[0] if snap_res.data else None
    except Exception as exc:
        logger.warning("canonical_weekly: snapshot load failed %s/%s: %s", client_id, period_end, exc)
        snapshot = None

    metrics_raw   = (snapshot or {}).get("metrics") or []
    source_health = (snapshot or {}).get("health")  or {}
    snapshot_id   = str(snapshot["id"]) if snapshot else None

    if isinstance(metrics_raw, dict):
        metrics_raw = list(metrics_raw.values())
    metrics_dict = {
        m["metric_key"]: m
        for m in metrics_raw
        if isinstance(m, dict) and "metric_key" in m
    }

    # Facts: only metrics with a real value (null-absent never becomes 0)
    facts = [
        {
            "metric_key":           k,
            "value":                v["value"],
            "value_status":         v.get("value_status", "UNKNOWN"),
            "certification_status": "PROVISIONAL",
            "unit":                 v.get("unit"),
        }
        for k, v in metrics_dict.items()
        if v.get("value") is not None
    ]

    # Campaign performance: exact-period canonical campaign evidence linked to snapshot_id
    from .campaign_period import read as read_campaign_period, missing as missing_campaign_period
    camp_store = CoreStore(sb)
    campaign_performance: dict = {}
    for platform in ("meta", "google"):
        try:
            campaign_performance[platform] = read_campaign_period(
                camp_store, client_id, platform, period_start, period_end, snapshot_id
            )
        except Exception:
            campaign_performance[platform] = missing_campaign_period(
                client_id, platform, period_start, period_end, snapshot_id,
                "CANONICAL_CAMPAIGN_READ_UNAVAILABLE",
            )

    # Channels: per-channel spend + conversion + source health
    channels: dict = {}
    for ch_alias, ch_src in (("meta", "meta_ads"), ("google", "google_ads")):
        sm    = metrics_dict.get(f"{ch_alias}_spend", {})
        cm    = metrics_dict.get(f"{ch_alias}_conversions", {})
        state = source_health.get(ch_src, "NOT_FOUND")
        if sm.get("value") is not None or state not in ("NOT_FOUND", "NOT_CONTRACTED"):
            channels[ch_alias] = {
                "spend":        sm.get("value"),
                "conversions":  cm.get("value"),
                "source_state": state,
            }

    source_state = [
        {"source_system": k, "source_state": v}
        for k, v in source_health.items()
    ]

    # Business truth: always a non-empty string
    rev  = metrics_dict.get("revenue_business", {})
    spnd = metrics_dict.get("total_spend", {})
    if rev.get("value") and spnd.get("value") and spnd["value"] > 0:
        business_truth = (
            f"{client_id} {period_start} to {period_end}. "
            f"Revenue R${rev['value']:,.2f}, spend R${spnd['value']:,.2f}. PROVISIONAL."
        )
    elif facts:
        business_truth = f"{client_id} {period_start} to {period_end}. {len(facts)} metrics available."
    elif snapshot:
        business_truth = (
            f"{client_id}: snapshot found, no metric values for {period_start} to {period_end}."
        )
    else:
        business_truth = (
            f"{client_id}: no snapshot for {period_start} to {period_end}. "
            "Source may be STALE or NOT_CONTRACTED."
        )

    # Change Digest — built before limitations so failures surface there
    change_summary = _build_change_summary(sb, client_id, period_start, period_end)

    # Limitations: explicit, not swallowed
    limitations = [
        "CORE_SCHEDULER_DIRECT: artifact built from core_metric_snapshots"
    ]
    if not snapshot:
        limitations.append("snapshot_not_found: pipeline may not have run for this period")
    for src, state in source_health.items():
        if state in _DEGRADED_STATES:
            limitations.append(f"{src}: {state}")
    for platform, cs in change_summary.items():
        if cs.get("error"):
            limitations.append(f"change_digest_{platform}: {cs['error']}")

    degraded       = any(v in _DEGRADED_STATES for v in source_health.values())
    content_status = "PARTIAL" if (not snapshot or degraded) else "READY_FOR_REVIEW"

    now_utc = datetime.now(timezone.utc).isoformat()
    ev      = _engine_version()

    # Hermes weekly brief — compact block, max 5 changes, no technical payload
    hermes_brief_items: list[str] = []
    for platform, cs in change_summary.items():
        for item in (cs.get("main_changes") or [])[:3]:
            hermes_brief_items.append(f"[{platform.upper()}] {item}")
    hermes_brief = {
        "title": "ALTERACOES RELEVANTES DA SEMANA",
        "items": hermes_brief_items[:5],
        "note":  "Baseado no Change Digest — apenas mudancas de impacto high/medium",
    }

    # Context manifest: operational context for analysis layer
    context = _load_context(sb, client_id, period_start, period_end)
    context_with_campaigns = {**context, "campaign_performance": campaign_performance}
    attribution_comparison = compute_attribution_comparison(metrics_dict)
    context_manifest = {
        "targets_loaded":        bool(context.get("targets")),
        "targets":               context.get("targets") or {},
        "alerts_count":          len(context.get("active_alerts") or []),
        "executed_actions_count": len(context.get("executed_actions") or []),
        "open_recommendations_count": len(context.get("open_recommendations") or []),
        "manual_changes_count":  len(context.get("manual_changes") or []),
        "attribution_comparison": attribution_comparison,
    }

    weekly_value = _load_weekly_value(sb, client_id, period_start, period_end)
    if weekly_value is not None:
        context_manifest["weekly_value"] = weekly_value

    # Analysis layer (Claude) — gated by CANONICAL_ANALYSIS_ENABLED (default: true)
    prev_snapshot = _fetch_prev_week_snapshot(sb, client_id, period_start)
    anomalies     = detect_anomalies(metrics_dict, channels)
    analysis_layer = build_analysis_layer(
        client_id      = client_id,
        period_start   = str(period_start),
        period_end     = str(period_end),
        metrics_dict   = metrics_dict,
        channels       = channels,
        business_truth = business_truth,
        change_summary = change_summary,
        limitations    = limitations,
        prev_snapshot  = prev_snapshot,
        context        = context_with_campaigns,
        period_type    = "weekly",
    )
    if analysis_layer.get("status") not in ("ANALYSIS_COMPLETE", "ANALYSIS_DISABLED"):
        limitations.append(f"analysis_layer: {analysis_layer.get('reason', 'UNAVAILABLE')}")

    # Promoted recommendations: use analysis layer when available, else empty list
    analysis_recs = []
    if analysis_layer.get("status") == "ANALYSIS_COMPLETE":
        analysis_recs = analysis_layer.get("recommendations") or []

    content = {
        "client_id":                client_id,
        "analysis_period":          {"start": str(period_start), "end": str(period_end)},
        "schema_version":           "h7.4-core-scheduler",
        "canonical_business_model": "ecommerce",
        "review_model":             "ECOMMERCE",
        "timezone":                 "America/Sao_Paulo",
        "origin":                   "CANONICAL_WEEKLY_SCHEDULER",
        "core_writes":              False,
        "platform_writes":          False,
        "facts":                    facts,
        "channels":                 channels,
        "campaign_performance":     campaign_performance,
        "source_snapshot_id":       snapshot_id,
        "attribution_comparison":   attribution_comparison,
        "targets":                  context.get("targets") or {},
        "business_truth":           business_truth,
        "change_summary":           change_summary,
        "manual_media_changes":     context.get("manual_changes") or [],
        "hermes_weekly_brief":      hermes_brief,
        "anomalies_detected":       anomalies,
        "analysis_layer":           analysis_layer,
        "context_manifest":         context_manifest,
        "observations":             source_state,
        "hypotheses":               [],
        "recommendations":          analysis_recs,
        "limitations":              limitations,
        "status":                   content_status,
    }

    # Compute quality scores for this artifact
    quality_scores = compute_quality_scores(content)

    cert = [
        {
            "window":                 "analysis",
            "metric_key":             k,
            "certification_status":   "PROVISIONAL",
            "value_status":           v.get("value_status", "UNKNOWN"),
        }
        for k, v in metrics_dict.items()
    ]

    return {
        "client_id":            client_id,
        "canonical_engine":     _ENGINE,
        "engine_version":       ev,
        "version":              version,
        "period_start":         str(period_start),
        "period_end":           str(period_end),
        "generated_at":         now_utc,
        "source_state":         source_state,
        "certification_status": cert,
        "review_status":        "READY" if facts else "PARTIAL",
        "quality_scores":       quality_scores,
        "content":              content,
        # Omit a generation-time timestamp from evidence_refs so the artifact
        # hash is stable across re-runs for the same snapshot (idempotency).
        "evidence_refs":        [
            {
                "source":        "core_metric_snapshots",
                "client_id":     client_id,
                "period_end":    str(period_end),
                "metric_count":  len(metrics_dict),
                "snapshot_id":   snapshot_id,
            }
        ],
    }


# ── Job tracking ───────────────────────────────────────────────────────────────

def _insert_running_job(sb, client_id: str, period_end: date) -> Optional[str]:
    run_key = f"{_JOB_TYPE}:{client_id}:{period_end.isoformat()}"
    job_id  = str(uuid.uuid4())
    try:
        res = sb.table("core_job_runs").insert({
            "id":         job_id,
            "job_type":   _JOB_TYPE,
            "run_key":    run_key,
            "status":     "RUNNING",
            "attempt":    1,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }).execute()
        return res.data[0]["id"] if res.data else job_id
    except Exception as exc:
        logger.warning("canonical_weekly: job insert failed %s: %s", client_id, exc)
        return None


def _finish_job(sb, job_id: Optional[str], status: str, error: Optional[str] = None) -> None:
    if not job_id:
        return
    try:
        payload: dict = {
            "status":      status,
            "finished_at": datetime.now(timezone.utc).isoformat(),
        }
        if error:
            payload["error"] = error[:_ERROR_TRUNC]
        sb.table("core_job_runs").update(payload).eq("id", job_id).execute()
    except Exception as exc:
        logger.warning("canonical_weekly: job finish failed %s: %s", job_id, exc)


# ── Public entrypoints ─────────────────────────────────────────────────────────

def run_canonical_weekly_for_client(
    client_id: str,
    period_start: date,
    period_end: date,
    sb=None,
    _store_override=None,   # injected in tests to avoid real DB for CAS
    version: int = 1,
) -> dict:
    """
    Generate H7 canonical record for one client, transition to READY_FOR_REVIEW.
    Returns {"client_id", "status", "report_id"?, "error"?, "violations"?}.

    Idempotent for same data. If CANONICAL_ANALYSIS_ENABLED=true and Claude output
    differs on retry (non-determinism), returns IMMUTABLE_VERSION_CONFLICT_SKIPPED
    with the existing record — v1 is locked once written.

    Quality gate: when CANONICAL_ANALYSIS_ENABLED=true, report stays DRAFT
    and job succeeds if analysis fields are incomplete.
    """
    if sb is None:
        sb = _get_db()

    analysis_enabled = os.getenv(FLAG_CANONICAL_ANALYSIS, "true").strip().lower() == "true"
    store   = _store_override if _store_override is not None else CoreStore(sb)
    reports = Reports(store)

    job_id = _insert_running_job(sb, client_id, period_end)
    try:
        # Ensure exact-period weekly snapshot + campaign_period evidence exist before
        # building the H7 artifact (non-fatal when provider read is unavailable).
        if _store_override is None:
            try:
                materialize_closed_week(
                    client_id, period_start, period_end, include_campaigns=True, sb=sb
                )
            except Exception as mat_exc:
                logger.warning(
                    "canonical_weekly: materialize_closed_week skipped/failed for %s (%s→%s): %s",
                    client_id, period_start, period_end, mat_exc,
                )

        artifact = _build_artifact(client_id, period_start, period_end, sb, version=version)
        if _store_override is not None:
            snap_id = (artifact.get("content") or {}).get("source_snapshot_id")
            if snap_id:
                from .campaign_period import read as read_campaign_period
                cp = (artifact.get("content") or {}).setdefault("campaign_performance", {})
                for platform in ("meta", "google"):
                    if not (isinstance(cp.get(platform), dict) and cp[platform].get("rows")):
                        try:
                            cand = read_campaign_period(
                                _store_override, client_id, platform, period_start, period_end, snap_id
                            )
                            if cand.get("rows") or platform not in cp:
                                cp[platform] = cand
                        except Exception:
                            pass
        try:
            doc = reports.generate(artifact)
        except ReportError as exc:
            if "IMMUTABLE_VERSION_CONFLICT" in str(exc) and analysis_enabled:
                # Analysis is non-deterministic; v already locked — return existing.
                import json as _json, uuid as _uuid
                rid = str(_uuid.uuid5(
                    _uuid.NAMESPACE_URL,
                    _json.dumps([client_id, "weekly", str(period_start), str(period_end)]),
                ))
                existing = store.get(f"report:{rid}:v{version}")
                if existing:
                    doc_ex = existing["document"]
                    _finish_job(sb, job_id, "SUCCEEDED")
                    logger.info(
                        "canonical_weekly: %s v%d already locked — returning existing %s",
                        client_id, version, doc_ex.get("status"),
                    )
                    return {
                        "client_id": client_id,
                        "status":    "IMMUTABLE_VERSION_CONFLICT_SKIPPED",
                        "report_id": doc_ex.get("report_id"),
                    }
            raise

        if doc["status"] == "DRAFT":
            analysis_status = doc.get("content", {}).get("analysis_layer", {}).get("status")

            # Async Hermes handoff: write contract and return, do not transition yet.
            if analysis_status == "WAITING_FOR_HERMES_ANALYSIS":
                analysis_request_id = str(uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"analysis-request:{doc['report_id']}:v{version}",
                ))
                handoff_context = _load_context(sb, client_id, period_start, period_end)
                handoff = build_hermes_handoff_from_artifact(
                    analysis_request_id=analysis_request_id,
                    report_id=doc["report_id"],
                    report_version=version,
                    artifact=doc,
                    period_type="weekly",
                    context=handoff_context,
                )
                reports.write_analysis_request(analysis_request_id, handoff)
                _finish_job(sb, job_id, "SUCCEEDED")
                logger.info(
                    "canonical_weekly: %s v%d → WAITING_FOR_HERMES_ANALYSIS (request=%s)",
                    client_id, version, analysis_request_id,
                )
                return {
                    "client_id":           client_id,
                    "status":              "WAITING_FOR_HERMES_ANALYSIS",
                    "report_id":           doc["report_id"],
                    "analysis_request_id": analysis_request_id,
                }

            # Quality gate: only transition when analysis is complete.
            gate_passes, violations = check_quality_gate(
                doc.get("content", {}), analysis_enabled=analysis_enabled
            )
            if not gate_passes:
                _finish_job(sb, job_id, "SUCCEEDED")
                logger.warning(
                    "canonical_weekly: %s v%d quality gate FAIL — left as DRAFT: %s",
                    client_id, version, violations,
                )
                return {
                    "client_id":  client_id,
                    "status":     "DRAFT_QUALITY_GATE_FAILED",
                    "report_id":  doc["report_id"],
                    "violations": violations,
                }

            at  = datetime.now(timezone.utc).isoformat()
            doc = reports.transition(
                doc["report_id"], version, "READY_FOR_REVIEW",
                actor=_ACTOR, at=at, expected_hash=doc["artifact_hash"],
            )

        _finish_job(sb, job_id, "SUCCEEDED")
        logger.info(
            "canonical_weekly: %s %s v%d → %s (report_id=%s)",
            client_id, period_end, version, doc["status"], doc["report_id"],
        )
        return {
            "client_id": client_id,
            "status":    doc["status"],
            "report_id": doc["report_id"],
        }

    except Exception as exc:
        error = str(exc)[:_ERROR_TRUNC]
        _finish_job(sb, job_id, "FAILED", error)
        logger.error("canonical_weekly: %s v%d failed: %s", client_id, version, exc)
        return {"client_id": client_id, "status": "FAILED", "error": error}


def run_canonical_weekly_all_clients() -> None:
    """
    Scheduler entry point — hourly interval, fires per client based on weekly_day_of_week+weekly_hour in their timezone.
    Loads active clients from DB, runs H7 generation for the last closed week.
    Per-client failure is isolated; does not abort the remaining clients.
    """
    flags = Flags.environment()
    if not flags.CANONICAL_WEEKLY_REVIEW_ENABLED:
        logger.info("canonical_weekly: CANONICAL_WEEKLY_REVIEW_ENABLED=false — skipping run")
        return

    period_start, period_end = _last_completed_week()
    sb      = _get_db()
    clients = _load_opted_in_clients(sb)

    logger.info(
        "canonical_weekly: checking %d opted-in clients — period %s to %s",
        len(clients), period_start, period_end,
    )

    results: list[dict] = []
    for c in clients:
        cid         = c["client_id"]
        tz_name     = c.get("report_timezone") or "America/Sao_Paulo"
        target_dow  = c.get("weekly_day_of_week", 0)
        target_hour = c.get("weekly_hour", 8)
        try:
            now_local = datetime.now(ZoneInfo(tz_name))
        except Exception:
            now_local = datetime.now(timezone.utc)
        in_window = (
            now_local.weekday() == target_dow
            and target_hour <= now_local.hour < min(target_hour + _SCHEDULE_GRACE_HOURS, 24)
        )
        if not in_window:
            logger.debug(
                "canonical_weekly: %s — not scheduled (tz=%s dow=%d h=%d, now dow=%d h=%d)",
                cid, tz_name, target_dow, target_hour, now_local.weekday(), now_local.hour,
            )
            results.append({"client_id": cid, "status": "SKIPPED_NOT_SCHEDULED"})
            continue
        try:
            result = run_canonical_weekly_for_client(cid, period_start, period_end, sb=sb)
            results.append(result)
        except Exception as exc:
            logger.error("canonical_weekly: unexpected error for %s: %s", cid, exc)
            results.append({"client_id": cid, "status": "FAILED", "error": str(exc)[:200]})

    ok_count     = sum(1 for r in results if r.get("status") == "READY_FOR_REVIEW")
    failed_count = sum(1 for r in results if r.get("status") == "FAILED")
    logger.info(
        "canonical_weekly: done — %d READY_FOR_REVIEW, %d FAILED, %d total",
        ok_count, failed_count, len(results),
    )
