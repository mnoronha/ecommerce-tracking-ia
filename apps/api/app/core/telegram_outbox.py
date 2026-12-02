"""
Unified Telegram Outbox & Policy Engine (Core Authority).

Consolidates all proactive Telegram notifications into two controlled channels:
  1. CRITICAL_IMMEDIATE — real critical alerts only, 24h dedupe_key, respects
     `alerts.silenced_until` and BRT quiet hours (22:00–07:59 BRT, except
     `ACCOUNT_BALANCE_EXHAUSTED`).
  2. MORNING_BRIEFING   — single daily 08:00 BRT (11:00 UTC) portfolio digest,
     idempotent via `morning_briefing:{YYYY-MM-DD_BRT}`.

Circuit-breaker & retry policy:
  - Permanent HTTP 4xx errors (400/401/403, e.g. `group_upgraded_to_supergroup`,
    `chat_not_found`, `bot_blocked`, `invalid_token`, `no_credentials`) fail
    fast immediately (`failed_permanent`) so broken chat configs never flood DB
    or Telegram API with infinite retries.
  - Transient errors (`429`, `5xx`, `network_error`) retry up to `max_attempts`
    (default 3), then stop (`failed_permanent`).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from ..services import telegram

logger = logging.getLogger(__name__)

# BRT is permanently UTC-3 (Brazil abolished DST in 2019).
# Use ZoneInfo when tzdata is installed; fall back safely to fixed UTC-3 on Windows.
try:
    from zoneinfo import ZoneInfo as _ZoneInfo
    BRT_TZ = _ZoneInfo("America/Sao_Paulo")
except Exception:
    BRT_TZ = timezone(timedelta(hours=-3))

CATEGORY_CRITICAL = "CRITICAL_IMMEDIATE"
CATEGORY_MORNING_BRIEFING = "MORNING_BRIEFING"

DEFAULT_MAX_ATTEMPTS = 3
QUIET_HOURS_START_BRT = 22  # 22:00 BRT
QUIET_HOURS_END_BRT = 8     # 07:59 BRT (quiet ends at 08:00 BRT)

# Only ACCOUNT_BALANCE_EXHAUSTED bypasses quiet hours 24/7.
QUIET_HOURS_BYPASS_TYPES = frozenset({
    "ACCOUNT_BALANCE_EXHAUSTED",
})

# Reasons that represent permanent configuration/permission errors (fail-fast, zero retries).
PERMANENT_TELEGRAM_REASONS = frozenset({
    "no_credentials",
    "invalid_token",
    "bot_blocked",
    "bot_not_member",
    "bot_kicked",
    "bot_blocked_or_kicked",
    "forbidden",
    "chat_not_found",
    "group_upgraded_to_supergroup",
    "invalid_parse_mode",
    "bad_request",
})


# ── Time / Policy Helpers ─────────────────────────────────────────────────────

def now_brt(now_utc: Optional[datetime] = None) -> datetime:
    base = now_utc or datetime.now(timezone.utc)
    if base.tzinfo is None:
        base = base.replace(tzinfo=timezone.utc)
    return base.astimezone(BRT_TZ)


def brt_date_str(now_utc: Optional[datetime] = None) -> str:
    return now_brt(now_utc).date().isoformat()


def is_quiet_hours_brt(now_utc: Optional[datetime] = None) -> bool:
    """Return True during quiet hours: 22:00–07:59 BRT."""
    hour = now_brt(now_utc).hour
    return hour >= QUIET_HOURS_START_BRT or hour < QUIET_HOURS_END_BRT


def should_suppress_for_quiet_hours(
    alert_type: str,
    now_utc: Optional[datetime] = None,
) -> bool:
    """Return True if an immediate alert must be suppressed due to BRT quiet hours."""
    if (alert_type or "").upper() in QUIET_HOURS_BYPASS_TYPES:
        return False
    return is_quiet_hours_brt(now_utc)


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


def is_alert_silenced(alert: dict, now_utc: Optional[datetime] = None) -> bool:
    """Return True if `alerts.silenced_until` is set in the future."""
    silenced_until = _parse_dt(alert.get("silenced_until"))
    if silenced_until is None:
        return False
    ref = now_utc or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    return silenced_until > ref


def is_permanent_telegram_error(tg_detail: dict[str, Any]) -> bool:
    """Classify HTTP 4xx (except 429) and known permanent Telegram errors as fail-fast."""
    reason = str(tg_detail.get("reason") or "").strip().lower()
    if reason in PERMANENT_TELEGRAM_REASONS:
        return True
    http_status = tg_detail.get("http_status")
    try:
        code = int(http_status) if http_status is not None else None
    except (TypeError, ValueError):
        code = None
    if code is not None and 400 <= code < 500 and code != 429:
        return True
    return False


def build_critical_dedupe_key(
    client_id: str,
    alert_type: str,
    dimension: str = "default",
    now_utc: Optional[datetime] = None,
) -> str:
    """Build deterministic 24h BRT dedupe_key for a critical alert."""
    dim = (dimension or "default").strip().lower().replace(" ", "_")[:80]
    return f"critical:{client_id.strip().lower()}:{alert_type.strip().upper()}:{dim}:{brt_date_str(now_utc)}"


def build_morning_briefing_dedupe_key(now_utc: Optional[datetime] = None) -> str:
    """Build deterministic daily dedupe_key for the 08:00 BRT morning briefing."""
    return f"morning_briefing:{brt_date_str(now_utc)}"


def split_telegram_message(text: str, max_len: int = 3900) -> list[str]:
    """Split a long Telegram message on line boundaries without exceeding Telegram's 4096-char cap."""
    if len(text) <= max_len:
        return [text]
    chunks: list[str] = []
    current_lines: list[str] = []
    current_len = 0
    for line in text.splitlines():
        line_len = len(line) + 1
        if current_lines and current_len + line_len > max_len:
            chunks.append("\n".join(current_lines))
            current_lines = [line]
            current_len = line_len
        else:
            current_lines.append(line)
            current_len += line_len
    if current_lines:
        chunks.append("\n".join(current_lines))
    return chunks


