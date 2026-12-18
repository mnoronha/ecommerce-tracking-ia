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
_PHYSICAL_STORE_TOKENS = ("loja-fisica", "loja fisica", "loja física", "store_visit", "store visit")
_LOCAL_WORD_RE = re.compile(r"\blocal\b", re.IGNORECASE)


def classify_campaign_scope(
    campaign_name: Optional[str] = None,
    *,
    campaign_id: Optional[str] = None,
    channel_sub_type: Optional[str] = None,
    goal_type: Optional[str] = None,
    manual_physical_campaigns: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Identify whether a campaign is 'Loja física' or 'Online' (name, goal/subtype, or manual config)."""
    cname = str(campaign_name or "").strip()
    cid = str(campaign_id or "").strip()
    low = cname.lower()
    sub = str(channel_sub_type or "").upper()
    goal = str(goal_type or "").upper()
    manual_set = {str(x).strip().lower() for x in (manual_physical_campaigns or []) if x}

    is_phys = (
        any(tok in low for tok in _PHYSICAL_STORE_TOKENS)
        or bool(_LOCAL_WORD_RE.search(cname))
        or "LOCAL" in sub
        or "STORE_VISIT" in sub
        or "LOCAL" in goal
        or "STORE_VISIT" in goal
        or (cname and low in manual_set)
        or (cid and cid.lower() in manual_set)
    )
    return {
        "is_physical_store": is_phys,
        "campaign_scope": "Loja física" if is_phys else "Online",
        "metric_focus": "visitas_e_acoes_locais" if is_phys else "roas_online",
    }


def _is_physical_store_campaign(campaign_name: Optional[str]) -> bool:
    return classify_campaign_scope(campaign_name)["is_physical_store"]


def split_google_campaign_summary(
    campaign_rows: list[dict[str, Any]],
    manual_physical_campaigns: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Separate online PURCHASE metrics from physical-store & fixed-1.0 conversion noise."""
    online_spend = 0.0
    online_purchases = 0.0
    online_revenue = 0.0
    local_spend = 0.0
    local_conversions = 0.0

    for r in campaign_rows:
        cname = str(r.get("campaign_name") or "")
        sp = float(r.get("spend") or 0.0)
        cv = float(r.get("conversions") or 0.0)
        val = float(r.get("revenue") if r.get("revenue") is not None else (r.get("conversion_value") or 0.0))
        cat = str(r.get("conversion_action_category") or "PURCHASE").upper()
        info = classify_campaign_scope(
            cname,
            campaign_id=r.get("campaign_id"),
            manual_physical_campaigns=manual_physical_campaigns,
        )
        if info["is_physical_store"]:
            local_spend += sp
            local_conversions += cv
        else:
            online_spend += sp
            if cat == "PURCHASE":
                online_purchases += cv
                if not (cv > 0 and abs(val - cv) < 1e-6):
                    online_revenue += val

    online_roas = round(online_revenue / online_spend, 2) if online_spend > 0 else 0.0
    return {
        "online_spend": round(online_spend, 2),
        "online_purchases": round(online_purchases, 2),
        "online_revenue": round(online_revenue, 2),
        "online_roas": online_roas,
        "local_spend": round(local_spend, 2),
        "local_conversions": round(local_conversions, 2),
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


def _strip_accents(value: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", str(value or "")) if unicodedata.category(c) != "Mn")


_IRRELEVANT_INTENT_RE = re.compile(
    r"\b("
    r"gratis|gratuito|gratuita|download|pdf|vaga|vagas|emprego|curriculo|trabalhe conosco|"
    r"telefone|whatsapp|sac|reclame aqui|usado|usada|segunda mao|olx|mercado livre|shopee|"
    r"replica|falsificado|pirata|como fazer|receita|bula|efeito colateral|login|entrar|cnpj"
    r")\b",
    re.IGNORECASE,
)


def classify_search_term(
    search_term: str,
    *,
    brand_patterns: list[re.Pattern[str]],
    catalog_tokens: Optional[set[str]] = None,
    competitor_terms: Optional[list[str]] = None,
) -> dict[str, Any]:
    """N-05: Classify a search term before recommending negative keyword addition.

    Classes:
      - `brand`: client's own brand -> NEVER negate (`negative_allowed=False`).
      - `irrelevant_intent`: clear non-buying/informational/used/replica intent -> HIGH priority negative.
      - `competitor`: matches known competitor from client memory -> optional negative (`review_competitor_negative`).
      - `product_match`: overlaps active catalog SKU/model/product tokens -> DO NOT auto-negate (`review_landing_or_bid`).
      - `generic_unconverted`: remaining generic terms -> MEDIUM priority negative with review.
    """
    raw = str(search_term or "").strip()
    norm = _strip_accents(raw).lower()

    if is_brand_term(raw, brand_patterns):
        return {
            "term_class": "brand",
            "negative_allowed": False,
            "priority": "BLOCKED",
            "reason": "termo_de_marca_propria",
        }

    if _IRRELEVANT_INTENT_RE.search(norm):
        return {
            "term_class": "irrelevant_intent",
            "negative_allowed": True,
            "priority": "HIGH",
            "reason": "intencao_nao_comercial_ou_irrelevante",
        }

    for comp in competitor_terms or []:
        c_norm = _strip_accents(str(comp or "")).lower().strip()
        if len(c_norm) >= 3 and re.search(rf"\b{re.escape(c_norm)}\b", norm):
            return {
                "term_class": "competitor",
                "negative_allowed": True,
                "priority": "MEDIUM",
                "reason": f"concorrente:{c_norm}",
            }

    if catalog_tokens:
        term_words = {w for w in re.findall(r"[a-z0-9]{3,}", norm)}
        matched = term_words.intersection(catalog_tokens)
        if matched:
            return {
                "term_class": "product_match",
                "negative_allowed": False,
                "priority": "REVIEW",
                "reason": f"casa_com_catalogo:{','.join(sorted(matched)[:3])}",
            }

    return {
        "term_class": "generic_unconverted",
        "negative_allowed": True,
        "priority": "MEDIUM",
        "reason": "generico_sem_conversao",
    }


def evaluate_search_term_optimizations(
    search_terms_rows: list[dict[str, Any]],
    *,
    client_id: str,
    account_avg_cpa_30d: Optional[float] = None,
    avg_ticket_brl: Optional[float] = None,
    break_even_roas: Optional[float] = None,
    extra_brand_terms: Optional[list[str]] = None,
    catalog_tokens: Optional[set[str]] = None,
    competitor_terms: Optional[list[str]] = None,
    min_winning_conversions: float = 2.0,
) -> dict[str, Any]:
    """Pure read-only evaluator for Google Ads search terms & PMax search categories.

    Returns:
      - `negative_terms`: `conversions == 0` and `cost >= 1.5 * ref_cpa`, classified via N-05
        (never brand terms; `product_match` routed to `review_terms` instead of blind negative).
      - `review_terms`: `product_match` terms with spend >= threshold (review landing/price/bid, do not blindly negate).
      - `winning_terms`: converting terms not yet added (`search_term_view` -> add keyword).
    """
    brand_patterns = _build_brand_patterns(client_id, extra_brand_terms)
    norm_catalog = {_strip_accents(str(t)).lower().strip() for t in (catalog_tokens or set()) if len(str(t).strip()) >= 3}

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
    review_terms: list[dict[str, Any]] = []
    winning_terms: list[dict[str, Any]] = []
    brand_excluded_from_negatives = 0
    class_counts: dict[str, int] = {}

    for item in agg.values():
        term = item["search_term"]
        cost = item["cost"]
        convs = item["conversions"]
        conv_val = item["conversions_value"]
        stype = item["source_type"]
        status = item["term_status"]

        # 1. Negative candidate (only search_term_view; classified before suggesting negative)
        if stype == "search_term_view" and convs == 0.0 and neg_threshold is not None and cost >= neg_threshold:
            cls = classify_search_term(
                term,
                brand_patterns=brand_patterns,
                catalog_tokens=norm_catalog,
                competitor_terms=competitor_terms,
            )
            tclass = cls["term_class"]
            class_counts[tclass] = class_counts.get(tclass, 0) + 1
            if tclass == "brand":
                brand_excluded_from_negatives += 1
            elif status not in ("EXCLUDED", "ADDED_EXCLUDED"):
                if not cls["negative_allowed"]:
                    review_terms.append({
                        **item,
                        "term_class": tclass,
                        "classification_reason": cls["reason"],
                        "priority": cls["priority"],
                        "ref_cpa_brl": ref_cpa,
                        "cpa_source": cpa_source,
                        "negative_threshold_brl": neg_threshold,
                        "action_type": "review_landing_or_bid",
                        "suggestion": (
                            f"NÃO negativar automaticamente '{term}' (casa com catálogo ativo; {cls['reason']}). "
                            f"Revisar página de destino, estoque, preço ou lance (R$ {cost:.2f} sem conversão)."
                        ),
                        "ads_write": False,
                    })
                else:
                    action_type = (
                        "review_competitor_negative" if tclass == "competitor" else "add_negative_keyword"
                    )
                    negative_terms.append({
                        **item,
                        "term_class": tclass,
                        "classification_reason": cls["reason"],
                        "priority": cls["priority"],
                        "ref_cpa_brl": ref_cpa,
                        "cpa_source": cpa_source,
                        "negative_threshold_brl": neg_threshold,
                        "action_type": action_type,
                        "suggestion": (
                            f"[{tclass}] Negativar termo '{term}' na campanha {item['campaign_name']} "
                            f"(R$ {cost:.2f} sem conversão; limiar 1,5× = R$ {neg_threshold:.2f})."
                        ),
                        "ads_write": False,
                    })

        # 2. Winning term candidate (Search only; PMax search themes moved to Phase 2 cross-campaign rule)
        if convs >= min_winning_conversions and stype == "search_term_view":
            roas = round(conv_val / cost, 2) if cost > 0 else None
            if break_even_roas is not None and roas is not None and roas < break_even_roas:
                continue
            if status not in ("ADDED", "EXCLUDED", "ADDED_EXCLUDED"):
                winning_terms.append({
                    **item,
                    "roas": roas,
                    "action_type": "add_search_keyword",
                    "suggestion": f"Adicionar '{term}' como palavra-chave (exata/frase) na campanha {item['campaign_name']}.",
                    "ads_write": False,
                })

    _prio_rank = {"HIGH": 0, "MEDIUM": 1, "REVIEW": 2}
    negative_terms.sort(key=lambda x: (_prio_rank.get(x.get("priority", "MEDIUM"), 1), -x["cost"], -x["clicks"], x["search_term"]))
    review_terms.sort(key=lambda x: (-x["cost"], -x["clicks"], x["search_term"]))
    winning_terms.sort(key=lambda x: (-x["conversions_value"], -x["conversions"], x["search_term"]))
    return {
        "ref_cpa_brl": ref_cpa,
        "cpa_source": cpa_source,
        "negative_threshold_brl": neg_threshold,
        "brand_excluded_from_negatives": brand_excluded_from_negatives,
        "classification_summary": class_counts,
        "negative_terms": negative_terms,
        "review_terms": review_terms,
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
    """Detect Meta creative fatigue from `meta_ad_window_metrics` comparing 7d vs 7d (>=7 days prior)."""
    if not window_rows:
        return []

    from datetime import date
    dates = sorted({str(r.get("snapshot_date") or "") for r in window_rows if r.get("snapshot_date")})
    if not dates:
        return []
    latest_date = dates[-1]
    latest_d = date.fromisoformat(latest_date[:10])
    prior_candidates = [d for d in dates[:-1] if (latest_d - date.fromisoformat(d[:10])).days >= 7]
    if not prior_candidates:
        return []
    prev_date = prior_candidates[-1]

    curr_7d: dict[str, dict[str, Any]] = {}
    prev_7d: dict[str, dict[str, Any]] = {}
    for r in window_rows:
        sdate = str(r.get("snapshot_date") or "")
        w = int(r.get("window_days") or 0)
        aid = str(r.get("ad_id") or "")
        if not aid or w != 7:
            continue
        if sdate == latest_date:
            curr_7d[aid] = r
        elif sdate == prev_date:
            prev_7d[aid] = r

    findings: list[dict[str, Any]] = []
    for aid, r7 in curr_7d.items():
        spend_7d = float(r7.get("spend") or 0.0)
        freq_7d = float(r7.get("frequency") or 0.0)
        ctr_7d = float(r7.get("ctr") or 0.0)
        if spend_7d < min_spend_7d or freq_7d < min_frequency_7d or ctr_7d <= 0:
            continue

        base = prev_7d.get(aid)
        base_label = f"7d ({prev_date})"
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


# ---------------------------------------------------------------------------
# Phase 2 Evaluators (Read-Only):
# (a) Commercial promotions (Liquidação de Janeiro)
# (b) Budget-lost impression share with good ROAS
# (c) Ad assets (RSA strength, PMax missing video/images) & sitelinks/extensions
# (d) PMax search themes (cross-campaign / uncovered volume, excl. loja física)
# ---------------------------------------------------------------------------

def evaluate_january_promotions_check(
    ads_promotions: list[dict[str, Any]],
    merchant_promotions: list[dict[str, Any]],
    *,
    today_date=None,
    lookahead_days: int = 30,
) -> dict[str, Any]:
    """(a) Check whether Merchant or Google Ads has an active promotion for the next commercial date."""
    from datetime import date, timedelta
    from .commercial_calendar import detect_commercial_events

    ref = today_date or date.today()
    upcoming = detect_commercial_events(ref, ref + timedelta(days=lookahead_days))
    # Focus on Liquidação de Janeiro when in window, otherwise next peak commercial event
    liq_events = [e for e in upcoming if e.get("id") == "liquidacao_janeiro"]
    peak_events = liq_events or [e for e in upcoming if e.get("impact") == "peak"] or upcoming
    next_event = peak_events[0] if peak_events else None

    active_ads = [p for p in (ads_promotions or []) if str(p.get("status") or "").upper() == "ENABLED"]
    active_merchant = [m for m in (merchant_promotions or []) if str(m.get("status") or "").upper() in ("ACTIVE", "ENABLED", "APPROVED", "")]
    has_promotion = bool(active_ads or active_merchant)

    finding = None
    if next_event and not has_promotion:
        ev_start = date.fromisoformat(str(next_event["start"])[:10])
        ev_end = date.fromisoformat(str(next_event["end"])[:10])
        finding = {
            "rule": "PROMO_MISSING_COMMERCIAL_DATE",
            "event_id": next_event.get("id"),
            "event_name": next_event.get("name"),
            "event_start": ev_start.isoformat(),
            "event_end": ev_end.isoformat(),
            "ads_promotions_count": len(active_ads),
            "merchant_promotions_count": len(active_merchant),
            "suggestion": (
                f"Cadastrar promoção no Google Merchant Center e recurso de promoção no Google Ads "
                f"para '{next_event.get('name')}' ({ev_start.strftime('%d/%m')}–{ev_end.strftime('%d/%m')})."
            ),
            "ads_write": False,
        }
    return {
        "next_commercial_event": (
            {
                "id": next_event.get("id"),
                "name": next_event.get("name"),
                "start": str(next_event.get("start") or "")[:10],
                "end": str(next_event.get("end") or "")[:10],
            }
            if next_event
            else None
        ),
        "has_active_promotion": has_promotion,
        "ads_promotions_count": len(active_ads),
        "merchant_promotions_count": len(active_merchant),
        "finding": finding,
    }


def evaluate_budget_lost_opportunities(
    campaign_rows: list[dict[str, Any]],
    *,
    break_even_roas: Optional[float] = None,
    min_lost_is: float = 0.15,
    min_spend_30d: float = 200.0,
    manual_physical_campaigns: Optional[list[str]] = None,
) -> list[dict[str, Any]]:
    """(b) Campaigns limited by budget: Online uses ROAS > break-even; Loja física uses local actions (never online ROAS)."""
    roas_floor = float(break_even_roas) if (break_even_roas is not None and break_even_roas > 0) else 2.0
    out: list[dict[str, Any]] = []
    for r in campaign_rows or []:
        cname = str(r.get("campaign_name") or "")
        cid = str(r.get("campaign_id") or "")
        scope_info = classify_campaign_scope(
            cname,
            campaign_id=cid,
            channel_sub_type=r.get("channel_sub_type"),
            goal_type=r.get("goal_type"),
            manual_physical_campaigns=manual_physical_campaigns,
        )
        is_phys = scope_info["is_physical_store"]
        spend = float(r.get("spend") or 0.0)
        roas = r.get("roas")
        lost_s = r.get("search_budget_lost_is")
        lost_c = r.get("content_budget_lost_is")
        lost_is = max(
            float(lost_s) if lost_s is not None else 0.0,
            float(lost_c) if lost_c is not None else 0.0,
        )
        if spend < min_spend_30d or lost_is < min_lost_is:
            continue

        if is_phys:
            local_actions = float(r.get("all_conversions") or r.get("conversions") or 0.0)
            if local_actions <= 0:
                continue
            cpa_local = round(spend / local_actions, 2)
            out.append({
                "campaign_id": cid,
                "campaign_name": cname,
                "channel_type": r.get("channel_type"),
                "campaign_scope": "Loja física",
                "metric_focus": "visitas_e_acoes_locais",
                "daily_budget_brl": r.get("daily_budget_brl"),
                "spend_30d": round(spend, 2),
                "local_actions_30d": round(local_actions, 2),
                "cost_per_local_action_brl": cpa_local,
                "roas_30d": None,
                "roas_floor": None,
                "budget_lost_is_pct": round(lost_is * 100.0, 1),
                "suggestion": (
                    f"[Loja física] Campanha '{cname}' perdeu {lost_is*100:.1f}% das impressões por orçamento "
                    f"com {local_actions:.0f} ações locais/visitas (R$ {cpa_local:.2f}/ação local). Avaliar aumento gradual de orçamento."
                ),
                "ads_write": False,
            })
        else:
            if roas is None or float(roas) <= roas_floor:
                continue
            # N-01: Evaluate by marginal ROAS (delta revenue / delta spend when spend grew >= R$ 50,
            # else conservative 70% diminishing-returns estimate from blended ROAS).
            marginal_roas: Optional[float] = None
            marginal_basis = "conservative_estimate_70pct"
            if r.get("marginal_roas") is not None:
                marginal_roas = round(float(r["marginal_roas"]), 2)
                marginal_basis = "provided"
            else:
                prev_spend = r.get("prev_spend")
                prev_rev = r.get("prev_revenue")
                curr_rev = r.get("revenue") if r.get("revenue") is not None else (spend * float(roas))
                if prev_spend is not None and prev_rev is not None:
                    delta_spend = spend - float(prev_spend)
                    if delta_spend >= 50.0:
                        delta_rev = float(curr_rev) - float(prev_rev)
                        marginal_roas = round(delta_rev / delta_spend, 2)
                        marginal_basis = "observed_delta"
                if marginal_roas is None:
                    marginal_roas = round(float(roas) * 0.70, 2)

            if marginal_roas <= roas_floor:
                continue

            out.append({
                "campaign_id": cid,
                "campaign_name": cname,
                "channel_type": r.get("channel_type"),
                "campaign_scope": "Online",
                "metric_focus": "roas_marginal_online",
                "daily_budget_brl": r.get("daily_budget_brl"),
                "spend_30d": round(spend, 2),
                "roas_30d": float(roas),
                "marginal_roas": marginal_roas,
                "marginal_roas_basis": marginal_basis,
                "roas_floor": round(roas_floor, 2),
                "budget_lost_is_pct": round(lost_is * 100.0, 1),
                "suggestion": (
                    f"Campanha '{cname}' perdeu {lost_is*100:.1f}% das impressões por orçamento "
                    f"com ROAS médio {float(roas):.2f}× e ROAS marginal {marginal_roas:.2f}× "
                    f"(acima do piso {roas_floor:.2f}×). Aumentar ~20%/semana acompanhando ROAS marginal."
                ),
                "ads_write": False,
            })
    out.sort(key=lambda x: (-x["budget_lost_is_pct"], -x["spend_30d"]))
    return out


def evaluate_broken_urls_and_gtin_conflicts(
    url_entries: list[dict[str, Any]],
    catalog_variants: list[dict[str, Any]],
    *,
    broken_urls: Optional[set[str]] = None,
) -> dict[str, Any]:
    """N-04: Consolidated monitor for broken ad/sitelink/offer URLs and swapped GTINs across variants."""
    broken_set = {str(u).strip() for u in (broken_urls or set()) if u}
    broken_findings: list[dict[str, Any]] = []
    seen_urls: set[tuple[str, str]] = set()
    for entry in url_entries or []:
        url = str(entry.get("url") or entry.get("final_url") or "").strip()
        if not url:
            continue
        status = entry.get("http_status")
        is_broken = (url in broken_set) or (isinstance(status, int) and status >= 400)
        if not is_broken:
            continue
        src = str(entry.get("source_type") or "sitelink")
        key = (src, url)
        if key in seen_urls:
            continue
        seen_urls.add(key)
        broken_findings.append({
            "source_type": src,
            "url": url,
            "http_status": status,
            "label": entry.get("label") or entry.get("link_text") or entry.get("campaign_name"),
            "campaign_name": entry.get("campaign_name"),
            "severity": "HIGH",
            "ads_write": False,
        })

    # Swapped / duplicate GTINs across distinct active variants/sizes/SKUs
    by_gtin: dict[str, list[dict[str, Any]]] = {}
    for v in catalog_variants or []:
        if v.get("is_active") is False:
            continue
        gtin = re.sub(r"\D+", "", str(v.get("gtin") or ""))
        if len(gtin) < 8:
            continue
        by_gtin.setdefault(gtin, []).append(v)

    gtin_conflicts: list[dict[str, Any]] = []
    for gtin, rows in by_gtin.items():
        distinct_ids = {
            str(r.get("variant_id") or r.get("sku") or r.get("id") or i)
            for i, r in enumerate(rows)
        }
        if len(distinct_ids) <= 1:
            continue
        skus = sorted({str(r.get("sku")) for r in rows if r.get("sku")})
        titles = sorted({str(r.get("title") or r.get("product_title") or "") for r in rows if (r.get("title") or r.get("product_title"))})
        gtin_conflicts.append({
            "gtin": gtin,
            "variants_count": len(distinct_ids),
            "skus": skus[:10],
            "titles": titles[:5],
            "severity": "HIGH" if len(distinct_ids) >= 3 else "MEDIUM",
            "ads_write": False,
        })
    gtin_conflicts.sort(key=lambda x: (-x["variants_count"], x["gtin"]))

    return {
        "broken_urls_count": len(broken_findings),
        "gtin_conflicts_count": len(gtin_conflicts),
        "broken_urls": broken_findings,
        "gtin_conflicts": gtin_conflicts,
    }


def evaluate_ad_assets_and_sitelinks(
    assets_data: dict[str, list[dict[str, Any]]],
    *,
    broken_urls: Optional[set[str]] = None,
    active_campaign_names: Optional[dict[str, str]] = None,
    campaign_channel_types: Optional[dict[str, str]] = None,
    manual_physical_campaigns: Optional[list[str]] = None,
) -> dict[str, list[dict[str, Any]]]:
    """(c) Audit RSA strength, PMax asset group completeness, and extensions/sitelinks (tagging Loja física)."""
    broken = {str(u).strip() for u in (broken_urls or set()) if u}

    def _scope(cname: Optional[str], cid: Optional[str] = None) -> dict[str, Any]:
        return classify_campaign_scope(cname, campaign_id=cid, manual_physical_campaigns=manual_physical_campaigns)

    weak_rsa: list[dict[str, Any]] = []
    for ad in (assets_data or {}).get("rsa_ads") or []:
        sc = _scope(ad.get("campaign_name"), ad.get("campaign_id"))
        strength = str(ad.get("ad_strength") or "").upper()
        if strength in ("POOR", "AVERAGE"):
            prefix = "[Loja física] " if sc["is_physical_store"] else ""
            weak_rsa.append({
                **ad,
                "campaign_scope": sc["campaign_scope"],
                "suggestion": f"{prefix}Melhorar força do RSA ({strength}) no grupo '{ad.get('ad_group_name')}' adicionando títulos e descrições distintos.",
                "ads_write": False,
            })

    incomplete_pmax: list[dict[str, Any]] = []
    for ag in (assets_data or {}).get("pmax_asset_groups") or []:
        sc = _scope(ag.get("campaign_name"), ag.get("campaign_id"))
        counts = ag.get("counts") or {}
        videos = int(counts.get("YOUTUBE_VIDEO") or 0)
        images = (
            int(counts.get("MARKETING_IMAGE") or 0)
            + int(counts.get("SQUARE_MARKETING_IMAGE") or 0)
            + int(counts.get("PORTRAIT_MARKETING_IMAGE") or 0)
        )
        headlines = int(counts.get("HEADLINE") or 0) + int(counts.get("LONG_HEADLINE") or 0)
        gaps: list[str] = []
        if videos == 0:
            gaps.append("sem vídeo (YouTube)")
        if images < 3:
            gaps.append(f"poucas imagens ({images})")
        if headlines < 5:
            gaps.append(f"poucos títulos ({headlines})")
        if gaps:
            prefix = "[Loja física] " if sc["is_physical_store"] else ""
            incomplete_pmax.append({
                **ag,
                "campaign_scope": sc["campaign_scope"],
                "gaps": gaps,
                "suggestion": f"{prefix}Completar grupo PMax '{ag.get('asset_group_name')}' ({ag.get('campaign_name')}): {', '.join(gaps)}.",
                "ads_write": False,
            })

    ext_by_camp: dict[str, set[str]] = {}
    broken_sitelinks: list[dict[str, Any]] = []
    for ext in (assets_data or {}).get("campaign_extensions") or []:
        cid = str(ext.get("campaign_id") or "")
        cname = str(ext.get("campaign_name") or "")
        sc = _scope(cname, cid)
        ft = str(ext.get("field_type") or "")
        ext_by_camp.setdefault(cid, set()).add(ft)
        if ft == "SITELINK":
            for u in ext.get("final_urls") or []:
                if str(u).strip() in broken:
                    prefix = "[Loja física] " if sc["is_physical_store"] else ""
                    broken_sitelinks.append({
                        **ext,
                        "campaign_scope": sc["campaign_scope"],
                        "broken_url": u,
                        "suggestion": f"{prefix}Corrigir/pausar sitelink '{ext.get('link_text')}' na campanha '{cname}' (URL quebrada: {u}).",
                        "ads_write": False,
                    })

    missing_extensions: list[dict[str, Any]] = []
    ch_map = campaign_channel_types or {}
    for cid, cname in (active_campaign_names or {}).items():
        sc = _scope(cname, cid)
        ctype = str(ch_map.get(cid) or "").upper()
        clow = str(cname or "").lower()
        if ctype in ("SHOPPING", "DEMAND_GEN") or "demand gen" in clow or "shopping" in clow:
            continue
        present = ext_by_camp.get(cid, set())
        missing = [t for t in ("SITELINK", "CALLOUT", "STRUCTURED_SNIPPET") if t not in present]
        if missing:
            prefix = "[Loja física] " if sc["is_physical_store"] else ""
            missing_extensions.append({
                "campaign_id": cid,
                "campaign_name": cname,
                "campaign_scope": sc["campaign_scope"],
                "channel_type": ctype or None,
                "missing_types": missing,
                "suggestion": f"{prefix}Adicionar extensões ausentes ({', '.join(missing)}) na campanha '{cname}'.",
                "ads_write": False,
            })

    return {
        "weak_rsa": weak_rsa,
        "incomplete_pmax_groups": incomplete_pmax,
        "broken_sitelinks": broken_sitelinks,
        "missing_extensions": missing_extensions,
    }


def evaluate_pmax_cross_campaign_themes(
    search_terms_rows: list[dict[str, Any]],
    asset_group_themes: list[dict[str, Any]],
    *,
    min_conversions: float = 2.0,
    manual_physical_campaigns: Optional[list[str]] = None,
) -> list[dict[str, Any]]:
    """(d) Suggest PMax search themes when a term converts outside a group covering it (tagging Loja física with local metric)."""
    themes_by_camp: dict[str, set[str]] = {}
    all_covered_themes: set[str] = set()
    for t in asset_group_themes or []:
        txt = str(t.get("search_theme") or "").strip().lower()
        cid = str(t.get("campaign_id") or "")
        if txt:
            themes_by_camp.setdefault(cid, set()).add(txt)
            all_covered_themes.add(txt)

    dedup: dict[tuple[str, str], dict[str, Any]] = {}
    for r in search_terms_rows or []:
        cname = str(r.get("campaign_name") or "")
        cid = str(r.get("campaign_id") or "")
        if str(r.get("source_type") or "") != "pmax_category":
            continue
        term = str(r.get("search_term") or "").strip()
        convs = float(r.get("conversions") or 0.0)
        if not term or convs < min_conversions:
            continue
        t_low = term.lower()
        if t_low in themes_by_camp.get(cid, set()):
            continue
        sc = classify_campaign_scope(cname, campaign_id=cid, manual_physical_campaigns=manual_physical_campaigns)
        key = (cid, t_low)
        prev = dedup.get(key)
        val = round(float(r.get("conversions_value") or 0.0), 2)
        if prev is None or convs > prev["conversions"]:
            reason = (
                "converteu em outra campanha/grupo diferente do que já tem esse tema cadastrado"
                if t_low in all_covered_themes
                else "converteu sem estar cadastrado como search_theme em nenhum grupo de recursos"
            )
            prefix = "[Loja física] " if sc["is_physical_store"] else ""
            dedup[key] = {
                "campaign_id": cid,
                "campaign_name": cname,
                "campaign_scope": sc["campaign_scope"],
                "metric_focus": sc["metric_focus"],
                "search_term": term,
                "conversions": convs,
                "conversions_value": None if sc["is_physical_store"] else val,
                "reason": reason,
                "suggestion": f"{prefix}Avaliar inclusão de '{term}' como search theme no grupo dedicado ({reason}).",
                "ads_write": False,
            }
    out = list(dedup.values())
    out.sort(key=lambda x: (-(x["conversions_value"] or 0.0), -x["conversions"], x["search_term"]))
    return out


def load_phase2_preview(
    client_uuid: str,
    client_id: str,
    *,
    sb=None,
) -> dict[str, Any]:
    """Read-only Phase 2 audit preview (a: Jan promotions, b: Budget Lost IS, c: Assets/Sitelinks, d: PMax Search Themes)."""
    from datetime import datetime, timedelta, timezone
    from ..services.crypto import decrypt_secret
    from ..services.google_ads import (
        fetch_ad_assets_and_sitelinks,
        fetch_campaign_budget_lost_is,
        fetch_pmax_search_themes,
        fetch_promotion_assets,
    )

    db = sb or get_supabase()
    crow = (
        db.table("clients")
        .select("google_ads_customer_id, google_ads_refresh_token")
        .eq("id", client_uuid)
        .limit(1)
        .execute()
    ).data or []
    if not crow:
        return {"error": "client_not_found"}

    g_cid = str(crow[0].get("google_ads_customer_id") or "")
    rtok = decrypt_secret(str(crow[0].get("google_ads_refresh_token") or ""))
    truth_row = (
        db.table("core_client_truth")
        .select("client_truth")
        .eq("client_id", client_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    ).data or []
    truth_dict = truth_row[0].get("client_truth") if truth_row else None
    break_even_roas = get_client_economics(truth_dict).get("break_even_roas")
    manual_phys = list((truth_dict or {}).get("physical_store_campaigns") or [])

    today = datetime.now(timezone.utc).date()
    start_30d = (today - timedelta(days=30)).isoformat()
    end_30d = (today - timedelta(days=1)).isoformat()

    ads_promos = fetch_promotion_assets(g_cid, rtok) if (g_cid and rtok) else []
    promo_check = evaluate_january_promotions_check(ads_promos, [], today_date=today)

    camp_rows = fetch_campaign_budget_lost_is(g_cid, rtok, start_30d, end_30d) if (g_cid and rtok) else []
    budget_opps = evaluate_budget_lost_opportunities(
        camp_rows,
        break_even_roas=break_even_roas,
        manual_physical_campaigns=manual_phys,
    )

    assets_data = fetch_ad_assets_and_sitelinks(g_cid, rtok) if (g_cid and rtok) else {}
    active_camps = {
        str(c["campaign_id"]): str(c["campaign_name"])
        for c in camp_rows
        if c.get("campaign_id") and c.get("campaign_name")
    }
    camp_channels = {
        str(c["campaign_id"]): str(c.get("channel_type") or "")
        for c in camp_rows
        if c.get("campaign_id")
    }
    # Probe sitelink URLs read-only (HEAD/GET) for HTTP >= 400
    broken_urls: set[str] = set()
    try:
        import httpx
        checked: set[str] = set()
        for ext in assets_data.get("campaign_extensions") or []:
            if ext.get("field_type") == "SITELINK":
                for u in ext.get("final_urls") or []:
                    u_str = str(u).strip()
                    if not u_str or u_str in checked or len(checked) >= 25:
                        continue
                    checked.add(u_str)
                    try:
                        resp = httpx.get(u_str, follow_redirects=True, timeout=8.0)
                        if resp.status_code >= 400:
                            broken_urls.add(u_str)
                    except Exception:
                        broken_urls.add(u_str)
    except Exception:
        pass
    assets_audit = evaluate_ad_assets_and_sitelinks(
        assets_data,
        broken_urls=broken_urls,
        active_campaign_names=active_camps,
        campaign_channel_types=camp_channels,
        manual_physical_campaigns=manual_phys,
    )

    pmax_themes = fetch_pmax_search_themes(g_cid, rtok) if (g_cid and rtok) else []
    st_rows = paginate_query(
        lambda: (
            db.table("google_ads_search_terms")
            .select("source_type, campaign_id, campaign_name, search_term, conversions, conversions_value")
            .eq("client_id", client_uuid)
            .gte("window_end", start_30d)
            .order("conversions_value", desc=True)
        ),
        order_by=None,
    )
    cross_themes = evaluate_pmax_cross_campaign_themes(
        st_rows,
        pmax_themes,
        manual_physical_campaigns=manual_phys,
    )

    return {
        "client_id": client_id,
        "physical_store_campaigns_detected": [
            {
                "campaign_id": c.get("campaign_id"),
                "campaign_name": c.get("campaign_name"),
                **classify_campaign_scope(
                    c.get("campaign_name"),
                    campaign_id=c.get("campaign_id"),
                    channel_sub_type=c.get("channel_sub_type"),
                    manual_physical_campaigns=manual_phys,
                ),
            }
            for c in camp_rows
            if classify_campaign_scope(
                c.get("campaign_name"),
                campaign_id=c.get("campaign_id"),
                channel_sub_type=c.get("channel_sub_type"),
                manual_physical_campaigns=manual_phys,
            )["is_physical_store"]
        ],
        "a_promotions": promo_check,
        "b_budget_lost": budget_opps,
        "c_assets_and_sitelinks": assets_audit,
        "d_pmax_themes_collected_count": len(pmax_themes),
        "d_pmax_cross_themes": cross_themes,
    }


def promote_phase2_to_action_queue(
    client_uuid: str,
    client_id: str,
    *,
    sb=None,
) -> dict[str, Any]:
    """Promote Phase 2 Google Ads optimization findings (a, b, c — never d) to `internal_action_queue`."""
    db = sb or get_supabase()
    truth_row = (
        db.table("core_client_truth")
        .select("client_truth")
        .eq("client_id", client_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    ).data or []
    truth_dict = truth_row[0].get("client_truth") if truth_row else {}
    if isinstance(truth_dict, dict) and truth_dict.get("media_optimizations_enabled") is False:
        return {"client_id": client_id, "promoted_count": 0, "skipped_reason": "media_optimizations_disabled", "action_keys": []}

    preview = load_phase2_preview(client_uuid, client_id, sb=db)
    if preview.get("error"):
        return preview

    existing_rows = paginate_query(
        lambda: (
            db.table("internal_action_queue")
            .select("action_key, state")
            .eq("client_id", client_uuid)
            .eq("subject_type", "google_ads_optimization")
            .order("action_key")
        ),
        order_by=None,
    )
    existing_state = {str(r["action_key"]): str(r.get("state") or "PENDING_REVIEW") for r in existing_rows}

    upserts: list[dict[str, Any]] = []
    client_label = "LK" if client_id == "lk-sneakers" else client_id.upper()

    # (b) Budget lost on high-ROAS campaigns
    b_list = preview.get("b_budget_lost") or []
    if b_list:
        akey = "ads_opt:budget_lost"
        upserts.append({
            "client_id": client_uuid,
            "action_key": akey,
            "subject_type": "google_ads_optimization",
            "subject_id": "budget_lost",
            "state": existing_state.get(akey, "PENDING_REVIEW"),
            "evidence": {
                "rule_code": "ADS_BUDGET_LOST",
                "title": "Aumentar orçamento das campanhas limitadas com ROAS alto",
                "recommendation": "Aumentar ~20% por semana, acompanhar ROAS e parcela perdida; medir em 14/30 dias.",
                "owner": f"NoroLabs (alinhar verba com a {client_label})",
                "severity": "HIGH",
                "campaigns": b_list,
                "ads_write": False,
            },
        })

    # (c) Broken sitelinks
    c_data = preview.get("c_assets_and_sitelinks") or {}
    broken = c_data.get("broken_sitelinks") or []
    if broken:
        akey = "ads_opt:broken_sitelinks"
        sl_summary = "; ".join(
            f"'{s.get('link_text')}' → {s.get('broken_url')}"
            for s in broken[:3]
        )
        upserts.append({
            "client_id": client_uuid,
            "action_key": akey,
            "subject_type": "google_ads_optimization",
            "subject_id": "broken_sitelinks",
            "state": existing_state.get(akey, "PENDING_REVIEW"),
            "evidence": {
                "rule_code": "ADS_BROKEN_SITELINK",
                "title": "Corrigir sitelink quebrado imediatamente",
                "recommendation": f"Corrigir URL e texto do(s) sitelink(s) com erro: {sl_summary}.",
                "owner": "NoroLabs",
                "severity": "HIGH",
                "sitelinks": broken,
                "ads_write": False,
            },
        })

    # (c) Missing extensions (excluding SHOPPING and DEMAND_GEN)
    missing_ext = c_data.get("missing_extensions") or []
    if missing_ext:
        akey = "ads_opt:missing_extensions"
        upserts.append({
            "client_id": client_uuid,
            "action_key": akey,
            "subject_type": "google_ads_optimization",
            "subject_id": "missing_extensions",
            "state": existing_state.get(akey, "PENDING_REVIEW"),
            "evidence": {
                "rule_code": "ADS_MISSING_EXTENSION",
                "title": "Adicionar extensões ausentes nas campanhas",
                "recommendation": "Adicionar sitelinks, frases de destaque (callout) e snippets estruturados nas campanhas Search/PMax elegíveis.",
                "owner": "NoroLabs",
                "severity": "MEDIUM",
                "campaigns": missing_ext,
                "ads_write": False,
            },
        })

    # (a) January liquidation promotion question
    promo = (preview.get("a_promotions") or {}).get("finding")
    if promo:
        akey = "ads_opt:january_promotion"
        upserts.append({
            "client_id": client_uuid,
            "action_key": akey,
            "subject_type": "google_ads_optimization",
            "subject_id": "january_promotion",
            "state": existing_state.get(akey, "PENDING_REVIEW"),
            "evidence": {
                "rule_code": "ADS_JANUARY_PROMO",
                "title": f"A {client_label} fará promoção na liquidação de janeiro? Se sim, cadastrar promoção no Merchant/Google Ads até 05/01",
                "recommendation": f"Confirmar com a {client_label} e, se positivo, cadastrar promoção no Google Merchant Center e recurso de promoção no Google Ads até 05/01.",
                "owner": client_label,
                "severity": "MEDIUM",
                "event": promo,
                "ads_write": False,
            },
        })

    if upserts:
        db.table("internal_action_queue").upsert(upserts, on_conflict="client_id,action_key").execute()

    return {
        "client_id": client_id,
        "promoted_count": len(upserts),
        "action_keys": [u["action_key"] for u in upserts],
    }


# ── Phase 3: Filtered Google Ads Recommendations (read-only) ──────────────────

_DISCARDED_GOOGLE_REC_TYPES: dict[str, str] = {
    "CAMPAIGN_BUDGET": "Aumento de orçamento sem evidência de ROAS/equilíbrio (já avaliado pelo motor próprio).",
    "FORECASTING_CAMPAIGN_BUDGET": "Projeção de aumento de orçamento descartada.",
    "MARGINAL_ROI_CAMPAIGN_BUDGET": "Sugestão automática de orçamento descartada.",
    "MOVE_UNUSED_BUDGET": "Realocação automática de orçamento descartada.",
    "MAXIMIZE_CLICKS_OPT_IN": "Estratégia de lances focada em cliques sem controle de retorno.",
    "MAXIMIZE_CONVERSIONS_OPT_IN": "Troca automática de estratégia de lances sem validação humana.",
    "TARGET_CPA_OPT_IN": "Alteração automática de lance descartada.",
    "SET_TARGET_CPA": "Alteração automática de CPA-alvo descartada.",
    "TARGET_ROAS_OPT_IN": "Alteração automática de lance descartada.",
    "FORECASTING_SET_TARGET_ROAS": "Alteração automática de ROAS-alvo descartada.",
    "ENHANCED_CPC_OPT_IN": "Alteração automática de lance descartada.",
    "USE_BROAD_MATCH_KEYWORD": "Expansão para correspondência ampla aumenta desperdício.",
    "KEYWORD_MATCH_TYPE": "Expansão de correspondência de palavras-chave descartada.",
    "DISPLAY_EXPANSION_OPT_IN": "Expansão automática para Rede de Display descartada.",
    "SEARCH_PARTNERS_OPT_IN": "Expansão automática para Parceiros de Pesquisa descartada.",
    "UPGRADE_LOCAL_CAMPAIGN_TO_PERFORMANCE_MAX": "Migração automática de campanha descartada.",
    "OPTIMIZE_AD_ROTATION": "Ajuste automático de rotação sem evidência.",
}

_KEPT_GOOGLE_REC_LABELS: dict[str, str] = {
    "RESPONSIVE_SEARCH_AD_IMPROVE_AD_STRENGTH": "Melhorar força do anúncio responsivo de pesquisa",
    "IMPROVE_PERFORMANCE_MAX_AD_STRENGTH": "Melhorar força dos recursos da campanha PMax",
    "IMPROVE_DEMAND_GEN_AD_STRENGTH": "Melhorar força dos anúncios Demand Gen",
    "RESPONSIVE_SEARCH_AD_ASSET": "Completar recursos de anúncio responsivo de pesquisa",
    "RESPONSIVE_SEARCH_AD": "Adicionar anúncio responsivo de pesquisa",
    "TEXT_AD": "Atualizar anúncio de texto",
    "SITELINK_ASSET": "Adicionar sitelinks recomendados",
    "SITELINK_EXTENSION": "Adicionar extensões de sitelink",
    "CALLOUT_ASSET": "Adicionar frases de destaque (callout)",
    "CALLOUT_EXTENSION": "Adicionar extensões de destaque",
    "STRUCTURED_SNIPPET_ASSET": "Adicionar snippets estruturados",
    "SHOPPING_ADD_GTIN": "Corrigir GTIN ausente no feed Shopping",
    "SHOPPING_ADD_COLOR": "Adicionar atributo de cor no feed Shopping",
    "SHOPPING_ADD_GENDER": "Adicionar atributo de gênero no feed Shopping",
    "SHOPPING_ADD_SIZE": "Adicionar atributo de tamanho no feed Shopping",
    "SHOPPING_ADD_AGE_GROUP": "Adicionar faixa etária no feed Shopping",
    "SHOPPING_FIX_DISAPPROVED_PRODUCTS": "Corrigir produtos reprovados no Merchant",
    "SHOPPING_FIX_SUSPENDED_MERCHANT_CENTER_ACCOUNT": "Resolver suspensão de conta Merchant",
    "ENHANCED_CONVERSIONS": "Revisar conversões otimizadas",
    "FIX_CONVERSION_TRACKING": "Corrigir rastreamento de conversões",
}


def filter_google_recommendations_phase3(
    raw_recommendations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Filter raw Google Ads recommendations, discarding spend/bidding bloat without evidence."""
    kept: list[dict[str, Any]] = []
    discarded: list[dict[str, Any]] = []
    for rec in raw_recommendations:
        if rec.get("dismissed") is True:
            continue
        rtype = str(rec.get("type") or "UNKNOWN").upper()
        if rtype in _DISCARDED_GOOGLE_REC_TYPES:
            discarded.append({
                "type": rtype,
                "campaign": rec.get("campaign"),
                "reason": _DISCARDED_GOOGLE_REC_TYPES[rtype],
            })
            continue
        if rtype not in _KEPT_GOOGLE_REC_LABELS:
            discarded.append({
                "type": rtype,
                "campaign": rec.get("campaign"),
                "reason": "Tipo não homologado para promoção automática; mantido fora da fila.",
            })
            continue
        kept.append({
            "resource_name": rec.get("resource_name"),
            "type": rtype,
            "label": _KEPT_GOOGLE_REC_LABELS[rtype],
            "campaign": rec.get("campaign"),
            "impact": rec.get("impact") or {},
            "ads_write": False,
        })
    return {
        "kept": kept,
        "discarded": discarded,
        "kept_count": len(kept),
        "discarded_count": len(discarded),
        "ads_write": False,
    }


def collect_and_evaluate_phase3(
    client_uuid: str,
    client_id: str,
    *,
    sb=None,
) -> dict[str, Any]:
    """Read-only collection and filtering of Google Ads recommendations (Phase 3)."""
    from ..config import settings
    from ..services.crypto import decrypt_secret
    from google.ads.googleads.client import GoogleAdsClient

    db = sb or get_supabase()
    crow = (
        db.table("clients")
        .select("google_ads_customer_id, google_ads_refresh_token, google_ads_login_customer_id")
        .eq("id", client_uuid)
        .limit(1)
        .execute()
    ).data or []
    if not crow or not crow[0].get("google_ads_customer_id") or not crow[0].get("google_ads_refresh_token"):
        return {"client_id": client_id, "error": "google_ads_not_connected", "kept": [], "discarded": [], "kept_count": 0, "discarded_count": 0}

    cfg = {
        "developer_token": settings.GOOGLE_ADS_DEVELOPER_TOKEN,
        "client_id": settings.GOOGLE_ADS_OAUTH_CLIENT_ID,
        "client_secret": settings.GOOGLE_ADS_OAUTH_CLIENT_SECRET,
        "refresh_token": decrypt_secret(str(crow[0]["google_ads_refresh_token"])),
        "use_proto_plus": True,
    }
    login_cid = crow[0].get("google_ads_login_customer_id") or settings.GOOGLE_ADS_MANAGER_ID
    if login_cid:
        cfg["login_customer_id"] = str(login_cid).replace("-", "")
    ga = GoogleAdsClient.load_from_dict(cfg).get_service("GoogleAdsService")
    cust = str(crow[0]["google_ads_customer_id"]).replace("-", "")

    q = (
        "SELECT recommendation.resource_name, recommendation.type, "
        "recommendation.campaign, recommendation.dismissed "
        "FROM recommendation WHERE recommendation.dismissed = FALSE"
    )
    raw: list[dict[str, Any]] = []
    for row in ga.search(customer_id=cust, query=q):
        rec = row.recommendation
        raw.append({
            "resource_name": rec.resource_name,
            "type": rec.type_.name,
            "campaign": rec.campaign or None,
            "dismissed": bool(rec.dismissed),
        })
    filtered = filter_google_recommendations_phase3(raw)
    return {"client_id": client_id, "raw_count": len(raw), **filtered}


def promote_phase3_to_action_queue(
    client_uuid: str,
    client_id: str,
    phase3_result: dict[str, Any],
    *,
    sb=None,
) -> dict[str, Any]:
    """Promote filtered Phase 3 Google recommendations into `internal_action_queue` (zero Ads writes)."""
    kept = phase3_result.get("kept") or []
    if not kept:
        return {"client_id": client_id, "promoted_count": 0, "action_keys": []}

    db = sb or get_supabase()
    akey = "ads_opt:google_recommendations"
    existing = (
        db.table("internal_action_queue")
        .select("state")
        .eq("client_id", client_uuid)
        .eq("action_key", akey)
        .limit(1)
        .execute()
    ).data or []
    state = existing[0].get("state") if existing else "PENDING_REVIEW"

    by_type: dict[str, int] = {}
    for item in kept:
        lbl = str(item.get("label") or item.get("type") or "")
        by_type[lbl] = by_type.get(lbl, 0) + 1
    summary = "; ".join(f"{lbl} ({cnt})" for lbl, cnt in by_type.items())

    row = {
        "client_id": client_uuid,
        "action_key": akey,
        "subject_type": "google_ads_optimization",
        "subject_id": "google_recommendations",
        "state": state or "PENDING_REVIEW",
        "evidence": {
            "rule_code": "ADS_GOOGLE_RECOMMENDATION",
            "title": "Revisar recomendações filtradas do Google Ads",
            "recommendation": f"Aplicar somente após validação humana: {summary}.",
            "owner": "NoroLabs",
            "severity": "MEDIUM",
            "recommendations": kept,
            "discarded_count": int(phase3_result.get("discarded_count") or 0),
            "ads_write": False,
        },
    }
    db.table("internal_action_queue").upsert([row], on_conflict="client_id,action_key").execute()
    return {"client_id": client_id, "promoted_count": 1, "action_keys": [akey]}
