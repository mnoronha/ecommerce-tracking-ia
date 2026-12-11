"""
Unified health checks across all integrations.

For each client, probes the live API of each connected platform and updates
the matching `<platform>_health` / `<platform>_checked_at` / `<platform>_error`
columns on clients. Powers both:

  - GET /integrations/{pixel}/status — the dashboard health card
  - the wizard's "Testar agora" buttons during onboarding

Each check is best-effort and never raises — a failure on Google Ads doesn't
break Meta's probe.

Health states (kept uniform per CHECK constraint in migration 017):
  healthy        — token works, expiry is comfortable
  expiring_soon  — token works but expires < 7 days (where applicable)
  expired        — token rejected for expiry reasons
  invalid        — credentials wrong / scopes missing / account banned
  unknown        — never probed
"""

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx

from ..config import settings
from ..database import get_supabase
from . import crypto
from .google_ads import _get_access_token as _google_ads_token

logger = logging.getLogger(__name__)

_TIMEOUT = 8.0


# ── individual probes ─────────────────────────────────────────────────────────

def check_meta(access_token: Optional[str], pixel_id: Optional[str] = None) -> dict:
    """
    Validates the Meta access token using `/me` (Authorization: Bearer header) —
    works without APP_SECRET and without requiring the developer account that owns
    the app to have completed Developer Registration. Falls through to `debug_token`
    only as optional expiry enrichment when app credentials are present.
    """
    if not access_token:
        return {"status": "unknown", "error": "no token configured"}
    try:
        me = httpx.get(
            "https://graph.facebook.com/v19.0/me",
            params={"fields": "id"},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=_TIMEOUT,
        )
        body = me.json()
        if me.status_code != 200 or not body.get("id"):
            err = (body.get("error") or {}).get("message") or me.text[:200]
            # Code 190 means token itself is rejected (expired/revoked/bad signature)
            code = (body.get("error") or {}).get("code")
            return {"status": "expired" if code == 190 else "invalid", "error": err}
    except Exception as exc:
        return {"status": "invalid", "error": f"{type(exc).__name__}: {exc}"}

    # Token works. Try debug_token for expiry info — only if APP credentials
    # are configured AND the developer account is active. Failure here is
    # informational only and doesn't downgrade the status.
    if settings.META_APP_ID and settings.META_APP_SECRET:
        try:
            r = httpx.get(
                "https://graph.facebook.com/v19.0/debug_token",
                params={"input_token": access_token},
                headers={"Authorization": f"Bearer {settings.META_APP_ID}|{settings.META_APP_SECRET}"},
                timeout=_TIMEOUT,
            )
            if r.status_code != 200:
                err_code = ((r.json().get("error") or {}).get("code")) if r.content else None
                logger.warning(
                    "integrations_health: optional /debug_token HTTP %s (code=%s) ignored because /me succeeded",
                    r.status_code,
                    err_code,
                )
                return {"status": "healthy", "expires_at": None}
            data = (r.json().get("data") or {})
            if data.get("is_valid"):
                expires = int(data.get("expires_at") or 0)
                now = time.time()
                if expires and expires - now < 7 * 86400 and expires > now:
                    return {"status": "expiring_soon", "expires_at": expires}
                if expires and expires <= now:
                    return {"status": "expired"}
                return {"status": "healthy", "expires_at": expires or None, "never_expires": expires == 0}
            # debug_token failed — that's fine if /me passed. Mark healthy
            # but signal we can't read expiry. Keeps the dashboard green
            # when the only failure is the agency's dev-registration step.
            logger.warning("integrations_health: optional /debug_token is_valid=False ignored because /me succeeded")
            return {"status": "healthy", "expires_at": None}
        except Exception as exc:
            logger.warning("integrations_health: optional /debug_token exception (%s) ignored", type(exc).__name__)
            return {"status": "healthy", "expires_at": None}
    return {"status": "healthy", "expires_at": None}


