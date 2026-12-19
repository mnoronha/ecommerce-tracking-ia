"""Read-only Hermes Agency API v1 views (Phase 1: Hermes reads only Noro Platform).

Every response includes the standard analytical metadata envelope:
  - source
  - synced_at
  - currency
  - attribution_model
  - conversion_date_basis

Zero credentials, zero tokens, zero PII.
"""
from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from threading import Lock
from time import monotonic
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..database import get_supabase, paginate_query
from .monthly_planning import get_monthly_planning_overview

_BRT = ZoneInfo("America/Sao_Paulo")
_GA4_LIVE_CACHE_TTL_S = 3600.0
_GA4_LIVE_CACHE: dict[tuple[str, int], tuple[float, str, list[dict[str, Any]]]] = {}
_GA4_LIVE_CACHE_LOCK = Lock()


def _envelope(
    *,
    source: str,
    synced_at: Optional[str],
    currency: str = "BRL",
    attribution_model: str = "business_truth",
    conversion_date_basis: str = "order_created_at_brt",
) -> dict[str, Any]:
    return {
        "source": source,
        "synced_at": synced_at,
        "currency": currency or "BRL",
        "attribution_model": attribution_model,
        "conversion_date_basis": conversion_date_basis,
    }


def build_client_context(sb, client_uuid: str, slug: str) -> dict[str, Any]:
    """Canonical slug, active integrations (booleans only, no secrets), and synced_at by source."""
    crow = (
        sb.table("clients")
        .select(
            "id, client_id, name, business_model, timezone, currency, country, "
            "ecommerce_platform, shopify_domain, shopify_last_sync_at, "
            "google_ads_customer_id, meta_ad_account_id, ga4_property_id, "
            "merchant_center_id, merchant_center_last_sync_at, "
            "search_console_site_url, tracking_enabled"
        )
        .eq("id", client_uuid)
        .limit(1)
        .execute()
    ).data or []
    c = crow[0] if crow else {}

    client_refs = [ref for ref in dict.fromkeys([slug, client_uuid]) if ref]
    ds_rows = (
        sb.table("core_data_sources")
        .select("source_key, source_system, health_state, source_state, last_data_at, last_attempt_at")
        .in_("client_id", client_refs)
        .execute()
    ).data or []

    synced_at_by_source: dict[str, Optional[str]] = {}
    health_by_source: dict[str, str] = {}
    latest_ts: Optional[str] = None
    for ds in ds_rows:
        raw_key = str(ds.get("source_key") or "")
        sname = str(ds.get("source_system") or (raw_key.split(":", 1)[0] if raw_key else "")).strip()
        if not sname:
            continue
        ts = ds.get("last_data_at") or ds.get("last_attempt_at")
        synced_at_by_source[sname] = str(ts) if ts else None
        hstate = ds.get("health_state") or ds.get("source_state")
        if hstate:
            health_by_source[sname] = str(hstate)
        if ts and (latest_ts is None or str(ts) > latest_ts):
            latest_ts = str(ts)

    if c.get("shopify_last_sync_at") and "shopify" not in synced_at_by_source:
        synced_at_by_source["shopify"] = str(c["shopify_last_sync_at"])
    if c.get("merchant_center_last_sync_at") and "merchant_center" not in synced_at_by_source:
        synced_at_by_source["merchant_center"] = str(c["merchant_center_last_sync_at"])

    active_integrations = {
        "ecommerce": bool(c.get("shopify_domain") or c.get("ecommerce_platform")),
        "google_ads": bool(c.get("google_ads_customer_id")),
        "meta_ads": bool(c.get("meta_ad_account_id")),
        "ga4": bool(c.get("ga4_property_id")),
        "merchant_center": bool(c.get("merchant_center_id")),
        "search_console": bool(c.get("search_console_site_url")),
        "tracking": bool(c.get("tracking_enabled")),
    }

    currency = str(c.get("currency") or "BRL")
    return {
        **_envelope(
            source="core.clients+core_data_sources",
            synced_at=latest_ts or datetime.now(timezone.utc).isoformat(),
            currency=currency,
            attribution_model="not_applicable",
            conversion_date_basis="not_applicable",
        ),
        "client_id": c.get("client_id") or slug,
        "client_uuid": client_uuid,
        "name": c.get("name") or slug,
        "business_model": c.get("business_model"),
        "timezone": c.get("timezone") or "America/Sao_Paulo",
        "country": c.get("country") or "BR",
        "active_integrations": active_integrations,
        "synced_at_by_source": synced_at_by_source,
        "health_by_source": health_by_source,
    }


