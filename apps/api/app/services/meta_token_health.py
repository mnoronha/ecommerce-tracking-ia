"""
Meta token health check — periodic verification of all clients' tokens.

Validates tokens primarily via Graph API `GET /me` using the
`Authorization: Bearer <token>` header (aligned with `integrations_health.py`).
`/debug_token` is treated strictly as optional expiry enrichment when
`META_APP_ID` / `META_APP_SECRET` are configured: if `/me` succeeds (HTTP 200)
and `/debug_token` fails (e.g. deleted/invalid app `code: 190` / HTTP 400),
we log a WARNING without downgrading the token to `expired` or firing a false
`META_TOKEN_EXPIRED` Telegram alert. Permanent System User Tokens keep
`meta_token_expires_at = NULL`.

Docs: https://developers.facebook.com/docs/graph-api/reference/v19.0/debug_token
"""

import logging
from datetime import datetime, timezone
from typing import Optional

import httpx

from ..config import settings
from ..database import get_supabase
from ..services import crypto

logger = logging.getLogger(__name__)

_GRAPH = "https://graph.facebook.com/v19.0"
_EXPIRING_SOON_DAYS = 7  # warn when token expires in <= 7 days


def _check_token(access_token: str, app_id: str = "", app_secret: str = "") -> dict:
    """
    Validate a Meta access token primarily via `GET /me` (Bearer header),
    then optionally enrich expiry via `/debug_token` when app credentials exist.

    Returns:
      {
        "valid": bool,
        "expires_at": int (unix ts) or 0 if permanent/unknown,
        "never_expires": bool,
        "scopes": [str],
        "error": Optional[str],
      }
    """
    if not access_token:
        return {"valid": False, "expires_at": 0, "never_expires": False, "scopes": [], "error": "empty token"}

    # 1. Primary live check: GET /me with Authorization: Bearer header
    try:
        me = httpx.get(
            f"{_GRAPH}/me",
            params={"fields": "id"},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10.0,
        )
        me_body = me.json() if me.content else {}
        if me.status_code != 200 or not me_body.get("id"):
            err_obj = me_body.get("error") or {}
            err_msg = err_obj.get("message") or me.text[:200]
            logger.warning(
                "meta_token_health: /me HTTP %s (code=%s): %s",
                me.status_code,
                err_obj.get("code"),
                err_msg,
            )
            return {
                "valid": False,
                "expires_at": 0,
                "never_expires": False,
                "scopes": [],
                "error": err_msg,
            }
    except Exception as exc:
        logger.warning("meta_token_health: /me exception: %s", type(exc).__name__)
        return {
            "valid": False,
            "expires_at": 0,
            "never_expires": False,
            "scopes": [],
            "error": str(exc),
        }

    # 2. Optional enrichment: /debug_token (never downgrades a valid /me 200)
    if not app_id or not app_secret:
        return {"valid": True, "expires_at": 0, "never_expires": False, "scopes": [], "error": None}

    try:
        resp = httpx.get(
            f"{_GRAPH}/debug_token",
            params={"input_token": access_token},
            headers={"Authorization": f"Bearer {app_id}|{app_secret}"},
            timeout=10.0,
        )
        if resp.status_code != 200:
            err_obj = (resp.json().get("error") or {}) if resp.content else {}
            logger.warning(
                "meta_token_health: optional /debug_token HTTP %s (code=%s) ignored because /me succeeded",
                resp.status_code,
                err_obj.get("code"),
            )
            return {"valid": True, "expires_at": 0, "never_expires": False, "scopes": [], "error": None}

        data = (resp.json().get("data") or {})
        if not data.get("is_valid"):
            logger.warning(
                "meta_token_health: optional /debug_token reported is_valid=False ignored because /me succeeded"
            )
            return {"valid": True, "expires_at": 0, "never_expires": False, "scopes": [], "error": None}

        expires_at = int(data.get("expires_at") or 0)
        return {
            "valid": True,
            "expires_at": expires_at,
            "never_expires": expires_at == 0,
            "scopes": data.get("scopes") or [],
            "error": None,
        }
    except Exception as exc:
        logger.warning(
            "meta_token_health: optional /debug_token exception (%s) ignored because /me succeeded",
            type(exc).__name__,
        )
        return {"valid": True, "expires_at": 0, "never_expires": False, "scopes": [], "error": None}


