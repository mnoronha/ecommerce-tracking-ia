"""
Telegram dispatcher for CRITICAL ACCOUNT_BALANCE_* alerts.

Consolidated policy (PR 2 — Telegram Unified Outbox):
  - Immediate Telegram send ONLY for:
      * ACCOUNT_BALANCE_EXHAUSTED (24/7 — bypasses BRT quiet hours)
      * ACCOUNT_BALANCE_CRITICAL  (respects BRT quiet hours 22:00–07:59 BRT)
  - ACCOUNT_BALANCE_LOW is silenced from immediate Telegram and included in
    the single 08:00 BRT Morning Briefing instead.
  - Persistent 24h deduplication via `core_telegram_outbox` (`dedupe_key`),
    respecting `alerts.silenced_until`, `max_attempts = 3`, and fail-fast on
    permanent HTTP 4xx errors (e.g., `group_upgraded_to_supergroup`).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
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

# Only CRITICAL and EXHAUSTED fire immediate Telegram messages.
# ACCOUNT_BALANCE_LOW is consolidated into the 08:00 BRT Morning Briefing.
_BALANCE_IMMEDIATE_TYPES = frozenset({
    "ACCOUNT_BALANCE_CRITICAL",
    "ACCOUNT_BALANCE_EXHAUSTED",
})

_EMOJI = {
    "ACCOUNT_BALANCE_CRITICAL":  "🚨",
    "ACCOUNT_BALANCE_EXHAUSTED": "🔴",
}
_HEADING = {
    "ACCOUNT_BALANCE_CRITICAL":  "Saldo crítico",
    "ACCOUNT_BALANCE_EXHAUSTED": "Saldo esgotado",
}
_PLATFORM_LABEL = {"google": "Google Ads", "meta": "Meta Ads"}


# ── Message builder ────────────────────────────────────────────────────────────

def _build_message(alert: dict) -> str:
    data       = alert.get("data") or {}
    alert_type = alert.get("type", "")
    emoji      = _EMOJI.get(alert_type, "🚨")
    heading    = _HEADING.get(alert_type, "Saldo crítico")
    client_id  = str(data.get("client_id") or "—")
    platform   = _PLATFORM_LABEL.get(str(data.get("platform") or ""), str(data.get("platform") or ""))
    balance    = data.get("balance")
    currency   = str(data.get("currency") or "")
    avg_spend  = data.get("avg_daily_spend")
    days       = data.get("estimated_days_remaining")
    window     = data.get("spend_avg_window_days")

    def _brl(v: object) -> str:
        try:
            s = f"{float(v):,.2f}"
            return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")
        except (TypeError, ValueError):
            return "—"

    bal_str   = _brl(balance) if balance is not None else "—"
    avg_str   = f"{_brl(avg_spend)}/dia" if avg_spend is not None else "—"
    win_str   = f" ({window}d)" if window else ""
    days_str  = (
        f"{float(days):.1f}".replace(".", ",") + " dia(s)"
        if days is not None else "—"
    )

    return "\n".join([
        f"{emoji} <b>{heading} — {platform} — {client_id}</b>",
        "",
        f"Saldo: <b>{bal_str} {currency}</b>",
        f"Gasto médio: {avg_str}{win_str}",
        f"Autonomia: <b>{days_str}</b>",
        "",
        "Ação necessária: recarregar a conta.",
    ])


# ── Dispatcher ─────────────────────────────────────────────────────────────────

def dispatch_balance_notifications(
    client_id: str,
    *,
    _db=None,
    now_utc: Optional[datetime] = None,
    send_fn: Optional[Callable[[str], tuple[bool, dict[str, Any]]]] = None,
) -> dict:
    """
    Read OPEN critical ACCOUNT_BALANCE_* alerts (CRITICAL / EXHAUSTED) for this
    client and dispatch Telegram messages through `core_telegram_outbox`.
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
        logger.error("balance_notifier: client lookup failed %s: %s", client_id, exc)
        return {"error": str(exc)}

    if not client_uuid:
        return {"error": f"client not found: {client_id}"}

    # Load OPEN critical balance alerts (excludes ACCOUNT_BALANCE_LOW by design)
    try:
        alert_res = (
            sb.table("alerts")
            .select("id, type, severity, title, message, data, silenced_until, created_at")
            .eq("client_id", client_uuid)
            .in_("type", list(_BALANCE_IMMEDIATE_TYPES))
            .eq("status", "OPEN")
            .is_("resolved_at", "null")
            .execute()
        )
        alerts = alert_res.data or []
    except Exception as exc:
        logger.error("balance_notifier: alert load failed %s: %s", client_id, exc)
        return {"error": str(exc)}

    sent = 0
    skipped = 0
    suppressed = 0
    failed = 0

    for alert in alerts:
        alert_id = alert["id"]
        alert_type = str(alert.get("type") or "")
        severity = str(alert.get("severity") or "HIGH")
        data = alert.get("data") or {}
        platform = str(data.get("platform") or "account")

        # 1. Respect alerts.silenced_until
        if is_alert_silenced(alert, now):
            suppressed += 1
            continue

        # 2. Respect BRT quiet hours (22:00-07:59 BRT), except ACCOUNT_BALANCE_EXHAUSTED
        if should_suppress_for_quiet_hours(alert_type, now):
            suppressed += 1
            continue

        dedupe_key = build_critical_dedupe_key(client_id, alert_type, platform, now)
        text = _build_message(alert)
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
        "balance_notifier: %s — sent=%d skipped=%d suppressed=%d failed=%d",
        client_id, sent, skipped, suppressed, failed,
    )
    return {
        "client_id":  client_id,
        "sent":       sent,
        "skipped":    skipped,
        "suppressed": suppressed,
        "failed":     failed,
    }
