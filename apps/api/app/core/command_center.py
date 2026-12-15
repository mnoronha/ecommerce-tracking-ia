"""Internal Command Center (agency-only, flag-gated).

Aggregates per-client operational state from canonical Core tables:
  1. Action Queue (`internal_action_queue`: OP-01, OP-02, AI Presence findings)
     ordered deterministically by estimated BRL impact (descending), then severity.
  2. Data Health (`core_data_sources` summary + per-source state).
  3. Revenue v2 & MER online / total (`core_daily_reconciliation`).
  4. Tracking Status (7d GA4 capture rate, pixel events, GA4 server-side dispatch,
     webhooks rejected, and active TR-01 / RV-01 alerts).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from ..database import get_supabase, paginate_query
from ..services.client_memory import list_memory
from .collectors.business import MER_ONLINE_INCLUDES_PHYSICAL_NOTE, REVENUE_DEFINITION_NOTE_V2
from .economics import apply_margin_to_op02, get_client_economics

logger = logging.getLogger(__name__)

COMMAND_CENTER_FLAG = "command_center_enabled"
VALID_ACTION_STATES = frozenset({"PENDING_REVIEW", "APPROVED", "DISMISSED", "DONE"})

_SEVERITY_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
_STATE_RANK = {"PENDING_REVIEW": 0, "APPROVED": 1, "DONE": 2, "DISMISSED": 3}


def is_command_center_enabled(client_truth: Optional[dict]) -> bool:
    """Return True ONLY when `core_client_truth.client_truth.command_center_enabled` is True."""
    if not isinstance(client_truth, dict):
        return False
    return client_truth.get(COMMAND_CENTER_FLAG) is True


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def normalize_action_queue_item(
    row: dict[str, Any],
    *,
    avg_margin_pct: Optional[float] = None,
) -> dict[str, Any]:
    """Normalize an `internal_action_queue` row for impact-ordered Command Center display."""
    subject_type = str(row.get("subject_type") or "")
    subject_id = str(row.get("subject_id") or "")
    action_key = str(row.get("action_key") or "")
    state = str(row.get("state") or "PENDING_REVIEW").upper()
    evidence = dict(row.get("evidence")) if isinstance(row.get("evidence"), dict) else {}

    rules: list[str] = []
    title = subject_id
    recommendation: Optional[str] = None
    owner: Optional[str] = None
    severity = "MEDIUM"
    impact_brl: Optional[float] = None
    regulatory_review = bool(evidence.get("regulatory_review"))

    if subject_type == "presence_finding":
        rules = ["AI_PRESENCE"]
        title = str(evidence.get("summary") or subject_id)
        recommendation = evidence.get("recommendation")
        owner = evidence.get("owner")
        sev_raw = str(evidence.get("severity") or "MEDIUM").upper()
        severity = sev_raw if sev_raw in _SEVERITY_RANK else "MEDIUM"
    else:
        rules_dict = dict(evidence.get("rules")) if isinstance(evidence.get("rules"), dict) else {}
        impact_sum = 0.0
        has_impact = False

        if "OP-01" in rules_dict and isinstance(rules_dict["OP-01"], dict):
            op1 = rules_dict["OP-01"]
            rules.append("OP-01")
            if op1.get("produto"):
                title = str(op1["produto"])
            imp1 = _safe_float(op1.get("estimativa_mensal"))
            if imp1 is None:
                wasted = _safe_float(op1.get("gasto_em_variante_esgotada"))
                if wasted is not None:
                    imp1 = round(wasted * 4.0, 2)
            if imp1 is not None and imp1 > 0:
                impact_sum += imp1
                has_impact = True

        if "OP-02" in rules_dict and isinstance(rules_dict["OP-02"], dict):
            op2 = apply_margin_to_op02(rules_dict["OP-02"], avg_margin_pct)
            rules_dict["OP-02"] = op2
            evidence["rules"] = rules_dict
            rules.append("OP-02")
            if op2.get("product_title") and title == subject_id:
                title = str(op2["product_title"])
            imp2 = _safe_float(op2.get("estimated_impact_brl"))
            if imp2 is None:
                imp2 = _safe_float(op2.get("spend_brl"))
            if imp2 is not None and imp2 > 0:
                impact_sum += imp2
                has_impact = True

        if "OP-05" in rules_dict and isinstance(rules_dict["OP-05"], dict):
            op5 = rules_dict["OP-05"]
            rules.append("OP-05")
            if op5.get("title") and title == subject_id:
                title = str(op5["title"])
            if not recommendation and op5.get("recommendation"):
                recommendation = str(op5["recommendation"])
            imp5 = _safe_float(op5.get("estimated_impact_brl"))
            if imp5 is not None and imp5 > 0:
                impact_sum += imp5
                has_impact = True

        if "FEED-GTIN" in rules_dict and isinstance(rules_dict["FEED-GTIN"], dict):
            fg = rules_dict["FEED-GTIN"]
            rules.append("FEED-GTIN")
            if fg.get("title") and title == subject_id:
                title = str(fg["title"])
            if not recommendation and fg.get("recommendation"):
                recommendation = str(fg["recommendation"])

        if not rules:
            rules = [subject_type.upper() or "OPPORTUNITY"]

        impact_brl = round(impact_sum, 2) if has_impact else None
        if impact_brl is not None and impact_brl >= 300.0:
            severity = "HIGH"
        elif impact_brl is not None and impact_brl >= 100.0:
            severity = "MEDIUM"
        else:
            severity = "LOW"
        owner = "NOROLABS_MEDIA"

    return {
        "action_key": action_key,
        "subject_type": subject_type,
        "subject_id": subject_id,
        "state": state,
        "rules": rules,
        "title": title,
        "recommendation": recommendation,
        "owner": owner,
        "severity": severity,
        "impact_brl": impact_brl,
        "regulatory_review": regulatory_review,
        "created_at": row.get("created_at"),
        "evidence": evidence,
    }


def _memory_matches_item(mem: dict[str, Any], item: dict[str, Any], client_id: str) -> bool:
    scope = str(mem.get("scope") or "").strip().lower()
    key = str(mem.get("scope_key") or "").strip().lower()
    if scope == "account":
        return not key or key == client_id.lower()
    if not key:
        return False

    rules_lower = {str(r).strip().lower() for r in (item.get("rules") or [])}
    action_key_lower = str(item.get("action_key") or "").lower()
    subject_lower = str(item.get("subject_id") or "").lower()
    title_lower = str(item.get("title") or "").lower()
    rec_lower = str(item.get("recommendation") or "").lower()

    if scope == "rule":
        return key in rules_lower or key == action_key_lower
    if scope == "product":
        return key == subject_lower or key == action_key_lower or key in title_lower
    if scope in ("campaign", "category"):
        return key in subject_lower or key in title_lower or key in rec_lower
    return False


def apply_client_memory_to_queue(
    items: list[dict[str, Any]],
    memory_rows: list[dict[str, Any]],
    *,
    client_id: str = "",
) -> list[dict[str, Any]]:
    """Attach `client_memory` suppression and priority context to action queue items."""
    out: list[dict[str, Any]] = []
    for item in items:
        copy = dict(item)
        suppressed_by: list[dict[str, Any]] = []
        context_hits: list[dict[str, Any]] = []
        priority_boost = False

        for mem in memory_rows:
            if not _memory_matches_item(mem, copy, client_id):
                continue
            mtype = str(mem.get("type") or "").strip().lower()
            mscope = str(mem.get("scope") or "").strip().lower()
            summary = {
                "id": mem.get("id"),
                "type": mtype,
                "scope": mscope,
                "scope_key": mem.get("scope_key"),
                "text": mem.get("text"),
                "reason": mem.get("reason"),
                "valid_until": mem.get("valid_until"),
            }
            if mtype == "restriction":
                suppressed_by.append(summary)
            else:
                context_hits.append(summary)
                if mtype in ("decision", "seasonality") and mscope != "account":
                    priority_boost = True

        copy["memory_suppressed"] = bool(suppressed_by)
        copy["suppressed_by"] = suppressed_by
        copy["memory_prioritized"] = bool(priority_boost and not suppressed_by)
        copy["memory_context"] = context_hits
        out.append(copy)
    return out


def sort_action_queue(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort queue: unsuppressed first, active states, memory-prioritized, highest BRL impact, severity."""
    return sorted(
        items,
        key=lambda it: (
            1 if it.get("memory_suppressed") else 0,
            _STATE_RANK.get(str(it.get("state") or "PENDING_REVIEW"), 9),
            0 if it.get("memory_prioritized") else 1,
            0 if it.get("impact_brl") is not None else 1,
            -(float(it["impact_brl"]) if it.get("impact_brl") is not None else 0.0),
            _SEVERITY_RANK.get(str(it.get("severity") or "MEDIUM"), 9),
            str(it.get("action_key") or ""),
        ),
    )


