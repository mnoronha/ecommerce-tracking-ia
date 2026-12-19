"""
Ad spend sync — pulls yesterday's spend from Google Ads and TikTok Marketing APIs
and upserts into the `ad_spend` table.

Google Ads: uses the same OAuth credentials already stored per-client
(google_ads_customer_id + google_ads_refresh_token + shared agency tokens).

TikTok: requires tiktok_advertiser_id + tiktok_access_token on the client row.
The Events API access_token doubles as the Marketing API token when the app has
the right permissions; no separate token needed.

Scheduler: runs daily at 06:00 UTC (after midnight UTC closes the previous day).
"""

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import httpx

from ..config import settings
from ..database import get_supabase
from ..services import crypto

logger = logging.getLogger(__name__)

_GOOGLE_ADS_API      = "https://googleads.googleapis.com/v23"
_TOKEN_URL           = "https://oauth2.googleapis.com/token"
_TIKTOK_REPORT       = "https://business-api.tiktok.com/open_api/v1.3/report/integrated/get/"
_META_INSIGHTS       = "https://graph.facebook.com/v19.0/act_{account_id}/insights"
_PINTEREST_ANALYTICS = "https://api.pinterest.com/v5/ad_accounts/{ad_account_id}/analytics"

_token_cache: dict = {}


# ── OAuth helper (shared with google_ads.py pattern) ─────────────────────────

def _get_google_token(refresh_token: str) -> Optional[str]:
    import time
    now = time.time()
    key = refresh_token[:16]
    cached = _token_cache.get(key, {})
    if cached.get("token") and cached.get("expires_at", 0) > now + 60:
        return cached["token"]
    try:
        resp = httpx.post(
            _TOKEN_URL,
            data={
                "client_id":     settings.GOOGLE_ADS_OAUTH_CLIENT_ID,
                "client_secret": settings.GOOGLE_ADS_OAUTH_CLIENT_SECRET,
                "refresh_token": refresh_token,
                "grant_type":    "refresh_token",
            },
            timeout=10.0,
        )
        if resp.status_code == 200:
            data = resp.json()
            _token_cache[key] = {"token": data["access_token"], "expires_at": now + data.get("expires_in", 3600)}
            return _token_cache[key]["token"]
    except Exception as exc:
        logger.warning("spend_sync: google token refresh failed: %s", exc)
    return None


# ── Google Ads spend ──────────────────────────────────────────────────────────

_ECOMMERCE_PLATFORMS = frozenset({
    "shopify", "vnda", "nuvemshop", "woocommerce", "vtex", "magento", "tray", "yampi",
})

_GOOGLE_LEAD_CATEGORIES = frozenset({
    "SUBMIT_LEAD_FORM",
    "CONTACT",
    "PHONE_CALL_LEAD",
    "BOOK_APPOINTMENT",
    "QUALIFIED_LEAD",
    "CONVERTED_LEAD",
    "IMPORTED_LEAD",
    "GET_DIRECTIONS",
    "SIGNUP",
    "DEFAULT",
})


def is_lead_gen_client(client_row: dict) -> bool:
    """Return True for non-ecommerce lead-generation clients (e.g., Clinica, Zipper, Spiti)."""
    plat = str((client_row or {}).get("ecommerce_platform") or "").strip().lower()
    return plat not in _ECOMMERCE_PLATFORMS


