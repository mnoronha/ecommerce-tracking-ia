"""Sparse Product Daily Facts Materializer & Shadow Opportunities (OP-05, OP-06, OP-09).

Materializes:
  - `public.product_daily_facts` (variant × day, sparse: only active/changed rows, 90d retention)
  - `public.product_parent_daily_facts` (parent product × day, 13-month retention)
  - `public.shadow_opportunities` (shadow-mode calibration for OP-05, OP-06, OP-09; never mutates
    `internal_action_queue` or client-visible queues).
"""

from __future__ import annotations

import hashlib
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..database import get_supabase, paginate_query
from .collectors.business import (
    ELIGIBLE_FINANCIAL_STATUSES,
    _effective_order_dt_utc,
    _is_offline_order,
    compute_local_period_utc_bounds,
)

logger = logging.getLogger(__name__)


def _fingerprint(client_uuid: str, rule_code: str, subject_id: str) -> str:
    raw = f"{client_uuid}:{rule_code}:{subject_id}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]


def _batch_upsert(sb, table: str, rows: list[dict[str, Any]], on_conflict: str, batch_size: int = 300) -> int:
    written = 0
    for i in range(0, len(rows), batch_size):
        chunk = rows[i : i + batch_size]
        sb.table(table).upsert(chunk, on_conflict=on_conflict).execute()
        written += len(chunk)
    return written