def _classify_health(token_info: dict, db_expires_at: Optional[str]) -> str:
    """
    Decide the health status for a token.

    Priority:
      1. Live /me check failed (valid=False) → expired
      2. Permanent token (never_expires=True) → healthy
      3. Future expires_at within 7 days → expiring_soon
      4. Otherwise → healthy (a stale past db_expires_at never overrides a live /me 200)
    """
    if not token_info.get("valid"):
        return "expired"

    if token_info.get("never_expires"):
        return "healthy"

    # Prefer Meta's own expires_at if available
    expires_unix = int(token_info.get("expires_at") or 0)
    now = datetime.now(timezone.utc).timestamp()

    if expires_unix == 0 and db_expires_at:
        # Use stored expiry ONLY if it is in the future (stale past dates from
        # replaced 60-day tokens must never override a live /me HTTP 200).
        try:
            stored_unix = int(datetime.fromisoformat(db_expires_at.replace("Z", "+00:00")).timestamp())
            if stored_unix > now:
                expires_unix = stored_unix
        except Exception:
            expires_unix = 0

    if expires_unix == 0:
        # Never expires (System User Token) or unknown expiry with live /me 200 — healthy
        return "healthy"

    if expires_unix <= now:
        return "healthy"
    if expires_unix - now <= _EXPIRING_SOON_DAYS * 24 * 3600:
        return "expiring_soon"
    return "healthy"


def _is_past_iso(value: Optional[str]) -> bool:
    if not value:
        return False
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        return ts <= datetime.now(timezone.utc).timestamp()
    except Exception:
        return False


def run_token_health_check() -> None:
    """
    Scheduler entry point. Iterates all active clients with meta_access_token
    and updates meta_token_health on each.
    """
    app_id = settings.META_APP_ID if hasattr(settings, "META_APP_ID") else ""
    app_secret = settings.META_APP_SECRET if hasattr(settings, "META_APP_SECRET") else ""

    sb = get_supabase()
    try:
        result = (
            sb.table("clients")
            .select("id, client_id, pixel_id, meta_access_token, meta_token_expires_at, meta_token_health, alert_email, slack_webhook_url")
            .eq("is_active", True)
            .not_.is_("meta_access_token", "null")
            .execute()
        )
    except Exception as exc:
        logger.error("meta_token_health: failed to load clients: %s", exc)
        return

    for c in (result.data or []):
        info = _check_token(crypto.decrypt_secret(c["meta_access_token"]), app_id, app_secret)
        db_expires_at = c.get("meta_token_expires_at")
        new_health = _classify_health(info, db_expires_at)
        old_health = c.get("meta_token_health") or "unknown"

        update: dict = {"meta_token_health": new_health}
        if info.get("expires_at"):
            update["meta_token_expires_at"] = datetime.fromtimestamp(
                info["expires_at"], tz=timezone.utc
            ).isoformat()
        elif new_health == "healthy" and (info.get("never_expires") or _is_past_iso(db_expires_at)):
            # Permanent System User Tokens (or valid tokens carrying stale past
            # expiry dates from replaced 60-day tokens) keep expires_at = NULL.
            update["meta_token_expires_at"] = None

        try:
            sb.table("clients").update(update).eq("id", c["id"]).execute()
        except Exception as exc:
            logger.warning("meta_token_health: failed to update client %s: %s", c["id"], exc)
            continue

        # Notify on degradation
        if new_health != old_health and new_health in ("expiring_soon", "expired"):
            _notify_degraded(c, new_health)


def _notify_degraded(client: dict, new_health: str) -> None:
    """Send Slack + Telegram critical alert when token health degrades. Best-effort, never raises."""
    pixel_id = client.get("pixel_id") or "unknown"
    client_slug = client.get("client_id") or pixel_id

    # Critical immediate Telegram alert ONLY when token actually expires (not expiring_soon)
    if new_health == "expired":
        try:
            from ..core.telegram_outbox import (
                CATEGORY_CRITICAL,
                build_critical_dedupe_key,
                send_with_outbox,
                should_suppress_for_quiet_hours,
            )
            if not should_suppress_for_quiet_hours("META_TOKEN_EXPIRED"):
                dedupe_key = build_critical_dedupe_key(client_slug, "META_TOKEN_EXPIRED", "meta")
                tg_text = (
                    f"🔑 <b>[{client_slug}] Token Meta Ads expirado</b>\n\n"
                    f"A integração Meta Ads / CAPI parou de funcionar. "
                    f"Reconecte em Settings → Meta."
                )
                send_with_outbox(
                    get_supabase(),
                    dedupe_key=dedupe_key,
                    category=CATEGORY_CRITICAL,
                    text=tg_text,
                    client_id=client_slug,
                    alert_type="META_TOKEN_EXPIRED",
                    severity="HIGH",
                )
        except Exception as exc:
            logger.debug("meta_token_health: telegram notification failed: %s", exc)

    webhook = client.get("slack_webhook_url")
    if not webhook:
        return
    msg = (
        f":warning: Meta token *{new_health}* para cliente `{pixel_id}`. "
        f"Reconecte em Settings → Meta para evitar interrupção do CAPI."
        if new_health == "expiring_soon"
        else
        f":rotating_light: Meta token *EXPIRED* para cliente `{pixel_id}`. "
        f"CAPI parou de funcionar — reconecte em Settings → Meta."
    )
    try:
        httpx.post(webhook, json={"text": msg}, timeout=5.0)
    except Exception as exc:
        logger.debug("slack notification failed: %s", exc)