# ── Outbox Store Operations ───────────────────────────────────────────────────

def _find_outbox_rows(sb, dedupe_key: str) -> list[dict]:
    try:
        res = (
            sb.table("core_telegram_outbox")
            .select("id, dedupe_key, status, attempt_count, max_attempts, last_error, sent_at, created_at")
            .eq("dedupe_key", dedupe_key)
            .order("created_at", desc=True)
            .limit(5)
            .execute()
        )
        return list(res.data or [])
    except Exception as exc:
        logger.warning("telegram_outbox: lookup failed key=%s: %s", dedupe_key, exc)
        # Conservative on DB error: signal caller via synthetic sentinel to avoid spam
        return [{"status": "sent", "dedupe_key": dedupe_key, "_lookup_error": str(exc)}]


def _has_recent_sent_24h(
    sb,
    *,
    category: str,
    client_id: Optional[str],
    alert_type: Optional[str],
    dedupe_key: str,
    now_utc: datetime,
) -> bool:
    """Check rolling 24h window for critical alerts across midnight BRT boundary."""
    if category != CATEGORY_CRITICAL or not client_id or not alert_type:
        return False
    # Prefix without trailing :YYYY-MM-DD matches same (client_id, alert_type, dimension)
    key_prefix = dedupe_key.rsplit(":", 1)[0] + ":"
    since_iso = (now_utc - timedelta(hours=24)).isoformat()
    try:
        res = (
            sb.table("core_telegram_outbox")
            .select("id, dedupe_key, sent_at")
            .eq("category", CATEGORY_CRITICAL)
            .eq("status", "sent")
            .eq("client_id", client_id)
            .eq("alert_type", alert_type)
            .gte("sent_at", since_iso)
            .limit(20)
            .execute()
        )
        for row in (res.data or []):
            if str(row.get("dedupe_key") or "").startswith(key_prefix):
                return True
        return False
    except Exception as exc:
        logger.warning("telegram_outbox: 24h rolling lookup failed key=%s: %s", dedupe_key, exc)
        return True  # conservative — avoid flood