def _fetch_google_spend(
    customer_id: str,
    refresh_token: str,
    target_date: date,
    manager_id: Optional[str] = None,
    manual_physical_campaigns: Optional[list[str]] = None,
    is_lead_gen: bool = False,
) -> Optional[dict]:
    """
    Query Google Ads Reporting API for spend on target_date.
    Separates physical-store campaigns ("Loja física") and fixed-1.0 non-purchase actions
    so `conversions` / `conversion_value` in `ad_spend` reflect ONLY online PURCHASE actions.
    """
    if not all([settings.GOOGLE_ADS_DEVELOPER_TOKEN, settings.GOOGLE_ADS_OAUTH_CLIENT_ID, settings.GOOGLE_ADS_OAUTH_CLIENT_SECRET]):
        return None

    token = _get_google_token(refresh_token)
    if not token:
        return None

    clean_cid = customer_id.replace("-", "").replace(" ", "")
    date_str  = target_date.isoformat()

    query_spend = (
        f"SELECT campaign.name, metrics.cost_micros, metrics.impressions, metrics.clicks "
        f"FROM campaign "
        f"WHERE segments.date = '{date_str}'"
    )
    query_conv = (
        f"SELECT campaign.name, segments.conversion_action_category, "
        f"metrics.conversions, metrics.conversions_value "
        f"FROM campaign "
        f"WHERE segments.date = '{date_str}'"
    )

    headers = {
        "Authorization":           f"Bearer {token}",
        "developer-token":         settings.GOOGLE_ADS_DEVELOPER_TOKEN,
        "Content-Type":            "application/json",
    }
    if manager_id:
        headers["login-customer-id"] = manager_id.replace("-", "").replace(" ", "")

    url = f"{_GOOGLE_ADS_API}/customers/{clean_cid}/googleAds:search"
    try:
        from ..core.ads_optimizations import classify_campaign_scope

        resp = httpx.post(url, json={"query": query_spend}, headers=headers, timeout=30.0)
        if resp.status_code != 200:
            logger.warning("google_spend: HTTP %s for customer %s: %s", resp.status_code, customer_id, resp.text[:200])
            return None
        results = (resp.json().get("results") or [])
        total_spend_micros = 0
        total_impressions  = 0
        total_clicks       = 0
        for row in results:
            m = row.get("metrics") or {}
            total_spend_micros   += int(m.get("costMicros", 0))
            total_impressions    += int(m.get("impressions", 0))
            total_clicks         += int(m.get("clicks", 0))

        online_purchases = 0.0
        online_conv_value = 0.0
        local_conversions = 0.0
        resp_c = httpx.post(url, json={"query": query_conv}, headers=headers, timeout=30.0)
        if resp_c.status_code == 200:
            for row in (resp_c.json().get("results") or []):
                cname = str((row.get("campaign") or {}).get("name") or "")
                seg = row.get("segments") or {}
                cat = str(seg.get("conversionActionCategory") or "").upper()
                m = row.get("metrics") or {}
                cv = float(m.get("conversions", 0) or 0)
                val = float(m.get("conversionsValue", 0) or 0)
                scope = classify_campaign_scope(cname, manual_physical_campaigns=manual_physical_campaigns).get("campaign_scope")
                if scope == "Loja física":
                    local_conversions += cv
                elif cat == "PURCHASE":
                    # Guard: fixed-1.0 actions (val == cv and cv >= 1 with no real order value) never sum into online revenue
                    online_purchases += cv
                    if not (cv > 0 and abs(val - cv) < 1e-6):
                        online_conv_value += val
                elif is_lead_gen and cat in _GOOGLE_LEAD_CATEGORIES:
                    online_purchases += cv
                    if not (cv > 0 and abs(val - cv) < 1e-6):
                        online_conv_value += val

        return {
            "spend":             round(total_spend_micros / 1_000_000, 2),
            "impressions":       total_impressions,
            "clicks":            total_clicks,
            "conversions":       round(online_purchases, 2),
            "conversion_value":  round(online_conv_value, 2),
            "local_conversions": round(local_conversions, 2),
        }
    except Exception as exc:
        logger.warning("google_spend: fetch failed for %s: %s", customer_id, exc)
        return None


# ── TikTok spend ──────────────────────────────────────────────────────────────

def _fetch_tiktok_spend(advertiser_id: str, access_token: str, target_date: date) -> Optional[dict]:
    """
    Query TikTok Marketing API Reporting for spend on target_date.
    Returns dict with spend/impressions/clicks/conversions or None on failure.
    """
    date_str = target_date.isoformat()
    params = {
        "advertiser_id": advertiser_id,
        "report_type":   "BASIC",
        "dimensions":    '["stat_time_day"]',
        "metrics":       '["spend","impressions","clicks","total_complete_payment_event_count"]',
        "data_level":    "AUCTION_ADVERTISER",
        "start_date":    date_str,
        "end_date":      date_str,
        "page_size":     1,
    }
    headers = {"Access-Token": access_token}
    try:
        resp = httpx.get(_TIKTOK_REPORT, params=params, headers=headers, timeout=30.0)
        body = resp.json()
        if body.get("code") != 0:
            logger.warning(
                "tiktok_spend: API error %s for advertiser %s — code=%s msg=%s raw=%s",
                resp.status_code, advertiser_id,
                body.get("code"), body.get("message", ""),
                str(body)[:300],
            )
            return None
        rows = (body.get("data") or {}).get("list") or []
        if not rows:
            return {"spend": 0.0, "impressions": 0, "clicks": 0, "conversions": 0.0}
        m = rows[0].get("metrics") or {}
        return {
            "spend":       round(float(m.get("spend", 0)), 2),
            "impressions": int(m.get("impressions", 0)),
            "clicks":      int(m.get("clicks", 0)),
            "conversions": round(float(m.get("total_complete_payment_event_count", 0)), 2),
        }
    except Exception as exc:
        logger.warning("tiktok_spend: fetch failed for %s: %s", advertiser_id, exc)
        return None


