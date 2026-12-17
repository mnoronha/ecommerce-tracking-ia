"""Read-only Google Ads & Meta Ads optimization evaluators (Phase 1: Search Terms + Meta Creative Fatigue).

Zero external writes (`ads_write = False` always).
"""

from __future__ import annotations

import re
from typing import Any, Optional

from ..database import get_supabase, paginate_query
from .economics import get_client_economics

_DEFAULT_BRAND_TERMS: dict[str, tuple[str, ...]] = {
    "lk-sneakers": ("lk", "lk sneakers", "lksneakers"),
    "enutri": ("enutri", "e-nutri"),
    "clinica-tarcio-caetano": ("tarcio", "tárcio", "tarcio caetano", "tárcio caetano", "clinica tarcio"),
}


def _build_brand_patterns(client_id: str, extra_brand_terms: Optional[list[str]] = None) -> list[re.Pattern[str]]:
    raw_terms = list(_DEFAULT_BRAND_TERMS.get(client_id, ()))
    if client_id:
        raw_terms.append(client_id.replace("-", " "))
    for t in extra_brand_terms or []:
        if t and str(t).strip():
            raw_terms.append(str(t).strip())
    patterns: list[re.Pattern[str]] = []
    seen: set[str] = set()
    for term in raw_terms:
        low = term.lower().strip()
        if not low or low in seen:
            continue
        seen.add(low)
        patterns.append(re.compile(rf"(?<!\w){re.escape(low)}(?!\w)", re.IGNORECASE))
    return patterns


def is_brand_term(search_term: str, brand_patterns: list[re.Pattern[str]]) -> bool:
    txt = str(search_term or "").strip()
    if not txt:
        return False
    return any(pat.search(txt) for pat in brand_patterns)


def evaluate_search_term_optimizations(
    search_terms_rows: list[dict[str, Any]],
    *,
    client_id: str,
    account_avg_cpa_30d: Optional[float] = None,
    avg_ticket_brl: Optional[float] = None,
    break_even_roas: Optional[float] = None,
    extra_brand_terms: Optional[list[str]] = None,
    min_winning_conversions: float = 2.0,
) -> dict[str, Any]:
    """Pure read-only evaluator for Google Ads search terms & PMax search categories.

    Returns:
      - `negative_terms`: `conversions == 0` and `cost >= 1.5 * ref_cpa`, never brand terms.
      - `winning_terms`: converting terms not yet added (`pmax_category` -> search theme;
        `search_term_view` -> add keyword).
    """
    brand_patterns = _build_brand_patterns(client_id, extra_brand_terms)

    # Reference CPA: break-even CPA when margin/ticket available, else account avg CPA 30d
    ref_cpa: Optional[float] = None
    cpa_source = "none"
    if avg_ticket_brl is not None and avg_ticket_brl > 0 and break_even_roas is not None and break_even_roas > 0:
        ref_cpa = round(avg_ticket_brl / break_even_roas, 2)
        cpa_source = "break_even_cpa"
    elif account_avg_cpa_30d is not None and account_avg_cpa_30d > 0:
        ref_cpa = round(float(account_avg_cpa_30d), 2)
        cpa_source = "account_avg_cpa_30d"

    neg_threshold = round(1.5 * ref_cpa, 2) if ref_cpa is not None else None

    # Aggregate across window rows per (source_type, campaign_id, search_term)
    agg: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in search_terms_rows or []:
        term = str(r.get("search_term") or "").strip()
        if not term:
            continue
        stype = str(r.get("source_type") or "search_term_view")
        cid = str(r.get("campaign_id") or "")
        key = (stype, cid, term.lower())
        b = agg.setdefault(
            key,
            {
                "source_type": stype,
                "campaign_id": cid,
                "campaign_name": r.get("campaign_name") or cid,
                "ad_group_id": str(r.get("ad_group_id") or ""),
                "channel_type": r.get("channel_type"),
                "search_term": term,
                "term_status": str(r.get("term_status") or "").upper(),
                "impressions": 0,
                "clicks": 0,
                "cost": 0.0,
                "conversions": 0.0,
                "conversions_value": 0.0,
            },
        )
        b["impressions"] += int(r.get("impressions") or 0)
        b["clicks"] += int(r.get("clicks") or 0)
        b["cost"] = round(b["cost"] + float(r.get("cost") or 0.0), 2)
        b["conversions"] = round(b["conversions"] + float(r.get("conversions") or 0.0), 4)
        b["conversions_value"] = round(b["conversions_value"] + float(r.get("conversions_value") or 0.0), 2)

    negative_terms: list[dict[str, Any]] = []
    winning_terms: list[dict[str, Any]] = []
    brand_excluded_from_negatives = 0

    for item in agg.values():
        term = item["search_term"]
        cost = item["cost"]
        convs = item["conversions"]
        conv_val = item["conversions_value"]
        stype = item["source_type"]
        status = item["term_status"]
        brand_hit = is_brand_term(term, brand_patterns)

        # 1. Negative candidate (only search_term_view; never brand terms)
        if stype == "search_term_view" and convs == 0.0 and neg_threshold is not None and cost >= neg_threshold:
            if brand_hit:
                brand_excluded_from_negatives += 1
            elif status not in ("EXCLUDED", "ADDED_EXCLUDED"):
                negative_terms.append({
                    **item,
                    "ref_cpa_brl": ref_cpa,
                    "cpa_source": cpa_source,
                    "negative_threshold_brl": neg_threshold,
                    "action_type": "add_negative_keyword",
                    "suggestion": f"Negativar termo '{term}' na campanha {item['campaign_name']} (R$ {cost:.2f} sem conversão; limiar 1,5× = R$ {neg_threshold:.2f}).",
                    "ads_write": False,
                })

        # 2. Winning term candidate
        if convs >= min_winning_conversions:
            roas = round(conv_val / cost, 2) if cost > 0 else None
            if break_even_roas is not None and roas is not None and roas < break_even_roas:
                continue
            if stype == "pmax_category":
                winning_terms.append({
                    **item,
                    "roas": roas,
                    "action_type": "pmax_search_theme",
                    "suggestion": f"Usar '{term}' como tema de pesquisa (search theme) na PMax ou avaliar campanha de Pesquisa dedicada.",
                    "ads_write": False,
                })
            elif status not in ("ADDED", "EXCLUDED", "ADDED_EXCLUDED"):
                winning_terms.append({
                    **item,
                    "roas": roas,
                    "action_type": "add_search_keyword",
                    "suggestion": f"Adicionar '{term}' como palavra-chave (exata/frase) na campanha {item['campaign_name']}.",
                    "ads_write": False,
                })

    negative_terms.sort(key=lambda x: (-x["cost"], -x["clicks"], x["search_term"]))
    winning_terms.sort(key=lambda x: (-x["conversions_value"], -x["conversions"], x["search_term"]))
    return {
        "ref_cpa_brl": ref_cpa,
        "cpa_source": cpa_source,
        "negative_threshold_brl": neg_threshold,
        "brand_excluded_from_negatives": brand_excluded_from_negatives,
        "negative_terms": negative_terms,
        "winning_terms": winning_terms,
    }


