"""Sparse Product Daily Facts Materializer & Shadow Opportunities (OP-05, OP-06, OP-09, FEED-GTIN).

Materializes:
  - `public.product_daily_facts` (variant × day, sparse: only active/changed rows, 90d retention)
  - `public.product_parent_daily_facts` (parent product × day, 13-month retention)
  - `public.shadow_opportunities` (shadow-mode calibration for OP-05, OP-06, OP-09, FEED-GTIN;
    never mutates `internal_action_queue` or client-visible queues).
"""

from __future__ import annotations

import hashlib
import logging
import re
import statistics
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..database import get_supabase, paginate_query
from ..services.crypto import decrypt_secret
from ..services.google_ads import fetch_shopping_product_insights
from .collectors.business import (
    ELIGIBLE_FINANCIAL_STATUSES,
    _effective_order_dt_utc,
    _is_offline_order,
    compute_local_period_utc_bounds,
)
from .economics import get_client_economics
from .revenue_variance import diagnose_client_revenue_variance

logger = logging.getLogger(__name__)

_SHOPIFY_ITEM_RE = re.compile(r"shopify_[a-z]{2}_(\d+)_(\d+)", re.IGNORECASE)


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


def _resolve_ads_item_ids(
    item_id: str,
    offer_to_variant: dict[str, str],
    vid_to_variant: dict[str, dict[str, Any]],
) -> tuple[str, str, bool]:
    """Resolve Google Ads `product_item_id` -> `(source_variant_id, source_product_id, matched)`."""
    raw = item_id.strip()
    low = raw.lower()
    if low in offer_to_variant:
        svid = offer_to_variant[low]
        spid = str((vid_to_variant.get(svid) or {}).get("source_product_id") or svid)
        return svid, spid, True

    m = _SHOPIFY_ITEM_RE.search(low)
    if m:
        spid, svid = m.group(1), m.group(2)
        if svid in vid_to_variant:
            return svid, str(vid_to_variant[svid].get("source_product_id") or spid), True
        return svid, spid, True

    if raw in vid_to_variant:
        return raw, str(vid_to_variant[raw].get("source_product_id") or raw), True

    return raw, raw, False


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
    avg_margin_pct: Optional[float] = None,
    variance_diagnosis: Optional[dict[str, Any]] = None,
    stock_by_pid: Optional[dict[str, int]] = None,
) -> list[dict[str, Any]]:
    """Pure deterministic shadow evaluator for OP-05, OP-06, OP-09 (variance), and FEED-GTIN."""
    titles = product_titles or {}
    now_iso = datetime.now(timezone.utc).isoformat()
    findings: list[dict[str, Any]] = []

    parent_agg: dict[str, dict[str, Any]] = {}
    total_account_cost = 0.0
    total_account_units = 0
    total_account_clicks = 0
    total_account_ads_conversions = 0.0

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
                "ads_conversions": 0.0,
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
        p["ads_conversions"] += float(row.get("ads_conversions") or 0.0)
        p["ga4_views"] += int(row.get("ga4_views") or 0)
        if row.get("price_diff_pct") is not None:
            p["price"] = row.get("price")
            p["benchmark_price"] = row.get("benchmark_price")
            p["price_diff_pct"] = float(row["price_diff_pct"])

        total_account_cost += float(row.get("ads_cost") or 0.0)
        total_account_units += int(row.get("units_sold") or 0)
        total_account_clicks += int(row.get("ads_clicks") or 0)
        total_account_ads_conversions += float(row.get("ads_conversions") or 0.0)

    account_cvr = (total_account_units / total_account_clicks) if total_account_clicks > 0 else None
    account_ads_cvr = (
        (total_account_ads_conversions / total_account_clicks)
        if (total_account_clicks > 0 and total_account_ads_conversions > 0)
        else None
    )
    account_cpc = (total_account_cost / total_account_clicks) if (total_account_cost > 0 and total_account_clicks > 0) else None
    reallocation_budget_cap = round(0.20 * total_account_cost, 2) if total_account_cost > 0 else None

    # OP-05: Produto "escondido"
    op05_candidates: list[tuple[str, dict[str, Any], float, Optional[float]]] = []
    op05_restock_only: list[tuple[str, dict[str, Any], float, int, Optional[float]]] = []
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

        stock_cap = (stock_by_pid or {}).get(pid)
        coverage_days: Optional[float] = None
        if stock_cap is not None:
            sc_int = int(stock_cap)
            daily_sales = units / 30.0
            coverage_days = round(sc_int / daily_sales, 1) if daily_sales > 0 else None
            has_min_stock = (sc_int >= 5) and (coverage_days is not None and coverage_days >= 21.0)
            if not has_min_stock:
                op05_restock_only.append((pid, agg, cost_share, sc_int, coverage_days))
                continue

        op05_candidates.append((pid, agg, cost_share, coverage_days))

    for pid, agg, cost_share, sc_int, coverage_days in op05_restock_only:
        units = agg["units_sold"]
        avg_ticket = round(agg["revenue_v2"] / units, 2) if units > 0 else 0.0
        cov_txt = f"{coverage_days:.1f}" if coverage_days is not None else "0.0"
        findings.append(
            {
                "client_id": client_uuid,
                "rule_code": "OP-05",
                "fingerprint": _fingerprint(client_uuid, "OP-05", pid),
                "subject_type": "shopify_parent_product",
                "subject_id": pid,
                "title": titles.get(pid) or f"Produto {pid}",
                "estimated_impact_brl": None,
                "evaluation_window_days": 30,
                "evaluated_at": now_iso,
                "evidence": {
                    "shadow_mode": True,
                    "restock_only": True,
                    "units_sold_30d": units,
                    "revenue_v2_30d": round(agg["revenue_v2"], 2),
                    "avg_ticket_brl": avg_ticket,
                    "ads_cost_30d": round(agg["ads_cost"], 2),
                    "ads_clicks_30d": agg["ads_clicks"],
                    "ads_cost_share_pct": round(cost_share * 100.0, 2),
                    "stock_cap_units": sc_int,
                    "coverage_days": coverage_days,
                    "impact_status": "reposição informativa",
                    "impact_scope": "estoque_insuficiente",
                    "impact_formula": f"vende bem ({units} unid./30d) e o estoque cobre só {cov_txt} dias (mínimo: ≥ 5 unid. e ≥ 21 dias).",
                    "recommendation": f"Vende bem e o estoque cobre só {cov_txt} dias — planejar reposição antes de escalar mídia (não aumentar verba).",
                },
            }
        )

    sum_op05_units = sum(agg["units_sold"] for _, agg, _, _ in op05_candidates)
    for pid, agg, cost_share, coverage_days in op05_candidates:
        units = agg["units_sold"]
        stock_cap = (stock_by_pid or {}).get(pid)
        avg_ticket = round(agg["revenue_v2"] / units, 2) if units > 0 else 0.0
        product_cpc = (agg["ads_cost"] / agg["ads_clicks"]) if (agg["ads_cost"] > 0 and agg["ads_clicks"] > 0) else account_cpc
        demand_share = (units / sum_op05_units) if sum_op05_units > 0 else 0.0
        allocated_budget = (
            round(reallocation_budget_cap * demand_share, 2)
            if reallocation_budget_cap is not None
            else None
        )
        inc_clicks = (
            (allocated_budget / product_cpc)
            if (allocated_budget is not None and allocated_budget > 0 and product_cpc is not None and product_cpc > 0)
            else None
        )

        # Conversão: sempre Ads conversions / Ads clicks (produto se >= 30 cliques, senão categoria/conta)
        if agg["ads_clicks"] >= 30 and agg["ads_conversions"] > 0:
            ads_cvr: Optional[float] = agg["ads_conversions"] / agg["ads_clicks"]
            cvr_source = "ads_produto"
        else:
            ads_cvr = account_ads_cvr
            cvr_source = "ads_categoria_conta"

        if inc_clicks is not None and ads_cvr is not None and ads_cvr > 0:
            raw_inc_units = inc_clicks * ads_cvr
            capped_units = min(raw_inc_units, float(units))
            if stock_cap is not None:
                expected_inc_units = round(min(capped_units, float(int(stock_cap))), 2)
            else:
                expected_inc_units = round(capped_units, 2)
            gross_potential_rev = round(expected_inc_units * avg_ticket, 2)
            cap_note = "teto 20% verba × demanda/CPC, máx. 1× vendas" + (" + estoque" if stock_cap is not None else "")
            if avg_margin_pct is not None and avg_margin_pct > 0:
                est_impact: Optional[float] = round(
                    gross_potential_rev * (float(avg_margin_pct) / 100.0), 2
                )
                impact_status = "estimado"
                impact_scope = "margem_incremental"
                impact_formula = (
                    f"{expected_inc_units} unid. incrementais ({inc_clicks:.1f} cliques prop. ({cap_note}) "
                    f"× {ads_cvr*100:.2f}% conv. {cvr_source}) × R$ {avg_ticket:.2f} ticket "
                    f"× {avg_margin_pct:.1f}% margem"
                )
            else:
                est_impact = gross_potential_rev
                impact_status = "receita potencial (sem margem)"
                impact_scope = "receita_potencial_sem_margem"
                impact_formula = (
                    f"{expected_inc_units} unid. incrementais ({inc_clicks:.1f} cliques prop. ({cap_note}) "
                    f"× {ads_cvr*100:.2f}% conv. {cvr_source}) × R$ {avg_ticket:.2f} ticket "
                    f"(receita potencial sem margem cadastrada)"
                )
        else:
            est_impact = None
            impact_status = "impacto não estimado"
            impact_scope = "sem_base"
            impact_formula = "impacto não estimado (sem base de conversão de Ads)"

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
                    "avg_ticket_brl": avg_ticket,
                    "ads_cost_30d": round(agg["ads_cost"], 2),
                    "ads_clicks_30d": agg["ads_clicks"],
                    "ads_conversions_30d": round(agg["ads_conversions"], 2),
                    "ads_cost_share_pct": round(cost_share * 100.0, 2),
                    "ads_cvr_pct": round(ads_cvr * 100.0, 2) if ads_cvr is not None else None,
                    "cvr_source": cvr_source,
                    "reallocation_budget_cap_brl": reallocation_budget_cap,
                    "allocated_budget_brl": allocated_budget,
                    "effective_cpc_brl": round(product_cpc, 4) if product_cpc is not None else None,
                    "capped_clicks": round(inc_clicks, 2) if inc_clicks is not None else None,
                    "units_cap_1x": units,
                    "stock_cap_units": int(stock_cap) if stock_cap is not None else None,
                    "coverage_days": coverage_days,
                    "restock_only": False,
                    "impact_status": impact_status,
                    "impact_scope": impact_scope,
                    "impact_formula": impact_formula,
                    "recommendation": "Aplicar custom_label 'oportunidade' via feed suplementar no Merchant.",
                },
            }
        )

    # OP-06: Preço fora do mercado (>= 10% above benchmark, gated by >= 20% benchmark coverage)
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
                est_impact_06 = round(gap_per_unit * max(1, agg["units_sold"]), 2)
                findings.append(
                    {
                        "client_id": client_uuid,
                        "rule_code": "OP-06",
                        "fingerprint": _fingerprint(client_uuid, "OP-06", pid),
                        "subject_type": "shopify_parent_product",
                        "subject_id": pid,
                        "title": titles.get(pid) or f"Produto {pid}",
                        "estimated_impact_brl": est_impact_06,
                        "evaluation_window_days": 30,
                        "evaluated_at": now_iso,
                        "evidence": {
                            "shadow_mode": True,
                            "price": price_val,
                            "benchmark_price": bench_val,
                            "price_diff_pct": round(diff, 2),
                            "benchmark_coverage_pct": round(benchmark_coverage * 100.0, 1),
                            "units_sold_30d": agg["units_sold"],
                            "impact_formula": f"(R$ {price_val:.2f} - R$ {bench_val:.2f}) × {agg['units_sold']} unid.",
                            "recommendation": "avaliar preço ou destacar diferencial (frete, prazo, parcelamento)",
                        },
                    }
                )

    # OP-09: Queda de eficiência com diagnóstico (Shapley S × CR × AOV + calendário comercial)
    if isinstance(variance_diagnosis, dict):
        decomp = variance_diagnosis.get("decomposition") or {}
        delta_pct = decomp.get("delta_pct")
        delta_brl = decomp.get("delta_brl")
        if decomp.get("ok") and delta_pct is not None and float(delta_pct) <= -10.0:
            periods = variance_diagnosis.get("periods") or {}
            curr_p = (periods.get("current") or {}).get("end") or "current"
            findings.append(
                {
                    "client_id": client_uuid,
                    "rule_code": "OP-09",
                    "fingerprint": _fingerprint(client_uuid, "OP-09", str(curr_p)),
                    "subject_type": "client_account",
                    "subject_id": str(variance_diagnosis.get("client_id") or client_uuid),
                    "title": f"Queda de eficiência ({float(delta_pct):.1f}% vs período base)",
                    "estimated_impact_brl": round(abs(float(delta_brl)), 2) if delta_brl is not None else None,
                    "evaluation_window_days": int(variance_diagnosis.get("days") or 7),
                    "evaluated_at": now_iso,
                    "evidence": {
                        "shadow_mode": True,
                        "compare_mode": variance_diagnosis.get("compare_mode"),
                        "periods": periods,
                        "decomposition": decomp,
                        "commercial_calendar_warning": variance_diagnosis.get("commercial_calendar_warning"),
                        "hypotheses": variance_diagnosis.get("hypotheses"),
                        "impact_formula": f"Delta de receita atribuído ao driver dominante ({decomp.get('dominant_driver')}) via Shapley S×CR×AOV",
                        "recommendation": "Revisar driver dominante da queda e comparação alternativa sem distorção sazonal.",
                    },
                }
            )

    # FEED-GTIN: Conflito de GTIN / vínculo de catálogo em produtos com venda ativa (achado de qualidade de feed)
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
                "rule_code": "FEED-GTIN",
                "fingerprint": _fingerprint(client_uuid, "FEED-GTIN", vid),
                "subject_type": "shopify_variant",
                "subject_id": vid,
                "title": str(cf.get("title") or titles.get(str(cf.get("source_product_id") or "")) or vid),
                "estimated_impact_brl": None,
                "evaluation_window_days": 30,
                "evaluated_at": now_iso,
                "evidence": {
                    "shadow_mode": True,
                    "quality_flags": cf.get("quality_flags"),
                    "units_sold_30d": vs["units"],
                    "revenue_v2_30d": round(vs["revenue_v2"], 2),
                    "impact_status": "impacto não estimado",
                    "impact_formula": "impacto não estimado (achado de qualidade de feed; ordenado por receita 30d)",
                    "recommendation": "Corrigir GTIN duplicado/conflitante no catálogo Shopify ↔ Merchant.",
                },
            }
        )

    return findings