def _record_legacy_delivery_best_effort(
    sb,
    *,
    alert_id: Optional[str],
    status: str,
    alert_type: Optional[str],
    severity: Optional[str],
    provider_response: Optional[dict],
    error: Optional[str],
) -> None:
    """Write audit row to legacy `core_notification_deliveries` when alert_id is present."""
    if not alert_id:
        return
    try:
        sb.table("core_notification_deliveries").insert({
            "alert_id":           alert_id,
            "channel":            "telegram",
            "status":             status,
            "alert_type_at_send": alert_type,
            "severity_at_send":   severity,
            "provider_response":  provider_response,
            "error":              error,
        }).execute()
    except Exception as exc:
        logger.debug("telegram_outbox: legacy delivery audit skipped alert=%s: %s", alert_id, exc)


def _append_sent_via_best_effort(sb, alert_id: Optional[str], channel: str = "telegram") -> None:
    if not alert_id:
        return
    try:
        row = (
            sb.table("alerts")
            .select("sent_via")
            .eq("id", alert_id)
            .limit(1)
            .execute()
        ).data
        current_via = list((row[0].get("sent_via") or []) if row else [])
        if channel not in current_via:
            current_via.append(channel)
            sb.table("alerts").update({"sent_via": current_via}).eq("id", alert_id).execute()
    except Exception as exc:
        logger.debug("telegram_outbox: sent_via update skipped alert=%s: %s", alert_id, exc)