# ── Meta Ads spend ────────────────────────────────────────────────────────────

_META_PURCHASE_ACTION_PRIORITY = (
    "purchase",
    "omni_purchase",
    "offsite_conversion.fb_pixel_purchase",
)

_META_LEAD_ACTION_PRIORITY = (
    "lead",
    "onsite_conversion.lead_grouped",
    "offsite_conversion.fb_pixel_lead",
    "onsite_conversion.messaging_conversation_started_7d",
    "onsite_conversion.messaging_first_reply",
    "contact_total",
)


def _extract_meta_action_metric(items: list, priority: tuple[str, ...]) -> float:
    """Extract canonical count or value from Meta `actions`/`action_values` without double-counting."""
    if not items:
        return 0.0
    for action_type in priority:
        matched: list[float] = []
        for entry in items:
            if not isinstance(entry, dict) or entry.get("action_type") != action_type:
                continue
            try:
                matched.append(float(entry.get("value") or 0))
            except (TypeError, ValueError):
                pass
        if matched:
            return sum(matched)
    return 0.0


def _extract_meta_purchase_metric(items: list) -> float:
    """Extract canonical purchase count or value from Meta `actions`/`action_values` without double-counting."""
    return _extract_meta_action_metric(items, _META_PURCHASE_ACTION_PRIORITY)


def _fetch_meta_spend(
    ad_account_id: str,
    access_token: str,
    target_date: date,
    *,
    is_lead_gen: bool = False,
) -> Optional[dict]:
    """
    Query Meta Marketing API for account-level spend on target_date.
    Uses `level=account` so we get a single aggregated row.
    """
    clean_id  = ad_account_id.removeprefix("act_")
    date_str  = target_date.isoformat()
    url       = _META_INSIGHTS.format(account_id=clean_id)
    try:
        resp = httpx.get(
            url,
            params={
                "fields":     "spend,impressions,clicks,actions,action_values",
                "time_range": f'{{"since":"{date_str}","until":"{date_str}"}}',
                "level":      "account",
            },
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=15.0,
        )
        if resp.status_code != 200:
            logger.warning("meta_spend: HTTP %s for act_%s: %s", resp.status_code, clean_id, resp.text[:200])
            return None
        rows = resp.json().get("data") or []
        if not rows:
            return {"spend": 0.0, "impressions": 0, "clicks": 0, "conversions": 0.0, "conversion_value": 0.0}
        row = rows[0]
        if is_lead_gen:
            conversions = _extract_meta_action_metric(row.get("actions") or [], _META_LEAD_ACTION_PRIORITY)
            conv_value = _extract_meta_action_metric(row.get("action_values") or [], _META_LEAD_ACTION_PRIORITY)
        else:
            conversions = _extract_meta_purchase_metric(row.get("actions") or [])
            conv_value = _extract_meta_purchase_metric(row.get("action_values") or [])
        return {
            "spend":            round(float(row.get("spend") or 0), 2),
            "impressions":      int(row.get("impressions") or 0),
            "clicks":           int(row.get("clicks") or 0),
            "conversions":      round(conversions, 2),
            "conversion_value": round(conv_value, 2),
        }
    except Exception as exc:
        logger.warning("meta_spend: fetch failed for act_%s: %s", clean_id, exc)
        return None


# ── Pinterest Ads spend ───────────────────────────────────────────────────────