def evaluate_meta_creative_fatigue(
    window_rows: list[dict[str, Any]],
    *,
    min_frequency_7d: float = 3.0,
    min_freq_rise_ratio: float = 1.20,
    max_ctr_ratio: float = 0.85,
    min_spend_7d: float = 50.0,
) -> list[dict[str, Any]]:
    """Detect Meta creative fatigue from `meta_ad_window_metrics` (`7d` vs `30d` or previous `7d`)."""
    if not window_rows:
        return []

    dates = sorted({str(r.get("snapshot_date") or "") for r in window_rows if r.get("snapshot_date")})
    if not dates:
        return []
    latest_date = dates[-1]
    prev_date = dates[-2] if len(dates) >= 2 else None

    curr_7d: dict[str, dict[str, Any]] = {}
    curr_30d: dict[str, dict[str, Any]] = {}
    prev_7d: dict[str, dict[str, Any]] = {}
    for r in window_rows:
        sdate = str(r.get("snapshot_date") or "")
        w = int(r.get("window_days") or 0)
        aid = str(r.get("ad_id") or "")
        if not aid:
            continue
        if sdate == latest_date and w == 7:
            curr_7d[aid] = r
        elif sdate == latest_date and w == 30:
            curr_30d[aid] = r
        elif prev_date and sdate == prev_date and w == 7:
            prev_7d[aid] = r

    findings: list[dict[str, Any]] = []
    for aid, r7 in curr_7d.items():
        spend_7d = float(r7.get("spend") or 0.0)
        freq_7d = float(r7.get("frequency") or 0.0)
        ctr_7d = float(r7.get("ctr") or 0.0)
        if spend_7d < min_spend_7d or freq_7d < min_frequency_7d or ctr_7d <= 0:
            continue

        base = curr_30d.get(aid) or prev_7d.get(aid)
        base_label = "30d" if aid in curr_30d else "7d_anterior"
        if not base:
            continue
        freq_base = float(base.get("frequency") or 0.0)
        ctr_base = float(base.get("ctr") or 0.0)
        if freq_base <= 0 or ctr_base <= 0:
            continue

        freq_ratio = freq_7d / freq_base
        ctr_ratio = ctr_7d / ctr_base
        if freq_ratio >= min_freq_rise_ratio and ctr_ratio <= max_ctr_ratio:
            findings.append({
                "ad_id": aid,
                "ad_name": r7.get("ad_name") or aid,
                "adset_name": r7.get("adset_name"),
                "campaign_name": r7.get("campaign_name"),
                "snapshot_date": latest_date,
                "baseline_window": base_label,
                "spend_7d": round(spend_7d, 2),
                "impressions_7d": int(r7.get("impressions") or 0),
                "reach_7d": int(r7.get("reach") or 0),
                "frequency_7d": round(freq_7d, 2),
                "frequency_baseline": round(freq_base, 2),
                "frequency_change_pct": round((freq_ratio - 1.0) * 100.0, 1),
                "ctr_7d_pct": round(ctr_7d, 3),
                "ctr_baseline_pct": round(ctr_base, 3),
                "ctr_change_pct": round((ctr_ratio - 1.0) * 100.0, 1),
                "suggestion": f"Renovar criativo '{r7.get('ad_name') or aid}': frequência 7d em {freq_7d:.2f} (+{(freq_ratio-1)*100:.0f}%) e CTR caiu {(1-ctr_ratio)*100:.0f}% vs {base_label}.",
                "ads_write": False,
            })

    findings.sort(key=lambda x: (-x["spend_7d"], -x["frequency_7d"]))
    return findings