def send_with_outbox(
    sb,
    *,
    dedupe_key: str,
    category: str,
    text: str,
    client_id: Optional[str] = None,
    alert_id: Optional[str] = None,
    alert_type: Optional[str] = None,
    severity: Optional[str] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    now_utc: Optional[datetime] = None,
    send_fn: Optional[Callable[[str], tuple[bool, dict[str, Any]]]] = None,
) -> dict[str, Any]:
    """
    Send a Telegram message guarded by `core_telegram_outbox`.

    Returns dict with keys:
      outcome: 'sent' | 'deduped' | 'skipped_permanent_failure' | 'skipped_max_attempts'
               | 'failed_permanent' | 'failed_retryable'
      dedupe_key, outbox_id, attempt_count, message_id, error
    """
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    sender = send_fn or telegram.send_message

    # 1. Exact dedupe_key check (sent / pending / failed_permanent / exhausted retryable)
    existing_rows = _find_outbox_rows(sb, dedupe_key)
    retryable_row: Optional[dict] = None
    for row in existing_rows:
        st = row.get("status")
        if st in ("sent", "pending"):
            return {"outcome": "deduped", "dedupe_key": dedupe_key, "outbox_id": row.get("id")}
        if st == "failed_permanent":
            return {
                "outcome": "skipped_permanent_failure",
                "dedupe_key": dedupe_key,
                "outbox_id": row.get("id"),
                "error": row.get("last_error"),
            }
        if st == "failed_retryable":
            attempts = int(row.get("attempt_count") or 0)
            row_max = int(row.get("max_attempts") or max_attempts)
            if attempts >= row_max:
                return {
                    "outcome": "skipped_max_attempts",
                    "dedupe_key": dedupe_key,
                    "outbox_id": row.get("id"),
                    "attempt_count": attempts,
                    "error": row.get("last_error"),
                }
            if retryable_row is None:
                retryable_row = row

    # 2. Rolling 24h dedup check across midnight BRT boundary for critical alerts
    if _has_recent_sent_24h(
        sb,
        category=category,
        client_id=client_id,
        alert_type=alert_type,
        dedupe_key=dedupe_key,
        now_utc=now,
    ):
        return {"outcome": "deduped", "dedupe_key": dedupe_key}

    # 3. Create or reuse outbox row
    outbox_id: Optional[str] = None
    prev_attempts = 0
    if retryable_row is not None:
        outbox_id = retryable_row.get("id")
        prev_attempts = int(retryable_row.get("attempt_count") or 0)
        try:
            sb.table("core_telegram_outbox").update({
                "status": "pending",
                "message_text": text,
                "updated_at": now.isoformat(),
            }).eq("id", outbox_id).execute()
        except Exception as exc:
            logger.warning("telegram_outbox: pending update failed id=%s: %s", outbox_id, exc)
    else:
        try:
            ins = sb.table("core_telegram_outbox").insert({
                "dedupe_key":    dedupe_key,
                "category":      category,
                "status":        "pending",
                "client_id":     client_id,
                "alert_id":      alert_id,
                "alert_type":    alert_type,
                "severity":      severity,
                "message_text":  text,
                "attempt_count": 0,
                "max_attempts":  max_attempts,
                "created_at":    now.isoformat(),
                "updated_at":    now.isoformat(),
            }).execute()
            outbox_id = ins.data[0]["id"] if (ins and ins.data) else None
        except Exception as exc:
            err_l = str(exc).lower()
            if any(k in err_l for k in ("23505", "unique", "duplicate")):
                return {"outcome": "deduped", "dedupe_key": dedupe_key}
            logger.error("telegram_outbox: insert failed key=%s: %s", dedupe_key, exc)
            return {"outcome": "deduped", "dedupe_key": dedupe_key, "error": str(exc)[:120]}

    # 4. Dispatch message (chunked safely if >3900 chars)
    chunks = split_telegram_message(text)
    attempt_num = prev_attempts + 1
    last_tg: dict[str, Any] = {}
    all_ok = True
    message_ids: list[Any] = []

    for chunk in chunks:
        ok, tg = sender(chunk)
        last_tg = tg or {}
        if ok:
            if last_tg.get("message_id") is not None:
                message_ids.append(last_tg.get("message_id"))
        else:
            all_ok = False
            break

    now_after = datetime.now(timezone.utc)
    http_status = last_tg.get("http_status")

    if all_ok:
        primary_msg_id = str(message_ids[0]) if message_ids else None
        if outbox_id:
            try:
                sb.table("core_telegram_outbox").update({
                    "status":              "sent",
                    "attempt_count":       attempt_num,
                    "last_http_status":    http_status or 200,
                    "last_error":          None,
                    "provider_message_id": primary_msg_id,
                    "provider_response":   last_tg,
                    "sent_at":             now_after.isoformat(),
                    "updated_at":          now_after.isoformat(),
                }).eq("id", outbox_id).execute()
            except Exception as exc:
                logger.error("telegram_outbox: mark sent failed id=%s: %s", outbox_id, exc)
        _record_legacy_delivery_best_effort(
            sb,
            alert_id=alert_id,
            status="sent",
            alert_type=alert_type,
            severity=severity,
            provider_response=last_tg,
            error=None,
        )
        _append_sent_via_best_effort(sb, alert_id, "telegram")
        return {
            "outcome":       "sent",
            "dedupe_key":    dedupe_key,
            "outbox_id":     outbox_id,
            "attempt_count": attempt_num,
            "message_id":    primary_msg_id,
            "chunks":        len(chunks),
        }

    # 5. Failure handling: fail-fast on permanent 4xx, bounded retry on transient errors
    reason = str(last_tg.get("reason") or "unknown")
    permanent = is_permanent_telegram_error(last_tg) or attempt_num >= max_attempts
    next_status = "failed_permanent" if permanent else "failed_retryable"

    if outbox_id:
        try:
            sb.table("core_telegram_outbox").update({
                "status":            next_status,
                "attempt_count":     attempt_num,
                "last_http_status":  http_status,
                "last_error":        reason[:240],
                "provider_response": last_tg,
                "updated_at":        now_after.isoformat(),
            }).eq("id", outbox_id).execute()
        except Exception as exc:
            logger.error("telegram_outbox: mark %s failed id=%s: %s", next_status, outbox_id, exc)

    _record_legacy_delivery_best_effort(
        sb,
        alert_id=alert_id,
        status="failed",
        alert_type=alert_type,
        severity=severity,
        provider_response=last_tg,
        error=reason[:240],
    )
    logger.warning(
        "telegram_outbox: %s key=%s attempt=%d/%d http=%s reason=%s",
        next_status, dedupe_key, attempt_num, max_attempts, http_status, reason,
    )
    return {
        "outcome":       next_status,
        "dedupe_key":    dedupe_key,
        "outbox_id":     outbox_id,
        "attempt_count": attempt_num,
        "http_status":   http_status,
        "error":         reason,
    }