def _fetch_pinterest_spend(ad_account_id: str, access_token: str, target_date: date) -> Optional[dict]:
    """
    Query Pinterest Ads Analytics API v5 for account-level spend on target_date.
    Returns dict with spend/impressions/clicks/conversions or None on failure.

    Pinterest returns values in the account's currency (usually BRL for BR accounts).
    SPEND_IN_DOLLAR field name is misleading — it's in account currency, not USD.
    """
    url      = _PINTEREST_ANALYTICS.format(ad_account_id=ad_account_id)
    date_str = target_date.isoformat()
    try:
        resp = httpx.get(
            url,
            params={
                "start_date":  date_str,
                "end_date":    date_str,
                "columns":     "SPEND_IN_DOLLAR,IMPRESSION_1,OUTBOUND_CLICK_1,TOTAL_CHECKOUT",
                "granularity": "DAY",
            },
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=15.0,
        )
        if resp.status_code != 200:
            logger.warning(
                "pinterest_spend: HTTP %s for %s — raw=%s",
                resp.status_code, ad_account_id, resp.text[:300],
            )
            return None
        # Pinterest v5 analytics response: {"value": [...], "summary_no_filter": {...}}
        body = resp.json()
        rows = body.get("value") if isinstance(body, dict) else body
        if not rows:
            return {"spend": 0.0, "impressions": 0, "clicks": 0, "conversions": 0.0}
        row = rows[0]
        return {
            "spend":       round(float(row.get("SPEND_IN_DOLLAR") or 0), 2),
            "impressions": int(row.get("IMPRESSION_1") or 0),
            "clicks":      int(row.get("OUTBOUND_CLICK_1") or 0),
            "conversions": round(float(row.get("TOTAL_CHECKOUT") or 0), 2),
        }
    except Exception as exc:
        logger.warning("pinterest_spend: fetch failed for %s: %s", ad_account_id, exc)
        return None


# ── Upsert helper ─────────────────────────────────────────────────────────────

def _upsert_spend(client_id: str, channel: str, target_date: date, metrics: dict) -> None:
    sb = get_supabase()
    row = {
        "client_id":        client_id,
        "channel":          channel,
        "date":             target_date.isoformat(),
        "spend":            metrics["spend"],
        "impressions":      metrics["impressions"],
        "clicks":           metrics["clicks"],
        "conversions":      metrics["conversions"],
        "conversion_value": metrics.get("conversion_value", 0),
        "updated_at":       datetime.now(timezone.utc).isoformat(),
    }
    try:
        sb.table("ad_spend").upsert(row, on_conflict="client_id,channel,date").execute()
    except Exception as exc:
        logger.warning("spend_sync: upsert failed for %s/%s/%s: %s", client_id, channel, target_date, exc)


# ── Scheduler entry point ─────────────────────────────────────────────────────

DEFAULT_DAILY_LOOKBACK_DAYS = 3
_OPTIONAL_SPEND_CHANNELS = frozenset({"tiktok_ads", "pinterest_ads"})


def _active_optional_channel_pairs(sb, lookback_days: int = 90) -> set[tuple[str, str]]:
    """Return `(client_id, channel)` pairs for optional channels (TikTok/Pinterest) that have real recent spend history."""
    cutoff = (datetime.now(timezone.utc).date() - timedelta(days=lookback_days)).isoformat()
    try:
        res = (
            sb.table("ad_spend")
            .select("client_id, channel")
            .in_("channel", list(_OPTIONAL_SPEND_CHANNELS))
            .gte("date", cutoff)
            .execute()
        )
        return {
            (str(r["client_id"]), str(r["channel"]))
            for r in (res.data or [])
            if r.get("client_id") and r.get("channel")
        }
    except Exception:
        return set()