def evaluate_op03_page_conversion(
    client_uuid: str,
    page_items_30d: list[dict[str, Any]],
    *,
    min_views: int = 300,
    excluded_op01_pids: Optional[set[str]] = None,
    excluded_op01_titles: Optional[set[str]] = None,
    stats_out: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """Pure shadow evaluator for OP-03 ("Página que não converte").

    Triggers when a product has `views >= 300` in 30d and its add-to-cart rate is
    below 50% of the account/category median (`views >= 100` baseline), excluding
    products that already have an active OP-01 (broken size grid).
    """
    ex_pids = {str(p).strip() for p in (excluded_op01_pids or set()) if p}
    ex_titles = {str(t).strip().lower() for t in (excluded_op01_titles or set()) if t}
    eligible_rates = [
        float(it["add_to_carts"]) / float(it["views"])
        for it in (page_items_30d or [])
        if int(it.get("views") or 0) >= 100 and float(it.get("add_to_carts") or 0) >= 0
    ]
    if not eligible_rates:
        return []
    median_atc = statistics.median(eligible_rates)
    if stats_out is not None:
        stats_out["median_atc_pct"] = round(median_atc * 100.0, 3)
    if median_atc <= 0:
        return []
    if median_atc < 0.005:
        # Subnotified GA4 add_to_cart signal (<0.5% median) — suspend OP-03 until fixed
        if stats_out is not None:
            stats_out["suspended_low_atc_signal"] = True
        return []

    total_atc = sum(int(it.get("add_to_carts") or 0) for it in page_items_30d)
    total_pur = sum(int(it.get("purchases") or 0) for it in page_items_30d)
    total_rev = sum(float(it.get("revenue") or 0.0) for it in page_items_30d)
    cart_to_purchase = (total_pur / total_atc) if total_atc > 0 else None
    avg_ticket = (total_rev / total_pur) if total_pur > 0 else None

    now_iso = datetime.now(timezone.utc).isoformat()
    out: list[dict[str, Any]] = []
    excluded_op01_count = 0
    for it in page_items_30d:
        views = int(it.get("views") or 0)
        atc = int(it.get("add_to_carts") or 0)
        if views < min_views:
            continue
        atc_rate = atc / views
        if atc_rate >= 0.50 * median_atc:
            continue
        subj_id = str(it.get("product_id") or it.get("title") or "").strip()
        title_str = str(it.get("title") or subj_id).strip()
        if not subj_id:
            continue
        if subj_id in ex_pids or title_str.lower() in ex_titles:
            excluded_op01_count += 1
            continue
        impact_brl: Optional[float] = None
        formula = "impacto não estimado (sem base de conversão carrinho→compra ou ticket)"
        if cart_to_purchase and avg_ticket and cart_to_purchase > 0 and avg_ticket > 0:
            impact_brl = round((median_atc - atc_rate) * views * cart_to_purchase * avg_ticket, 2)
            formula = "(mediana_atc - taxa_atc) × views × conv_carrinho_compra × ticket"

        out.append({
            "client_id": client_uuid,
            "rule_code": "OP-03",
            "fingerprint": _fingerprint(client_uuid, "OP-03", subj_id),
            "subject_type": "shopify_product",
            "subject_id": subj_id,
            "title": title_str,
            "estimated_impact_brl": impact_brl,
            "evaluation_window_days": 30,
            "evaluated_at": now_iso,
            "evidence": {
                "shadow_mode": True,
                "source": it.get("source") or "ga4_or_pixel",
                "views_30d": views,
                "add_to_carts_30d": atc,
                "atc_rate_pct": round(atc_rate * 100.0, 2),
                "median_atc_rate_pct": round(median_atc * 100.0, 2),
                "ratio_to_median": round(atc_rate / median_atc, 3),
                "impact_formula": formula,
                "recommendation": "Revisar preço, fotos, grade, estoque e descrição",
            },
        })
    if stats_out is not None:
        stats_out["excluded_op01_count"] = excluded_op01_count
    return out


def evaluate_op04_checkout_drop(
    client_uuid: str,
    weekly_series_by_device: dict[str, list[dict[str, Any]]],
    *,
    min_checkouts: int = 20,
    status_out: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """Pure shadow evaluator for OP-04 ("Queda no checkout").

    Compares current 7d checkout->purchase rate against the prior 4-week mean - 2 stdev
    per device (or overall `'all'`), sourced from `funnel_stats` (`visitor_cookie_id`) or GA4.
    Requires both `begin_checkout > 0` and `purchases > 0` across all 5 weeks; otherwise
    marks `"sem dados suficientes"` instead of reporting a drop.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    out: list[dict[str, Any]] = []
    for device, weeks in (weekly_series_by_device or {}).items():
        if len(weeks) < 5:
            if status_out is not None:
                status_out[device] = "sem dados suficientes"
            continue

        # Completeness check: both begin_checkout and purchases must be present (> 0) in every week
        incomplete = any(
            int(w.get("begin_checkout") or 0) <= 0 or int(w.get("purchases") or 0) <= 0
            for w in weeks
        )
        if incomplete:
            if status_out is not None:
                status_out[device] = "sem dados suficientes"
            continue

        prior_4 = weeks[:-1]
        curr = weeks[-1]
        curr_chk = int(curr.get("begin_checkout") or 0)
        curr_pur = int(curr.get("purchases") or 0)
        if curr_chk < min_checkouts:
            if status_out is not None:
                status_out[device] = "sem dados suficientes"
            continue

        prior_rates = [
            float(w.get("purchases") or 0) / float(w.get("begin_checkout") or 0)
            for w in prior_4
            if int(w.get("begin_checkout") or 0) >= 10
        ]
        if len(prior_rates) < 4:
            if status_out is not None:
                status_out[device] = "sem dados suficientes"
            continue

        mean_rate = statistics.mean(prior_rates)
        stdev_rate = statistics.stdev(prior_rates)
        if stdev_rate <= 0:
            if status_out is not None:
                status_out[device] = "ok_sem_queda"
            continue

        curr_rate = curr_pur / curr_chk
        threshold = mean_rate - (2.0 * stdev_rate)
        if status_out is not None:
            status_out[device] = "queda_detectada" if curr_rate < threshold else "ok_sem_queda"
        if curr_rate >= threshold:
            continue

        prior_pur = sum(int(w.get("purchases") or 0) for w in prior_4)
        prior_rev = sum(float(w.get("revenue") or 0.0) for w in prior_4)
        avg_ticket = (prior_rev / prior_pur) if prior_pur > 0 else None
        lost_orders = max(0.0, (mean_rate - curr_rate) * curr_chk)
        impact_brl = round(lost_orders * avg_ticket, 2) if (avg_ticket and avg_ticket > 0) else None

        out.append({
            "client_id": client_uuid,
            "rule_code": "OP-04",
            "fingerprint": _fingerprint(client_uuid, "OP-04", f"checkout:{device}"),
            "subject_type": "client_funnel",
            "subject_id": str(device),
            "title": f"Queda no checkout ({device}: {curr_rate*100:.1f}% vs {mean_rate*100:.1f}%)",
            "estimated_impact_brl": impact_brl,
            "evaluation_window_days": 7,
            "evaluated_at": now_iso,
            "evidence": {
                "shadow_mode": True,
                "device": device,
                "source": curr.get("source") or "pixel_or_ga4",
                "current_checkouts_7d": curr_chk,
                "current_purchases_7d": curr_pur,
                "current_rate_pct": round(curr_rate * 100.0, 2),
                "baseline_mean_pct": round(mean_rate * 100.0, 2),
                "baseline_stdev_pct": round(stdev_rate * 100.0, 2),
                "threshold_pct": round(threshold * 100.0, 2),
                "lost_orders_est": round(lost_orders, 2),
                "impact_formula": "pedidos_perdidos_est × ticket_medio" if impact_brl is not None else "impacto não estimado (sem ticket médio)",
                "recommendation": "Investigar pagamento, frete, erro de página",
            },
        })
    return out


def _fetch_op03_op04_inputs(
    db,
    client_uuid: str,
    ref_today: date,
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Best-effort fetch of 30d product page metrics (GA4) and 5-week checkout funnel (Pixel RPC / GA4)."""
    page_items: list[dict[str, Any]] = []
    funnel_by_device: dict[str, list[dict[str, Any]]] = {}
    try:
        crow = (
            db.table("clients")
            .select("ga4_property_id, google_ads_refresh_token")
            .eq("id", client_uuid)
            .limit(1)
            .execute()
        ).data or []
        cmeta = crow[0] if crow else {}
    except Exception:
        cmeta = {}

    # OP-04 Pixel funnel via RPC `funnel_stats` (uses visitor_cookie_id)
    try:
        pixel_weeks: list[dict[str, Any]] = []
        for idx in range(4, -1, -1):
            w_end = ref_today - timedelta(days=1 + idx * 7)
            w_start = w_end - timedelta(days=6)
            res = db.rpc("funnel_stats", {
                "p_client_id": client_uuid,
                "p_start": f"{w_start.isoformat()}T00:00:00+00:00",
                "p_end": f"{w_end.isoformat()}T23:59:59+00:00",
                "p_device": None,
            }).execute()
            f = res.data or {}
            chk = int(f.get("begin_checkout") or 0)
            pur = int(f.get("purchase") or 0)
            pixel_weeks.append({
                "begin_checkout": chk,
                "purchases": pur,
                "revenue": 0.0,
                "source": "pixel_visitor_cookie_id",
            })
        if any(w["begin_checkout"] >= 20 for w in pixel_weeks):
            funnel_by_device["all"] = pixel_weeks
    except Exception:
        pass

    # GA4 fallback / enrichment for OP-03 (items) and OP-04 (if pixel inactive)
    if cmeta.get("ga4_property_id") and cmeta.get("google_ads_refresh_token"):
        try:
            import httpx
            from ..services.crypto import decrypt_secret
            from ..services.ga4_reporting import _GA4_API_URL, _get_token

            rt = decrypt_secret(str(cmeta["google_ads_refresh_token"]))
            tok = _get_token(rt) if rt else None
            if tok:
                url = _GA4_API_URL.format(property_id=str(cmeta["ga4_property_id"]))
                hdrs = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
                s30 = (ref_today - timedelta(days=30)).isoformat()
                e30 = (ref_today - timedelta(days=1)).isoformat()
                r = httpx.post(
                    url,
                    json={
                        "dateRanges": [{"startDate": s30, "endDate": e30}],
                        "dimensions": [{"name": "itemId"}, {"name": "itemName"}],
                        "metrics": [
                            {"name": "itemsViewed"},
                            {"name": "itemsAddedToCart"},
                            {"name": "itemsPurchased"},
                            {"name": "itemRevenue"},
                        ],
                        "orderBys": [{"metric": {"metricName": "itemsViewed"}, "desc": True}],
                        "limit": 200,
                    },
                    headers=hdrs,
                    timeout=15.0,
                )
                if r.status_code == 200:
                    for row in r.json().get("rows", []):
                        dims = row.get("dimensionValues", [])
                        vals = row.get("metricValues", [])
                        page_items.append({
                            "product_id": dims[0]["value"] if len(dims) > 0 else "",
                            "title": dims[1]["value"] if len(dims) > 1 else "",
                            "views": int(vals[0]["value"]) if len(vals) > 0 else 0,
                            "add_to_carts": int(vals[1]["value"]) if len(vals) > 1 else 0,
                            "purchases": int(vals[2]["value"]) if len(vals) > 2 else 0,
                            "revenue": float(vals[3]["value"]) if len(vals) > 3 else 0.0,
                            "source": "ga4_items_30d",
                        })

                if "all" not in funnel_by_device:
                    ga4_weeks: list[dict[str, Any]] = []
                    for idx in range(4, -1, -1):
                        w_end = ref_today - timedelta(days=1 + idx * 7)
                        w_start = w_end - timedelta(days=6)
                        rf = httpx.post(
                            url,
                            json={
                                "dateRanges": [{"startDate": w_start.isoformat(), "endDate": w_end.isoformat()}],
                                "metrics": [
                                    {"name": "checkouts"},
                                    {"name": "ecommercePurchases"},
                                    {"name": "purchaseRevenue"},
                                ],
                            },
                            headers=hdrs,
                            timeout=15.0,
                        )
                        if rf.status_code == 200:
                            rows_f = rf.json().get("rows", [])
                            vals_f = rows_f[0].get("metricValues", []) if rows_f else []
                            ga4_weeks.append({
                                "begin_checkout": int(vals_f[0]["value"]) if len(vals_f) > 0 else 0,
                                "purchases": int(vals_f[1]["value"]) if len(vals_f) > 1 else 0,
                                "revenue": float(vals_f[2]["value"]) if len(vals_f) > 2 else 0.0,
                                "source": "ga4_checkout_funnel",
                            })
                    if len(ga4_weeks) == 5:
                        funnel_by_device["all"] = ga4_weeks
        except Exception:
            pass

    return page_items, funnel_by_device


def _price_tier(price: Optional[float]) -> str:
    if price is None or price <= 0:
        return "sem_preco"
    if price <= 400:
        return "ate_400"
    if price <= 800:
        return "400_a_800"
    return "acima_800"


_COLOR_WORDS = {
    "preto", "preta", "branco", "branca", "azul", "verde", "vermelho", "vermelha",
    "bege", "marrom", "cinza", "rosa", "roxo", "amarelo", "laranja", "dourado",
    "prata", "black", "white", "blue", "green", "red", "beige", "brown", "grey", "gray",
    "cream", "birch", "peacoat", "safari", "french", "vin", "clay", "stout",
}
_GENDER_WORDS = {
    "masculino", "masculina", "feminino", "feminina", "unissex", "infantil",
    "kids", "men", "women", "mens", "womens", "unisex", "youth",
}
_MATERIAL_WORDS = {
    "couro", "camurca", "camurça", "suede", "leather", "mesh", "gore-tex", "goretex",
    "canvas", "lona", "nylon", "malha", "knit", "sintetico", "sintético", "borracha",
}


_NUTRITION_HINTS = {
    "nutri", "suplement", "enteral", "dieta", "whey", "creatina", "fresubin",
    "fortini", "nutridrink", "cubitan", "diasip", "immax", "trophic", "novasource",
    "peptamen", "isosource", "impact", "modulen", "pediasure", "ensure", "glucerna",
    "neocate", "pregomin", "aptamil", "sustagen", "colageno", "colágeno", "vitamina",
    "omega", "ômega", "proteina", "proteína", "glutamina", "bcaa", "kcal", "sonda",
    "fibra", "fibre", "proline", "pro-line", "amilopectina", "suplemento", "oral",
}
_FLAVOR_WORDS = {
    "baunilha", "vanilla", "chocolate", "morango", "banana", "frutas", "cappuccino",
    "caramelo", "coco", "limao", "limão", "laranja", "abacaxi", "pessego", "pêssego",
    "neutro", "sem sabor", "natural", "café", "cafe", "uva", "tangerina", "melancia",
    "maçã", "maca", "framboesa", "doce de leite", "cookies", "avelã", "avela",
    "maracuja", "maracujá", "neutro", "sem adicao",
}
_PRESENTATION_WORDS = {
    "lata", "caixa", "cx", "unidade", "unidades", "unid", "sache", "sachê",
    "frasco", "garrafa", "pote", "kit", "pack", "display", "envelope",
    "capsula", "cápsula", "capsulas", "cápsulas", "comprimido", "comprimidos",
    "tablete", "tabletes", "bag", "tetra", "easybag", "easypack", "ampola",
    "stick", "bisnaga", "galão", "galao", "c/",
}
_WEIGHT_VOLUME_RE = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:ml|l|g|kg|mg|mcg|kcal)\b", re.IGNORECASE)


def _is_nutrition_category(title: str, meta: dict[str, Any], vertical: Optional[str] = None) -> bool:
    if vertical == "nutrition":
        return True
    cat = str(meta.get("category") or meta.get("vertical") or "").lower()
    low = title.lower()
    if any(h in cat for h in _NUTRITION_HINTS):
        return True
    if any(h in low for h in _NUTRITION_HINTS):
        return True
    return False


def _missing_title_attributes(title: str, meta: dict[str, Any], *, vertical: Optional[str] = None) -> list[str]:
    low = f" {title.lower()} "
    missing: list[str] = []
    brand = str(meta.get("brand") or "").strip().lower()
    if not (brand and brand in low) and len(title.split()) < 3:
        missing.append("marca")
    elif brand and brand not in low:
        missing.append("marca")

    if _is_nutrition_category(title, meta, vertical=vertical):
        has_flavor = bool(meta.get("flavor")) or any(f in low for f in _FLAVOR_WORDS)
        if not has_flavor:
            missing.append("sabor")
        has_weight = bool(meta.get("weight") or meta.get("volume")) or bool(_WEIGHT_VOLUME_RE.search(low))
        if not has_weight:
            missing.append("peso/volume")
        has_pres = bool(meta.get("presentation")) or any(p in low for p in _PRESENTATION_WORDS)
        if not has_pres:
            missing.append("apresentação")
        return missing

    # Calçados/roupas: marca, modelo, cor, gênero, material
    words = [w for w in low.split() if len(w) >= 2 and w != brand]
    if len(words) < 2:
        missing.append("modelo")
    has_color = bool(meta.get("color")) or any(c in low for c in _COLOR_WORDS)
    if not has_color:
        missing.append("cor")
    has_gender = bool(meta.get("gender")) or any(g in low for g in _GENDER_WORDS)
    if not has_gender:
        missing.append("gênero")
    has_material = bool(meta.get("material")) or any(m in low for m in _MATERIAL_WORDS)
    if not has_material:
        missing.append("material")
    return missing


def evaluate_op08_weak_feed_title(
    client_uuid: str,
    parent_facts_30d: list[dict[str, Any]],
    *,
    product_titles: Optional[dict[str, str]] = None,
    product_meta: Optional[dict[str, dict[str, Any]]] = None,
    op06_pids: Optional[set[str]] = None,
    min_impressions: int = 1000,
    vertical: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Pure shadow evaluator for OP-08 ("Título fraco no feed").

    Compares each parent product's CTR (`ads_impressions >= 1000`) against the
    median CTR of its same `(category, price_tier)` peer group (falling back to
    `category` or account median when <3 eligible peers exist). Lists missing
    title attributes and flags `prioritize_op06` when OP-06 also applies.
    """
    titles = product_titles or {}
    meta_map = product_meta or {}
    op6_set = {str(p) for p in (op06_pids or set()) if p}

    agg: dict[str, dict[str, Any]] = {}
    tot_units = 0
    tot_clicks = 0
    tot_rev = 0.0
    for row in parent_facts_30d or []:
        pid = str(row.get("source_product_id") or "").strip()
        if not pid:
            continue
        b = agg.setdefault(pid, {"impr": 0, "clicks": 0, "cost": 0.0, "units": 0, "rev": 0.0, "price": None})
        b["impr"] += int(row.get("ads_impressions") or 0)
        b["clicks"] += int(row.get("ads_clicks") or 0)
        b["cost"] += float(row.get("ads_cost") or 0.0)
        b["units"] += int(row.get("units_sold") or 0)
        b["rev"] += float(row.get("revenue_v2") or 0.0)
        if row.get("price") is not None:
            b["price"] = float(row["price"])
        tot_units += int(row.get("units_sold") or 0)
        tot_clicks += int(row.get("ads_clicks") or 0)
        tot_rev += float(row.get("revenue_v2") or 0.0)

    by_cat_tier: dict[tuple[str, str], list[float]] = {}
    by_cat: dict[str, list[float]] = {}
    all_ctrs: list[float] = []
    for pid, b in agg.items():
        if b["impr"] < 500:
            continue
        ctr_val = b["clicks"] / b["impr"]
        m = meta_map.get(pid, {})
        cat = str(m.get("category") or m.get("brand") or "geral").strip().lower() or "geral"
        tier = _price_tier(m.get("price") if m.get("price") is not None else b.get("price"))
        by_cat_tier.setdefault((cat, tier), []).append(ctr_val)
        by_cat.setdefault(cat, []).append(ctr_val)
        all_ctrs.append(ctr_val)

    if not all_ctrs:
        return []
    global_median = statistics.median(all_ctrs)
    if global_median <= 0:
        return []

    account_cvr = (tot_units / tot_clicks) if tot_clicks > 0 else None
    avg_ticket = (tot_rev / tot_units) if tot_units > 0 else None
    now_iso = datetime.now(timezone.utc).isoformat()

    out: list[dict[str, Any]] = []
    for pid, b in agg.items():
        impr = b["impr"]
        clicks = b["clicks"]
        if impr < min_impressions:
            continue
        m = meta_map.get(pid, {})
        cat = str(m.get("category") or m.get("brand") or "geral").strip().lower() or "geral"
        tier = _price_tier(m.get("price") if m.get("price") is not None else b.get("price"))

        peer_scope = "categoria_faixa_preco"
        peers = by_cat_tier.get((cat, tier), [])
        if len(peers) < 3:
            peers = by_cat.get(cat, [])
            peer_scope = "categoria"
        if len(peers) < 3:
            peers = all_ctrs
            peer_scope = "conta"
        median_ctr = statistics.median(peers)
        if median_ctr <= 0:
            continue

        ctr = clicks / impr
        if ctr >= 0.50 * median_ctr:
            continue

        current_title = str(m.get("title") or titles.get(pid) or pid)
        missing_attrs = _missing_title_attributes(current_title, m, vertical=vertical)
        attr_profile = "nutricao_suplementos" if _is_nutrition_category(current_title, m, vertical=vertical) else "calcados_roupas"
        has_op06 = pid in op6_set

        add_clicks = (median_ctr - ctr) * impr
        impact_brl: Optional[float] = None
        formula = "impacto não estimado (sem base de CVR ou ticket)"
        if account_cvr and avg_ticket and account_cvr > 0 and avg_ticket > 0:
            impact_brl = round(add_clicks * account_cvr * avg_ticket, 2)
            formula = f"(mediana_ctr_{peer_scope} - ctr_atual) × impressoes × cvr_conta × ticket"

        out.append({
            "client_id": client_uuid,
            "rule_code": "OP-08",
            "fingerprint": _fingerprint(client_uuid, "OP-08", pid),
            "subject_type": "shopify_product",
            "subject_id": pid,
            "title": current_title,
            "estimated_impact_brl": impact_brl,
            "evaluation_window_days": 30,
            "evaluated_at": now_iso,
            "evidence": {
                "shadow_mode": True,
                "current_title": current_title,
                "category": cat,
                "price_tier": tier,
                "peer_scope": peer_scope,
                "peer_count": len(peers),
                "missing_attributes": missing_attrs,
                "attribute_profile": attr_profile,
                "prioritize_op06": has_op06,
                "op06_priority_note": (
                    "Produto também tem preço acima do mercado (OP-06) — priorizar OP-06 antes de editar título."
                    if has_op06
                    else None
                ),
                "ads_impressions_30d": impr,
                "ads_clicks_30d": clicks,
                "ctr_pct": round(ctr * 100.0, 3),
                "median_ctr_pct": round(median_ctr * 100.0, 3),
                "ratio_to_median": round(ctr / median_ctr, 3),
                "ads_cost_30d": round(b["cost"], 2),
                "units_sold_30d": b["units"],
                "revenue_v2_30d": round(b["rev"], 2),
                "impact_formula": formula,
                "recommendation": (
                    "Priorizar ajuste de preço (OP-06) e depois completar atributos no título."
                    if has_op06
                    else "Reescrever título e descrição (Product Studio) incluindo atributos ausentes."
                ),
            },
        })
    return out


def sync_shopify_catalog_variants(db, client_uuid: str) -> dict[str, Any]:
    """Read-only Shopify products sync -> `catalog_variants` & `catalog_variant_offers`."""
    import httpx
    from ..services.crypto import decrypt_secret

    crow = (
        db.table("clients")
        .select("shopify_domain, shopify_access_token")
        .eq("id", client_uuid)
        .limit(1)
        .execute()
    ).data or []
    if not crow or not crow[0].get("shopify_domain") or not crow[0].get("shopify_access_token"):
        return {"ok": False, "reason": "missing_shopify_credentials"}

    domain = str(crow[0]["shopify_domain"]).strip()
    token = decrypt_secret(str(crow[0]["shopify_access_token"]))
    if not token:
        return {"ok": False, "reason": "decrypt_failed"}

    variants_rows: list[dict[str, Any]] = []
    next_url: Optional[str] = f"https://{domain}/admin/api/2024-10/products.json?limit=250"
    while next_url:
        r = httpx.get(next_url, headers={"X-Shopify-Access-Token": token}, timeout=25.0)
        if r.status_code != 200:
            break
        for p in r.json().get("products", []):
            pid = str(p.get("id") or "")
            ptitle = str(p.get("title") or "").strip()
            is_active = str(p.get("status") or "").lower() == "active"
            for v in p.get("variants") or []:
                vid = str(v.get("id") or "")
                if not vid:
                    continue
                vtitle = str(v.get("title") or "").strip()
                full_title = f"{ptitle} - {vtitle}" if (vtitle and vtitle.lower() != "default title") else ptitle
                variants_rows.append({
                    "client_id": client_uuid,
                    "source_platform": "shopify",
                    "source_variant_id": vid,
                    "source_product_id": pid,
                    "sku": (v.get("sku") or None),
                    "gtin": (v.get("barcode") or None),
                    "size_label": vtitle if vtitle.lower() != "default title" else None,
                    "title": full_title,
                    "is_active": is_active,
                    "inventory_quantity": (
                        int(v["inventory_quantity"])
                        if v.get("inventory_quantity") is not None
                        else None
                    ),
                    "source_updated_at": v.get("updated_at") or p.get("updated_at"),
                })
        link_hdr = r.headers.get("Link") or ""
        next_url = None
        for part in link_hdr.split(","):
            if 'rel="next"' in part and "<" in part and ">" in part:
                next_url = part.split("<", 1)[1].split(">", 1)[0]
                break

    written_variants = _batch_upsert(db, "catalog_variants", variants_rows, "client_id,source_platform,source_variant_id")

    # Match latest merchant_products to catalog_variants (platform_id > variant_link > unique_gtin)
    snap = (
        db.table("merchant_products")
        .select("snapshot_date")
        .eq("client_id", client_uuid)
        .order("snapshot_date", desc=True)
        .limit(1)
        .execute()
    ).data or []
    written_offers = 0
    if snap:
        sdate = snap[0]["snapshot_date"]
        mps = paginate_query(
            lambda: (
                db.table("merchant_products")
                .select("product_id, link, gtin")
                .eq("client_id", client_uuid)
                .eq("snapshot_date", sdate)
                .order("product_id")
            ),
            order_by=None,
        )
        by_vid = {v["source_variant_id"]: v for v in variants_rows}
        gtin_counts: dict[str, list[str]] = {}
        for v in variants_rows:
            g = str(v.get("gtin") or "").strip()
            if g:
                gtin_counts.setdefault(g, []).append(v["source_variant_id"])

        offers_rows: list[dict[str, Any]] = []
        for mp in mps:
            mpid = str(mp.get("product_id") or "")
            matched_vid: Optional[str] = None
            method: Optional[str] = None
            # 1. platform_id (shopify_XX_<pid>_<vid>)
            tail = mpid.rsplit("_", 1)[-1] if "_" in mpid else ""
            if tail in by_vid:
                matched_vid = tail
                method = "platform_id"
            # 2. variant_link (?variant=<vid>)
            if not matched_vid and mp.get("link") and "variant=" in str(mp["link"]):
                vparam = str(mp["link"]).split("variant=", 1)[1].split("&", 1)[0].strip()
                if vparam in by_vid:
                    matched_vid = vparam
                    method = "variant_link"
            # 3. unique_gtin
            if not matched_vid and mp.get("gtin"):
                g_cands = gtin_counts.get(str(mp["gtin"]).strip(), [])
                if len(g_cands) == 1:
                    matched_vid = g_cands[0]
                    method = "unique_gtin"
            if matched_vid and method:
                offers_rows.append({
                    "client_id": client_uuid,
                    "merchant_product_id": mpid,
                    "source_platform": "shopify",
                    "source_variant_id": matched_vid,
                    "match_method": method,
                    "quality_flags": [],
                })
        written_offers = _batch_upsert(db, "catalog_variant_offers", offers_rows, "client_id,merchant_product_id")

    return {"ok": True, "variants_synced": written_variants, "offers_matched": written_offers}


def materialize_product_daily_facts_and_shadow(
    client_uuid: str,
    client_id: str,
    *,
    lookback_days: int = 30,
    client_timezone: str = "America/Sao_Paulo",
    sb=None,
) -> dict[str, Any]:
    """Materialize sparse `product_daily_facts`, `product_parent_daily_facts`, and shadow OP-05/06/09 + FEED-GTIN."""
    db = sb or get_supabase()
    tz = ZoneInfo(client_timezone or "America/Sao_Paulo")
    end_d = datetime.now(tz).date() - timedelta(days=1)
    start_d = end_d - timedelta(days=max(1, lookback_days) - 1)
    start_utc, end_utc, _ = compute_local_period_utc_bounds(start_d, end_d, client_timezone)
    buf_start = (start_utc - timedelta(days=1)).isoformat()
    buf_end = (end_utc + timedelta(days=1)).isoformat()

    # Load client metadata (Google Ads creds + economics margin)
    client_row = (
        db.table("clients")
        .select("google_ads_customer_id, google_ads_refresh_token, google_ads_login_customer_id")
        .eq("id", client_uuid)
        .limit(1)
        .execute()
    ).data or []
    cmeta = client_row[0] if client_row else {}
    truth_row = (
        db.table("core_client_truth")
        .select("client_truth")
        .eq("client_id", client_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    ).data or []
    avg_margin_pct = get_client_economics(truth_row[0].get("client_truth") if truth_row else None).get("avg_margin_pct")

    # 1. Load catalog_variants & offers
    variants = paginate_query(
        lambda: (
            db.table("catalog_variants")
            .select("source_variant_id, source_product_id, sku, title, is_active, inventory_quantity")
            .eq("client_id", client_uuid)
            .order("source_variant_id")
        ),
        order_by=None,
    )
    sku_to_variant: dict[str, dict[str, Any]] = {}
    vid_to_variant: dict[str, dict[str, Any]] = {}
    title_to_product: dict[str, str] = {}
    ambiguous_titles: set[str] = set()
    product_titles: dict[str, str] = {}
    stock_by_pid: dict[str, int] = {}
    for v in variants:
        vid = str(v.get("source_variant_id") or "")
        pid = str(v.get("source_product_id") or "")
        sku = str(v.get("sku") or "").strip().lower()
        t_low = str(v.get("title") or "").strip().lower()
        if pid and v.get("is_active") is not False and v.get("inventory_quantity") is not None:
            stock_by_pid[pid] = stock_by_pid.get(pid, 0) + max(0, int(v["inventory_quantity"]))
        if vid:
            vid_to_variant[vid] = v
        if sku:
            sku_to_variant[sku] = v
        if pid and v.get("title") and pid not in product_titles:
            product_titles[pid] = str(v["title"]).split(" - ")[0]
        if t_low and pid:
            if t_low in title_to_product and title_to_product[t_low] != pid:
                ambiguous_titles.add(t_low)
            else:
                title_to_product[t_low] = pid
    for at in ambiguous_titles:
        title_to_product.pop(at, None)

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
            offer_to_variant[mpid.lower()] = svid
            if ":" in mpid:
                offer_to_variant[mpid.split(":")[-1].lower()] = svid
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

    facts_map: dict[tuple[str, str], dict[str, Any]] = {}

    def _get_or_init_fact(fdate_iso: str, svid: str, spid: str, sku_val: Optional[str] = None, offer_val: Optional[str] = None) -> dict[str, Any]:
        key = (fdate_iso, svid)
        row = facts_map.get(key)
        if row is None:
            row = {
                "client_id": client_uuid,
                "fact_date": fdate_iso,
                "source_variant_id": svid,
                "source_product_id": spid,
                "sku": sku_val,
                "merchant_offer_id": offer_val,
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
        return row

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

        row = _get_or_init_fact(fdate.isoformat(), svid, spid, sku_val=sku_raw or (vmeta.get("sku") if vmeta else None))
        row["units_sold"] += int(it.get("quantity") or 0)
        row["revenue_v2"] = round(row["revenue_v2"] + float(it.get("line_total") or 0.0), 2)

    # 3. Fetch Google Ads Shopping/PMax product spend & reconcile
    total_shopping_spend = 0.0
    matched_shopping_spend = 0.0
    unmatched_shopping_spend = 0.0
    g_cid = cmeta.get("google_ads_customer_id")
    g_tok = decrypt_secret(cmeta.get("google_ads_refresh_token") or "") if cmeta.get("google_ads_refresh_token") else None
    if g_cid and g_tok:
        g_rows = fetch_shopping_product_insights(
            str(g_cid),
            g_tok,
            start_d.isoformat(),
            end_d.isoformat(),
            manager_id=cmeta.get("google_ads_login_customer_id"),
        )
        # Fallback title lookup from latest merchant_products for non-standard offer_ids (e.g. 2036757578429075603)
        unmatched_offers = sorted({
            gr["product_item_id"]
            for gr in g_rows
            if not _resolve_ads_item_ids(gr["product_item_id"], offer_to_variant, vid_to_variant)[2]
        })
        offer_title_to_pid: dict[str, str] = {}
        if unmatched_offers and title_to_product:
            try:
                latest_mp = (
                    db.table("merchant_products")
                    .select("snapshot_date")
                    .eq("client_id", client_uuid)
                    .order("snapshot_date", desc=True)
                    .limit(1)
                    .execute()
                ).data or []
                if latest_mp:
                    snap_d = latest_mp[0]["snapshot_date"]
                    for i in range(0, len(unmatched_offers), 200):
                        chunk = unmatched_offers[i : i + 200]
                        mp_rows = paginate_query(
                            lambda c=chunk: (
                                db.table("merchant_products")
                                .select("offer_id, title")
                                .eq("client_id", client_uuid)
                                .eq("snapshot_date", snap_d)
                                .in_("offer_id", c)
                                .order("offer_id")
                            ),
                            order_by=None,
                        )
                        for mr in mp_rows:
                            mt = str(mr.get("title") or "").strip().lower()
                            if mt in title_to_product:
                                offer_title_to_pid[str(mr["offer_id"]).lower()] = title_to_product[mt]
            except Exception as exc:
                logger.debug("product_daily_facts: offer title fallback warning %s: %s", client_id, exc)

        for gr in g_rows:
            svid, spid, matched = _resolve_ads_item_ids(gr["product_item_id"], offer_to_variant, vid_to_variant)
            if not matched and gr["product_item_id"].lower() in offer_title_to_pid:
                spid = offer_title_to_pid[gr["product_item_id"].lower()]
                matched = True
            cost = float(gr.get("cost") or 0.0)
            total_shopping_spend += cost
            if matched:
                matched_shopping_spend += cost
            else:
                unmatched_shopping_spend += cost
            vmeta = vid_to_variant.get(svid, {})
            row = _get_or_init_fact(
                gr["date"],
                svid,
                spid,
                sku_val=vmeta.get("sku"),
                offer_val=gr["product_item_id"],
            )
            row["ads_impressions"] += int(gr.get("impressions") or 0)
            row["ads_clicks"] += int(gr.get("clicks") or 0)
            row["ads_cost"] = round(row["ads_cost"] + cost, 2)
            row["ads_conversions"] = round(row["ads_conversions"] + float(gr.get("conversions") or 0.0), 2)
            row["ads_conversion_value"] = round(row["ads_conversion_value"] + float(gr.get("conversion_value") or 0.0), 2)

    # 4. Attach latest Merchant price benchmarks if available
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

    # 5. Evaluate OP-09 revenue variance (7d Shapley + commercial calendar)
    variance_diag: Optional[dict[str, Any]] = None
    try:
        variance_diag = diagnose_client_revenue_variance(client_uuid, client_id, days=7, sb=db)
    except Exception as exc:
        logger.debug("product_daily_facts: variance diagnosis skipped %s: %s", client_id, exc)

    shadow_rows = evaluate_shadow_rules_from_facts(
        client_uuid=client_uuid,
        parent_facts_30d=parent_rows,
        variant_facts_30d=variant_rows,
        total_online_catalog_count=len(variants),
        benchmark_covered_count=benchmark_covered,
        catalog_conflict_flags=conflict_flags,
        product_titles=product_titles,
        avg_margin_pct=avg_margin_pct,
        variance_diagnosis=variance_diag,
        stock_by_pid=stock_by_pid or None,
    )

    op03_stats: dict[str, Any] = {}
    op04_status: dict[str, Any] = {}
    try:
        op01_pids: set[str] = set()
        op01_titles: set[str] = set()
        q_rows = (
            db.table("internal_action_queue")
            .select("subject_id, state, evidence")
            .eq("client_id", client_uuid)
            .in_("state", ["PENDING_REVIEW", "APPROVED"])
            .execute()
        ).data or []
        for qr in q_rows:
            rules = (qr.get("evidence") or {}).get("rules") or {}
            if "OP-01" in rules:
                if qr.get("subject_id"):
                    op01_pids.add(str(qr["subject_id"]))
                t = (rules.get("OP-01") or {}).get("product_title")
                if t:
                    op01_titles.add(str(t))

        page_items_30d, funnel_by_device = _fetch_op03_op04_inputs(db, client_uuid, today)
        shadow_rows.extend(
            evaluate_op03_page_conversion(
                client_uuid,
                page_items_30d,
                excluded_op01_pids=op01_pids,
                excluded_op01_titles=op01_titles,
                stats_out=op03_stats,
            )
        )
        shadow_rows.extend(
            evaluate_op04_checkout_drop(client_uuid, funnel_by_device, status_out=op04_status)
        )
    except Exception as exc:
        logger.debug("product_daily_facts: OP-03/OP-04 shadow skipped %s: %s", client_id, exc)

    op06_pids = {str(r.get("subject_id") or "") for r in shadow_rows if r.get("rule_code") == "OP-06"}
    shadow_rows.extend(
        evaluate_op08_weak_feed_title(
            client_uuid,
            parent_rows,
            product_titles=product_titles,
            op06_pids=op06_pids,
            vertical="nutrition" if client_id == "enutri" else None,
        )
    )

    try:
        from uuid import UUID as _UUID
        from ..services.noro_presence.op07_evidence import read_op07_evidence

        latest_av = (
            db.table("ai_visibility_metrics")
            .select("date")
            .eq("client_id", client_uuid)
            .order("date", desc=True)
            .limit(1)
            .execute()
        ).data or []
        if latest_av and latest_av[0].get("date"):
            c_type = str(cmeta.get("business_model") or cmeta.get("vertical") or "").lower()
            is_clinical = "clinic" in c_type or "clínica" in c_type or "clinica" in client_id.lower()
            op07_ev = read_op07_evidence(
                db,
                _UUID(str(client_uuid)),
                date.fromisoformat(str(latest_av[0]["date"])[:10]),
                clinical=is_clinical,
            )
            shadow_rows.extend(evaluate_op07_unanswered_demand(client_uuid, op07_ev))
    except Exception as exc:
        logger.debug("product_daily_facts: OP-07 shadow skipped %s: %s", client_id, exc)

    # Replace current shadow snapshot cleanly so old triggers (or renamed OP-09->FEED-GTIN) don't linger
    db.table("shadow_opportunities").delete().eq("client_id", client_uuid).execute()
    written_shadow = _batch_upsert(db, "shadow_opportunities", shadow_rows, "client_id,fingerprint") if shadow_rows else 0

    try:
        from .analysis_requests import enqueue_analysis_request

        for sr in shadow_rows:
            if sr.get("rule_code") == "OP-09":
                enqueue_analysis_request(
                    client_uuid=client_uuid,
                    slug=client_id,
                    request_type="op09_efficiency_drop",
                    reference_id=str(sr.get("fingerprint") or sr.get("subject_id") or "op09"),
                    priority=2,
                    payload={"title": sr.get("title"), "rule_code": "OP-09"},
                    sb=db,
                )
    except Exception:
        pass

    spend_cov = (
        round((matched_shopping_spend / total_shopping_spend) * 100.0, 2)
        if total_shopping_spend > 0
        else None
    )

    return {
        "client_id": client_id,
        "lookback_days": lookback_days,
        "variant_facts_written": written_variants,
        "parent_facts_written": written_parents,
        "shadow_opportunities_written": written_shadow,
        "shadow_by_rule": {
            rc: sum(1 for r in shadow_rows if r["rule_code"] == rc)
            for rc in ("OP-03", "OP-04", "OP-05", "OP-06", "OP-07", "OP-08", "OP-09", "FEED-GTIN")
        },
        "op03_excluded_op01_count": op03_stats.get("excluded_op01_count", 0),
        "op04_completeness": op04_status,
        "spend_reconciliation": {
            "total_shopping_pmax_spend": round(total_shopping_spend, 2),
            "matched_product_spend": round(matched_shopping_spend, 2),
            "unmatched_product_spend": round(unmatched_shopping_spend, 2),
            "spend_coverage_pct": spend_cov,
        },
    }


OP05_SUGGESTED_ACTIONS = [
    "separar em grupo de produtos/asset group com orçamento próprio",
    "aplicar custom_label de mais vendidos",
]


def evaluate_op07_unanswered_demand(
    client_uuid: str,
    op07_evidence: dict[str, Any],
    *,
    gsc_low_ctr_queries: Optional[list[dict[str, Any]]] = None,
) -> list[dict[str, Any]]:
    """Pure shadow evaluator for OP-07 ("Demanda sem resposta").

    Consumes the versioned v1.1 `read_op07_evidence` contract (AI Presence) and
    optional Search Console low-CTR queries (`impressions >= 500, ctr < 1%`).
    Groups AI observations by `prompt_id` so each unanswered non-brand question
    produces one actionable shadow finding with `competitor_mentions`, `surfaces`,
    and `sources`.
    """
    observations = (op07_evidence or {}).get("observations") or []
    now_iso = datetime.now(timezone.utc).isoformat()
    out: list[dict[str, Any]] = []

    by_prompt: dict[str, dict[str, Any]] = {}
    for obs in observations:
        pid = str(obs.get("prompt_id") or "").strip()
        if not pid:
            continue
        grp = by_prompt.setdefault(
            pid,
            {
                "prompt_id": pid,
                "question": obs.get("question") or pid,
                "intent": obs.get("intent"),
                "category_key": obs.get("category_key"),
                "product_key": obs.get("product_key"),
                "surfaces": set(),
                "competitors": set(),
                "domains": set(),
                "observation_ids": [],
            },
        )
        if obs.get("surface"):
            grp["surfaces"].add(str(obs["surface"]))
        for cm in obs.get("competitor_mentions") or []:
            if cm:
                grp["competitors"].add(str(cm))
        for src in obs.get("sources") or []:
            if isinstance(src, dict) and src.get("domain"):
                grp["domains"].add(str(src["domain"]))
        if obs.get("observation_id"):
            grp["observation_ids"].append(str(obs["observation_id"]))

    for pid, grp in by_prompt.items():
        comps = sorted(grp["competitors"])
        surfs = sorted(grp["surfaces"])
        # Prioritize observations with explicit competitor mentions or multi-surface absence
        if not comps and len(surfs) < 2:
            continue
        out.append({
            "client_id": client_uuid,
            "rule_code": "OP-07",
            "fingerprint": _fingerprint(client_uuid, "OP-07", f"prompt:{pid}"),
            "subject_type": "ai_presence_prompt",
            "subject_id": pid,
            "title": str(grp["question"])[:180],
            "estimated_impact_brl": None,
            "evaluation_window_days": 30,
            "evaluated_at": now_iso,
            "evidence": {
                "shadow_mode": True,
                "contract_version": (op07_evidence or {}).get("version"),
                "contract_version_minor": (op07_evidence or {}).get("version_minor"),
                "collection_date": (op07_evidence or {}).get("collection_date"),
                "intent": grp["intent"],
                "category_key": grp["category_key"],
                "product_key": grp["product_key"],
                "surfaces_absent": surfs,
                "competitor_mentions": comps,
                "cited_domains": sorted(grp["domains"])[:10],
                "observation_ids": grp["observation_ids"],
                "impact_formula": "impacto não estimado (demanda em IA / GSC)",
                "recommendation": "Conteúdo, SEO da página, feed ou presença off-site para responder à consulta sem marca.",
            },
        })

    for q in gsc_low_ctr_queries or []:
        impr = int(q.get("impressions") or 0)
        ctr = float(q.get("ctr") or 0.0)
        qtext = str(q.get("query") or "").strip()
        if not qtext or impr < 500 or ctr >= 0.01:
            continue
        out.append({
            "client_id": client_uuid,
            "rule_code": "OP-07",
            "fingerprint": _fingerprint(client_uuid, "OP-07", f"gsc:{qtext.lower()}"),
            "subject_type": "search_console_query",
            "subject_id": qtext[:160],
            "title": f"GSC baixa CTR: {qtext[:140]}",
            "estimated_impact_brl": None,
            "evaluation_window_days": 30,
            "evaluated_at": now_iso,
            "evidence": {
                "shadow_mode": True,
                "source": "search_console",
                "impressions": impr,
                "ctr_pct": round(ctr * 100.0, 2),
                "impact_formula": "impacto não estimado (Search Console)",
                "recommendation": "Melhorar título/snippet SEO ou página dedicada para capturar a demanda.",
            },
        })
    return out


def promote_shadow_to_action_queue(
    client_uuid: str,
    client_id: str,
    *,
    rule_codes: tuple[str, ...] = ("OP-05", "FEED-GTIN"),
    sb=None,
) -> dict[str, Any]:
    """Promote shadow OP-05 & FEED-GTIN items to `internal_action_queue`, deduplicating by parent product.

    - Preserves `state` and existing `evidence.rules` (`OP-01`, `OP-02`) on matched parent products.
    - Keeps `estimated_impact_brl = None` ("impacto não estimado") when economics margin is absent.
    - Never performs any write to external Ads accounts (`ads_write = False`).
    """
    db = sb or get_supabase()
    shadow_rows = paginate_query(
        lambda: (
            db.table("shadow_opportunities")
            .select("rule_code, subject_type, subject_id, title, estimated_impact_brl, evidence")
            .eq("client_id", client_uuid)
            .in_("rule_code", list(rule_codes))
            .order("subject_id")
        ),
        order_by=None,
    )
    if not shadow_rows:
        return {"client_id": client_id, "promoted": 0, "merged_with_existing": 0, "inserted_new": 0}

    variants = paginate_query(
        lambda: (
            db.table("catalog_variants")
            .select("source_variant_id, source_product_id, title")
            .eq("client_id", client_uuid)
            .order("source_variant_id")
        ),
        order_by=None,
    )
    vid_to_pid = {str(v["source_variant_id"]): str(v.get("source_product_id") or "") for v in variants if v.get("source_variant_id")}

    existing_rows = paginate_query(
        lambda: (
            db.table("internal_action_queue")
            .select("action_key, subject_type, subject_id, state, evidence")
            .eq("client_id", client_uuid)
            .eq("subject_type", "shopify_product")
            .order("action_key")
        ),
        order_by=None,
    )
    existing_by_key = {str(r["action_key"]): r for r in existing_rows}

    # Group shadow items by parent product (`shopify_product:{pid}`)
    by_parent: dict[str, dict[str, Any]] = {}
    for sr in shadow_rows:
        rc = str(sr["rule_code"])
        sid = str(sr["subject_id"])
        ev = dict(sr.get("evidence") or {})
        pid = vid_to_pid.get(sid, sid) if rc == "FEED-GTIN" else sid
        if not pid:
            pid = sid

        bucket = by_parent.setdefault(pid, {"rules": {}, "remove_rules": set(), "title": sr.get("title") or pid})
        if rc == "OP-05" and ev.get("restock_only"):
            bucket["rules"]["OP-05-RESTOCK"] = {
                "title": sr.get("title"),
                "units_sold_30d": ev.get("units_sold_30d"),
                "revenue_v2_30d": ev.get("revenue_v2_30d"),
                "stock_cap_units": ev.get("stock_cap_units"),
                "coverage_days": ev.get("coverage_days"),
                "estimated_impact_brl": None,
                "impact_status": "reposição informativa",
                "impact_formula": ev.get("impact_formula"),
                "recommendation": ev.get("recommendation") or "Reposição de estoque necessária antes de escalar mídia (informativo — não aumentar verba).",
                "ads_write": False,
            }
            bucket["remove_rules"].add("OP-05")
        elif rc == "OP-05":
            bucket["rules"]["OP-05"] = {
                "title": sr.get("title"),
                "units_sold_30d": ev.get("units_sold_30d"),
                "revenue_v2_30d": ev.get("revenue_v2_30d"),
                "avg_ticket_brl": ev.get("avg_ticket_brl"),
                "ads_cost_30d": ev.get("ads_cost_30d"),
                "ads_cost_share_pct": ev.get("ads_cost_share_pct"),
                "ads_clicks_30d": ev.get("ads_clicks_30d"),
                "stock_cap_units": ev.get("stock_cap_units"),
                "coverage_days": ev.get("coverage_days"),
                "estimated_impact_brl": sr.get("estimated_impact_brl"),
                "impact_status": ev.get("impact_status") or "impacto não estimado",
                "impact_formula": ev.get("impact_formula"),
                "actions_suggested": list(OP05_SUGGESTED_ACTIONS),
                "recommendation": " | ".join(OP05_SUGGESTED_ACTIONS),
                "ads_write": False,
            }
            bucket["remove_rules"].add("OP-05-RESTOCK")
        elif rc == "OP-06":
            bucket["rules"]["OP-06"] = {
                "title": sr.get("title"),
                "price": ev.get("price"),
                "benchmark_price": ev.get("benchmark_price"),
                "price_diff_pct": ev.get("price_diff_pct"),
                "units_sold_30d": ev.get("units_sold_30d"),
                "estimated_impact_brl": sr.get("estimated_impact_brl"),
                "impact_status": "preço acima da média do Google Shopping",
                "impact_formula": ev.get("impact_formula"),
                "recommendation": "avaliar preço ou destacar diferencial (frete, prazo, parcelamento)",
                "ads_write": False,
            }
        elif rc == "FEED-GTIN":
            fg = bucket["rules"].setdefault(
                "FEED-GTIN",
                {
                    "title": str(sr.get("title") or pid).split(" - ")[0],
                    "variants": [],
                    "units_sold_30d": 0,
                    "revenue_v2_30d": 0.0,
                    "estimated_impact_brl": None,
                    "impact_status": "impacto não estimado",
                    "recommendation": ev.get("recommendation") or "Corrigir GTIN duplicado/conflitante no catálogo Shopify ↔ Merchant.",
                },
            )
            fg["variants"].append({
                "source_variant_id": sid,
                "quality_flags": ev.get("quality_flags"),
                "units_sold_30d": ev.get("units_sold_30d"),
                "revenue_v2_30d": ev.get("revenue_v2_30d"),
            })
            fg["units_sold_30d"] += int(ev.get("units_sold_30d") or 0)
            fg["revenue_v2_30d"] = round(fg["revenue_v2_30d"] + float(ev.get("revenue_v2_30d") or 0.0), 2)

    upserts: list[dict[str, Any]] = []
    merged_cnt = 0
    inserted_cnt = 0
    for pid, bundle in by_parent.items():
        akey = f"shopify_product:{pid}"
        existing = existing_by_key.get(akey)
        if existing:
            ev = dict(existing.get("evidence") or {})
            rules = dict(ev.get("rules") or {})
            for rem in bundle.get("remove_rules") or ():
                rules.pop(rem, None)
            rules.update(bundle["rules"])
            ev["rules"] = rules
            upserts.append({
                "client_id": client_uuid,
                "action_key": akey,
                "subject_type": "shopify_product",
                "subject_id": pid,
                "state": existing.get("state") or "PENDING_REVIEW",
                "evidence": ev,
            })
            merged_cnt += 1
        else:
            upserts.append({
                "client_id": client_uuid,
                "action_key": akey,
                "subject_type": "shopify_product",
                "subject_id": pid,
                "state": "PENDING_REVIEW",
                "evidence": {"rules": bundle["rules"]},
            })
            inserted_cnt += 1

    written = _batch_upsert(db, "internal_action_queue", upserts, "client_id,action_key") if upserts else 0
    try:
        from .analysis_requests import enqueue_analysis_request

        for u in upserts:
            if u.get("action_key") not in existing_by_key:
                ev_rules = (u.get("evidence") or {}).get("rules") or {}
                is_high = any(
                    isinstance(rv, dict) and float(rv.get("estimated_impact_brl") or 0) >= 300.0
                    for rv in ev_rules.values()
                )
                if is_high:
                    enqueue_analysis_request(
                        client_uuid=client_uuid,
                        slug=client_id,
                        request_type="high_opportunity",
                        reference_id=str(u["action_key"]),
                        priority=2,
                        payload={"action_key": u["action_key"], "rules": sorted(ev_rules.keys())},
                        sb=db,
                    )
    except Exception:
        pass
    return {
        "client_id": client_id,
        "shadow_items_read": len(shadow_rows),
        "unique_parent_products": len(by_parent),
        "promoted": written,
        "merged_with_existing": merged_cnt,
        "inserted_new": inserted_cnt,
    }


def promote_op07_shadow_to_queue(
    client_uuid: str,
    client_id: str,
    *,
    sb=None,
) -> dict[str, Any]:
    """Promote validated shadow OP-07 prompts into `internal_action_queue` (preserving existing state)."""
    db = sb or get_supabase()
    shadow_rows = paginate_query(
        lambda: (
            db.table("shadow_opportunities")
            .select("rule_code, subject_type, subject_id, title, evidence")
            .eq("client_id", client_uuid)
            .eq("rule_code", "OP-07")
            .order("subject_id")
        ),
        order_by=None,
    )
    if not shadow_rows:
        return {"client_id": client_id, "shadow_items_read": 0, "promoted": 0, "inserted_new": 0, "updated_existing": 0}

    existing_rows = paginate_query(
        lambda: (
            db.table("internal_action_queue")
            .select("action_key, state, evidence")
            .eq("client_id", client_uuid)
            .eq("subject_type", "presence_finding")
            .order("action_key")
        ),
        order_by=None,
    )
    existing_by_key = {str(r["action_key"]): r for r in existing_rows}

    upserts: list[dict[str, Any]] = []
    inserted_cnt = 0
    updated_cnt = 0
    for sr in shadow_rows:
        sid = str(sr.get("subject_id") or "")
        if not sid:
            continue
        akey = f"op07:{sid}"
        existing = existing_by_key.get(akey)
        ev = dict(sr.get("evidence") or {})
        ev.pop("shadow_mode", None)
        ev["rule_code"] = "OP-07"
        ev["title"] = sr.get("title") or sid
        ev["owner"] = ev.get("owner") or "NoroLabs"
        ev["severity"] = ev.get("severity") or "MEDIUM"
        if existing:
            state = existing.get("state") or "PENDING_REVIEW"
            updated_cnt += 1
        else:
            state = "PENDING_REVIEW"
            inserted_cnt += 1
        upserts.append({
            "client_id": client_uuid,
            "action_key": akey,
            "subject_type": "presence_finding",
            "subject_id": sid,
            "state": state,
            "evidence": ev,
        })

    written = _batch_upsert(db, "internal_action_queue", upserts, "client_id,action_key") if upserts else 0
    try:
        from .analysis_requests import enqueue_analysis_request

        for u in upserts:
            if u.get("action_key") not in existing_by_key:
                ev_rules = (u.get("evidence") or {}).get("rules") or {}
                is_high = any(
                    isinstance(rv, dict) and float(rv.get("estimated_impact_brl") or 0) >= 300.0
                    for rv in ev_rules.values()
                )
                if is_high:
                    enqueue_analysis_request(
                        client_uuid=client_uuid,
                        slug=client_id,
                        request_type="high_opportunity",
                        reference_id=str(u["action_key"]),
                        priority=2,
                        payload={"action_key": u["action_key"], "rules": sorted(ev_rules.keys())},
                        sb=db,
                    )
    except Exception:
        pass
    return {
        "client_id": client_id,
        "shadow_items_read": len(shadow_rows),
        "promoted": written,
        "inserted_new": inserted_cnt,
        "updated_existing": updated_cnt,
    }
