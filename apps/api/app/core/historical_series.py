"""Historical series collectors (daily/hourly worker) and Hermes read-only views.

Covers:
1. Daily inventory snapshots (`daily_inventory_snapshots`): catalog active vs out-of-stock & Merchant offers.
2. Hourly pixel health (`pixel_hourly_health`): events/hour, last_event_at, alert when pixel stopped >24h while store sells.
3. Daily conversion composition (`daily_conversion_composition`): true single-day Google Ads conversions by
   campaign + conversion_action_name (never 7d rolling `ad_campaigns`), flagging fixed value (1.0) & physical store.
4. Canonical consent summary (`build_consent_summary`): reconciles `tracking_order_matches` (orders consent +
   ga4_dispatch blocks) and `tracking_events` (session consent) with zero 1,000-row truncation.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..database import get_supabase, paginate_query
from .ads_optimizations import _is_physical_store_campaign
from .hermes_read_api import _envelope

logger = logging.getLogger(__name__)
_BRT = ZoneInfo("America/Sao_Paulo")


def _is_fixed_value_conversion(conversions: float, conversion_value: float, action_name: str = "") -> bool:
    """Detect fixed-value (e.g. R$ 1.00 per event) or non-purchase conversion actions."""
    if conversions >= 1.0 and conversion_value > 0:
        unit_val = conversion_value / conversions
        if abs(unit_val - 1.0) <= 0.02:
            return True
    low = (action_name or "").lower()
    if any(kw in low for kw in ("store visit", "visita", "local action", "rota", "ligação", "whatsapp", "lead", "página de produto", "youtube")):
        return True
    return False


# ── 1. Daily Inventory Snapshots ──────────────────────────────────────────────


def collect_daily_inventory_snapshots(sb=None, *, snapshot_date: Optional[date] = None) -> dict[str, int]:
    """Capture daily active vs out-of-stock snapshot from `catalog_variants` and `merchant_products`."""
    db = sb or get_supabase()
    snap_d = snapshot_date or datetime.now(_BRT).date()
    now_iso = datetime.now(timezone.utc).isoformat()

    clients = (
        db.table("clients")
        .select("id, client_id")
        .eq("is_active", True)
        .execute()
    ).data or []

    written = 0
    for cl in clients:
        uid = str(cl["id"])
        # Catalog variants (only active variants, grouped by parent source_product_id)
        try:
            cv_rows = paginate_query(
                lambda uid=uid: (
                    db.table("catalog_variants")
                    .select("source_product_id, is_active, inventory_quantity")
                    .eq("client_id", uid)
                    .eq("is_active", True)
                    .order("source_variant_id")
                ),
                order_by=None,
            )
        except Exception:
            cv_rows = []

        cat_active = cat_oos = None
        cat_oos_pct = None
        cat_active_vars = cat_oos_vars = None
        cat_oos_vars_pct = None
        if cv_rows:
            qty_by_prod: dict[str, int] = {}
            vars_total = 0
            vars_oos = 0
            for r in cv_rows:
                pid = str(r.get("source_product_id") or "")
                q = int(r.get("inventory_quantity") or 0)
                vars_total += 1
                if q <= 0:
                    vars_oos += 1
                if not pid:
                    continue
                qty_by_prod[pid] = qty_by_prod.get(pid, 0) + max(0, q)
            cat_active = len(qty_by_prod)
            cat_oos = sum(1 for q in qty_by_prod.values() if q <= 0)
            cat_oos_pct = round((cat_oos / cat_active) * 100.0, 2) if cat_active > 0 else None
            cat_active_vars = vars_total
            cat_oos_vars = vars_oos
            cat_oos_vars_pct = round((vars_oos / vars_total) * 100.0, 2) if vars_total > 0 else None

        # Merchant products (latest snapshot_date)
        merch_total = merch_oos = None
        merch_oos_pct = None
        try:
            latest_m = (
                db.table("merchant_products")
                .select("snapshot_date")
                .eq("client_id", uid)
                .order("snapshot_date", desc=True)
                .limit(1)
                .execute()
            ).data or []
            if latest_m and latest_m[0].get("snapshot_date"):
                msnap = str(latest_m[0]["snapshot_date"])
                m_rows = paginate_query(
                    lambda uid=uid, msnap=msnap: (
                        db.table("merchant_products")
                        .select("availability")
                        .eq("client_id", uid)
                        .eq("snapshot_date", msnap)
                        .order("id")
                    ),
                    order_by=None,
                )
                merch_total = len(m_rows)
                merch_oos = sum(
                    1 for r in m_rows if str(r.get("availability") or "").strip().lower() == "out of stock"
                )
                merch_oos_pct = round((merch_oos / merch_total) * 100.0, 2) if merch_total > 0 else None
        except Exception:
            pass

        if cat_active is None and merch_total is None:
            continue

        row = {
            "client_id": uid,
            "snapshot_date": snap_d.isoformat(),
            "catalog_active_products": cat_active,
            "catalog_out_of_stock": cat_oos,
            "catalog_out_of_stock_pct": cat_oos_pct,
            "catalog_active_variants": cat_active_vars,
            "catalog_out_of_stock_variants": cat_oos_vars,
            "catalog_out_of_stock_variants_pct": cat_oos_vars_pct,
            "merchant_total_offers": merch_total,
            "merchant_out_of_stock": merch_oos,
            "merchant_out_of_stock_pct": merch_oos_pct,
            "synced_at": now_iso,
        }
        db.table("daily_inventory_snapshots").upsert(row, on_conflict="client_id,snapshot_date").execute()
        written += 1

    return {"written": written, "snapshot_date": snap_d.isoformat()}


def build_inventory_daily(sb, client_uuid: str, slug: str, *, days: int = 30) -> dict[str, Any]:
    since_d = (datetime.now(_BRT).date() - timedelta(days=max(1, days))).isoformat()
    rows = (
        sb.table("daily_inventory_snapshots")
        .select(
            "snapshot_date, catalog_active_products, catalog_out_of_stock, catalog_out_of_stock_pct, "
            "catalog_active_variants, catalog_out_of_stock_variants, catalog_out_of_stock_variants_pct, "
            "merchant_total_offers, merchant_out_of_stock, merchant_out_of_stock_pct, synced_at"
        )
        .eq("client_id", client_uuid)
        .gte("snapshot_date", since_d)
        .order("snapshot_date", desc=True)
        .limit(days + 5)
        .execute()
    ).data or []
    latest_ts = max((str(r["synced_at"]) for r in rows if r.get("synced_at")), default=None)
    return {
        **_envelope(
            source="daily_inventory_snapshots",
            synced_at=latest_ts,
            currency="BRL",
            attribution_model="not_applicable",
            conversion_date_basis="snapshot_date_brt",
        ),
        "client_id": slug,
        "days": days,
        "snapshots": rows,
    }


# ── 2. Hourly Pixel Health ────────────────────────────────────────────────────


def collect_pixel_hourly_health(sb=None, *, now_utc: Optional[datetime] = None) -> dict[str, int]:
    """Record hourly event volume, last_event_at, and >24h stopped alert when store has orders."""
    db = sb or get_supabase()
    ref_now = (now_utc or datetime.now(timezone.utc)).replace(minute=0, second=0, microsecond=0)
    hour_start = ref_now - timedelta(hours=1)
    hour_end = ref_now
    since_24h = (ref_now - timedelta(hours=24)).isoformat()
    now_iso = datetime.now(timezone.utc).isoformat()

    clients = (
        db.table("clients")
        .select("id, client_id, pixel_id, ecommerce_platform, shopify_domain")
        .eq("is_active", True)
        .execute()
    ).data or []

    written = alerts = 0
    for cl in clients:
        if not (cl.get("ecommerce_platform") or cl.get("shopify_domain")):
            continue
        uid = str(cl["id"])
        ev_hr = paginate_query(
            lambda uid=uid: (
                db.table("tracking_events")
                .select("id")
                .eq("client_id", uid)
                .gte("created_at", hour_start.isoformat())
                .lt("created_at", hour_end.isoformat())
                .order("id")
            ),
            order_by=None,
        )
        events_count = len(ev_hr)

        last_ev_rows = (
            db.table("tracking_events")
            .select("created_at")
            .eq("client_id", uid)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        ).data or []
        last_event_at = str(last_ev_rows[0]["created_at"]) if last_ev_rows else None
        hours_since: Optional[float] = None
        if last_event_at:
            try:
                dt_last = datetime.fromisoformat(last_event_at.replace("Z", "+00:00"))
                hours_since = round(max(0.0, (ref_now - dt_last).total_seconds() / 3600.0), 2)
            except ValueError:
                hours_since = None

        ord_24h = paginate_query(
            lambda uid=uid: (
                db.table("orders")
                .select("id")
                .eq("client_id", uid)
                .gte("created_at", since_24h)
                .in_("financial_status", ["paid", "partially_refunded"])
                .order("id")
            ),
            order_by=None,
        )
        store_orders_24h = len(ord_24h)
        alert_stopped = bool(store_orders_24h > 0 and (hours_since is None or hours_since > 24.0))
        if alert_stopped:
            alerts += 1
            logger.warning(
                "pixel_hourly_health: ALERT pixel stopped >24h while store sells client=%s orders_24h=%d last_event=%s",
                cl.get("client_id"),
                store_orders_24h,
                last_event_at,
            )

        row = {
            "client_id": uid,
            "pixel_id": cl.get("pixel_id"),
            "hour_utc": hour_start.isoformat(),
            "events_count": events_count,
            "last_event_at": last_event_at,
            "hours_since_last_event": hours_since,
            "store_orders_24h": store_orders_24h,
            "alert_pixel_stopped_24h": alert_stopped,
            "synced_at": now_iso,
        }
        db.table("pixel_hourly_health").upsert(row, on_conflict="client_id,hour_utc").execute()
        written += 1

    return {"written": written, "alerts_stopped_24h": alerts, "hour_utc": hour_start.isoformat()}


def build_pixel_hourly_health(sb, client_uuid: str, slug: str, *, hours: int = 48) -> dict[str, Any]:
    since_iso = (datetime.now(timezone.utc) - timedelta(hours=max(1, hours))).isoformat()
    rows = (
        sb.table("pixel_hourly_health")
        .select(
            "pixel_id, hour_utc, events_count, last_event_at, hours_since_last_event, "
            "store_orders_24h, alert_pixel_stopped_24h, synced_at"
        )
        .eq("client_id", client_uuid)
        .gte("hour_utc", since_iso)
        .order("hour_utc", desc=True)
        .limit(hours + 4)
        .execute()
    ).data or []
    latest = rows[0] if rows else {}
    return {
        **_envelope(
            source="pixel_hourly_health",
            synced_at=latest.get("synced_at"),
            currency="BRL",
            attribution_model="not_applicable",
            conversion_date_basis="event_created_at_utc",
        ),
        "client_id": slug,
        "hours": hours,
        "latest_last_event_at": latest.get("last_event_at"),
        "alert_pixel_stopped_24h": bool(latest.get("alert_pixel_stopped_24h", False)),
        "hourly": rows,
    }


# ── 3. Daily Conversion Composition (true daily, never 7d rolling) ────────────


def collect_daily_conversion_composition(sb=None, *, days: int = 3) -> dict[str, int]:
    """Collect true single-day Google Ads conversions segmented by campaign & conversion_action_name."""
    from ..services import crypto
    from ..services.google_ads import _gaql_search_stream

    db = sb or get_supabase()
    end_d = datetime.now(_BRT).date() - timedelta(days=1)
    start_d = end_d - timedelta(days=max(1, days) - 1)
    now_iso = datetime.now(timezone.utc).isoformat()

    clients = (
        db.table("clients")
        .select("id, client_id, google_ads_customer_id, google_ads_refresh_token, google_ads_login_customer_id")
        .eq("is_active", True)
        .execute()
    ).data or []

    total_rows = 0
    for cl in clients:
        if not (cl.get("google_ads_customer_id") and cl.get("google_ads_refresh_token")):
            continue
        creds = crypto.decrypt_client_secrets(cl)
        uid = str(cl["id"])
        cid = str(creds["google_ads_customer_id"]).replace("-", "")
        login_cid = str(creds.get("google_ads_login_customer_id") or "").replace("-", "") or None

        primary_map: dict[str, bool] = {}
        try:
            ca_raw = _gaql_search_stream(
                cid,
                str(creds["google_ads_refresh_token"]),
                "SELECT conversion_action.name, conversion_action.primary_for_goal FROM conversion_action",
                manager_id=login_cid,
                label="daily_conversion_composition_roles",
            )
            for ca_item in (ca_raw or []):
                ca = ca_item.get("conversionAction") or ca_item.get("conversion_action") or {}
                ca_name = str(ca.get("name") or "")
                pfg = ca.get("primaryForGoal") if "primaryForGoal" in ca else ca.get("primary_for_goal")
                if ca_name and isinstance(pfg, bool):
                    primary_map[ca_name] = pfg
        except Exception as exc:
            logger.warning("daily_conversion_composition: conversion_action role lookup failed for %s: %s", cl.get("client_id"), exc)

        query = (
            "SELECT segments.date, campaign.id, campaign.name, segments.conversion_action_name, "
            "metrics.conversions, metrics.conversions_value, "
            "metrics.all_conversions, metrics.all_conversions_value "
            "FROM campaign "
            f"WHERE segments.date BETWEEN '{start_d.isoformat()}' AND '{end_d.isoformat()}' "
            "AND metrics.all_conversions > 0"
        )
        try:
            raw = _gaql_search_stream(
                cid,
                str(creds["google_ads_refresh_token"]),
                query,
                manager_id=login_cid,
                label="daily_conversion_composition",
            )
        except Exception as exc:
            logger.warning("daily_conversion_composition: GAQL failed for %s: %s", cl.get("client_id"), exc)
            continue

        batch: list[dict[str, Any]] = []
        for item in (raw or []):
            seg = item.get("segments") or {}
            camp = item.get("campaign") or {}
            met = item.get("metrics") or {}
            d_str = str(seg.get("date") or "")
            cname = str(camp.get("name") or "")
            camp_id = str(camp.get("id") or "")
            act_name = str(seg.get("conversionActionName") or seg.get("conversion_action_name") or "(unknown)")
            conv = float(met.get("conversions") or 0.0)
            cval = float(met.get("conversionsValue") or met.get("conversions_value") or 0.0)
            all_conv = float(met.get("allConversions") or met.get("all_conversions") or 0.0)
            all_cval = float(met.get("allConversionsValue") or met.get("all_conversions_value") or 0.0)
            if not d_str or not camp_id or (conv <= 0 and all_conv <= 0):
                continue
            if act_name in primary_map:
                role = "primary" if primary_map[act_name] else "secondary"
            elif conv > 0:
                role = "primary"
            elif all_conv > 0:
                role = "secondary"
            else:
                role = "unknown"
            ref_conv = conv if conv > 0 else all_conv
            ref_val = cval if conv > 0 else all_cval
            batch.append({
                "client_id": uid,
                "date": d_str,
                "platform": "google_ads",
                "campaign_id": camp_id,
                "campaign_name": cname,
                "conversion_action_name": act_name,
                "conversions": round(conv, 4),
                "conversion_value": round(cval, 2),
                "all_conversions": round(all_conv, 4),
                "all_conversion_value": round(all_cval, 2),
                "conversion_role": role,
                "is_fixed_value": _is_fixed_value_conversion(ref_conv, ref_val, act_name),
                "is_physical_store": bool(_is_physical_store_campaign(cname)),
                "synced_at": now_iso,
            })

        for i in range(0, len(batch), 500):
            db.table("daily_conversion_composition").upsert(
                batch[i : i + 500],
                on_conflict="client_id,date,platform,campaign_id,conversion_action_name",
            ).execute()
        total_rows += len(batch)

    return {"rows_written": total_rows, "start_date": start_d.isoformat(), "end_date": end_d.isoformat()}


def build_conversions_daily_composition(sb, client_uuid: str, slug: str, *, days: int = 30) -> dict[str, Any]:
    since_d = (datetime.now(_BRT).date() - timedelta(days=max(1, days))).isoformat()
    rows = paginate_query(
        lambda: (
            sb.table("daily_conversion_composition")
            .select(
                "date, platform, campaign_id, campaign_name, conversion_action_name, "
                "conversions, conversion_value, all_conversions, all_conversion_value, "
                "conversion_role, is_fixed_value, is_physical_store, synced_at"
            )
            .eq("client_id", client_uuid)
            .gte("date", since_d)
            .order("date", desc=True)
        ),
        order_by=None,
    )
    latest_ts = max((str(r["synced_at"]) for r in rows if r.get("synced_at")), default=None)
    return {
        **_envelope(
            source="daily_conversion_composition",
            synced_at=latest_ts,
            currency="BRL",
            attribution_model="google_ads_daily_segmented",
            conversion_date_basis="ad_click_or_conversion_date",
        ),
        "client_id": slug,
        "days": days,
        "rows": rows,
    }


# ── 4. Canonical Single Consent Metric (Orders + Sessions) ────────────────────


def build_consent_summary(sb, client_uuid: str, slug: str, *, days: int = 30) -> dict[str, Any]:
    """Canonical consent summary reconciling `tracking_order_matches` (orders) and `tracking_events` (sessions).

    Eliminates discrepancies caused by 1,000-row PostgREST truncation or mixing order vs session denominators.
    Explicitly separates `granted`, `denied`, and `unknown` (UNKNOWN != ZERO).
    """
    since_iso = (datetime.now(timezone.utc) - timedelta(days=max(1, days))).isoformat()

    matches = paginate_query(
        lambda: (
            sb.table("tracking_order_matches")
            .select("shadow_ga4, ga4_send_result, order_created_at")
            .eq("client_id", client_uuid)
            .gte("order_created_at", since_iso)
            .order("order_created_at", desc=True)
        ),
        order_by=None,
    )

    ord_granted = ord_denied = ord_unknown = dispatch_blocked = dispatch_sent = 0
    latest_match_ts: Optional[str] = None
    for m in matches:
        ts = m.get("order_created_at")
        if ts and (latest_match_ts is None or str(ts) > latest_match_ts):
            latest_match_ts = str(ts)
        sh = m.get("shadow_ga4") or {}
        ca = sh.get("consent_analytics") if isinstance(sh, dict) else None
        if ca is True:
            ord_granted += 1
        elif ca is False:
            ord_denied += 1
        else:
            ord_unknown += 1
        gsr = str(m.get("ga4_send_result") or "")
        if gsr == "skipped:analytics_consent_not_granted":
            dispatch_blocked += 1
        elif gsr == "sent":
            dispatch_sent += 1

    ord_total = len(matches)
    orders_consent = {
        "total_matched_orders": ord_total,
        "analytics_granted": ord_granted,
        "analytics_denied": ord_denied,
        "analytics_unknown": ord_unknown,
        "analytics_granted_pct": round((ord_granted / ord_total) * 100.0, 2) if ord_total > 0 else None,
        "analytics_denied_or_unknown_pct": round(((ord_denied + ord_unknown) / ord_total) * 100.0, 2) if ord_total > 0 else None,
        "ga4_dispatch_blocked_no_consent": dispatch_blocked,
        "ga4_dispatch_sent": dispatch_sent,
    }

    return {
        **_envelope(
            source="tracking_order_matches",
            synced_at=latest_match_ts,
            currency="BRL",
            attribution_model="shopify_customer_privacy_api",
            conversion_date_basis="order_created_at_utc",
        ),
        "client_id": slug,
        "days": days,
        "canonical_definition": (
            "Pedidos casados em tracking_order_matches paginados sem truncamento: "
            "analytics_granted (shadow_ga4.consent_analytics=true), analytics_denied (=false), "
            "analytics_unknown (null/legado). ga4_dispatch_blocked_no_consent conta pedidos pagos "
            "bloqueados por falta de consentimento analytics no envio server-side PIX/boleto."
        ),
        "orders_consent": orders_consent,
    }