def run_daily_spend_sync(lookback_days: int = DEFAULT_DAILY_LOOKBACK_DAYS) -> dict:
    """
    Pull rolling `D-lookback_days .. D-1` ad spend (default 3 days) for every active
    client and upsert idempotently into `ad_spend`. Rolling 3-day window automatically
    self-heals single-day outages (e.g. DB/API maintenance windows) without extra jobs.
    Inactive optional channels (TikTok/Pinterest without recent spend history) record
    warnings rather than fatal errors so the job stays `SUCCEEDED`.
    Called daily at 06:00 UTC.
    """
    days_n = max(1, int(lookback_days))
    today_utc = datetime.now(timezone.utc).date()
    target_dates = [today_utc - timedelta(days=offset) for offset in range(days_n, 0, -1)]
    sb = get_supabase()

    try:
        clients = (
            sb.table("clients")
            .select(
                "id, client_id, pixel_id, ecommerce_platform, "
                "meta_ad_account_id, meta_access_token, "
                "google_ads_customer_id, google_ads_refresh_token, google_ads_login_customer_id, "
                "tiktok_advertiser_id, tiktok_access_token, "
                "pinterest_ad_account_id, pinterest_access_token"
            )
            .eq("is_active", True)
            .execute()
        )
    except Exception as exc:
        logger.error("spend_sync: clients query failed: %s", exc)
        return {"clients": 0, "rows": 0, "days": days_n, "errors": [f"clients_query: {type(exc).__name__}"], "warnings": []}

    active_optional = _active_optional_channel_pairs(sb)
    rows_written = 0
    errors: list[str] = []
    warnings: list[str] = []
    client_rows = clients.data or []

    for c in client_rows:
        crypto.decrypt_client_secrets(c)
        pixel = c.get("client_id") or c.get("pixel_id") or c["id"]
        cid = str(c["id"])
        # Short-circuit inactive optional channels after 1st failed date to avoid 3x noise
        failed_inactive_optional: set[str] = set()

        lead_gen = is_lead_gen_client(c)
        for target_date in target_dates:
            # ── Meta Ads ──────────────────────────────────────────────────
            if c.get("meta_ad_account_id") and c.get("meta_access_token"):
                metrics = _fetch_meta_spend(
                    ad_account_id=c["meta_ad_account_id"],
                    access_token=c["meta_access_token"],
                    target_date=target_date,
                    is_lead_gen=lead_gen,
                )
                if metrics is not None:
                    _upsert_spend(c["id"], "meta_ads", target_date, metrics)
                    rows_written += 1
                    logger.info("spend_sync: meta_ads %s %s → R$%.2f", pixel, target_date, metrics["spend"])
                else:
                    errors.append(f"{pixel}/meta_ads/{target_date}")

            # ── Google Ads ────────────────────────────────────────────────
            if c.get("google_ads_customer_id") and c.get("google_ads_refresh_token"):
                manager = c.get("google_ads_login_customer_id") or settings.GOOGLE_ADS_MANAGER_ID or None
                metrics = _fetch_google_spend(
                    customer_id=c["google_ads_customer_id"],
                    refresh_token=c["google_ads_refresh_token"],
                    target_date=target_date,
                    manager_id=manager,
                    is_lead_gen=lead_gen,
                )
                if metrics is not None:
                    _upsert_spend(c["id"], "google_ads", target_date, metrics)
                    rows_written += 1
                    logger.info("spend_sync: google_ads %s %s → R$%.2f", pixel, target_date, metrics["spend"])
                else:
                    errors.append(f"{pixel}/google_ads/{target_date}")

            # ── TikTok (optional channel) ─────────────────────────────────
            if (
                c.get("tiktok_advertiser_id")
                and c.get("tiktok_access_token")
                and "tiktok_ads" not in failed_inactive_optional
            ):
                metrics = _fetch_tiktok_spend(
                    advertiser_id=c["tiktok_advertiser_id"],
                    access_token=c["tiktok_access_token"],
                    target_date=target_date,
                )
                if metrics is not None:
                    _upsert_spend(c["id"], "tiktok_ads", target_date, metrics)
                    rows_written += 1
                    logger.info("spend_sync: tiktok_ads %s %s → R$%.2f", pixel, target_date, metrics["spend"])
                elif (cid, "tiktok_ads") in active_optional:
                    errors.append(f"{pixel}/tiktok_ads/{target_date}")
                else:
                    failed_inactive_optional.add("tiktok_ads")
                    msg = f"{pixel}/tiktok_ads (inactive channel skipped)"
                    warnings.append(msg)
                    logger.warning("spend_sync: %s", msg)

            # ── Pinterest (optional channel) ──────────────────────────────
            if (
                c.get("pinterest_ad_account_id")
                and c.get("pinterest_access_token")
                and "pinterest_ads" not in failed_inactive_optional
            ):
                metrics = _fetch_pinterest_spend(
                    ad_account_id=c["pinterest_ad_account_id"],
                    access_token=c["pinterest_access_token"],
                    target_date=target_date,
                )
                if metrics is not None:
                    _upsert_spend(c["id"], "pinterest_ads", target_date, metrics)
                    rows_written += 1
                    logger.info("spend_sync: pinterest_ads %s %s → R$%.2f", pixel, target_date, metrics["spend"])
                elif (cid, "pinterest_ads") in active_optional:
                    errors.append(f"{pixel}/pinterest_ads/{target_date}")
                else:
                    failed_inactive_optional.add("pinterest_ads")
                    msg = f"{pixel}/pinterest_ads (inactive channel skipped)"
                    warnings.append(msg)
                    logger.warning("spend_sync: %s", msg)

    return {
        "clients": len(client_rows),
        "rows": rows_written,
        "days": days_n,
        "errors": errors,
        "warnings": warnings,
    }