def build_pacing_forecast(
    sb,
    client_uuid: str,
    slug: str,
    month_ref: Optional[str] = None,
    *,
    today_brt: Optional[date] = None,
) -> dict[str, Any]:
    """Monthly closing forecast + required daily spend per channel (reusing Monthly Planning)."""
    ref_today = today_brt or datetime.now(_BRT).date()
    mref = month_ref or ref_today.strftime("%Y-%m")
    y, m = int(mref[:4]), int(mref[5:7])
    days_in_month = calendar.monthrange(y, m)[1]
    m_start = date(y, m, 1)
    m_end = date(y, m, days_in_month)

    overview = get_monthly_planning_overview(client_uuid, slug, mref, sb=sb)
    daily = overview.get("daily_tracking") or {}
    closed_days = int(daily.get("closed_days") or 0)
    days_remaining = max(0, days_in_month - closed_days)

    cfg_rows = (
        sb.table("core_budget_config")
        .select("platform, monthly_budget, currency")
        .eq("client_id", slug)
        .eq("period_label", mref)
        .execute()
    ).data or []
    budget_by_ch: dict[str, float] = {}
    currency = "BRL"
    for r in cfg_rows:
        plat = str(r.get("platform") or "").lower()
        if plat and r.get("monthly_budget") is not None:
            budget_by_ch[plat] = float(r["monthly_budget"])
        if r.get("currency"):
            currency = str(r["currency"])

    spend_rows = paginate_query(
        lambda: (
            sb.table("ad_spend")
            .select("channel, spend, date")
            .eq("client_id", client_uuid)
            .gte("date", m_start.isoformat())
            .lte("date", m_end.isoformat())
            .order("date")
        ),
        order_by=None,
    )
    spend_mtd_by_ch: dict[str, float] = defaultdict(float)
    latest_date: Optional[str] = None
    for r in spend_rows:
        ch = str(r.get("channel") or "").lower()
        norm_ch = "google" if "google" in ch else ("meta" if "meta" in ch else ch)
        spend_mtd_by_ch[norm_ch] += float(r.get("spend") or 0.0)
        d = r.get("date")
        if d and (latest_date is None or str(d) > latest_date):
            latest_date = str(d)

    channels: list[dict[str, Any]] = []
    all_chs = sorted(set(budget_by_ch.keys()) | set(spend_mtd_by_ch.keys()))
    for ch in all_chs:
        mtd = round(spend_mtd_by_ch.get(ch, 0.0), 2)
        bud = budget_by_ch.get(ch)
        proj_eom = round((mtd / closed_days) * days_in_month, 2) if closed_days > 0 else None
        req_daily = (
            round(max(0.0, bud - mtd) / days_remaining, 2)
            if (bud is not None and days_remaining > 0)
            else None
        )
        channels.append({
            "channel": ch,
            "monthly_budget_brl": bud,
            "spend_mtd_brl": mtd,
            "projected_eom_spend_brl": proj_eom,
            "remaining_budget_brl": round(bud - mtd, 2) if bud is not None else None,
            "required_daily_spend_brl": req_daily,
        })

    return {
        **_envelope(
            source="core.monthly_planning+core_budget_config+ad_spend",
            synced_at=latest_date,
            currency=currency,
            attribution_model="blended_mer_v2",
            conversion_date_basis="order_created_at_brt",
        ),
        "client_id": slug,
        "month_ref": mref,
        "days_in_month": days_in_month,
        "closed_days": closed_days,
        "days_remaining": days_remaining,
        "mtd_realized_revenue_brl": daily.get("mtd_realized_revenue_brl"),
        "mtd_planned_revenue_brl": daily.get("mtd_planned_revenue_brl"),
        "revenue_pacing_pct": daily.get("revenue_pacing_pct"),
        "projected_eom_revenue_brl": daily.get("projected_eom_revenue_brl"),
        "channels": channels,
    }