def check_google_ads(
    customer_id: Optional[str],
    refresh_token: Optional[str],
    login_customer_id: Optional[str] = None,
) -> dict:
    """
    Refreshes the access token and runs a 1-row query against the customer.
    `login_customer_id` is the per-client MCC; falls back to the agency-wide
    GOOGLE_ADS_MANAGER_ID env var.
    """
    if not (customer_id and refresh_token):
        return {"status": "unknown", "error": "no customer_id or refresh_token"}
    if not (settings.GOOGLE_ADS_OAUTH_CLIENT_ID and settings.GOOGLE_ADS_OAUTH_CLIENT_SECRET and settings.GOOGLE_ADS_DEVELOPER_TOKEN):
        return {"status": "unknown", "error": "Google Ads OAuth env vars missing"}
    try:
        token = _google_ads_token(
            settings.GOOGLE_ADS_OAUTH_CLIENT_ID,
            settings.GOOGLE_ADS_OAUTH_CLIENT_SECRET,
            refresh_token,
        )
        if not token:
            return {"status": "expired", "error": "refresh_token rejected"}
        clean_cid = customer_id.replace("-", "").replace(" ", "")
        # Probe a customer-scoped endpoint that actually exists across
        # Google Ads API versions. googleAds:search with a one-row query
        # validates: OAuth token → developer token → customer access.
        # We try the current versions in order; first non-404 wins.
        headers = {
            "Authorization":   f"Bearer {token}",
            "developer-token": settings.GOOGLE_ADS_DEVELOPER_TOKEN,
            "Content-Type":    "application/json",
        }
        mcc = login_customer_id or settings.GOOGLE_ADS_MANAGER_ID
        if mcc:
            headers["login-customer-id"] = mcc.replace("-", "")

        r = None
        for version in ("v23", "v22", "v21", "v20", "v19"):
            r = httpx.post(
                f"https://googleads.googleapis.com/{version}/customers/{clean_cid}/googleAds:search",
                headers=headers,
                # No pageSize — Google rejects it alongside LIMIT in the query.
                json={"query": "SELECT customer.id FROM customer LIMIT 1"},
                timeout=_TIMEOUT,
            )
            if r.status_code == 404:
                continue
            if r.status_code == 400 and "UNSUPPORTED_VERSION" in r.text:
                continue
            break
        if r is None:
            return {"status": "invalid", "error": "no version returned a response"}
        if r.status_code == 200:
            return {"status": "healthy"}
        if r.status_code == 401:
            return {"status": "expired", "error": "OAuth token rejected"}
        if r.status_code == 403:
            txt = r.text
            if "USER_PERMISSION_DENIED" in txt:
                hint = ("conta-cliente sem acesso. Defina GOOGLE_ADS_MANAGER_ID "
                        "(MCC) no Railway ou conceda acesso ao usuário OAuth.")
                return {"status": "invalid", "error": hint}
            if "DEVELOPER_TOKEN" in txt:
                return {"status": "invalid", "error": "developer token não aprovado/ inválido"}
            return {"status": "invalid", "error": "acesso negado: " + txt[:2000]}
        return {"status": "invalid", "error": f"HTTP {r.status_code}: {r.text[:2000]}"}
    except Exception as exc:
        return {"status": "invalid", "error": f"{type(exc).__name__}: {exc}"}


def check_ga4(measurement_id: Optional[str], api_secret: Optional[str]) -> dict:
    """Sends a debug event to GA4. Returns the validation_messages payload."""
    if not (measurement_id and api_secret):
        return {"status": "unknown", "error": "no measurement_id or api_secret"}
    try:
        r = httpx.post(
            "https://www.google-analytics.com/debug/mp/collect",
            params={"measurement_id": measurement_id, "api_secret": api_secret},
            json={
                "client_id": "health.check",
                "events": [{"name": "page_view", "params": {}}],
            },
            timeout=_TIMEOUT,
        )
        if r.status_code != 200:
            return {"status": "invalid", "error": f"HTTP {r.status_code}"}
        body = r.json()
        msgs = body.get("validationMessages") or []
        if msgs:
            return {"status": "invalid", "error": str(msgs[0])[:200]}
        return {"status": "healthy"}
    except Exception as exc:
        return {"status": "invalid", "error": f"{type(exc).__name__}: {exc}"}


