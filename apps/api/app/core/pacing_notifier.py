"""
Telegram dispatcher for CRITICAL immediate operational/performance alerts.

Consolidated policy (PR 2 — Telegram Unified Outbox):
  - Immediate Telegram send ONLY for real critical HIGH-severity events:
      * REVENUE_DROP (HIGH)
      * CONVERSIONS_DROP (HIGH)
      * SOURCE_ERROR (HIGH, NEW only: occurrence_count <= 1 or created within 24h)
      * TOKEN_EXPIRED / META_TOKEN_EXPIRED / GOOGLE_TOKEN_EXPIRED (HIGH)
  - All MEDIUM / pacing / target / informational alerts (BUDGET_PACING_*,
    PROJECTED_OVERSPEND/UNDERSPEND, *_TARGET_AT_RISK, MER/ROAS/CPA, SPEND_DROP,
    SOURCE_STALE) are silenced from immediate Telegram and consolidated into
    the single 08:00 BRT Morning Briefing (`morning_briefing.py`).
  - Persistent 24h deduplication via `core_telegram_outbox` (`dedupe_key`),
    respecting `alerts.silenced_until`, BRT quiet hours (22:00–07:59 BRT),
    `max_attempts = 3`, and fail-fast on permanent HTTP 4xx errors.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from ..database import get_supabase
from .telegram_outbox import (
    CATEGORY_CRITICAL,
    build_critical_dedupe_key,
    is_alert_silenced,
    send_with_outbox,
    should_suppress_for_quiet_hours,
)

logger = logging.getLogger(__name__)

# Strict allowlist for immediate Telegram dispatch (all other alerts go to 08:00 BRT briefing).
_CRITICAL_IMMEDIATE_TYPES = frozenset({
    "REVENUE_DROP",
    "CONVERSIONS_DROP",
    "SOURCE_ERROR",
    "TOKEN_EXPIRED",
    "META_TOKEN_EXPIRED",
    "GOOGLE_TOKEN_EXPIRED",
})

_EMOJI = {
    "REVENUE_DROP":          "🚨",
    "CONVERSIONS_DROP":      "🚨",
    "SOURCE_ERROR":          "🔴",
    "TOKEN_EXPIRED":         "🔑",
    "META_TOKEN_EXPIRED":    "🔑",
    "GOOGLE_TOKEN_EXPIRED":  "🔑",
}

_SOURCE_ERROR_NEW_WINDOW_HOURS = 24


def _parse_dt(value: object) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _is_new_source_error(alert: dict, now_utc: datetime) -> bool:
    """Only notify SOURCE_ERROR immediately when newly opened (not chronic legacy errors)."""
    occ = alert.get("occurrence_count")
    if occ is not None:
        try:
            if int(occ) <= 1:
                return True
        except (TypeError, ValueError):
            pass
    created_at = _parse_dt(alert.get("created_at"))
    if created_at is not None:
        return (now_utc - created_at) <= timedelta(hours=_SOURCE_ERROR_NEW_WINDOW_HOURS)
    return False


def _extract_dimension(alert: dict) -> str:
    data = alert.get("data") or {}
    for key in ("source_key", "platform", "channel", "metric_key"):
        val = data.get(key)
        if val:
            return str(val)
    fp = str(alert.get("fingerprint") or "")
    if fp:
        parts = fp.split(":")
        if len(parts) >= 3:
            return ":".join(parts[2:])
    return str(alert.get("id") or "default")[:16]


def _build_message(alert: dict, client_id: str) -> str:
    alert_type = str(alert.get("type") or "")
    emoji = _EMOJI.get(alert_type, "🚨")
    title = str(alert.get("title") or alert_type)
    message = str(alert.get("message") or "")
    lines = [
        f"{emoji} <b>[{client_id}] {title}</b>",
        "",
        message,
    ]
    return "\n".join(line for line in lines if line is not None)


def dispatch_pacing_notifications(
    client_id: str,
    *,
    _db=None,
    now_utc: Optional[datetime] = None,
    send_fn: Optional[Callable[[str], tuple[bool, dict[str, Any]]]] = None,
) -> dict:
    """
    Evaluate OPEN critical alerts for `client_id` and dispatch immediate Telegram
    notifications through `core_telegram_outbox`.

    Function name is preserved for backwards compatibility with `core_scheduler.py`
    and existing unit test mocks.
    """
    sb = _db or get_supabase()
    now = now_utc or datetime.now(timezone.utc)

    # Resolve client UUID
    try:
        res = (
            sb.table("clients")
            .select("id")
            .eq("client_id", client_id)
            .limit(1)
            .execute()
        )
        client_uuid: Optional[str] = res.data[0]["id"] if (res and res.data) else None
    except Exception as exc:
        logger.error("pacing_notifier: client lookup failed %s: %s", client_id, exc)
        return {"error": str(exc)}

    if not client_uuid:
        return {"error": f"client not found: {client_id}"}

    # Load OPEN critical alerts in allowlist only
    try:
        alert_res = (
            sb.table("alerts")
            .select("id, type, severity, title, message, data, fingerprint, occurrence_count, silenced_until, created_at")
            .eq("client_id", client_uuid)
            .in_("type", list(_CRITICAL_IMMEDIATE_TYPES))
            .eq("status", "OPEN")
            .is_("resolved_at", "null")
            .execute()
        )
        alerts = alert_res.data or []
    except Exception as exc:
        logger.error("pacing_notifier: alert load failed %s: %s", client_id, exc)
        return {"error": str(exc)}

    sent = 0
    skipped = 0
    suppressed = 0
    failed = 0

    for alert in alerts:
        alert_id = alert["id"]
        alert_type = str(alert.get("type") or "")
        severity = str(alert.get("severity") or "").upper()

        # 1. Require HIGH / CRITICAL severity
        if severity not in ("HIGH", "CRITICAL"):
            suppressed += 1
            continue

        # 2. SOURCE_ERROR only fires immediately when newly opened (not chronic)
        if alert_type == "SOURCE_ERROR" and not _is_new_source_error(alert, now):
            suppressed += 1
            continue

        # 3. Respect alerts.silenced_until
        if is_alert_silenced(alert, now):
            suppressed += 1
            continue

        # 4. Respect BRT quiet hours (22:00–07:59 BRT)
        if should_suppress_for_quiet_hours(alert_type, now):
            suppressed += 1
            continue

        dimension = _extract_dimension(alert)
        dedupe_key = build_critical_dedupe_key(client_id, alert_type, dimension, now)
        text = _build_message(alert, client_id)

        outcome = send_with_outbox(
            sb,
            dedupe_key=dedupe_key,
            category=CATEGORY_CRITICAL,
            text=text,
            client_id=client_id,
            alert_id=alert_id,
            alert_type=alert_type,
            severity=severity,
            now_utc=now,
            send_fn=send_fn,
        )

        st = outcome.get("outcome")
        if st == "sent":
            sent += 1
        elif st in ("deduped", "skipped_permanent_failure", "skipped_max_attempts"):
            skipped += 1
        else:
            failed += 1

    logger.info(
        "pacing_notifier: %s — sent=%d skipped=%d suppressed=%d failed=%d",
        client_id, sent, skipped, suppressed, failed,
    )
    return {
        "client_id":  client_id,
        "sent":       sent,
        "skipped":    skipped,
        "suppressed": suppressed,
        "failed":     failed,
    }