def aggregate_parent_daily_facts(
    variant_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Aggregate sparse `product_daily_facts` rows into `product_parent_daily_facts`."""
    buckets: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in variant_rows:
        parent_id = str(r.get("source_product_id") or "").strip()
        if not parent_id:
            continue
        key = (str(r["client_id"]), str(r["fact_date"]), parent_id)
        b = buckets.get(key)
        if b is None:
            b = {
                "client_id": r["client_id"],
                "fact_date": r["fact_date"],
                "source_product_id": parent_id,
                "ads_impressions": 0,
                "ads_clicks": 0,
                "ads_cost": 0.0,
                "ads_conversions": 0.0,
                "ads_conversion_value": 0.0,
                "ga4_views": 0,
                "ga4_add_to_carts": 0,
                "ga4_checkouts": 0,
                "units_sold": 0,
                "revenue_v2": 0.0,
                "price": r.get("price"),
                "benchmark_price": r.get("benchmark_price"),
                "price_diff_pct": r.get("price_diff_pct"),
            }
            buckets[key] = b

        b["ads_impressions"] += int(r.get("ads_impressions") or 0)
        b["ads_clicks"] += int(r.get("ads_clicks") or 0)
        b["ads_cost"] = round(b["ads_cost"] + float(r.get("ads_cost") or 0.0), 2)
        b["ads_conversions"] = round(b["ads_conversions"] + float(r.get("ads_conversions") or 0.0), 2)
        b["ads_conversion_value"] = round(b["ads_conversion_value"] + float(r.get("ads_conversion_value") or 0.0), 2)
        b["ga4_views"] += int(r.get("ga4_views") or 0)
        b["ga4_add_to_carts"] += int(r.get("ga4_add_to_carts") or 0)
        b["ga4_checkouts"] += int(r.get("ga4_checkouts") or 0)
        b["units_sold"] += int(r.get("units_sold") or 0)
        b["revenue_v2"] = round(b["revenue_v2"] + float(r.get("revenue_v2") or 0.0), 2)
        if r.get("price_diff_pct") is not None and (
            b["price_diff_pct"] is None or float(r["price_diff_pct"]) > float(b["price_diff_pct"])
        ):
            b["price"] = r.get("price")
            b["benchmark_price"] = r.get("benchmark_price")
            b["price_diff_pct"] = r.get("price_diff_pct")

    return list(buckets.values())


def evaluate_shadow_rules_from_facts(
    *,
    client_uuid: str,
    parent_facts_30d: list[dict[str, Any]],
    variant_facts_30d: list[dict[str, Any]],
    total_online_catalog_count: int = 0,
    benchmark_covered_count: int = 0,
    catalog_conflict_flags: Optional[list[dict[str, Any]]] = None,
    product_titles: Optional[dict[str, str]] = None,
) -> list[dict[str, Any]]:
    """Pure deterministic shadow evaluator for OP-05, OP-06, and OP-09."""
    titles = product_titles or {}
    now_iso = datetime.now(timezone.utc).isoformat()
    findings: list[dict[str, Any]] = []

    # Aggregate 30d by parent product
    parent_agg: dict[str, dict[str, Any]] = {}
    total_account_cost = 0.0
    total_account_units = 0
    total_account_clicks = 0

    for row in parent_facts_30d:
        pid = str(row.get("source_product_id") or "").strip()
        if not pid:
            continue
        p = parent_agg.setdefault(
            pid,
            {
                "units_sold": 0,
                "revenue_v2": 0.0,
                "ads_cost": 0.0,
                "ads_clicks": 0,
                "ads_impressions": 0,
                "ga4_views": 0,
                "price": None,
                "benchmark_price": None,
                "price_diff_pct": None,
            },
        )
        p["units_sold"] += int(row.get("units_sold") or 0)
        p["revenue_v2"] += float(row.get("revenue_v2") or 0.0)
        p["ads_cost"] += float(row.get("ads_cost") or 0.0)
        p["ads_clicks"] += int(row.get("ads_clicks") or 0)
        p["ads_impressions"] += int(row.get("ads_impressions") or 0)
        p["ga4_views"] += int(row.get("ga4_views") or 0)
        if row.get("price_diff_pct") is not None:
            p["price"] = row.get("price")
            p["benchmark_price"] = row.get("benchmark_price")
            p["price_diff_pct"] = float(row["price_diff_pct"])

        total_account_cost += float(row.get("ads_cost") or 0.0)
        total_account_units += int(row.get("units_sold") or 0)
        total_account_clicks += int(row.get("ads_clicks") or 0)

    account_cvr = (total_account_units / total_account_clicks) if total_account_clicks > 0 else None

    # OP-05: Produto "escondido"
    # >= 5 units in 30d, < 2% of Ads cost (when ads_cost > 0) or high organic demand with ~0 ads,
    # and conversion rate >= 1.5x account rate when click/view denominator exists.
    for pid, agg in parent_agg.items():
        units = agg["units_sold"]
        if units < 5:
            continue
        cost_share = (agg["ads_cost"] / total_account_cost) if total_account_cost > 0 else 0.0
        if total_account_cost > 0 and cost_share >= 0.02:
            continue

        denom = agg["ads_clicks"] if agg["ads_clicks"] > 0 else agg["ga4_views"]
        if account_cvr is not None and denom > 0:
            prod_cvr = units / denom
            if prod_cvr < 1.5 * account_cvr:
                continue

        avg_ticket = agg["revenue_v2"] / units if units > 0 else 0.0
        est_impact = round(max(1.0, units * 0.25) * avg_ticket, 2)
        findings.append(
            {
                "client_id": client_uuid,
                "rule_code": "OP-05",
                "fingerprint": _fingerprint(client_uuid, "OP-05", pid),
                "subject_type": "shopify_parent_product",
                "subject_id": pid,
                "title": titles.get(pid) or f"Produto {pid}",
                "estimated_impact_brl": est_impact,
                "evaluation_window_days": 30,
                "evaluated_at": now_iso,
                "evidence": {
                    "shadow_mode": True,
                    "units_sold_30d": units,
                    "revenue_v2_30d": round(agg["revenue_v2"], 2),
                    "ads_cost_30d": round(agg["ads_cost"], 2),
                    "ads_cost_share_pct": round(cost_share * 100.0, 2),
                    "recommendation": "Aplicar custom_label 'oportunidade' via feed suplementar no Merchant.",
                },
            }
        )

    # OP-06: Preço fora do mercado (>= 10% above benchmark with demand, gated by >= 20% benchmark coverage)
    benchmark_coverage = (
        (benchmark_covered_count / total_online_catalog_count)
        if total_online_catalog_count > 0
        else (1.0 if benchmark_covered_count > 0 else 0.0)
    )
    if benchmark_coverage >= 0.20:
        for pid, agg in parent_agg.items():
            diff = agg.get("price_diff_pct")
            has_demand = agg["units_sold"] >= 2 or agg["ads_clicks"] >= 20 or agg["ga4_views"] >= 50
            if diff is not None and diff >= 10.0 and has_demand:
                price_val = float(agg.get("price") or 0.0)
                bench_val = float(agg.get("benchmark_price") or 0.0)
                gap_per_unit = max(0.0, price_val - bench_val)
                est_impact = round(gap_per_unit * max(1, agg["units_sold"]), 2)
                findings.append(
                    {
                        "client_id": client_uuid,
                        "rule_code": "OP-06",
                        "fingerprint": _fingerprint(client_uuid, "OP-06", pid),
                        "subject_type": "shopify_parent_product",
                        "subject_id": pid,
                        "title": titles.get(pid) or f"Produto {pid}",
                        "estimated_impact_brl": est_impact,
                        "evaluation_window_days": 30,
                        "evaluated_at": now_iso,
                        "evidence": {
                            "shadow_mode": True,
                            "price": price_val,
                            "benchmark_price": bench_val,
                            "price_diff_pct": round(diff, 2),
                            "benchmark_coverage_pct": round(benchmark_coverage * 100.0, 1),
                            "units_sold_30d": agg["units_sold"],
                            "recommendation": "Avaliar ajuste de preço, destacar diferencial ou reduzir lance.",
                        },
                    }
                )

    # OP-09: Conflito de GTIN / vínculo de catálogo em produtos com venda ativa (shadow mode)
    variant_sales: dict[str, dict[str, Any]] = {}
    for vr in variant_facts_30d:
        vid = str(vr.get("source_variant_id") or "")
        s = variant_sales.setdefault(vid, {"units": 0, "revenue_v2": 0.0})
        s["units"] += int(vr.get("units_sold") or 0)
        s["revenue_v2"] += float(vr.get("revenue_v2") or 0.0)

    for cf in catalog_conflict_flags or []:
        vid = str(cf.get("source_variant_id") or "").strip()
        if not vid:
            continue
        vs = variant_sales.get(vid, {"units": 0, "revenue_v2": 0.0})
        if vs["units"] <= 0:
            continue
        findings.append(
            {
                "client_id": client_uuid,
                "rule_code": "OP-09",
                "fingerprint": _fingerprint(client_uuid, "OP-09", vid),
                "subject_type": "shopify_variant",
                "subject_id": vid,
                "title": str(cf.get("title") or titles.get(str(cf.get("source_product_id") or "")) or vid),
                "estimated_impact_brl": round(vs["revenue_v2"] * 0.15, 2),
                "evaluation_window_days": 30,
                "evaluated_at": now_iso,
                "evidence": {
                    "shadow_mode": True,
                    "quality_flags": cf.get("quality_flags"),
                    "units_sold_30d": vs["units"],
                    "revenue_v2_30d": round(vs["revenue_v2"], 2),
                    "recommendation": "Corrigir GTIN duplicado/conflitante no catálogo Shopify ↔ Merchant.",
                },
            }
        )

    return findings


def materialize_product_daily_facts_and_shadow(
    client_uuid: str,
    client_id: str,
    *,
    lookback_days: int = 30,
    client_timezone: str = "America/Sao_Paulo",
    sb=None,
) -> dict[str, Any]:
    """Materialize sparse `product_daily_facts`, `product_parent_daily_facts`, and shadow OP-05/06/09."""
    db = sb or get_supabase()
    tz = ZoneInfo(client_timezone or "America/Sao_Paulo")
    end_d = datetime.now(tz).date() - timedelta(days=1)
    start_d = end_d - timedelta(days=max(1, lookback_days) - 1)
    start_utc, end_utc, _ = compute_local_period_utc_bounds(start_d, end_d, client_timezone)
    buf_start = (start_utc - timedelta(days=1)).isoformat()
    buf_end = (end_utc + timedelta(days=1)).isoformat()

    # 1. Load catalog_variants & offers
    variants = paginate_query(
        lambda: (
            db.table("catalog_variants")
            .select("source_variant_id, source_product_id, sku, title, is_active")
            .eq("client_id", client_uuid)
            .order("source_variant_id")
        ),
        order_by=None,
    )
    sku_to_variant: dict[str, dict[str, Any]] = {}
    vid_to_variant: dict[str, dict[str, Any]] = {}
    product_titles: dict[str, str] = {}
    for v in variants:
        vid = str(v.get("source_variant_id") or "")
        pid = str(v.get("source_product_id") or "")
        sku = str(v.get("sku") or "").strip().lower()
        if vid:
            vid_to_variant[vid] = v
        if sku:
            sku_to_variant[sku] = v
        if pid and v.get("title") and pid not in product_titles:
            product_titles[pid] = str(v["title"]).split(" - ")[0]

    offers = paginate_query(
        lambda: (
            db.table("catalog_variant_offers")
            .select("merchant_product_id, source_variant_id, quality_flags")
            .eq("client_id", client_uuid)
            .order("merchant_product_id")
        ),
        order_by=None,
    )
    offer_to_variant: dict[str, str] = {}
    conflict_flags: list[dict[str, Any]] = []
    for o in offers:
        mpid = str(o.get("merchant_product_id") or "")
        svid = str(o.get("source_variant_id") or "")
        if mpid and svid:
            offer_to_variant[mpid] = svid
        qflags = o.get("quality_flags")
        if qflags and svid:
            vmeta = vid_to_variant.get(svid, {})
            conflict_flags.append(
                {
                    "source_variant_id": svid,
                    "source_product_id": vmeta.get("source_product_id"),
                    "title": vmeta.get("title"),
                    "quality_flags": qflags,
                }
            )

    # 2. Load eligible orders + order_items in window
    orders = paginate_query(
        lambda: (
            db.table("orders")
            .select("id, financial_status, cancelled_at, paid_at, created_at, order_source_name, platform_source")
            .eq("client_id", client_uuid)
            .in_("financial_status", list(ELIGIBLE_FINANCIAL_STATUSES))
            .is_("cancelled_at", "null")
            .gte("created_at", buf_start)
            .lte("created_at", buf_end)
            .order("id")
        )
    )
    order_date_map: dict[str, date] = {}
    for o in orders:
        if _is_offline_order(o):
            continue
        dt_utc, _ = _effective_order_dt_utc(o)
        if dt_utc is None:
            continue
        ld = dt_utc.astimezone(tz).date()
        if start_d <= ld <= end_d:
            order_date_map[str(o["id"])] = ld

    order_ids = list(order_date_map.keys())
    items_rows: list[dict[str, Any]] = []
    for i in range(0, len(order_ids), 200):
        chunk = order_ids[i : i + 200]
        items_rows.extend(
            paginate_query(
                lambda c=chunk: (
                    db.table("order_items")
                    .select("id, order_id, platform_product_id, sku, name, quantity, line_total")
                    .eq("client_id", client_uuid)
                    .in_("order_id", c)
                ),
                order_by="id",
            )
        )

    facts_map: dict[tuple[date, str], dict[str, Any]] = {}
    for it in items_rows:
        oid = str(it.get("order_id") or "")
        fdate = order_date_map.get(oid)
        if fdate is None:
            continue
        sku_raw = str(it.get("sku") or "").strip()
        vmeta = sku_to_variant.get(sku_raw.lower()) if sku_raw else None
        pid_raw = str(it.get("platform_product_id") or "").strip()
        svid = str(vmeta["source_variant_id"]) if vmeta else (sku_raw or pid_raw or "unknown")
        spid = str(vmeta.get("source_product_id") or "") if vmeta else (pid_raw or svid)
        if spid and it.get("name") and spid not in product_titles:
            product_titles[spid] = str(it["name"])

        key = (fdate, svid)
        row = facts_map.get(key)
        if row is None:
            row = {
                "client_id": client_uuid,
                "fact_date": fdate.isoformat(),
                "source_variant_id": svid,
                "source_product_id": spid,
                "sku": sku_raw or (vmeta.get("sku") if vmeta else None),
                "merchant_offer_id": None,
                "ads_impressions": 0,
                "ads_clicks": 0,
                "ads_cost": 0.0,
                "ads_conversions": 0.0,
                "ads_conversion_value": 0.0,
                "merchant_status": None,
                "merchant_availability": None,
                "price": None,
                "benchmark_price": None,
                "price_diff_pct": None,
                "ga4_views": 0,
                "ga4_add_to_carts": 0,
                "ga4_checkouts": 0,
                "units_sold": 0,
                "revenue_v2": 0.0,
                "status_changed": False,
            }
            facts_map[key] = row

        row["units_sold"] += int(it.get("quantity") or 0)
        row["revenue_v2"] = round(row["revenue_v2"] + float(it.get("line_total") or 0.0), 2)

    # 3. Attach latest Merchant price benchmarks if available
    benchmark_covered = 0
    try:
        latest_bm = (
            db.table("merchant_price_benchmarks")
            .select("snapshot_date")
            .eq("client_id", client_uuid)
            .order("snapshot_date", desc=True)
            .limit(1)
            .execute()
        ).data or []
        if latest_bm:
            bm_date = latest_bm[0]["snapshot_date"]
            bm_rows = paginate_query(
                lambda: (
                    db.table("merchant_price_benchmarks")
                    .select("product_id, product_price, benchmark_price, price_difference_pct")
                    .eq("client_id", client_uuid)
                    .eq("snapshot_date", bm_date)
                    .order("product_id")
                ),
                order_by=None,
            )
            benchmark_covered = len(bm_rows)
            bm_by_vid: dict[str, dict[str, Any]] = {}
            for bm in bm_rows:
                svid = offer_to_variant.get(str(bm.get("product_id") or ""))
                if svid:
                    bm_by_vid[svid] = bm
            for (_fdate, svid), frow in facts_map.items():
                if svid in bm_by_vid:
                    bm = bm_by_vid[svid]
                    frow["price"] = bm.get("product_price")
                    frow["benchmark_price"] = bm.get("benchmark_price")
                    frow["price_diff_pct"] = bm.get("price_difference_pct")
    except Exception as exc:
        logger.debug("product_daily_facts: benchmark lookup warning %s: %s", client_id, exc)

    variant_rows = list(facts_map.values())
    parent_rows = aggregate_parent_daily_facts(variant_rows)

    written_variants = _batch_upsert(db, "product_daily_facts", variant_rows, "client_id,fact_date,source_variant_id")
    written_parents = _batch_upsert(db, "product_parent_daily_facts", parent_rows, "client_id,fact_date,source_product_id")

    shadow_rows = evaluate_shadow_rules_from_facts(
        client_uuid=client_uuid,
        parent_facts_30d=parent_rows,
        variant_facts_30d=variant_rows,
        total_online_catalog_count=len(variants),
        benchmark_covered_count=benchmark_covered,
        catalog_conflict_flags=conflict_flags,
        product_titles=product_titles,
    )
    written_shadow = _batch_upsert(db, "shadow_opportunities", shadow_rows, "client_id,fingerprint") if shadow_rows else 0

    return {
        "client_id": client_id,
        "lookback_days": lookback_days,
        "variant_facts_written": written_variants,
        "parent_facts_written": written_parents,
        "shadow_opportunities_written": written_shadow,
        "shadow_by_rule": {
            rc: sum(1 for r in shadow_rows if r["rule_code"] == rc)
            for rc in ("OP-05", "OP-06", "OP-09")
        },
    }