def build_meta_creative_performance(
    sb,
    client_uuid: str,
    slug: str,
    *,
    window_days: int = 7,
    limit: int = 100,
) -> dict[str, Any]:
    """Meta performance by adset, ad, and creative, including non-additive frequency from meta_ad_window_metrics."""
    win_label = "30d" if window_days >= 28 else "7d"
    win_rows = paginate_query(
        lambda: (
            sb.table("meta_ad_window_metrics")
            .select(
                "window_days, snapshot_date, campaign_id, campaign_name, "
                "adset_id, adset_name, ad_id, ad_name, spend, impressions, "
                "reach, frequency, clicks, ctr"
            )
            .eq("client_id", client_uuid)
            .eq("window_days", 30 if win_label == "30d" else 7)
            .order("snapshot_date", desc=True)
        ),
        order_by=None,
    )
    latest_snap = str(win_rows[0]["snapshot_date"]) if win_rows else None
    if latest_snap:
        win_rows = [r for r in win_rows if str(r.get("snapshot_date")) == latest_snap]

    # Attach creative_url and 7d conversions from ONLY the latest single snapshot of ad_campaigns
    # (never sum across multiple `date` snapshots, since each row is a 7d rolling window).
    start_d = (datetime.now(_BRT).date() - timedelta(days=window_days)).isoformat()
    camp_rows = paginate_query(
        lambda: (
            sb.table("ad_campaigns")
            .select("ad_id, ad_name, adset_id, adset_name, creative_url, spend, impressions, clicks, conversions, revenue, date")
            .eq("client_id", client_uuid)
            .eq("platform", "meta")
            .gte("date", start_d)
            .order("date", desc=True)
        ),
        order_by=None,
    )
    latest_camp_date = max((str(cr.get("date")) for cr in camp_rows if cr.get("date")), default=None)
    if latest_camp_date:
        camp_rows = [cr for cr in camp_rows if str(cr.get("date")) == latest_camp_date]
    creative_by_ad: dict[str, Optional[str]] = {}
    conv_by_ad: dict[str, tuple[float, float]] = defaultdict(lambda: (0.0, 0.0))
    for cr in camp_rows:
        aid = str(cr.get("ad_id") or "")
        if not aid:
            continue
        if aid not in creative_by_ad and cr.get("creative_url"):
            creative_by_ad[aid] = str(cr["creative_url"])
        prev_c, prev_r = conv_by_ad[aid]
        conv_by_ad[aid] = (prev_c + float(cr.get("conversions") or 0.0), prev_r + float(cr.get("revenue") or 0.0))

    ads_out: list[dict[str, Any]] = []
    adsets_agg: dict[str, dict[str, Any]] = {}
    creatives_agg: dict[str, dict[str, Any]] = {}

    for r in win_rows:
        aid = str(r.get("ad_id") or "")
        asid = str(r.get("adset_id") or "")
        sp = float(r.get("spend") or 0.0)
        imp = int(r.get("impressions") or 0)
        reach = int(r.get("reach") or 0)
        freq = float(r["frequency"]) if r.get("frequency") is not None else (round(imp / reach, 2) if reach > 0 else None)
        clk = int(r.get("clicks") or 0)
        ctr = float(r["ctr"]) if r.get("ctr") is not None else (round((clk / imp) * 100.0, 2) if imp > 0 else None)
        cv, rev = conv_by_ad.get(aid, (0.0, 0.0))
        curl = creative_by_ad.get(aid)
        ads_out.append({
            "campaign_id": r.get("campaign_id"),
            "campaign_name": r.get("campaign_name"),
            "adset_id": asid or None,
            "adset_name": r.get("adset_name"),
            "ad_id": aid or None,
            "ad_name": r.get("ad_name"),
            "creative_url": curl,
            "spend": round(sp, 2),
            "impressions": imp,
            "reach": reach,
            "frequency": freq,
            "clicks": clk,
            "ctr_pct": ctr,
            "conversions": round(cv, 2),
            "revenue": round(rev, 2),
        })

        if asid:
            b = adsets_agg.setdefault(asid, {
                "adset_id": asid, "adset_name": r.get("adset_name"), "campaign_name": r.get("campaign_name"),
                "spend": 0.0, "impressions": 0, "clicks": 0, "conversions": 0.0, "revenue": 0.0, "max_ad_frequency": 0.0,
            })
            b["spend"] += sp
            b["impressions"] += imp
            b["clicks"] += clk
            b["conversions"] += cv
            b["revenue"] += rev
            if freq is not None and freq > b["max_ad_frequency"]:
                b["max_ad_frequency"] = freq

        ckey = curl or str(r.get("ad_name") or aid)
        cb = creatives_agg.setdefault(ckey, {
            "creative_key": ckey, "creative_url": curl, "ads_count": 0,
            "spend": 0.0, "impressions": 0, "clicks": 0, "conversions": 0.0, "revenue": 0.0, "max_frequency": 0.0,
        })
        cb["ads_count"] += 1
        cb["spend"] += sp
        cb["impressions"] += imp
        cb["clicks"] += clk
        cb["conversions"] += cv
        cb["revenue"] += rev
        if freq is not None and freq > cb["max_frequency"]:
            cb["max_frequency"] = freq

    ads_out.sort(key=lambda x: x["spend"], reverse=True)
    adsets_out = sorted(
        (
            {
                **v,
                "spend": round(v["spend"], 2),
                "conversions": round(v["conversions"], 2),
                "revenue": round(v["revenue"], 2),
                "ctr_pct": round((v["clicks"] / v["impressions"]) * 100.0, 2) if v["impressions"] > 0 else None,
            }
            for v in adsets_agg.values()
        ),
        key=lambda x: x["spend"],
        reverse=True,
    )
    creatives_out = sorted(
        (
            {
                **v,
                "spend": round(v["spend"], 2),
                "conversions": round(v["conversions"], 2),
                "revenue": round(v["revenue"], 2),
                "ctr_pct": round((v["clicks"] / v["impressions"]) * 100.0, 2) if v["impressions"] > 0 else None,
            }
            for v in creatives_agg.values()
        ),
        key=lambda x: x["spend"],
        reverse=True,
    )

    return {
        **_envelope(
            source="meta_ad_window_metrics+ad_campaigns",
            synced_at=latest_snap,
            currency="BRL",
            attribution_model="meta_7d_click_1d_view",
            conversion_date_basis="meta_reporting_window",
        ),
        "client_id": slug,
        "window": win_label,
        "adsets": adsets_out[:limit],
        "ads": ads_out[:limit],
        "creatives": creatives_out[:limit],
    }


