"""Daily Reconciliation Materializer & Deterministic Data Health Rules (PR 3).

Materializes per-(client_id, date, channel_scope) canonical facts into
`public.core_daily_reconciliation` using the approved Revenue v2 contract:
  - Eligible statuses: `financial_status IN ('paid', 'partially_refunded')` AND `cancelled_at IS NULL`
  - Formula: `MAX(0, MIN(current_subtotal_price, subtotal_price - refunds))`
  - `partially_paid` is NEVER included in v2 revenue — reported separately as
    "pendente de pagamento" in `notes`.
  - Legacy `v1` (`SUM(total_price)` for `financial_status = 'paid'`) preserved
    side-by-side (`legacy_revenue_v1`, `mer_v1`).
  - Online vs. POS vs. All channel scopes stored cleanly; on clients with POS
    (e.g. LK Sneakers), `notes.mer_scope_note` explicitly states that online MER
    uses total media spend including physical-store campaigns.

Also implements deterministic operational rules:
  - `DH-01` (Data Health): failed/stale sources + 1-day `ad_spend` gaps in last 7d
  - `TR-01` (Tracking Health): GA4 capture ratio drift + webhook rejection rate
    (separating LGPD consent skips from technical failures)
  - `RV-01` (Revenue Intelligence): phantom `NULL/0` orders, refund spikes, and
    MER certification block whenever `DH-01` has an active spend gap
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from ..database import get_supabase, paginate_query
from .collectors.business import (
    ELIGIBLE_FINANCIAL_STATUSES,
    MER_ONLINE_INCLUDES_PHYSICAL_NOTE,
    REVENUE_DEFINITION_NOTE_V2,
    _effective_order_dt_utc,
    _fetch_refunds_by_order,
    _is_offline_order,
    compute_local_period_utc_bounds,
    compute_order_net_merchandise_v2,
)

logger = logging.getLogger(__name__)

DATA_HEALTH_ALERT_TYPES = frozenset({"DH_01", "TR_01", "RV_01"})


def _empty_day_bucket() -> dict[str, Any]:
    return {
        "orders_count": 0,
        "cancelled_orders_count": 0,
        "partially_paid_orders_count": 0,
        "partially_paid_amount": 0.0,
        "gross_sales": 0.0,
        "discounts_total": 0.0,
        "refunds_total": 0.0,
        "shipping_total": 0.0,
        "tax_total": 0.0,
        "net_merchandise_revenue_v2": 0.0,
        "legacy_revenue_v1": 0.0,
    }


def _accumulate_order(bucket: dict[str, Any], row: dict, refunded_amount: float) -> None:
    status = (row.get("financial_status") or "").strip().lower()
    cancelled = row.get("cancelled_at") is not None and str(row.get("cancelled_at")).strip() != ""
    total = float(row.get("total_price") or 0.0)

    if cancelled or status in ("voided", "refunded"):
        bucket["cancelled_orders_count"] += 1
        return

    if status == "partially_paid":
        bucket["partially_paid_orders_count"] += 1
        curr_sub = row.get("current_subtotal_price")
        bucket["partially_paid_amount"] += float(curr_sub if curr_sub is not None else total)
        return

    if status not in ELIGIBLE_FINANCIAL_STATUSES:
        return

    net_v2 = compute_order_net_merchandise_v2(row, refunded_amount)
    sub = float(row.get("subtotal_price") if row.get("subtotal_price") is not None else total)
    disc = float(row.get("total_discounts") or 0.0)
    ship = float(row.get("total_shipping") or 0.0)
    tax = float(row.get("total_tax") or 0.0)
    deducted_ref = min(max(0.0, refunded_amount), max(0.0, sub))

    bucket["orders_count"] += 1
    bucket["gross_sales"] += sub + disc
    bucket["discounts_total"] += disc
    bucket["refunds_total"] += deducted_ref
    bucket["shipping_total"] += ship
    bucket["tax_total"] += tax
    bucket["net_merchandise_revenue_v2"] += net_v2
    if status == "paid" and total > 0:
        bucket["legacy_revenue_v1"] += total


def build_daily_reconciliation_rows(
    *,
    client_uuid: str,
    target_dates: list[date],
    orders: list[dict],
    refunds_by_order: dict[str, float],
    spend_rows: list[dict],
    webhook_rows: list[dict],
    ga4_by_date: Optional[dict[str, dict]] = None,
    expected_spend_channels: Optional[set[str]] = None,
    client_timezone: str = "America/Sao_Paulo",
) -> list[dict[str, Any]]:
    """Pure builder producing `core_daily_reconciliation` upsert dicts (zero DB calls)."""
    if not target_dates:
        return []

    date_set = {d.isoformat() for d in target_dates}
    _, _, tz = compute_local_period_utc_bounds(min(target_dates), max(target_dates), client_timezone)

    # Aggregate orders by (date_iso, scope)
    by_day_scope: dict[tuple[str, str], dict[str, Any]] = {}
    has_any_pos = False
    for d_iso in date_set:
        by_day_scope[(d_iso, "online")] = _empty_day_bucket()
        by_day_scope[(d_iso, "pos")] = _empty_day_bucket()
        by_day_scope[(d_iso, "all")] = _empty_day_bucket()

    for row in orders:
        eff_dt, _ = _effective_order_dt_utc(row)
        if eff_dt is None:
            continue
        d_iso = eff_dt.astimezone(tz).date().isoformat()
        if d_iso not in date_set:
            continue
        oid = str(row.get("id") or "")
        ref_amt = refunds_by_order.get(oid, 0.0)
        is_pos = _is_offline_order(row)
        if is_pos:
            has_any_pos = True
            _accumulate_order(by_day_scope[(d_iso, "pos")], row, ref_amt)
        else:
            _accumulate_order(by_day_scope[(d_iso, "online")], row, ref_amt)
        _accumulate_order(by_day_scope[(d_iso, "all")], row, ref_amt)

    # Aggregate ad_spend by date
    spend_by_day: dict[str, dict[str, Any]] = {
        d_iso: {
            "total": 0.0,
            "google": 0.0,
            "meta": 0.0,
            "google_conv": 0.0,
            "google_val": 0.0,
            "meta_conv": 0.0,
            "meta_val": 0.0,
            "channels_seen": set(),
        }
        for d_iso in date_set
    }
    for s in spend_rows:
        d_iso = str(s.get("date") or "")[:10]
        if d_iso not in spend_by_day:
            continue
        ch = (s.get("channel") or "").strip().lower()
        amt = float(s.get("spend") or 0.0)
        conv = float(s.get("conversions") or 0.0)
        val = float(s.get("conversion_value") or 0.0)
        b = spend_by_day[d_iso]
        b["total"] += amt
        b["channels_seen"].add(ch)
        if ch == "google_ads":
            b["google"] += amt
            b["google_conv"] += conv
            b["google_val"] += val
        elif ch == "meta_ads":
            b["meta"] += amt
            b["meta_conv"] += conv
            b["meta_val"] += val

    # Aggregate webhooks by date
    wh_by_day: dict[str, dict[str, int]] = {d_iso: {"received": 0, "rejected": 0} for d_iso in date_set}
    for wh in webhook_rows:
        raw_ts = wh.get("received_at") or wh.get("created_at")
        if not raw_ts:
            continue
        d_iso = str(raw_ts)[:10]
        if d_iso not in wh_by_day:
            continue
        wh_by_day[d_iso]["received"] += 1
        st = (wh.get("status") or "").strip().lower()
        if st not in ("processed", "ok", "accepted", "duplicate"):
            wh_by_day[d_iso]["rejected"] += 1

    expected_ch = expected_spend_channels or set()
    scopes_to_emit = ("online", "pos", "all") if has_any_pos else ("online",)
    now_iso = datetime.now(timezone.utc).isoformat()
    out: list[dict[str, Any]] = []

    for d_iso in sorted(date_set):
        sp = spend_by_day[d_iso]
        wh = wh_by_day[d_iso]
        ga4 = (ga4_by_date or {}).get(d_iso) or {}
        missing_ch = sorted(expected_ch - sp["channels_seen"])
        spend_complete = len(missing_ch) == 0

        for scope in scopes_to_emit:
            b = by_day_scope[(d_iso, scope)]
            net_v2 = round(b["net_merchandise_revenue_v2"], 2)
            leg_v1 = round(b["legacy_revenue_v1"], 2)
            sp_total = round(sp["total"], 2)

            # Never certify MER when spend is missing/zero or expected channel has a gap
            if scope == "pos" or sp_total <= 0 or not spend_complete:
                mer_v2 = None
                mer_v1 = None
            else:
                mer_v2 = round(net_v2 / sp_total, 4)
                mer_v1 = round(leg_v1 / sp_total, 4)

            ga4_purch = ga4.get("purchases") if scope == "online" else None
            ga4_rev = ga4.get("revenue") if scope == "online" else None
            capture_rate = (
                round(float(ga4_purch) / b["orders_count"], 4)
                if (scope == "online" and ga4_purch is not None and b["orders_count"] > 0)
                else None
            )

            recon_status = "OK"
            if not spend_complete and expected_ch:
                recon_status = "WARN"
            elif capture_rate is not None and (capture_rate < 0.65 or capture_rate > 1.25):
                recon_status = "WARN"

            notes: dict[str, Any] = {
                "revenue_definition_note": REVENUE_DEFINITION_NOTE_V2,
                "partially_paid_label": "pendente de pagamento",
                "partially_paid_orders_count": b["partially_paid_orders_count"],
                "partially_paid_amount": round(b["partially_paid_amount"], 2),
                "missing_spend_channels": missing_ch,
                "mer_certified": spend_complete and sp_total > 0 and scope != "pos",
            }
            if has_any_pos and scope == "online":
                notes["mer_scope_note"] = MER_ONLINE_INCLUDES_PHYSICAL_NOTE
            if ga4.get("ss_no_consent") is not None:
                notes["ga4_dispatch_no_consent"] = int(ga4["ss_no_consent"])

            out.append({
                "client_id":                  client_uuid,
                "date":                       d_iso,
                "channel_scope":              scope,
                "revenue_metric_version":     "v2",
                "orders_count":               b["orders_count"],
                "cancelled_orders_count":     b["cancelled_orders_count"],
                "gross_sales":                round(b["gross_sales"], 2),
                "discounts_total":            round(b["discounts_total"], 2),
                "refunds_total":              round(b["refunds_total"], 2),
                "shipping_total":             round(b["shipping_total"], 2),
                "tax_total":                  round(b["tax_total"], 2),
                "net_merchandise_revenue_v2": net_v2,
                "legacy_revenue_v1":          leg_v1,
                "ad_spend_total":             sp_total if scope != "pos" else 0.0,
                "ad_spend_google":            round(sp["google"], 2) if scope != "pos" else 0.0,
                "ad_spend_meta":              round(sp["meta"], 2) if scope != "pos" else 0.0,
                "mer_v2":                     mer_v2,
                "mer_v1":                     mer_v1,
                "ga4_purchases":              ga4_purch,
                "ga4_revenue":                ga4_rev,
                "google_ads_conversions":     round(sp["google_conv"], 2) if scope != "pos" else None,
                "google_ads_conv_value":      round(sp["google_val"], 2) if scope != "pos" else None,
                "meta_purchases":             round(sp["meta_conv"], 2) if scope != "pos" else None,
                "meta_conv_value":            round(sp["meta_val"], 2) if scope != "pos" else None,
                "pixel_purchase_events":      ga4.get("pixel_purchases") if scope == "online" else None,
                "ga4_dispatch_sent":          ga4.get("ss_sent") if scope == "online" else None,
                "ga4_dispatch_failed":        ga4.get("ss_failed") if scope == "online" else None,
                "webhooks_received":          wh["received"] if scope == "online" else 0,
                "webhooks_rejected":          wh["rejected"] if scope == "online" else 0,
                "tracking_capture_rate":      capture_rate,
                "reconciliation_status":      recon_status,
                "notes":                      notes,
                "computed_at":                now_iso,
                "updated_at":                 now_iso,
            })

    return out


def materialize_daily_reconciliation(
    client_uuid: str,
    client_id: str,
    target_dates: list[date],
    *,
    client_timezone: str = "America/Sao_Paulo",
    sb=None,
) -> dict[str, Any]:
    """Load facts for `target_dates` and upsert into `public.core_daily_reconciliation`."""
    if not target_dates:
        return {"rows_written": 0, "dates": 0}
    db = sb or get_supabase()
    start_d, end_d = min(target_dates), max(target_dates)
    start_utc, end_utc, _ = compute_local_period_utc_bounds(start_d, end_d, client_timezone)
    buf_start = (start_utc - timedelta(days=1)).isoformat()
    buf_end = (end_utc + timedelta(days=1)).isoformat()

    # Load client expected spend channels
    expected_ch: set[str] = set()
    try:
        crow = (
            db.table("clients")
            .select("meta_ad_account_id, meta_access_token, google_ads_customer_id, google_ads_refresh_token")
            .eq("id", client_uuid)
            .limit(1)
            .execute()
        ).data or []
        if crow:
            c0 = crow[0]
            if c0.get("meta_ad_account_id") and c0.get("meta_access_token"):
                expected_ch.add("meta_ads")
            if c0.get("google_ads_customer_id") and c0.get("google_ads_refresh_token"):
                expected_ch.add("google_ads")
    except Exception as exc:
        logger.debug("daily_reconciliation: client lookup warning %s: %s", client_id, exc)

    # Fetch orders (all statuses so we also track cancelled & partially_paid separately)
    orders_rows: list[dict] = []
    try:
        orders_rows = paginate_query(
            lambda: (
                db.table("orders")
                .select(
                    "id, total_price, subtotal_price, total_discounts, total_shipping, total_tax, "
                    "current_subtotal_price, current_total_price, order_source_name, platform_source, "
                    "financial_status, paid_at, created_at, cancelled_at"
                )
                .eq("client_id", client_uuid)
                .gte("created_at", buf_start)
                .lte("created_at", buf_end)
                .order("id")
            )
        )
    except Exception as exc:
        logger.warning("daily_reconciliation: orders query failed %s: %s", client_id, exc)
        return {"rows_written": 0, "error": str(exc)}

    order_ids = [str(r["id"]) for r in orders_rows if r.get("id")]
    refunds_by_order = _fetch_refunds_by_order(db, client_uuid, order_ids)

    spend_rows: list[dict] = []
    try:
        spend_rows = paginate_query(
            lambda: (
                db.table("ad_spend")
                .select("channel, date, spend, conversions, conversion_value")
                .eq("client_id", client_uuid)
                .gte("date", start_d.isoformat())
                .lte("date", end_d.isoformat())
            ),
            order_by="date",
        )
    except Exception as exc:
        logger.warning("daily_reconciliation: ad_spend query failed %s: %s", client_id, exc)

    webhook_rows: list[dict] = []
    try:
        webhook_rows = paginate_query(
            lambda: (
                db.table("webhook_deliveries")
                .select("status, received_at")
                .eq("client_id", client_uuid)
                .gte("received_at", start_utc.isoformat())
                .lte("received_at", end_utc.isoformat())
                .order("id")
            )
        )
    except Exception as exc:
        logger.debug("daily_reconciliation: webhook_deliveries query warning %s: %s", client_id, exc)

    rows = build_daily_reconciliation_rows(
        client_uuid=client_uuid,
        target_dates=target_dates,
        orders=orders_rows,
        refunds_by_order=refunds_by_order,
        spend_rows=spend_rows,
        webhook_rows=webhook_rows,
        expected_spend_channels=expected_ch,
        client_timezone=client_timezone,
    )

    if not rows:
        return {"rows_written": 0, "dates": len(target_dates)}

    written = 0
    for i in range(0, len(rows), 100):
        chunk = rows[i : i + 100]
        db.table("core_daily_reconciliation").upsert(
            chunk, on_conflict="client_id,date,channel_scope"
        ).execute()
        written += len(chunk)

    logger.info(
        "daily_reconciliation: client=%s dates=%d rows_written=%d",
        client_id, len(target_dates), written,
    )
    return {"rows_written": written, "dates": len(target_dates)}


# ── Deterministic Rules DH-01, TR-01, RV-01 ───────────────────────────────────


def evaluate_data_health_rules_pure(
    *,
    client_uuid: str,
    client_id: str,
    data_sources: list[dict],
    expected_spend_channels: set[str],
    spend_dates_by_channel: dict[str, set[str]],
    expected_7d_dates: list[str],
    reconciliation_7d: list[dict],
    phantom_orders_count: int = 0,
    refund_rate_7d: Optional[float] = None,
    refund_rate_30d: Optional[float] = None,
    refunds_count_7d: int = 0,
) -> list[dict[str, Any]]:
    """Pure deterministic evaluator for DH-01, TR-01, and RV-01 alerts."""
    alerts: list[dict[str, Any]] = []
    has_spend_gap = False

    # ── DH-01: Data Health (sources + 1-day ad_spend gap in trailing 7d) ─────
    for ds in data_sources:
        hs = (ds.get("health_state") or "").strip().upper()
        src = ds.get("source_key") or ds.get("source_system") or "unknown"
        if hs in ("UNCONFIGURED", "NOT_APPLICABLE", "HEALTHY", ""):
            continue
        if hs == "FAILED":
            alerts.append({
                "fingerprint": f"DH-01:{client_uuid}:{src}",
                "type": "DH_01",
                "severity": "HIGH",
                "title": f"Fonte com falha: {client_id}/{src}",
                "message": f"Fonte {src} em estado FAILED ({ds.get('last_error') or 'verificar credencial/coleta'}).",
                "evidence": {"rule": "DH-01", "source": src, "health_state": hs, "client_id": client_id},
            })
        elif hs in ("DELAYED", "PARTIAL"):
            alerts.append({
                "fingerprint": f"DH-01:{client_uuid}:{src}",
                "type": "DH_01",
                "severity": "MEDIUM",
                "title": f"Fonte atrasada/parcial: {client_id}/{src}",
                "message": f"Fonte {src} em estado {hs} (acima do SLA esperado).",
                "evidence": {"rule": "DH-01", "source": src, "health_state": hs, "client_id": client_id},
            })

    for ch in sorted(expected_spend_channels):
        present = spend_dates_by_channel.get(ch) or set()
        missing = [d for d in expected_7d_dates if d not in present]
        if missing:
            has_spend_gap = True
            alerts.append({
                "fingerprint": f"DH-01:{client_uuid}:ad_spend_gap:{ch}",
                "type": "DH_01",
                "severity": "MEDIUM",
                "title": f"Buraco de gasto ({ch}): {client_id}",
                "message": f"Faltam {len(missing)} dia(s) de {ch} em ad_spend nos últimos 7 dias ({', '.join(missing[:3])}).",
                "evidence": {"rule": "DH-01", "channel": ch, "missing_dates": missing, "client_id": client_id},
            })

    # ── TR-01: Tracking Health (separating LGPD consent skips from tech bugs) ─
    online_7d = [r for r in reconciliation_7d if r.get("channel_scope") == "online"]
    orders_7d = sum(int(r.get("orders_count") or 0) for r in online_7d)
    ga4_rows = [r for r in online_7d if r.get("ga4_purchases") is not None]
    if ga4_rows and orders_7d >= 10:
        ga4_purch_7d = sum(int(r.get("ga4_purchases") or 0) for r in ga4_rows)
        no_consent_7d = sum(int((r.get("notes") or {}).get("ga4_dispatch_no_consent") or 0) for r in ga4_rows)
        # Adjust expected online capture ceiling for LGPD consent denials so consent != tech failure
        eligible_for_ga4 = max(1, orders_7d - no_consent_7d)
        raw_ratio = ga4_purch_7d / orders_7d
        tech_ratio = ga4_purch_7d / eligible_for_ga4
        if tech_ratio < 0.65 or raw_ratio > 1.25:
            sev = "HIGH" if tech_ratio < 0.50 else "MEDIUM"
            alerts.append({
                "fingerprint": f"TR-01:{client_uuid}:ga4_capture_ratio",
                "type": "TR_01",
                "severity": sev,
                "title": f"Drift de captura GA4: {client_id} ({round(raw_ratio * 100, 1)}%)",
                "message": (
                    f"GA4 registrou {ga4_purch_7d} compras vs {orders_7d} pedidos online em 7d "
                    f"(taxa técnica descontando {no_consent_7d} recusas LGPD: {round(tech_ratio * 100, 1)}%)."
                ),
                "evidence": {
                    "rule": "TR-01",
                    "ga4_purchases_7d": ga4_purch_7d,
                    "orders_online_7d": orders_7d,
                    "lgpd_no_consent_7d": no_consent_7d,
                    "raw_ratio": round(raw_ratio, 4),
                    "tech_ratio": round(tech_ratio, 4),
                },
            })

    wh_recv = sum(int(r.get("webhooks_received") or 0) for r in online_7d)
    wh_rej = sum(int(r.get("webhooks_rejected") or 0) for r in online_7d)
    if wh_recv >= 20 and (wh_rej / wh_recv) > 0.05:
        alerts.append({
            "fingerprint": f"TR-01:{client_uuid}:webhook_rejection_rate",
            "type": "TR_01",
            "severity": "HIGH",
            "title": f"Taxa de rejeição de webhooks > 5%: {client_id}",
            "message": f"{wh_rej} de {wh_recv} webhooks rejeitados nos últimos 7 dias ({round(wh_rej / wh_recv * 100, 1)}%).",
            "evidence": {"rule": "TR-01", "webhooks_received": wh_recv, "webhooks_rejected": wh_rej},
        })

    # ── RV-01: Revenue Intelligence (phantoms, refund spikes, MER guard) ─────
    if phantom_orders_count > 0:
        alerts.append({
            "fingerprint": f"RV-01:{client_uuid}:phantom_null_orders",
            "type": "RV_01",
            "severity": "HIGH",
            "title": f"Pedidos fantasma (status NULL / R$ 0): {client_id}",
            "message": f"Detectados {phantom_orders_count} pedido(s) com financial_status NULL e total_price = 0.",
            "evidence": {"rule": "RV-01", "phantom_orders_count": phantom_orders_count},
        })

    if (
        refund_rate_7d is not None
        and refund_rate_30d is not None
        and refund_rate_30d > 0
        and refunds_count_7d >= 3
        and refund_rate_7d > (refund_rate_30d * 2.0)
    ):
        alerts.append({
            "fingerprint": f"RV-01:{client_uuid}:refund_spike",
            "type": "RV_01",
            "severity": "MEDIUM",
            "title": f"Pico de reembolso (7d > 2× média 30d): {client_id}",
            "message": (
                f"Taxa de reembolso 7d ({round(refund_rate_7d * 100, 1)}%) superou 2× a média de 30d "
                f"({round(refund_rate_30d * 100, 1)}%)."
            ),
            "evidence": {
                "rule": "RV-01",
                "refund_rate_7d": round(refund_rate_7d, 4),
                "refund_rate_30d": round(refund_rate_30d, 4),
                "refunds_count_7d": refunds_count_7d,
            },
        })

    if has_spend_gap:
        alerts.append({
            "fingerprint": f"RV-01:{client_uuid}:mer_uncertified_spend_gap",
            "type": "RV_01",
            "severity": "MEDIUM",
            "title": f"MER não certificável (lacuna em ad_spend): {client_id}",
            "message": "Certificação de MER bloqueada até preenchimento das lacunas de gasto detectadas em DH-01.",
            "evidence": {"rule": "RV-01", "blocked_by": "DH-01:ad_spend_gap"},
        })

    return alerts


def evaluate_data_health_rules(client_uuid: str, client_id: str, *, sb=None) -> dict[str, Any]:
    """Load production state for a client, run DH-01/TR-01/RV-01, and upsert/auto-resolve alerts."""
    db = sb or get_supabase()
    now = datetime.now(timezone.utc)
    today = now.date()
    expected_7d = [(today - timedelta(days=i)).isoformat() for i in range(1, 8)]

    expected_ch: set[str] = set()
    try:
        crow = (
            db.table("clients")
            .select("meta_ad_account_id, meta_access_token, google_ads_customer_id, google_ads_refresh_token")
            .eq("id", client_uuid)
            .limit(1)
            .execute()
        ).data or []
        if crow:
            c0 = crow[0]
            if c0.get("meta_ad_account_id") and c0.get("meta_access_token"):
                expected_ch.add("meta_ads")
            if c0.get("google_ads_customer_id") and c0.get("google_ads_refresh_token"):
                expected_ch.add("google_ads")
    except Exception:
        pass

    data_sources = (
        db.table("core_data_sources")
        .select("source_system, source_key, source_state, health_state, last_error")
        .eq("client_id", client_id)
        .execute()
    ).data or []

    spend_rows = (
        db.table("ad_spend")
        .select("channel, date")
        .eq("client_id", client_uuid)
        .gte("date", min(expected_7d))
        .lte("date", max(expected_7d))
        .execute()
    ).data or []
    spend_dates: dict[str, set[str]] = {}
    for s in spend_rows:
        ch = (s.get("channel") or "").strip().lower()
        if ch and s.get("date"):
            spend_dates.setdefault(ch, set()).add(str(s["date"])[:10])

    recon_7d = (
        db.table("core_daily_reconciliation")
        .select("date, channel_scope, orders_count, ga4_purchases, webhooks_received, webhooks_rejected, notes")
        .eq("client_id", client_uuid)
        .gte("date", min(expected_7d))
        .lte("date", max(expected_7d))
        .execute()
    ).data or []

    phantom_res = (
        db.table("orders")
        .select("id", count="exact", head=True)
        .eq("client_id", client_uuid)
        .is_("financial_status", "null")
        .eq("total_price", 0)
        .execute()
    )
    phantom_cnt = int(phantom_res.count or 0)

    fired = evaluate_data_health_rules_pure(
        client_uuid=client_uuid,
        client_id=client_id,
        data_sources=data_sources,
        expected_spend_channels=expected_ch,
        spend_dates_by_channel=spend_dates,
        expected_7d_dates=expected_7d,
        reconciliation_7d=recon_7d,
        phantom_orders_count=phantom_cnt,
    )

    open_res = (
        db.table("alerts")
        .select("id, type, fingerprint, occurrence_count")
        .eq("client_id", client_uuid)
        .in_("type", list(DATA_HEALTH_ALERT_TYPES))
        .eq("status", "OPEN")
        .is_("resolved_at", "null")
        .execute()
    )
    existing_open = {r["fingerprint"]: r for r in (open_res.data or []) if r.get("fingerprint")}
    current_fps: set[str] = set()

    created = 0
    updated = 0
    for a in fired:
        fp = a["fingerprint"]
        current_fps.add(fp)
        if fp in existing_open:
            db.table("alerts").update({
                "occurrence_count": existing_open[fp]["occurrence_count"] + 1,
                "data": a["evidence"],
                "severity": a["severity"],
            }).eq("id", existing_open[fp]["id"]).execute()
            updated += 1
        else:
            db.table("alerts").insert({
                "type": a["type"],
                "client_id": client_uuid,
                "title": a["title"],
                "message": a["message"],
                "severity": a["severity"],
                "status": "OPEN",
                "fingerprint": fp,
                "data": a["evidence"],
                "occurrence_count": 1,
            }).execute()
            created += 1
            try:
                from .analysis_requests import enqueue_analysis_request

                if str(a.get("type") or "").upper() == "DATA_HEALTH":
                    enqueue_analysis_request(
                        client_uuid=client_uuid,
                        slug=client_id,
                        request_type="data_health_degraded",
                        reference_id=fp,
                        priority=1,
                        payload={"title": a["title"], "severity": a["severity"]},
                        sb=db,
                    )
                elif str(a.get("severity") or "").upper() == "CRITICAL":
                    enqueue_analysis_request(
                        client_uuid=client_uuid,
                        slug=client_id,
                        request_type="critical_alert",
                        reference_id=fp,
                        priority=1,
                        payload={"title": a["title"], "type": a["type"]},
                        sb=db,
                    )
            except Exception:
                pass

    resolved = 0
    for fp, row in existing_open.items():
        if fp not in current_fps:
            db.table("alerts").update({
                "status": "RESOLVED",
                "resolved_at": now.isoformat(),
            }).eq("id", row["id"]).execute()
            resolved += 1

    return {"created": created, "updated": updated, "resolved": resolved, "fired": len(fired)}


# ── Per-Client Portal Rollout Flag (OFF by default) ───────────────────────────

PORTAL_REVENUE_V2_DATA_HEALTH_FLAG = "portal_revenue_v2_data_health_enabled"


def is_portal_revenue_v2_data_health_enabled(client_truth: Optional[dict]) -> bool:
    """Return True ONLY when the agency explicitly opted this client's portal into
    Receita v2 + Data Health (`core_client_truth.client_truth.portal_revenue_v2_data_health_enabled`).
    Defaults strictly to False for every client.
    """
    if not isinstance(client_truth, dict):
        return False
    return client_truth.get(PORTAL_REVENUE_V2_DATA_HEALTH_FLAG) is True


def apply_portal_revenue_audience_filter(
    raw_metrics: list[dict],
    *,
    audience: str,
    portal_flag_enabled: bool,
    v1_fallback: Optional[float] = None,
) -> list[dict]:
    """Enforce audience separation for `GET /agency/v1/clients/{client_id}/metrics`:

    - Agency view (`audience == 'agency'`) or opted-in portal (`portal_flag_enabled=True`):
      receives canonical Receita v2 (`revenue_business`) and MER v2 (`mer`).
    - Default client portal (`audience == 'portal'` and `portal_flag_enabled=False`):
      keeps the client's legacy Receita v1 (`revenue_business_v1` or `v1_fallback`)
      and recomputes `mer` on v1 so portal numbers do not jump before client notice.
      Auxiliary `revenue_business_v1` / `revenue_business_v2` keys are stripped.
    """
    if audience != "portal" or portal_flag_enabled:
        return list(raw_metrics)

    by_key = {m.get("metric_key"): m for m in raw_metrics if isinstance(m, dict)}
    v1_entry = by_key.get("revenue_business_v1")
    v1_val = v1_entry.get("value") if isinstance(v1_entry, dict) else None
    if v1_val is None and v1_fallback is not None:
        v1_val = float(v1_fallback)

    spend_entry = by_key.get("total_spend")
    total_spend = spend_entry.get("value") if isinstance(spend_entry, dict) else None

    out: list[dict] = []
    for m in raw_metrics:
        if not isinstance(m, dict):
            continue
        k = m.get("metric_key")
        if k in ("revenue_business_v1", "revenue_business_v2"):
            continue
        cloned = dict(m)
        if k == "revenue_business" and v1_val is not None:
            cloned["value"] = round(float(v1_val), 2)
        elif k == "mer" and v1_val is not None and total_spend is not None and float(total_spend) > 0:
            cloned["value"] = round(float(v1_val) / float(total_spend), 4)
        out.append(cloned)
    return out


def load_client_data_health_view(
    client_uuid: str,
    client_id: str,
    *,
    days: int = 30,
    channel_scope: str = "online",
    portal_flag_enabled: bool = False,
    sb=None,
) -> dict[str, Any]:
    """Assemble the agency (or opted-in portal) Data Health + Receita v2 contract."""
    db = sb or get_supabase()
    today = datetime.now(timezone.utc).date()
    start_date = (today - timedelta(days=max(1, int(days)))).isoformat()

    sources = (
        db.table("core_data_sources")
        .select(
            "source_system, source_key, source_state, health_state, sla_hours, "
            "completeness_30d, missing_days_30d, last_data_at, last_attempt_at, last_error"
        )
        .eq("client_id", client_id)
        .order("source_system")
        .execute()
    ).data or []

    recon_rows = (
        db.table("core_daily_reconciliation")
        .select(
            "date, channel_scope, revenue_metric_version, orders_count, cancelled_orders_count, "
            "gross_sales, discounts_total, refunds_total, shipping_total, tax_total, "
            "net_merchandise_revenue_v2, legacy_revenue_v1, ad_spend_total, ad_spend_google, "
            "ad_spend_meta, mer_v2, mer_v1, ga4_purchases, ga4_revenue, "
            "webhooks_received, webhooks_rejected, tracking_capture_rate, "
            "reconciliation_status, notes"
        )
        .eq("client_id", client_uuid)
        .eq("channel_scope", channel_scope)
        .gte("date", start_date)
        .order("date", desc=True)
        .execute()
    ).data or []

    has_pos_scope = any(
        isinstance(r.get("notes"), dict) and r["notes"].get("mer_scope_note")
        for r in recon_rows
    )
    partially_paid_orders = sum(
        int((r.get("notes") or {}).get("partially_paid_orders_count") or 0)
        for r in recon_rows
        if isinstance(r.get("notes"), dict)
    )
    partially_paid_amount = round(
        sum(
            float((r.get("notes") or {}).get("partially_paid_amount") or 0.0)
            for r in recon_rows
            if isinstance(r.get("notes"), dict)
        ),
        2,
    )
    total_v2 = round(sum(float(r.get("net_merchandise_revenue_v2") or 0.0) for r in recon_rows), 2)
    total_v1 = round(sum(float(r.get("legacy_revenue_v1") or 0.0) for r in recon_rows), 2)
    total_spend = round(sum(float(r.get("ad_spend_total") or 0.0) for r in recon_rows), 2)

    return {
        "client_id": client_id,
        "channel_scope": channel_scope,
        "days": int(days),
        "revenue_metric_version": "v2",
        "portal_revenue_v2_data_health_enabled": bool(portal_flag_enabled),
        "revenue_definition_note": REVENUE_DEFINITION_NOTE_V2,
        "mer_scope_note": MER_ONLINE_INCLUDES_PHYSICAL_NOTE if (has_pos_scope and channel_scope == "online") else None,
        "summary": {
            "net_merchandise_revenue_v2": total_v2,
            "legacy_revenue_v1": total_v1,
            "ad_spend_total": total_spend,
            "mer_v2": round(total_v2 / total_spend, 4) if total_spend > 0 else None,
            "mer_v1": round(total_v1 / total_spend, 4) if total_spend > 0 else None,
            "partially_paid_label": "pendente de pagamento",
            "partially_paid_orders_count": partially_paid_orders,
            "partially_paid_amount": partially_paid_amount,
        },
        "sources": sources,
        "daily_reconciliation": recon_rows,
    }