def load_phase1_preview(
    client_uuid: str,
    client_id: str,
    *,
    sb=None,
) -> dict[str, Any]:
    """Read-only preview of Phase 1 optimizations (Search Terms + Meta Creative Fatigue) without queue writes."""
    db = sb or get_supabase()

    truth_row = (
        db.table("core_client_truth")
        .select("client_truth")
        .eq("client_id", client_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    ).data or []
    econ = get_client_economics(truth_row[0].get("client_truth") if truth_row else None)
    break_even_roas = econ.get("break_even_roas")

    # Account 30d Google Ads cost/conversions for fallback CPA
    from datetime import datetime, timedelta, timezone
    today = datetime.now(timezone.utc).date()
    start_30d = (today - timedelta(days=30)).isoformat()
    end_30d = (today - timedelta(days=1)).isoformat()

    gspend = paginate_query(
        lambda: (
            db.table("ad_spend")
            .select("spend, conversions")
            .eq("client_id", client_uuid)
            .eq("channel", "google_ads")
            .gte("date", start_30d)
            .lte("date", end_30d)
            .order("date")
        ),
        order_by=None,
    )
    tot_cost = sum(float(r.get("spend") or 0.0) for r in gspend)
    tot_conv = sum(float(r.get("conversions") or 0.0) for r in gspend)
    account_avg_cpa = (tot_cost / tot_conv) if tot_conv > 0 else None

    # Average ticket 30d from core_daily_reconciliation (if available)
    recon = (
        db.table("core_daily_reconciliation")
        .select("orders_count, net_merchandise_revenue_v2")
        .eq("client_id", client_uuid)
        .eq("channel_scope", "total")
        .gte("date", start_30d)
        .lte("date", end_30d)
        .execute()
    ).data or []
    tot_orders = sum(int(r.get("orders_count") or 0) for r in recon)
    tot_rev = sum(float(r.get("net_merchandise_revenue_v2") or 0.0) for r in recon)
    avg_ticket = (tot_rev / tot_orders) if tot_orders > 0 else None

    st_rows = paginate_query(
        lambda: (
            db.table("google_ads_search_terms")
            .select("source_type, campaign_id, campaign_name, ad_group_id, channel_type, search_term, term_status, impressions, clicks, cost, conversions, conversions_value")
            .eq("client_id", client_uuid)
            .gte("window_end", start_30d)
            .order("cost", desc=True)
        ),
        order_by=None,
    )
    st_res = evaluate_search_term_optimizations(
        st_rows,
        client_id=client_id,
        account_avg_cpa_30d=account_avg_cpa,
        avg_ticket_brl=avg_ticket,
        break_even_roas=break_even_roas,
    )

    meta_rows = paginate_query(
        lambda: (
            db.table("meta_ad_window_metrics")
            .select("snapshot_date, window_days, ad_id, ad_name, adset_name, campaign_name, impressions, reach, frequency, clicks, ctr, spend")
            .eq("client_id", client_uuid)
            .order("snapshot_date", desc=True)
        ),
        order_by=None,
    )
    meta_fatigue = evaluate_meta_creative_fatigue(meta_rows)

    return {
        "client_id": client_id,
        "search_terms_count": len(st_rows),
        "meta_window_rows_count": len(meta_rows),
        "search_terms": st_res,
        "meta_creative_fatigue": meta_fatigue,
    }