def check_tiktok(access_token: Optional[str], pixel_code: Optional[str] = None) -> dict:
    """Validates a TikTok Events API Business Token.

    Uses the Events API with an empty data array — the correct validation method for
    Business tokens (the /oauth2/access_token_info/ endpoint only accepts OAuth2 tokens
    and returns an empty body for Business tokens, causing JSONDecodeError).

    Expected outcome when token is valid: TikTok returns code 40001 (empty data array)
    or similar validation error — which confirms the token authenticated successfully.
    Auth errors (40003/40004) indicate an invalid or expired token.
    """
    if not access_token:
        return {"status": "unknown", "error": "no token configured"}
    _pixel = pixel_code or "HEALTH_CHECK"
    try:
        r = httpx.post(
            "https://business-api.tiktok.com/open_api/v1.3/event/track/",
            headers={"Access-Token": access_token, "Content-Type": "application/json"},
            json={"pixel_code": _pixel, "data": []},
            timeout=_TIMEOUT,
        )
        if not r.text:
            return {"status": "invalid", "error": "empty response — token may be invalid"}
        body = r.json()
        code = body.get("code", -1)
        # TikTok auth error codes: 40100=auth failed, 40101=expired, 40102=missing,
        # 40103=revoked, 40104=empty. 40004=expired (legacy range).
        if code in (40004, 40100, 40101, 40102, 40103, 40104):
            return {"status": "invalid", "error": body.get("message", f"auth error code={code}")[:200]}
        # Any other code (including 40001/40002 "no data/invalid pixel") means auth passed → healthy
        return {"status": "healthy"}
    except Exception as exc:
        return {"status": "invalid", "error": f"{type(exc).__name__}: {exc}"}


def check_pinterest(ad_account_id: Optional[str], access_token: Optional[str]) -> dict:
    """
    Validates a Conversions API token. These tokens are write-only (no ads:read
    or user_accounts:read), so we can't validate by reading. Instead we POST an
    empty event batch to the conversions endpoint and read the auth outcome:

      401/403  → token rejected / wrong scopes  → expired
      400      → token authenticated, payload invalid (expected) → healthy
      200      → accepted → healthy

    Sending data:[] never creates a real conversion.
    """
    if not (ad_account_id and access_token):
        return {"status": "unknown", "error": "no ad_account_id or token"}
    try:
        r = httpx.post(
            f"https://api.pinterest.com/v5/ad_accounts/{ad_account_id}/events",
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
            json={"data": []},
            timeout=_TIMEOUT,
        )
        if r.status_code in (200, 400):
            return {"status": "healthy"}
        if r.status_code in (401, 403):
            return {"status": "expired", "error": r.text[:200]}
        return {"status": "invalid", "error": f"HTTP {r.status_code}: {r.text[:200]}"}
    except Exception as exc:
        return {"status": "invalid", "error": f"{type(exc).__name__}: {exc}"}


def check_shopify(shop_domain: Optional[str], access_token: Optional[str]) -> dict:
    """Calls /admin/api/{ver}/shop.json — the cheapest authenticated probe."""
    if not (shop_domain and access_token):
        return {"status": "unknown", "error": "no domain or token"}
    try:
        r = httpx.get(
            f"https://{shop_domain}/admin/api/2024-10/shop.json",
            headers={
                "X-Shopify-Access-Token": access_token,
                "Accept":                 "application/json",
            },
            timeout=_TIMEOUT,
        )
        if r.status_code == 200:
            return {"status": "healthy"}
        if r.status_code in (401, 403):
            return {"status": "invalid", "error": "token rejected by Shopify"}
        return {"status": "invalid", "error": f"HTTP {r.status_code}"}
    except Exception as exc:
        return {"status": "invalid", "error": f"{type(exc).__name__}: {exc}"}