def run_overnight_spend_gap_backfill(
    *,
    lookback_days: int = 60,
    max_days_per_client: int = 14,
    batch_size: int = 7,
    batch_pause_seconds: float = 0.5,
) -> dict:
    """
    Overnight batched gap-healer (03:45 UTC / 00:45 BRT):
    Inspects `ad_spend` over the last `lookback_days` closed days (`D-60..D-1`)
    for each active client with Meta/Google credentials and backfills ONLY missing
    dates (most recent gaps first, e.g. 07/12), capped at `max_days_per_client`
    per night in `batch_size` chunks. Makes zero external API calls when there
    are no gaps.
    """
    import time

    sb = get_supabase()
    today_utc = datetime.now(timezone.utc).date()
    end_date = today_utc - timedelta(days=1)
    start_date = today_utc - timedelta(days=max(1, int(lookback_days)))
    expected_dates = [
        end_date - timedelta(days=offset)
        for offset in range(0, (end_date - start_date).days + 1)
    ]

    try:
        client_rows = (
            sb.table("clients")
            .select(
                "id, client_id, pixel_id, "
                "meta_ad_account_id, meta_access_token, "
                "google_ads_customer_id, google_ads_refresh_token, google_ads_login_customer_id"
            )
            .eq("is_active", True)
            .execute()
        ).data or []
    except Exception as exc:
        logger.error("spend_gap_backfill: clients query failed: %s", exc)
        return {"clients": 0, "rows": 0, "gaps_found": 0, "errors": [f"clients_query: {type(exc).__name__}"]}

    total_rows = 0
    total_gaps = 0
    errors: list[str] = []

    for c in client_rows:
        crypto.decrypt_client_secrets(c)
        slug = c.get("client_id") or c.get("pixel_id") or c["id"]
        channels: list[str] = []
        if c.get("meta_ad_account_id") and c.get("meta_access_token"):
            channels.append("meta_ads")
        if c.get("google_ads_customer_id") and c.get("google_ads_refresh_token"):
            channels.append("google_ads")
        if not channels:
            continue

        try:
            existing_res = (
                sb.table("ad_spend")
                .select("channel, date")
                .eq("client_id", c["id"])
                .gte("date", start_date.isoformat())
                .lte("date", end_date.isoformat())
                .execute()
            )
            present_by_ch: dict[str, set[str]] = {ch: set() for ch in channels}
            for r in (existing_res.data or []):
                ch = r.get("channel")
                if ch in present_by_ch and r.get("date"):
                    present_by_ch[ch].add(str(r["date"])[:10])
        except Exception as exc:
            errors.append(f"{slug}: ad_spend_lookup_{type(exc).__name__}")
            continue

        manager = c.get("google_ads_login_customer_id") or settings.GOOGLE_ADS_MANAGER_ID or None

        for ch in channels:
            missing = [d for d in expected_dates if d.isoformat() not in present_by_ch[ch]]
            if not missing:
                continue
            total_gaps += len(missing)
            to_heal = missing[: max(1, int(max_days_per_client))]

            for idx, d in enumerate(to_heal):
                if ch == "meta_ads":
                    metrics = _fetch_meta_spend(c["meta_ad_account_id"], c["meta_access_token"], d)
                else:
                    metrics = _fetch_google_spend(
                        c["google_ads_customer_id"],
                        c["google_ads_refresh_token"],
                        d,
                        manager,
                    )
                if metrics is not None:
                    _upsert_spend(c["id"], ch, d, metrics)
                    total_rows += 1
                    logger.info("spend_gap_backfill: %s %s %s → R$%.2f", ch, slug, d, metrics["spend"])
                else:
                    errors.append(f"{slug}/{ch}/{d}")

                if batch_pause_seconds > 0 and (idx + 1) % max(1, int(batch_size)) == 0 and (idx + 1) < len(to_heal):
                    time.sleep(batch_pause_seconds)

    return {
        "clients": len(client_rows),
        "rows": total_rows,
        "gaps_found": total_gaps,
        "errors": errors,
    }