def build_revenue_v2_daily(
    sb,
    client_uuid: str,
    slug: str,
    *,
    date_from: str,
    date_to: str,
    channel_scope: str = "online",
) -> dict[str, Any]:
    """Daily Revenue v2 (net merchandise revenue, paid + partially_refunded, non-cancelled) from core_daily_reconciliation."""
    rows = paginate_query(
        lambda: (
            sb.table("core_daily_reconciliation")
            .select(
                "date, channel_scope, orders_count, cancelled_orders_count, "
                "net_merchandise_revenue_v2, ad_spend_total, ad_spend_google, "
                "ad_spend_meta, mer_v2, computed_at"
            )
            .eq("client_id", client_uuid)
            .eq("channel_scope", channel_scope)
            .gte("date", date_from)
            .lte("date", date_to)
            .order("date")
        ),
        order_by=None,
    )
    latest_comp = max((str(r["computed_at"]) for r in rows if r.get("computed_at")), default=None)
    days = [
        {
            "date": str(r["date"]),
            "channel_scope": r.get("channel_scope"),
            "orders_count": int(r.get("orders_count") or 0),
            "cancelled_orders_count": int(r.get("cancelled_orders_count") or 0),
            "revenue_v2_brl": round(float(r.get("net_merchandise_revenue_v2") or 0.0), 2),
            "ad_spend_total_brl": round(float(r.get("ad_spend_total") or 0.0), 2),
            "ad_spend_google_brl": round(float(r.get("ad_spend_google") or 0.0), 2),
            "ad_spend_meta_brl": round(float(r.get("ad_spend_meta") or 0.0), 2),
            "mer_v2": float(r["mer_v2"]) if r.get("mer_v2") is not None else None,
        }
        for r in rows
    ]
    return {
        **_envelope(
            source="core_daily_reconciliation",
            synced_at=latest_comp,
            currency="BRL",
            attribution_model="business_truth_v2",
            conversion_date_basis="order_created_at_brt",
        ),
        "client_id": slug,
        "date_from": date_from,
        "date_to": date_to,
        "channel_scope": channel_scope,
        "days": days,
    }