# ── aggregate ────────────────────────────────────────────────────────────────

_PLATFORM_COLS = {
    "meta":       ("meta_token_health",       "meta_token_expires_at",         "meta_last_error"),
    "google_ads": ("google_ads_token_health", "google_ads_token_checked_at",   "google_ads_token_error"),
    "ga4":        ("ga4_health",              "ga4_checked_at",                "ga4_error"),
    "tiktok":     ("tiktok_token_health",     "tiktok_token_checked_at",       "tiktok_token_error"),
    "pinterest":  ("pinterest_token_health",  "pinterest_token_checked_at",    "pinterest_token_error"),
    "shopify":    ("shopify_health",          "shopify_checked_at",            "shopify_error"),
}


def check_all(client: dict, persist: bool = True) -> dict:
    """
    Run every probe for one client row. Returns a dict keyed by platform,
    each value `{status, last_checked, expires_at?, error?, configured: bool}`.

    `client` must include the credential columns selected from `clients`.
    When `persist=True`, also writes the result back to the matching
    `<platform>_health` / `<platform>_checked_at` columns.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    results: dict[str, dict] = {}

    results["meta"]       = check_meta(client.get("meta_access_token"), client.get("meta_pixel_id"))
    results["google_ads"] = check_google_ads(
        client.get("google_ads_customer_id"),
        client.get("google_ads_refresh_token"),
        client.get("google_ads_login_customer_id"),
    )
    results["ga4"]        = check_ga4(client.get("ga4_measurement_id"), client.get("ga4_api_secret"))
    results["tiktok"]     = check_tiktok(client.get("tiktok_access_token"), client.get("tiktok_pixel_id"))
    results["pinterest"]  = check_pinterest(
        client.get("pinterest_ad_account_id"), client.get("pinterest_access_token"),
    )
    results["shopify"]    = check_shopify(
        client.get("shopify_store_domain") or client.get("shopify_domain"),
        client.get("shopify_access_token"),
    )

    for platform, info in results.items():
        info["configured"] = info.get("status") != "unknown" or info.get("error") not in (
            "no token configured", "no customer_id or refresh_token",
            "no measurement_id or api_secret", "no domain or token",
        )
        info["last_checked"] = now_iso

    if not persist:
        return results

    sb = get_supabase()
    update: dict = {}
    for platform, info in results.items():
        cols = _PLATFORM_COLS.get(platform)
        if not cols:
            continue
        health_col, checked_col, error_col = cols
        # Meta uses its own (existing) columns for health + expires_at and lacks
        # a dedicated error column, so we skip the error part to stay schema-safe.
        if platform == "meta":
            update[health_col]  = info["status"]
            if info.get("expires_at"):
                update[checked_col] = datetime.fromtimestamp(info["expires_at"], tz=timezone.utc).isoformat()
            elif info.get("never_expires"):
                update[checked_col] = None
            continue
        update[health_col]  = info["status"]
        update[checked_col] = now_iso
        if info.get("error"):
            update[error_col] = info["error"][:500]
        else:
            update[error_col] = None

    try:
        sb.table("clients").update(update).eq("id", client["id"]).execute()
    except Exception as exc:
        logger.warning("integrations_health persist failed for %s: %s", client.get("pixel_id"), exc)

    return results


_SOURCE_SYSTEM_TO_PROBE = {
    "meta_ads":   "meta",
    "google_ads": "google_ads",
    "shopify":    "shopify",
    "ga4":        "ga4",
}

_DEFAULT_SLA_HOURS = {
    "meta_ads":   24,
    "google_ads": 24,
    "ga4":        24,
    "shopify":    24,
}


def _compute_health_state(
    *,
    source_system: str,
    source_state: str,
    probe_status: Optional[str],
    probe_configured: bool,
    last_data_at: Optional[str],
    sla_hours: int,
    missing_days_30d: Optional[int],
    now_utc: datetime,
) -> str:
    """Deterministic Data Health state resolver (DH-01)."""
    st = (source_state or "").strip().upper()
    if st in ("NOT_CONTRACTED", "NOT_APPLICABLE"):
        return "NOT_APPLICABLE"
    if probe_status in ("expired", "invalid"):
        return "FAILED"
    if st in ("PERMISSION_DENIED", "ACCESS_MISSING", "ERROR"):
        return "FAILED"
    if not probe_configured and st in ("MISSING", ""):
        return "UNCONFIGURED"

    age_hours: Optional[float] = None
    if last_data_at:
        try:
            dt = datetime.fromisoformat(str(last_data_at).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            age_hours = max(0.0, (now_utc - dt).total_seconds() / 3600.0)
        except Exception:
            age_hours = None

    if age_hours is None:
        if st == "NO_DATA":
            return "PARTIAL"
        return "DELAYED" if probe_configured else "UNCONFIGURED"
    if age_hours > sla_hours * 2:
        return "FAILED"
    if age_hours > sla_hours:
        return "DELAYED"
    if missing_days_30d is not None and missing_days_30d > 0:
        return "PARTIAL"
    if st == "PARTIAL":
        return "PARTIAL"
    return "HEALTHY"


def _sync_core_data_sources_health(
    sb,
    client: dict,
    probe_results: dict,
    *,
    now_utc: Optional[datetime] = None,
) -> int:
    """
    Persist Data Health metadata (`health_state`, `sla_hours`, `completeness_30d`,
    `missing_days_30d`) on `public.core_data_sources` for a client.
    Preserves existing `source_state` for backwards compatibility with H7/H8.
    """
    slug = client.get("client_id")
    client_uuid = client.get("id")
    if not slug or not client_uuid:
        return 0

    ref_now = now_utc or datetime.now(timezone.utc)
    end_d = ref_now.date() - timedelta(days=1)
    start_d = ref_now.date() - timedelta(days=30)

    try:
        ds_rows = (
            sb.table("core_data_sources")
            .select("id, source_key, source_system, source_state, last_data_at")
            .eq("client_id", slug)
            .execute()
        ).data or []
    except Exception as exc:
        logger.debug("integrations_health: core_data_sources read failed for %s: %s", slug, exc)
        return 0

    if not ds_rows:
        return 0

    # 30-day completeness for ad_spend channels (meta_ads / google_ads)
    spend_days_by_ch: dict[str, set[str]] = {"meta_ads": set(), "google_ads": set()}
    try:
        sp_rows = (
            sb.table("ad_spend")
            .select("channel, date")
            .eq("client_id", client_uuid)
            .gte("date", start_d.isoformat())
            .lte("date", end_d.isoformat())
            .execute()
        ).data or []
        for r in sp_rows:
            ch = r.get("channel")
            if ch in spend_days_by_ch and r.get("date"):
                spend_days_by_ch[ch].add(str(r["date"])[:10])
    except Exception as exc:
        logger.debug("integrations_health: ad_spend 30d lookup failed for %s: %s", slug, exc)

    updated = 0
    now_iso = ref_now.isoformat()

    for row in ds_rows:
        src_sys = (row.get("source_system") or "").strip().lower()
        probe_key = _SOURCE_SYSTEM_TO_PROBE.get(src_sys)
        probe_info = probe_results.get(probe_key) if probe_key else None
        probe_status = probe_info.get("status") if isinstance(probe_info, dict) else None
        probe_configured = bool(probe_info.get("configured")) if isinstance(probe_info, dict) else False

        sla_hours = _DEFAULT_SLA_HOURS.get(src_sys, 24)
        effective_last_data_at = row.get("last_data_at")
        if src_sys == "shopify":
            if client.get("shopify_sync_enabled"):
                sla_hours = 2
            sync_at = client.get("shopify_last_sync_at")
            if sync_at:
                try:
                    dt_sync = datetime.fromisoformat(str(sync_at).replace("Z", "+00:00"))
                    if dt_sync.tzinfo is None:
                        dt_sync = dt_sync.replace(tzinfo=timezone.utc)
                    dt_row = None
                    if effective_last_data_at:
                        dt_row = datetime.fromisoformat(str(effective_last_data_at).replace("Z", "+00:00"))
                        if dt_row.tzinfo is None:
                            dt_row = dt_row.replace(tzinfo=timezone.utc)
                    if dt_row is None or dt_sync > dt_row:
                        effective_last_data_at = dt_sync.isoformat()
                except Exception:
                    pass

        completeness_30d: Optional[float] = None
        missing_days_30d: Optional[int] = None
        if src_sys in spend_days_by_ch:
            present = len(spend_days_by_ch[src_sys])
            if present > 0:
                completeness_30d = round(min(1.0, present / 30.0), 4)
                missing_days_30d = max(0, 30 - present)

        health_state = _compute_health_state(
            source_system=src_sys,
            source_state=row.get("source_state") or "",
            probe_status=probe_status,
            probe_configured=probe_configured,
            last_data_at=effective_last_data_at,
            sla_hours=sla_hours,
            missing_days_30d=missing_days_30d,
            now_utc=ref_now,
        )

        patch = {
            "health_state":     health_state,
            "sla_hours":        sla_hours,
            "completeness_30d": completeness_30d,
            "missing_days_30d": missing_days_30d,
            "updated_at":       now_iso,
        }
        if effective_last_data_at and effective_last_data_at != row.get("last_data_at"):
            patch["last_data_at"] = effective_last_data_at
        try:
            sb.table("core_data_sources").update(patch).eq("id", row["id"]).execute()
            updated += 1
        except Exception as exc:
            if "42703" in str(exc) or "health_state" in str(exc).lower():
                logger.debug("integrations_health: migration 096 columns unavailable yet: %s", exc)
                break
            logger.warning("integrations_health: core_data_sources update failed %s/%s: %s", slug, row.get("source_key"), exc)

    return updated


def run_hourly_for_all_clients() -> dict:
    """Cron entry point — probe every active client once an hour and sync Data Health."""
    sb = get_supabase()
    try:
        clients = (
            sb.table("clients")
            .select(
                "id, client_id, pixel_id, shopify_sync_enabled, shopify_last_sync_at, "
                "meta_access_token, meta_pixel_id, "
                "google_ads_customer_id, google_ads_refresh_token, google_ads_login_customer_id, "
                "ga4_measurement_id, ga4_api_secret, "
                "tiktok_pixel_id, tiktok_access_token, "
                "pinterest_ad_account_id, pinterest_access_token, "
                "shopify_store_domain, shopify_domain, shopify_access_token"
            )
            .eq("is_active", True)
            .execute()
        ).data or []
    except Exception as exc:
        logger.error("integrations_health: client load failed: %s", exc)
        return {"clients": 0, "rows": 0, "errors": [f"client_load: {type(exc).__name__}"]}

    sources_updated = 0
    errors: list[str] = []

    for c in clients:
        slug = c.get("client_id") or c.get("pixel_id") or c.get("id")
        try:
            # Credentials are encrypted at rest (enc:v1:). Decrypt before probing,
            # otherwise every probe authenticates with ciphertext and fails — which
            # silently marked every client broken each hour until a manual re-test.
            decrypted = crypto.decrypt_client_secrets(c)
            probe_results = check_all(decrypted, persist=True)
            sources_updated += _sync_core_data_sources_health(sb, decrypted, probe_results)
        except Exception as exc:
            logger.warning("integrations_health: %s failed: %s", slug, exc)
            errors.append(f"{slug}: {type(exc).__name__}")

    logger.info("integrations_health: checked %d clients (%d core_data_sources updated)", len(clients), sources_updated)
    return {"clients": len(clients), "rows": sources_updated, "errors": errors}