# ── Monthly range helpers (efficient — 1 API call per platform) ───────────────

def fetch_meta_spend_monthly(
    ad_account_id: str,
    access_token: str,
    start_date: date,
    end_date: date,
) -> list:
    """
    Fetch monthly Meta Ads spend aggregates for a date range in a single API call.
    Returns list of dicts: {date, spend, impressions, clicks, conversions}.
    """
    clean_id = ad_account_id.removeprefix("act_")
    url = _META_INSIGHTS.format(account_id=clean_id)
    try:
        resp = httpx.get(
            url,
            params={
                "fields":         "spend,impressions,clicks,actions,action_values",
                "time_range":     f'{{"since":"{start_date.isoformat()}","until":"{end_date.isoformat()}"}}',
                "time_increment": "monthly",
                "level":          "account",
            },
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=30.0,
        )
        if resp.status_code != 200:
            logger.warning("meta_monthly: HTTP %s: %s", resp.status_code, resp.text[:300])
            return []
        rows = resp.json().get("data") or []
        result = []
        for row in rows:
            purchases = _extract_meta_purchase_metric(row.get("actions") or [])
            purchase_value = _extract_meta_purchase_metric(row.get("action_values") or [])
            month_date = date.fromisoformat(row.get("date_start", start_date.isoformat()))
            result.append({
                "date":             month_date,
                "spend":            round(float(row.get("spend") or 0), 2),
                "impressions":      int(row.get("impressions") or 0),
                "clicks":           int(row.get("clicks") or 0),
                "conversions":      round(purchases, 2),
                "conversion_value": round(purchase_value, 2),
            })
        return result
    except Exception as exc:
        logger.warning("meta_monthly: fetch failed: %s", exc)
        return []


def fetch_google_spend_monthly(
    customer_id: str,
    refresh_token: str,
    start_date: date,
    end_date: date,
    manager_id: Optional[str] = None,
) -> list:
    """
    Fetch monthly Google Ads spend aggregates for a date range in a single API call.
    Returns list of dicts: {date, spend, impressions, clicks, conversions}.
    """
    if not all([settings.GOOGLE_ADS_DEVELOPER_TOKEN, settings.GOOGLE_ADS_OAUTH_CLIENT_ID, settings.GOOGLE_ADS_OAUTH_CLIENT_SECRET]):
        return []

    token = _get_google_token(refresh_token)
    if not token:
        return []

    clean_cid = customer_id.replace("-", "").replace(" ", "")
    query = (
        "SELECT segments.month, metrics.cost_micros, metrics.impressions, "
        "metrics.clicks, metrics.conversions, metrics.conversions_value "
        "FROM customer "
        f"WHERE segments.date BETWEEN '{start_date.isoformat()}' AND '{end_date.isoformat()}'"
    )

    headers = {
        "Authorization":   f"Bearer {token}",
        "developer-token": settings.GOOGLE_ADS_DEVELOPER_TOKEN,
        "Content-Type":    "application/json",
    }
    if manager_id:
        headers["login-customer-id"] = manager_id.replace("-", "").replace(" ", "")

    url = f"{_GOOGLE_ADS_API}/customers/{clean_cid}/googleAds:search"
    try:
        resp = httpx.post(url, json={"query": query}, headers=headers, timeout=30.0)
        if resp.status_code != 200:
            logger.warning("google_monthly: HTTP %s for %s: %s", resp.status_code, customer_id, resp.text[:300])
            return []

        monthly: dict = {}
        for row in (resp.json().get("results") or []):
            seg    = row.get("segments") or {}
            m_str  = seg.get("month")  # "2025-01-01"
            if not m_str:
                continue
            m_date = date.fromisoformat(m_str)
            m      = row.get("metrics") or {}
            if m_date not in monthly:
                monthly[m_date] = {"date": m_date, "spend": 0.0, "impressions": 0, "clicks": 0, "conversions": 0.0, "conversion_value": 0.0}
            monthly[m_date]["spend"]            += int(m.get("costMicros", 0)) / 1_000_000
            monthly[m_date]["impressions"]      += int(m.get("impressions", 0))
            monthly[m_date]["clicks"]           += int(m.get("clicks", 0))
            monthly[m_date]["conversions"]      += float(m.get("conversions", 0))
            monthly[m_date]["conversion_value"] += float(m.get("conversionsValue", 0))

        return [
            {**v, "spend": round(v["spend"], 2), "conversions": round(v["conversions"], 2),
             "conversion_value": round(v["conversion_value"], 2)}
            for v in sorted(monthly.values(), key=lambda x: x["date"])
        ]
    except Exception as exc:
        logger.warning("google_monthly: fetch failed for %s: %s", customer_id, exc)
        return []