def _summarize_reconciliation_scope(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {
            "available": False,
            "days": 0,
            "orders_count": None,
            "net_merchandise_revenue_v2": None,
            "legacy_revenue_v1": None,
            "ad_spend_total": None,
            "mer_v2": None,
            "mer_v1": None,
            "partially_paid_orders_count": 0,
            "partially_paid_amount": 0.0,
        }
    rev_v2 = round(sum(float(r.get("net_merchandise_revenue_v2") or 0.0) for r in rows), 2)
    rev_v1 = round(sum(float(r.get("legacy_revenue_v1") or 0.0) for r in rows), 2)
    spend = round(sum(float(r.get("ad_spend_total") or 0.0) for r in rows), 2)
    orders = sum(int(r.get("orders_count") or 0) for r in rows)
    partial_cnt = sum(
        int((r.get("notes") or {}).get("partially_paid_orders_count") or 0)
        for r in rows
        if isinstance(r.get("notes"), dict)
    )
    partial_amt = round(
        sum(
            float((r.get("notes") or {}).get("partially_paid_amount") or 0.0)
            for r in rows
            if isinstance(r.get("notes"), dict)
        ),
        2,
    )
    return {
        "available": True,
        "days": len(rows),
        "orders_count": orders,
        "net_merchandise_revenue_v2": rev_v2,
        "legacy_revenue_v1": rev_v1,
        "ad_spend_total": spend,
        "mer_v2": round(rev_v2 / spend, 4) if spend > 0 else None,
        "mer_v1": round(rev_v1 / spend, 4) if spend > 0 else None,
        "partially_paid_orders_count": partial_cnt,
        "partially_paid_amount": partial_amt,
    }


def _build_tracking_status(
    online_rows_7d: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    open_tracking_alerts: int,
) -> dict[str, Any]:
    if not online_rows_7d and not sources:
        return {
            "status": "NO_DATA",
            "orders_7d": None,
            "ga4_purchases_7d": None,
            "pixel_purchases_7d": None,
            "capture_rate_7d": None,
            "ga4_dispatch_sent_7d": 0,
            "ga4_dispatch_failed_7d": 0,
            "lgpd_no_consent_7d": 0,
            "webhooks_received_7d": 0,
            "webhooks_rejected_7d": 0,
            "webhooks_rejected_pct": None,
            "open_tracking_alerts": open_tracking_alerts,
            "reason": "sem_dados_reconciliacao_7d",
        }

    orders_7d = sum(int(r.get("orders_count") or 0) for r in online_rows_7d)
    ga4_rows = [r for r in online_rows_7d if r.get("ga4_purchases") is not None]
    ga4_purch_7d = sum(int(r.get("ga4_purchases") or 0) for r in ga4_rows) if ga4_rows else None
    pix_rows = [r for r in online_rows_7d if r.get("pixel_purchase_events") is not None]
    pix_purch_7d = sum(int(r.get("pixel_purchase_events") or 0) for r in pix_rows) if pix_rows else None

    ss_sent = sum(int(r.get("ga4_dispatch_sent") or 0) for r in online_rows_7d)
    ss_failed = sum(int(r.get("ga4_dispatch_failed") or 0) for r in online_rows_7d)
    wh_recv = sum(int(r.get("webhooks_received") or 0) for r in online_rows_7d)
    wh_rej = sum(int(r.get("webhooks_rejected") or 0) for r in online_rows_7d)
    no_consent = sum(
        int((r.get("notes") or {}).get("ga4_dispatch_no_consent") or 0)
        for r in online_rows_7d
        if isinstance(r.get("notes"), dict)
    )

    cap_rate: Optional[float] = None
    if ga4_purch_7d is not None and orders_7d > 0:
        eligible = max(1, orders_7d - no_consent)
        cap_rate = round(ga4_purch_7d / eligible, 4)

    wh_rej_pct = round(wh_rej / wh_recv * 100.0, 2) if wh_recv > 0 else None

    pix_health = next(
        (str(s.get("health_state") or "").upper() for s in sources if s.get("source_system") == "pixel"),
        None,
    )
    ga4_health = next(
        (str(s.get("health_state") or "").upper() for s in sources if s.get("source_system") == "ga4"),
        None,
    )

    status = "HEALTHY"
    if not online_rows_7d:
        status = "NO_DATA"
    elif (
        open_tracking_alerts > 0
        or (wh_rej_pct is not None and wh_rej_pct > 5.0 and wh_recv >= 20)
        or (cap_rate is not None and cap_rate < 0.50 and orders_7d >= 10)
        or ga4_health == "FAILED"
    ):
        status = "DEGRADED"
    elif (
        (cap_rate is not None and (cap_rate < 0.70 or cap_rate > 1.25) and orders_7d >= 10)
        or ss_failed > 0
        or pix_health in ("FAILED", "DELAYED")
    ):
        status = "ATTENTION"

    return {
        "status": status,
        "orders_7d": orders_7d if online_rows_7d else None,
        "ga4_purchases_7d": ga4_purch_7d,
        "pixel_purchases_7d": pix_purch_7d,
        "capture_rate_7d": cap_rate,
        "ga4_dispatch_sent_7d": ss_sent,
        "ga4_dispatch_failed_7d": ss_failed,
        "lgpd_no_consent_7d": no_consent,
        "webhooks_received_7d": wh_recv,
        "webhooks_rejected_7d": wh_rej,
        "webhooks_rejected_pct": wh_rej_pct,
        "open_tracking_alerts": open_tracking_alerts,
        "pixel_health_state": pix_health,
        "ga4_health_state": ga4_health,
    }


def load_command_center_view(
    client_uuid: str,
    client_id: str,
    *,
    days: int = 30,
    client_truth: Optional[dict[str, Any]] = None,
    sb=None,
) -> dict[str, Any]:
    """Assemble internal Command Center payload for one client."""
    db = sb or get_supabase()
    economics = get_client_economics(client_truth)
    avg_margin_pct = economics["avg_margin_pct"]
    n = max(1, min(int(days), 90))
    today = datetime.now(timezone.utc).date()
    start_date = (today - timedelta(days=n)).isoformat()
    start_7d = (today - timedelta(days=7)).isoformat()

    # 1. Data Health (`core_data_sources`)
    sources = paginate_query(
        lambda: (
            db.table("core_data_sources")
            .select(
                "source_system, source_key, source_state, health_state, sla_hours, "
                "completeness_30d, missing_days_30d, last_data_at, last_attempt_at, last_error"
            )
            .eq("client_id", client_id)
            .order("source_system")
        ),
        order_by=None,
    )
    health_counts: dict[str, int] = {
        "HEALTHY": 0,
        "DELAYED": 0,
        "PARTIAL": 0,
        "FAILED": 0,
        "UNCONFIGURED": 0,
        "NOT_APPLICABLE": 0,
    }
    for s in sources:
        hs = str(s.get("health_state") or "UNCONFIGURED").upper()
        health_counts[hs] = health_counts.get(hs, 0) + 1

    overall_data_health = "NO_DATA"
    if sources:
        if health_counts["FAILED"] > 0:
            overall_data_health = "DEGRADED"
        elif health_counts["DELAYED"] > 0 or health_counts["PARTIAL"] > 0:
            overall_data_health = "ATTENTION"
        elif health_counts["HEALTHY"] > 0:
            overall_data_health = "HEALTHY"
        else:
            overall_data_health = "UNCONFIGURED"

    # 2. Revenue v2 + MER online & total (`core_daily_reconciliation`)
    recon_rows = paginate_query(
        lambda: (
            db.table("core_daily_reconciliation")
            .select(
                "date, channel_scope, orders_count, net_merchandise_revenue_v2, legacy_revenue_v1, "
                "ad_spend_total, mer_v2, mer_v1, ga4_purchases, pixel_purchase_events, "
                "ga4_dispatch_sent, ga4_dispatch_failed, webhooks_received, webhooks_rejected, notes"
            )
            .eq("client_id", client_uuid)
            .in_("channel_scope", ["online", "all"])
            .gte("date", start_date)
            .order("date", desc=True)
        ),
        order_by=None,
    )
    online_rows = [r for r in recon_rows if r.get("channel_scope") == "online"]
    all_rows = [r for r in recon_rows if r.get("channel_scope") == "all"]

    has_pos = bool(all_rows) or any(
        isinstance(r.get("notes"), dict) and r["notes"].get("mer_scope_note")
        for r in online_rows
    )

    # 3. Tracking status (trailing 7d online + open TR_01/RV_01 alerts)
    online_7d = [r for r in online_rows if str(r.get("date") or "") >= start_7d]
    open_tracking_alerts = 0
    try:
        alert_rows = paginate_query(
            lambda: (
                db.table("alerts")
                .select("id, type")
                .eq("client_id", client_uuid)
                .in_("type", ["TR_01", "RV_01"])
                .eq("status", "OPEN")
                .is_("resolved_at", "null")
            )
        )
        open_tracking_alerts = len(alert_rows)
    except Exception:
        open_tracking_alerts = 0

    tracking_status = _build_tracking_status(online_7d, sources, open_tracking_alerts)

    # 4. Internal Action Queue (`internal_action_queue`) ordered by impact
    queue_rows = paginate_query(
        lambda: (
            db.table("internal_action_queue")
            .select("action_key, subject_type, subject_id, state, evidence, created_at")
            .eq("client_id", client_uuid)
            .order("created_at", desc=True)
        ),
        order_by=None,
    )
    memory_rows: list[dict[str, Any]] = []
    try:
        memory_rows = list_memory(db, client_uuid, include_expired=False)
    except Exception:
        memory_rows = []

    normalized_queue = sort_action_queue(
        apply_client_memory_to_queue(
            [normalize_action_queue_item(r, avg_margin_pct=avg_margin_pct) for r in queue_rows],
            memory_rows,
            client_id=client_id,
        )
    )
    rank = 0
    for item in normalized_queue:
        if not item.get("memory_suppressed") and item.get("state") in ("PENDING_REVIEW", "APPROVED") and rank < 10:
            rank += 1
            item["priority_of_week"] = True
            item["priority_rank"] = rank
        else:
            item["priority_of_week"] = False
            item["priority_rank"] = None
    queue_summary = {
        "total": len(normalized_queue),
        "pending_review": sum(
            1 for it in normalized_queue if it["state"] == "PENDING_REVIEW" and not it.get("memory_suppressed")
        ),
        "approved": sum(1 for it in normalized_queue if it["state"] == "APPROVED"),
        "done": sum(1 for it in normalized_queue if it["state"] == "DONE"),
        "dismissed": sum(1 for it in normalized_queue if it["state"] == "DISMISSED"),
        "suppressed_count": sum(1 for it in normalized_queue if it.get("memory_suppressed")),
        "client_memory_active_count": len(memory_rows),
        "total_pending_impact_brl": round(
            sum(
                float(it["impact_brl"])
                for it in normalized_queue
                if it["state"] in ("PENDING_REVIEW", "APPROVED")
                and not it.get("memory_suppressed")
                and it.get("impact_brl") is not None
            ),
            2,
        ),
    }

    return {
        "client_id": client_id,
        "days": n,
        "command_center_enabled": True,
        "economics": economics,
        "revenue_definition_note": REVENUE_DEFINITION_NOTE_V2,
        "mer_scope_note": MER_ONLINE_INCLUDES_PHYSICAL_NOTE if has_pos else None,
        "revenue_and_mer": {
            "online": _summarize_reconciliation_scope(online_rows),
            "total": _summarize_reconciliation_scope(all_rows),
            "has_pos": has_pos,
        },
        "data_health": {
            "overall_status": overall_data_health,
            "counts": health_counts,
            "sources": sources,
        },
        "tracking_status": tracking_status,
        "action_queue": normalized_queue,
        "action_queue_summary": queue_summary,
    }


def update_action_queue_state(
    client_uuid: str,
    action_key: str,
    state: str,
    *,
    sb=None,
) -> dict[str, Any]:
    """Transition an `internal_action_queue` item's state."""
    norm_state = (state or "").strip().upper()
    if norm_state not in VALID_ACTION_STATES:
        raise ValueError(f"Invalid action queue state: {state!r}")

    db = sb or get_supabase()
    res = (
        db.table("internal_action_queue")
        .update({"state": norm_state})
        .eq("client_id", client_uuid)
        .eq("action_key", action_key)
        .execute()
    )
    if not res.data:
        raise LookupError(f"Action queue item not found: {action_key!r}")
    return normalize_action_queue_item(res.data[0])
