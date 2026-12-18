"""Real-time Analysis Requests queue for Hermes (Phase 1).

- Per-client opt-in flag: `core_client_truth.client_truth.realtime_analysis_requests_enabled` (default False).
- Dedup: at most 1 open (`pending`/`claimed`) request per `(client_id, request_type, reference_id)`.
- Rate limit: configurable `analysis_requests_max_per_hour` per client (default 3/hour) to protect Hermes quota.
- Hermes can list pending requests and transition `pending -> claimed -> done|failed` (write ONLY to this queue).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from ..database import get_supabase

ANALYSIS_REQUESTS_FLAG = "realtime_analysis_requests_enabled"
DEFAULT_MAX_PER_HOUR = 3

VALID_REQUEST_TYPES = frozenset({
    "high_opportunity",
    "critical_alert",
    "data_health_degraded",
    "op09_efficiency_drop",
})
VALID_STATUSES = frozenset({"pending", "claimed", "done", "failed"})


def get_client_analysis_queue_config(sb, slug: str) -> tuple[bool, int]:
    """Return `(enabled, max_per_hour)` from latest `core_client_truth` for `slug`."""
    try:
        rows = (
            sb.table("core_client_truth")
            .select("client_truth")
            .eq("client_id", slug)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        ).data or []
        ct = rows[0].get("client_truth") if rows else None
        if not isinstance(ct, dict):
            return False, DEFAULT_MAX_PER_HOUR
        enabled = ct.get(ANALYSIS_REQUESTS_FLAG) is True
        raw_lim = ct.get("analysis_requests_max_per_hour")
        max_hr = int(raw_lim) if raw_lim is not None and int(raw_lim) > 0 else DEFAULT_MAX_PER_HOUR
        return enabled, max_hr
    except Exception:
        return False, DEFAULT_MAX_PER_HOUR


def enqueue_analysis_request(
    client_uuid: str,
    slug: str,
    request_type: str,
    reference_id: str,
    *,
    priority: int = 2,
    payload: Optional[dict[str, Any]] = None,
    sb=None,
) -> dict[str, Any]:
    """Create a pending analysis request if flag is on, under hourly quota, and not already open."""
    if request_type not in VALID_REQUEST_TYPES:
        raise ValueError(f"Unsupported request_type: {request_type!r}")
    if not reference_id or not str(reference_id).strip():
        raise ValueError("reference_id is required")

    db = sb or get_supabase()
    enabled, max_per_hour = get_client_analysis_queue_config(db, slug)
    if not enabled:
        return {"enqueued": False, "reason": "flag_disabled", "client_id": slug}

    # 1. Dedup check: at most 1 open (pending/claimed) per (client_id, request_type, reference_id)
    existing_open = (
        db.table("analysis_requests")
        .select("id, status")
        .eq("client_id", client_uuid)
        .eq("request_type", request_type)
        .eq("reference_id", str(reference_id))
        .in_("status", ["pending", "claimed"])
        .limit(1)
        .execute()
    ).data or []
    if existing_open:
        return {
            "enqueued": False,
            "reason": "duplicate_open",
            "existing_id": existing_open[0].get("id"),
            "client_id": slug,
        }

    # 2. Hourly per-client rate limit (protects Hermes ChatGPT quota)
    since_iso = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    recent = (
        db.table("analysis_requests")
        .select("id")
        .eq("client_id", client_uuid)
        .gte("created_at", since_iso)
        .execute()
    ).data or []
    if len(recent) >= max_per_hour:
        return {
            "enqueued": False,
            "reason": "hourly_rate_limited",
            "hourly_count": len(recent),
            "max_per_hour": max_per_hour,
            "client_id": slug,
        }

    clamped_prio = max(1, min(5, int(priority)))
    row = {
        "client_id": client_uuid,
        "request_type": request_type,
        "reference_id": str(reference_id),
        "priority": clamped_prio,
        "status": "pending",
        "payload": dict(payload or {}),
    }
    res = db.table("analysis_requests").insert(row).execute()
    inserted = (res.data or [row])[0]
    return {"enqueued": True, "request": inserted, "client_id": slug}


def list_analysis_requests(
    *,
    client_uuid: Optional[str] = None,
    status: str = "pending",
    limit: int = 50,
    sb=None,
) -> list[dict[str, Any]]:
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status: {status!r}")
    db = sb or get_supabase()
    q = db.table("analysis_requests").select("*").eq("status", status)
    if client_uuid:
        q = q.eq("client_id", client_uuid)
    rows = q.order("priority", desc=False).order("created_at", desc=False).limit(limit).execute().data or []
    return rows


def transition_analysis_request(
    request_id: str,
    *,
    new_status: str,
    actor: str = "hermes_service",
    error_message: Optional[str] = None,
    sb=None,
) -> dict[str, Any]:
    """Transition an analysis request (`pending -> claimed`, `claimed -> done|failed`, `pending -> failed`)."""
    if new_status not in ("claimed", "done", "failed"):
        raise ValueError(f"Invalid target status: {new_status!r}")
    db = sb or get_supabase()
    existing = (
        db.table("analysis_requests")
        .select("*")
        .eq("id", request_id)
        .limit(1)
        .execute()
    ).data or []
    if not existing:
        raise LookupError(f"analysis_request not found: {request_id}")

    cur = existing[0]
    cur_status = str(cur.get("status") or "")
    allowed = {
        "pending": {"claimed", "failed"},
        "claimed": {"done", "failed"},
    }
    if new_status not in allowed.get(cur_status, set()):
        raise ValueError(f"Invalid transition: {cur_status} -> {new_status}")

    now_iso = datetime.now(timezone.utc).isoformat()
    patch: dict[str, Any] = {"status": new_status, "updated_at": now_iso}
    if new_status == "claimed":
        patch["claimed_by"] = actor
        patch["claimed_at"] = now_iso
    elif new_status in ("done", "failed"):
        patch["completed_at"] = now_iso
        if new_status == "failed" and error_message:
            patch["error_message"] = str(error_message)[:500]

    res = db.table("analysis_requests").update(patch).eq("id", request_id).eq("status", cur_status).execute()
    updated = (res.data or [{**cur, **patch}])[0]
    return updated