# ── Historical backfill ───────────────────────────────────────────────────────

def backfill_spend_range(client_id: str, pixel_id: str, start_date: date, end_date: date) -> dict:
    """
    Fetches and upserts ad spend for every day in [start_date, end_date] inclusive.
    Returns a summary of what was synced.
    """
    sb = get_supabase()
    client_row = (
        sb.table("clients")
        .select(
            "id, pixel_id, "
            "meta_ad_account_id, meta_access_token, "
            "google_ads_customer_id, google_ads_refresh_token, google_ads_login_customer_id, "
            "tiktok_advertiser_id, tiktok_access_token, "
            "pinterest_ad_account_id, pinterest_access_token"
        )
        .eq("id", client_id)
        .limit(1)
        .execute()
    )
    if not (client_row and client_row.data):
        return {"error": "cliente não encontrado"}

    c       = crypto.decrypt_client_secrets(client_row.data[0])
    results = {"meta_ads": [], "google_ads": [], "tiktok_ads": [], "pinterest_ads": [], "errors": []}
    manager = c.get("google_ads_login_customer_id") or settings.GOOGLE_ADS_MANAGER_ID or None

    current = start_date
    while current <= end_date:
        d = current

        if c.get("meta_ad_account_id") and c.get("meta_access_token"):
            m = _fetch_meta_spend(c["meta_ad_account_id"], c["meta_access_token"], d)
            if m is not None:
                _upsert_spend(client_id, "meta_ads", d, m)
                results["meta_ads"].append({"date": d.isoformat(), "spend": m["spend"]})
                logger.info("backfill: meta_ads %s %s → R$%.2f", pixel_id, d, m["spend"])
            else:
                results["errors"].append(f"meta_ads {d}: fetch failed")

        if c.get("google_ads_customer_id") and c.get("google_ads_refresh_token"):
            m = _fetch_google_spend(c["google_ads_customer_id"], c["google_ads_refresh_token"], d, manager)
            if m is not None:
                _upsert_spend(client_id, "google_ads", d, m)
                results["google_ads"].append({"date": d.isoformat(), "spend": m["spend"]})
                logger.info("backfill: google_ads %s %s → R$%.2f", pixel_id, d, m["spend"])
            else:
                results["errors"].append(f"google_ads {d}: fetch failed")

        if c.get("tiktok_advertiser_id") and c.get("tiktok_access_token"):
            m = _fetch_tiktok_spend(c["tiktok_advertiser_id"], c["tiktok_access_token"], d)
            if m is not None:
                _upsert_spend(client_id, "tiktok_ads", d, m)
                results["tiktok_ads"].append({"date": d.isoformat(), "spend": m["spend"]})
            else:
                results["errors"].append(f"tiktok_ads {d}: fetch failed")

        if c.get("pinterest_ad_account_id") and c.get("pinterest_access_token"):
            m = _fetch_pinterest_spend(c["pinterest_ad_account_id"], c["pinterest_access_token"], d)
            if m is not None:
                _upsert_spend(client_id, "pinterest_ads", d, m)
                results["pinterest_ads"].append({"date": d.isoformat(), "spend": m["spend"]})
                logger.info("backfill: pinterest_ads %s %s → R$%.2f", pixel_id, d, m["spend"])
            else:
                results["errors"].append(f"pinterest_ads {d}: fetch failed")

        current += timedelta(days=1)

    totals = {
        ch: round(sum(r["spend"] for r in lst), 2)
        for ch, lst in results.items()
        if ch != "errors"
    }
    return {
        "client":    pixel_id,
        "start":     start_date.isoformat(),
        "end":       end_date.isoformat(),
        "days_synced": (end_date - start_date).days + 1,
        "totals":    totals,
        "errors":    results["errors"],
    }
