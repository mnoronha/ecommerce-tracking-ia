"""
Google Ads Search Terms & Performance Max Search Categories Collector (Read-Only).

Collects two complementary search-intent feeds into `public.google_ads_search_terms`:
  1. `source_type = 'search_term_view'` (Search & Shopping campaigns):
     Daily rolling D-3..D-1 pull via `googleAds:searchStream`, filtered to rows
     with `clicks >= 1 OR cost_micros > 0` (applied in Python because GAQL `WHERE`
     does not support `OR`, while filtering `metrics.impressions >= 1` server-side).
  2. `source_type = 'pmax_category'` (Performance Max campaigns):
     Bi-weekly (Mon/Thu) pull via `campaign_search_term_insight` (`LAST_30_DAYS`)
     for every `ENABLED` PMax campaign with `cost_micros > 0`. `cost` is stored as
     `None` (NULL) because Google Ads does not expose cost per PMax category.

Strictly READ-ONLY: zero negative-keyword mutations or account writes.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import httpx

from ..config import settings
from ..database import get_supabase
from . import crypto, google_ads

logger = logging.getLogger(__name__)

_GOOGLE_ADS_API = "https://googleads.googleapis.com/v23"
_UPSERT_CONFLICT = "client_id,source_type,campaign_id,ad_group_id,search_term,window_start,window_end"


def _build_headers(access_token: str, login_customer_id: Optional[str] = None) -> dict[str, str]:
    headers = {
        "Authorization":   f"Bearer {access_token}",
        "developer-token": settings.GOOGLE_ADS_DEVELOPER_TOKEN or "",
        "Content-Type":    "application/json",
    }
    if login_customer_id:
        clean_login = login_customer_id.replace("-", "").replace(" ", "")
        if clean_login:
            headers["login-customer-id"] = clean_login
    return headers


def _get_token_for_client(refresh_token: str) -> Optional[str]:
    if not all([
        settings.GOOGLE_ADS_DEVELOPER_TOKEN,
        settings.GOOGLE_ADS_OAUTH_CLIENT_ID,
        settings.GOOGLE_ADS_OAUTH_CLIENT_SECRET,
        refresh_token,
    ]):
        return None
    return google_ads._get_access_token(
        settings.GOOGLE_ADS_OAUTH_CLIENT_ID,
        settings.GOOGLE_ADS_OAUTH_CLIENT_SECRET,
        refresh_token,
    )


def _run_search_stream(
    customer_id: str,
    access_token: str,
    query: str,
    login_customer_id: Optional[str] = None,
) -> list[dict]:
    """
    Execute a read-only GAQL query against `googleAds:searchStream` and return
    flattened result rows. Never calls mutate endpoints.
    """
    clean_cid = customer_id.replace("-", "").replace(" ", "")
    url = f"{_GOOGLE_ADS_API}/customers/{clean_cid}/googleAds:searchStream"
    headers = _build_headers(access_token, login_customer_id)

    resp = httpx.post(url, json={"query": query}, headers=headers, timeout=60.0)
    if resp.status_code != 200:
        logger.warning(
            "google_ads_search_terms HTTP %s for customer %s: %s",
            resp.status_code, clean_cid, resp.text[:300],
        )
        return []

    body = resp.json()
    results: list[dict] = []
    if isinstance(body, list):
        for batch in body:
            if isinstance(batch, dict):
                results.extend(batch.get("results") or [])
    elif isinstance(body, dict):
        results.extend(body.get("results") or [])
    return results


def fetch_search_terms_for_client(
    client_uuid: str,
    customer_id: str,
    refresh_token: str,
    start_date: date,
    end_date: date,
    login_customer_id: Optional[str] = None,
) -> list[dict]:
    """
    Fetch daily Search/Shopping search terms for `[start_date, end_date]` keeping
    only rows with `clicks >= 1 OR cost_micros > 0`.
    """
    access_token = _get_token_for_client(refresh_token)
    if not access_token:
        return []

    query = (
        "SELECT "
        "segments.date, "
        "campaign.id, "
        "campaign.name, "
        "campaign.advertising_channel_type, "
        "ad_group.id, "
        "search_term_view.search_term, "
        "search_term_view.status, "
        "metrics.impressions, "
        "metrics.clicks, "
        "metrics.cost_micros, "
        "metrics.conversions, "
        "metrics.conversions_value "
        "FROM search_term_view "
        f"WHERE segments.date BETWEEN '{start_date.isoformat()}' AND '{end_date.isoformat()}' "
        "AND metrics.impressions >= 1"
    )

    raw_rows = _run_search_stream(customer_id, access_token, query, login_customer_id)
    merged: dict[tuple, dict] = {}
    for row in raw_rows:
        metrics = row.get("metrics") or {}
        clicks = int(metrics.get("clicks") or 0)
        cost_micros = int(metrics.get("costMicros") or 0)
        if clicks < 1 and cost_micros <= 0:
            continue

        seg = row.get("segments") or {}
        camp = row.get("campaign") or {}
        ag = row.get("adGroup") or {}
        stv = row.get("searchTermView") or {}

        day_str = str(seg.get("date") or "").strip()
        campaign_id = str(camp.get("id") or "").strip()
        search_term = str(stv.get("searchTerm") or "").strip()
        if not (day_str and campaign_id and search_term):
            continue

        ad_group_id = str(ag.get("id") or "").strip()
        key = (campaign_id, ad_group_id, search_term, day_str, day_str)
        impressions = int(metrics.get("impressions") or 0)
        conversions = float(metrics.get("conversions") or 0)
        conv_value = float(metrics.get("conversionsValue") or 0)

        if key in merged:
            agg = merged[key]
            agg["impressions"] += impressions
            agg["clicks"] += clicks
            agg["_cost_micros"] += cost_micros
            agg["conversions"] = round(agg["conversions"] + conversions, 4)
            agg["conversions_value"] = round(agg["conversions_value"] + conv_value, 2)
        else:
            merged[key] = {
                "client_id":         client_uuid,
                "source_type":       "search_term_view",
                "campaign_id":       campaign_id,
                "campaign_name":     camp.get("name"),
                "ad_group_id":       ad_group_id,
                "channel_type":      camp.get("advertisingChannelType"),
                "search_term":       search_term,
                "term_status":       stv.get("status"),
                "window_start":      day_str,
                "window_end":        day_str,
                "impressions":       impressions,
                "clicks":            clicks,
                "_cost_micros":      cost_micros,
                "conversions":       round(conversions, 4),
                "conversions_value": round(conv_value, 2),
                "synced_at":         "now()",
            }

    out: list[dict] = []
    for rec in merged.values():
        cost_micros = rec.pop("_cost_micros")
        rec["cost"] = round(cost_micros / 1_000_000, 2)
        out.append(rec)
    return out


def fetch_pmax_categories_for_client(
    client_uuid: str,
    customer_id: str,
    refresh_token: str,
    window_start: date,
    window_end: date,
    login_customer_id: Optional[str] = None,
) -> list[dict]:
    """
    Fetch Performance Max search term insight categories (`LAST_30_DAYS`) for
    every active PMax campaign with positive spend. `cost` is explicitly `None`
    because `campaign_search_term_insight` does not expose `cost_micros`.
    """
    access_token = _get_token_for_client(refresh_token)
    if not access_token:
        return []

    pmax_query = (
        "SELECT campaign.id, campaign.name "
        "FROM campaign "
        "WHERE campaign.advertising_channel_type = 'PERFORMANCE_MAX' "
        "AND campaign.status = 'ENABLED' "
        "AND segments.date DURING LAST_30_DAYS "
        "AND metrics.cost_micros > 0"
    )
    camp_rows = _run_search_stream(customer_id, access_token, pmax_query, login_customer_id)
    campaigns: dict[str, Optional[str]] = {}
    for row in camp_rows:
        c = row.get("campaign") or {}
        cid = str(c.get("id") or "").strip()
        if cid:
            campaigns[cid] = c.get("name")

    if not campaigns:
        return []

    w_start_str = window_start.isoformat()
    w_end_str = window_end.isoformat()
    merged: dict[tuple, dict] = {}

    for camp_id, camp_name in campaigns.items():
        if not camp_id.isdigit():
            continue
        insight_query = (
            "SELECT "
            "campaign_search_term_insight.campaign_id, "
            "campaign_search_term_insight.category_label, "
            "metrics.impressions, "
            "metrics.clicks, "
            "metrics.conversions, "
            "metrics.conversions_value "
            "FROM campaign_search_term_insight "
            f"WHERE campaign_search_term_insight.campaign_id = {camp_id} "
            "AND segments.date DURING LAST_30_DAYS"
        )
        insight_rows = _run_search_stream(customer_id, access_token, insight_query, login_customer_id)
        for row in insight_rows:
            ins = row.get("campaignSearchTermInsight") or {}
            metrics = row.get("metrics") or {}
            label = str(ins.get("categoryLabel") or "").strip()
            impressions = int(metrics.get("impressions") or 0)
            clicks = int(metrics.get("clicks") or 0)
            if not label or (clicks < 1 and impressions < 1):
                continue

            conversions = float(metrics.get("conversions") or 0)
            conv_value = float(metrics.get("conversionsValue") or 0)
            key = (camp_id, label, w_start_str, w_end_str)
            if key in merged:
                agg = merged[key]
                agg["impressions"] += impressions
                agg["clicks"] += clicks
                agg["conversions"] = round(agg["conversions"] + conversions, 4)
                agg["conversions_value"] = round(agg["conversions_value"] + conv_value, 2)
            else:
                merged[key] = {
                    "client_id":         client_uuid,
                    "source_type":       "pmax_category",
                    "campaign_id":       camp_id,
                    "campaign_name":     camp_name,
                    "ad_group_id":       "",
                    "channel_type":      "PERFORMANCE_MAX",
                    "search_term":       label,
                    "term_status":       None,
                    "window_start":      w_start_str,
                    "window_end":        w_end_str,
                    "impressions":       impressions,
                    "clicks":            clicks,
                    "cost":              None,
                    "conversions":       round(conversions, 4),
                    "conversions_value": round(conv_value, 2),
                    "synced_at":         "now()",
                }

    return list(merged.values())


def _batch_upsert_search_terms(sb, rows: list[dict], chunk_size: int = 200) -> tuple[int, int]:
    inserted = 0
    errors = 0
    for i in range(0, len(rows), chunk_size):
        chunk = rows[i : i + chunk_size]
        try:
            sb.table("google_ads_search_terms").upsert(
                chunk, on_conflict=_UPSERT_CONFLICT
            ).execute()
            inserted += len(chunk)
        except Exception as exc:
            errors += 1
            logger.warning("google_ads_search_terms upsert failed (chunk=%d): %s", i, exc)
    return inserted, errors


def _load_active_google_ads_clients(sb) -> list[dict]:
    return (
        sb.table("clients")
        .select("id, pixel_id, google_ads_customer_id, google_ads_refresh_token, google_ads_login_customer_id")
        .eq("is_active", True)
        .not_.is_("google_ads_customer_id", "null")
        .not_.is_("google_ads_refresh_token", "null")
        .execute()
    ).data or []


def run_daily_search_terms_all_clients(lookback_days: int = 3) -> dict:
    """
    Daily cron (07:00 UTC) — pull rolling D-lookback_days..D-1 Search/Shopping
    search terms (`clicks >= 1 OR cost_micros > 0`) for all active Google Ads clients.
    """
    sb = get_supabase()
    clients = _load_active_google_ads_clients(sb)
    today = datetime.now(timezone.utc).date()
    end_date = today - timedelta(days=1)
    start_date = today - timedelta(days=max(1, int(lookback_days)))

    total_rows = 0
    errors = 0
    for c in clients:
        try:
            crypto.decrypt_client_secrets(c)
            rows = fetch_search_terms_for_client(
                client_uuid=c["id"],
                customer_id=c["google_ads_customer_id"],
                refresh_token=c["google_ads_refresh_token"],
                start_date=start_date,
                end_date=end_date,
                login_customer_id=c.get("google_ads_login_customer_id"),
            )
            ins, err = _batch_upsert_search_terms(sb, rows)
            total_rows += ins
            errors += err
        except Exception as exc:
            errors += 1
            logger.warning("google_ads_search_terms_daily failed for %s: %s", c.get("pixel_id"), exc)

    logger.info(
        "google_ads_search_terms_daily: clients=%d rows=%d errors=%d window=%s..%s",
        len(clients), total_rows, errors, start_date.isoformat(), end_date.isoformat(),
    )
    return {
        "clients":      len(clients),
        "rows":         total_rows,
        "errors":       errors,
        "window_start": start_date.isoformat(),
        "window_end":   end_date.isoformat(),
    }


def run_pmax_categories_all_clients() -> dict:
    """
    Bi-weekly cron (Mon/Thu 07:10 UTC) — pull Performance Max search categories
    (`LAST_30_DAYS`) for all active Google Ads clients.
    """
    sb = get_supabase()
    clients = _load_active_google_ads_clients(sb)
    today = datetime.now(timezone.utc).date()
    window_end = today - timedelta(days=1)
    window_start = today - timedelta(days=30)

    total_rows = 0
    errors = 0
    for c in clients:
        try:
            crypto.decrypt_client_secrets(c)
            rows = fetch_pmax_categories_for_client(
                client_uuid=c["id"],
                customer_id=c["google_ads_customer_id"],
                refresh_token=c["google_ads_refresh_token"],
                window_start=window_start,
                window_end=window_end,
                login_customer_id=c.get("google_ads_login_customer_id"),
            )
            ins, err = _batch_upsert_search_terms(sb, rows)
            total_rows += ins
            errors += err
        except Exception as exc:
            errors += 1
            logger.warning("google_ads_pmax_search_categories failed for %s: %s", c.get("pixel_id"), exc)

    logger.info(
        "google_ads_pmax_search_categories: clients=%d rows=%d errors=%d window=%s..%s",
        len(clients), total_rows, errors, window_start.isoformat(), window_end.isoformat(),
    )
    return {
        "clients":      len(clients),
        "rows":         total_rows,
        "errors":       errors,
        "window_start": window_start.isoformat(),
        "window_end":   window_end.isoformat(),
    }


def purge_old_search_terms(retention_days: int = 90) -> dict:
    """Weekly cron (Saturday 02:30 UTC) — delete search terms older than 90 days."""
    cutoff_date = (datetime.now(timezone.utc).date() - timedelta(days=retention_days)).isoformat()
    sb = get_supabase()
    res = (
        sb.table("google_ads_search_terms")
        .delete()
        .lt("window_end", cutoff_date)
        .execute()
    )
    deleted = len(res.data or [])
    logger.info(
        "google_ads_search_terms_retention: deleted %d rows with window_end < %s (%dd)",
        deleted, cutoff_date, retention_days,
    )
    return {"rows": deleted, "cutoff_date": cutoff_date, "retention_days": retention_days}