def build_ga4_sources(
    sb,
    client_uuid: str,
    slug: str,
    *,
    days: int = 28,
) -> dict[str, Any]:
    """GA4 sessions, ecommercePurchases, and purchaseRevenue by sessionSource / sessionMedium (zero PII).

    Reads from synced `ga4_daily_sources` first (parity with platform daily sync, `synced_at` = last sync).
    Falls back to live GA4 Data API with a 1-hour in-memory cache (`synced_at` = live query timestamp).
    """
    crow = (
        sb.table("clients")
        .select("ga4_property_id, ga4_reporting_enabled, google_ads_refresh_token, currency")
        .eq("id", client_uuid)
        .limit(1)
        .execute()
    ).data or []
    prop_id = crow[0].get("ga4_property_id") if crow else None
    refresh_token = crow[0].get("google_ads_refresh_token") if crow else None
    currency = str((crow[0].get("currency") if crow else None) or "BRL")

    end_d = datetime.now(_BRT).date() - timedelta(days=1)
    start_d = end_d - timedelta(days=max(1, days) - 1)

    sources_list: list[dict[str, Any]] = []
    synced_at: Optional[str] = None
    data_source = "ga4_daily_sources"

    # 1. Primary: read from synced `ga4_daily_sources` table
    try:
        synced_rows = paginate_query(
            lambda: (
                sb.table("ga4_daily_sources")
                .select("session_source, session_medium, sessions, purchases, revenue, synced_at")
                .eq("client_id", client_uuid)
                .gte("date", start_d.isoformat())
                .lte("date", end_d.isoformat())
                .order("date", desc=True)
            ),
            order_by=None,
        )
    except Exception:
        synced_rows = []

    if synced_rows:
        agg: dict[tuple[str, str], dict[str, Any]] = {}
        for r in synced_rows:
            src = str(r.get("session_source") or "(not set)")
            med = str(r.get("session_medium") or "(not set)")
            b = agg.setdefault((src, med), {
                "session_source": src,
                "session_medium": med,
                "sessions": 0,
                "purchases": 0,
                "revenue": 0.0,
            })
            b["sessions"] += int(r.get("sessions") or 0)
            b["purchases"] += int(r.get("purchases") or 0)
            b["revenue"] += float(r.get("revenue") or 0.0)
            ts = r.get("synced_at")
            if ts and (synced_at is None or str(ts) > synced_at):
                synced_at = str(ts)
        sources_list = sorted(
            ({**v, "revenue": round(v["revenue"], 2)} for v in agg.values()),
            key=lambda x: x["sessions"],
            reverse=True,
        )
    elif prop_id and refresh_token:
        # 2. Plan B: live GA4 query with 1-hour TTL cache
        data_source = "ga4_reporting_live_fallback"
        cache_key = (client_uuid, int(days))
        now_m = monotonic()
        cached = None
        with _GA4_LIVE_CACHE_LOCK:
            entry = _GA4_LIVE_CACHE.get(cache_key)
            if entry and (now_m - entry[0]) < _GA4_LIVE_CACHE_TTL_S:
                cached = entry
        if cached is not None:
            synced_at = cached[1]
            sources_list = list(cached[2])
        else:
            try:
                from ..services.crypto import decrypt_secret
                from ..services.ga4_reporting import fetch_daily_sources

                ga4_tok = decrypt_secret(str(refresh_token))
                raw = fetch_daily_sources(
                    property_id=str(prop_id),
                    refresh_token=str(ga4_tok),
                    start_date=start_d,
                    end_date=end_d,
                )
                if isinstance(raw, dict) and not raw.get("error"):
                    agg_live: dict[tuple[str, str], dict[str, Any]] = {}
                    for r in (raw.get("rows") or []):
                        src = str(r.get("session_source") or "(not set)")
                        med = str(r.get("session_medium") or "(not set)")
                        b = agg_live.setdefault((src, med), {
                            "session_source": src,
                            "session_medium": med,
                            "sessions": 0,
                            "purchases": 0,
                            "revenue": 0.0,
                        })
                        b["sessions"] += int(r.get("sessions") or 0)
                        b["purchases"] += int(r.get("purchases") or 0)
                        b["revenue"] += float(r.get("revenue") or 0.0)
                    sources_list = sorted(
                        ({**v, "revenue": round(v["revenue"], 2)} for v in agg_live.values()),
                        key=lambda x: x["sessions"],
                        reverse=True,
                    )
                    synced_at = datetime.now(timezone.utc).isoformat()
                    with _GA4_LIVE_CACHE_LOCK:
                        _GA4_LIVE_CACHE[cache_key] = (now_m, synced_at, list(sources_list))
            except Exception:
                sources_list = []

    return {
        **_envelope(
            source=data_source,
            synced_at=synced_at,
            currency=currency,
            attribution_model="ga4_session_attribution",
            conversion_date_basis="ga4_event_date",
        ),
        "client_id": slug,
        "days": days,
        "ga4_connected": bool(prop_id),
        "sources": sources_list,
    }


def build_leads_summary_by_platform(
    sb,
    client_uuid: str,
    slug: str,
    *,
    days: int = 30,
) -> dict[str, Any]:
    """Read-only per-platform lead metrics (spend, leads, CPL, impressions, clicks, CTR, CPC)
    from `ad_spend` for lead-generation clients (e.g., Clinica, Zipper, Spiti). No PII.
    """
    since_d = (date.today() - timedelta(days=max(1, days))).isoformat()
    rows = paginate_query(
        lambda: (
            sb.table("ad_spend")
            .select("channel, date, spend, impressions, clicks, conversions, updated_at")
            .eq("client_id", client_uuid)
            .gte("date", since_d)
            .order("date", desc=True)
        ),
        order_by=None,
    )
    by_ch: dict[str, dict[str, Any]] = {}
    latest_ts: Optional[str] = None
    for r in rows:
        ch = str(r.get("channel") or "unknown")
        b = by_ch.setdefault(
            ch,
            {"platform": ch, "days_with_data": 0, "spend_brl": 0.0, "impressions": 0, "clicks": 0, "leads": 0.0},
        )
        b["days_with_data"] += 1
        b["spend_brl"] = round(b["spend_brl"] + float(r.get("spend") or 0.0), 2)
        b["impressions"] += int(r.get("impressions") or 0)
        b["clicks"] += int(r.get("clicks") or 0)
        b["leads"] = round(b["leads"] + float(r.get("conversions") or 0.0), 2)
        u = r.get("updated_at")
        if u and (latest_ts is None or str(u) > latest_ts):
            latest_ts = str(u)

    platforms: list[dict[str, Any]] = []
    tot_spend = 0.0
    tot_leads = 0.0
    for b in sorted(by_ch.values(), key=lambda x: -x["spend_brl"]):
        sp = b["spend_brl"]
        ld = b["leads"]
        imp = b["impressions"]
        clk = b["clicks"]
        tot_spend = round(tot_spend + sp, 2)
        tot_leads = round(tot_leads + ld, 2)
        platforms.append({
            **b,
            "cpl_brl": round(sp / ld, 2) if ld > 0 else None,
            "ctr_pct": round(clk / imp * 100.0, 2) if imp > 0 else None,
            "cpc_brl": round(sp / clk, 2) if clk > 0 else None,
        })

    return {
        **_envelope(
            source="ad_spend",
            synced_at=latest_ts,
            currency="BRL",
            attribution_model="platform_reported_leads",
            conversion_date_basis="ad_click_or_conversion_date",
        ),
        "client_id": slug,
        "days": days,
        "total_spend_brl": tot_spend,
        "total_leads": tot_leads,
        "blended_cpl_brl": round(tot_spend / tot_leads, 2) if tot_leads > 0 else None,
        "platforms": platforms,
    }
