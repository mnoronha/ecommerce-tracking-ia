"""
Google Ads Dashboard endpoint.

GET /google-ads/{pixel_id}/overview?days=30

Usa dados server-side (pedidos + match_type do Google) — sem chamada
live à Google Ads API. Foca em:
  - Receita atribuída a tráfego Google (utm_source=google/cpc)
  - Cobertura de conversão: gclid vs enhanced vs sem match
  - Breakdown por campanha UTM
  - Série diária
  - Funil de eventos
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException

from ..database import get_supabase, paginate_query

logger = logging.getLogger(__name__)
router = APIRouter()

_GOOGLE_SOURCES = {"google", "cpc", "paid_search", "ppc", "adwords"}
_GOOGLE_MEDIUMS = {"cpc", "paid_search", "ppc", "google"}


def _is_google(source: Optional[str], medium: Optional[str]) -> bool:
    s = (source or "").lower()
    m = (medium or "").lower()
    return "google" in s or s in _GOOGLE_SOURCES or m in _GOOGLE_MEDIUMS


def _delta(curr: float | None, prev: float | None) -> float | None:
    if curr is None or prev is None or prev == 0:
        return None
    return round((curr - prev) / prev * 100, 1)


@router.get(
    "/google-ads/{pixel_id}/overview",
    summary="Dashboard Google Ads — dados server-side (pedidos + match_type)",
    tags=["google_ads"],
)
def google_overview(
    pixel_id: str,
    days: int = 30,
    start: str | None = None,
    end:   str | None = None,
):
    """
    Retorna:
    - KPIs: compras, receita, cobertura gclid/enhanced, CPA estimado
    - % Δ vs período anterior
    - Série diária
    - Breakdown por campanha UTM
    - Match type (gclid / gbraid / enhanced_only)
    - Funil de eventos
    - Produtos por campanha (via order_items)
    """
    sb = get_supabase()

    creds = (
        sb.table("clients")
        .select("id, google_ads_customer_id, google_ads_conversion_action_id, "
                "google_ads_refresh_token, google_ads_login_customer_id, tracking_enabled")
        .eq("pixel_id", pixel_id)
        .eq("is_active", True)
        .limit(1)
        .execute()
    )
    if not (creds and creds.data):
        raise HTTPException(status_code=404, detail="Client not found or inactive")
    from ..services import crypto
    c         = crypto.decrypt_client_secrets(creds.data[0])
    client_id = c["id"]
    has_creds = bool(c.get("google_ads_customer_id"))

    if start and end:
        d_start = datetime.fromisoformat(start).date()
        d_end   = datetime.fromisoformat(end).date()
        days    = max(1, (d_end - d_start).days + 1)
    else:
        today   = datetime.now(timezone.utc).date()
        d_end   = today
        d_start = today - timedelta(days=days - 1)
    d_prev_end   = d_start - timedelta(days=1)
    d_prev_start = d_prev_end - timedelta(days=days - 1)

    def _fetch_orders(d_from, d_to):
        return paginate_query(
            lambda: (
                sb.table("orders")
                .select(
                    "id, total_price, created_at, utm_source, utm_medium, utm_campaign, "
                    "google_sent, google_match_type, google_last_error, platform_source"
                )
                .eq("client_id", client_id)
                .eq("financial_status", "paid")
                .gt("total_price", 0)
                .gte("created_at", f"{d_from}T00:00:00+00:00")
                .lte("created_at", f"{d_to}T23:59:59+00:00")
            )
        )

    curr_orders = _fetch_orders(d_start, d_end)
    prev_orders = _fetch_orders(d_prev_start, d_prev_end)

    # ── Ad spend (Google) — tabela ad_spend (sync diário, account-level) ─────
    def _fetch_spend(d_from, d_to):
        return (
            sb.table("ad_spend")
            .select("date, spend, impressions, clicks, conversions, conversion_value")
            .eq("client_id", client_id)
            .eq("channel", "google_ads")
            .gte("date", str(d_from))
            .lte("date", str(d_to))
            .execute()
        ).data or []

    curr_spend_rows = _fetch_spend(d_start, d_end)
    prev_spend_rows = _fetch_spend(d_prev_start, d_prev_end)
    curr_spend      = round(sum(float(r.get("spend") or 0)            for r in curr_spend_rows), 2)
    prev_spend      = round(sum(float(r.get("spend") or 0)            for r in prev_spend_rows), 2)
    curr_impr       = sum(int(r.get("impressions") or 0)              for r in curr_spend_rows)
    curr_clicks     = sum(int(r.get("clicks") or 0)                   for r in curr_spend_rows)
    curr_conv       = round(sum(float(r.get("conversions") or 0)      for r in curr_spend_rows), 2)
    prev_conv       = round(sum(float(r.get("conversions") or 0)      for r in prev_spend_rows), 2)
    curr_conv_value = round(sum(float(r.get("conversion_value") or 0) for r in curr_spend_rows), 2)
    prev_conv_value = round(sum(float(r.get("conversion_value") or 0) for r in prev_spend_rows), 2)
    has_spend       = len(curr_spend_rows) > 0
    # Clientes com tracking nativo (tracking_enabled=false) não usam nosso CAPI.
    # Para eles, a Google Ads API (ad_spend) é a fonte primária de conversões.
    use_api_primary = not c.get("tracking_enabled", True)
    spend_by_day: dict = {}
    for r in curr_spend_rows:
        spend_by_day[str(r["date"])[:10]] = float(r.get("spend") or 0)

    # Partition: Google-attributed vs all conversions sent to Google
    def _partition(orders):
        google_attr = [o for o in orders if _is_google(o.get("utm_source"), o.get("utm_medium"))]
        all_sent    = [o for o in orders if o.get("google_sent")]
        return google_attr, all_sent

    curr_google, curr_sent = _partition(curr_orders)
    prev_google, prev_sent = _partition(prev_orders)

    def _agg(orders):
        revenue = sum(float(o.get("total_price") or 0) for o in orders)
        n       = len(orders)
        return {"orders": n, "revenue": round(revenue, 2)}

    def _match_breakdown(orders):
        sent = [o for o in orders if o.get("google_sent")]
        return {
            "gclid":          sum(1 for o in sent if o.get("google_match_type") == "gclid"),
            "gbraid":         sum(1 for o in sent if o.get("google_match_type") == "gbraid"),
            "enhanced_only":  sum(1 for o in sent if o.get("google_match_type") == "enhanced_only"),
            "not_sent":       sum(1 for o in orders if not o.get("google_sent")
                                  and o.get("platform_source") != "pos"),
            "total_sent":     len(sent),
        }

    curr_agg   = _agg(curr_google)
    prev_agg   = _agg(prev_google)
    curr_match = _match_breakdown(curr_orders)
    prev_match = _match_breakdown(prev_orders)

    sent_coverage_curr = (
        round(curr_match["total_sent"] / len(curr_orders) * 100, 1)
        if curr_orders else None
    )
    gclid_pct_curr = (
        round(curr_match["gclid"] / curr_match["total_sent"] * 100, 1)
        if curr_match["total_sent"] > 0 else None
    )

    # ── Totals with deltas ─────────────────────────────────────────────────
    prev_roas       = round(prev_agg["revenue"] / prev_spend, 2) if prev_spend > 0 else None
    curr_roas_google = round(curr_conv_value / curr_spend, 2) if (curr_spend > 0 and curr_conv_value > 0) else None
    prev_roas_google = round(prev_conv_value / prev_spend, 2) if (prev_spend > 0 and prev_conv_value > 0) else None
    totals = {
        **curr_agg,
        "spend":             curr_spend,
        "has_spend":         has_spend,
        "impressions":       curr_impr,
        "clicks":            curr_clicks,
        "conversions":       curr_conv if curr_conv > 0 else None,
        "conversions_value": curr_conv_value if curr_conv_value > 0 else None,
        # roas = server-side (pedidos com utm=google ÷ spend) — mede cobertura do tracking
        "roas":              round(curr_agg["revenue"] / curr_spend, 2) if curr_spend > 0 else None,
        # roas_google = conversão reportada pelo Google Ads (inclui view-through, enhanced)
        "roas_google":       curr_roas_google,
        # métricas de cobertura CAPI — None quando cliente usa tracking nativo
        "total_sent":        None if use_api_primary else curr_match["total_sent"],
        "sent_coverage_pct": None if use_api_primary else sent_coverage_curr,
        "gclid_pct":         None if use_api_primary else gclid_pct_curr,
        "gclid":             None if use_api_primary else curr_match["gclid"],
        "gbraid":            None if use_api_primary else curr_match["gbraid"],
        "enhanced_only":     None if use_api_primary else curr_match["enhanced_only"],
        "not_sent":          None if use_api_primary else curr_match["not_sent"],
        "cpa": round(curr_spend / curr_conv, 2) if (has_spend and curr_conv > 0) else None,
        "avg_ticket": round(curr_agg["revenue"] / curr_agg["orders"], 2) if curr_agg["orders"] > 0 else None,
        "tracking_native":   use_api_primary,
    }
    prev_totals = {
        **prev_agg,
        "spend":             prev_spend,
        "roas":              prev_roas,
        "roas_google":       prev_roas_google,
        "conversions":       prev_conv if prev_conv > 0 else None,
        "conversions_value": prev_conv_value if prev_conv_value > 0 else None,
        "gclid":             prev_match["gclid"],
        "total_sent":        prev_match["total_sent"],
    }
    deltas = {
        "orders":            _delta(curr_agg["orders"],  prev_agg["orders"]),
        "revenue":           _delta(curr_agg["revenue"], prev_agg["revenue"]),
        "spend":             _delta(curr_spend, prev_spend),
        "roas":              _delta(totals["roas"], prev_roas),
        "roas_google":       _delta(curr_roas_google, prev_roas_google),
        "conversions":       _delta(curr_conv, prev_conv),
        "conversions_value": _delta(curr_conv_value, prev_conv_value),
        "gclid":       _delta(curr_match["gclid"], prev_match["gclid"]),
        "total_sent":  _delta(curr_match["total_sent"], prev_match["total_sent"]),
    }

    # ── Daily time series ──────────────────────────────────────────────────
    daily_map: dict = {}
    for o in curr_orders:
        if not _is_google(o.get("utm_source"), o.get("utm_medium")):
            continue
        d = o["created_at"][:10]
        if d not in daily_map:
            daily_map[d] = {"date": d, "orders": 0, "revenue": 0.0, "gclid": 0, "enhanced": 0}
        daily_map[d]["orders"]   += 1
        daily_map[d]["revenue"]  += float(o.get("total_price") or 0)
        mt = o.get("google_match_type") or ""
        if mt == "gclid":    daily_map[d]["gclid"]    += 1
        elif "enhanced" in mt: daily_map[d]["enhanced"] += 1

    # Para tracking nativo: série diária usa conversões/receita do ad_spend (API Google)
    if use_api_primary:
        api_daily_map = {
            str(r["date"])[:10]: {
                "orders":  round(float(r.get("conversions") or 0), 2),
                "revenue": round(float(r.get("conversion_value") or 0), 2),
                "gclid": 0, "enhanced": 0,
            }
            for r in curr_spend_rows
        }
    daily = []
    for i in range(days):
        d = str(d_start + timedelta(days=i))
        if use_api_primary:
            row = api_daily_map.get(d, {"date": d, "orders": 0, "revenue": 0.0, "gclid": 0, "enhanced": 0})
            row["date"] = d
        else:
            row = daily_map.get(d, {"date": d, "orders": 0, "revenue": 0.0, "gclid": 0, "enhanced": 0})
            row["revenue"] = round(row["revenue"], 2)
        row["spend"]   = round(spend_by_day.get(d, 0.0), 2)
        roas_d         = row["revenue"] / row["spend"] if row["spend"] > 0 else None
        row["roas"]    = round(roas_d, 2) if roas_d is not None else None
        daily.append(row)

    # ── Campaign breakdown ─────────────────────────────────────────────────
    camp_map: dict = {}
    prev_camp: dict = {}
    for o in prev_google:
        cam = o.get("utm_campaign") or "(sem campanha)"
        e   = prev_camp.setdefault(cam, {"orders": 0, "revenue": 0.0})
        e["orders"]  += 1
        e["revenue"] += float(o.get("total_price") or 0)

    for o in curr_google:
        cam = o.get("utm_campaign") or "(sem campanha)"
        e   = camp_map.setdefault(cam, {
            "campaign": cam,
            "orders": 0, "revenue": 0.0,
            "gclid": 0, "enhanced": 0,
        })
        e["orders"]  += 1
        e["revenue"] += float(o.get("total_price") or 0)
        mt = o.get("google_match_type") or ""
        if mt == "gclid":    e["gclid"]    += 1
        elif "enhanced" in mt: e["enhanced"] += 1

    # Fetch order_items for product breakdown
    curr_google_ids = [o["id"] for o in curr_google]
    items_by_order: dict = {}
    if curr_google_ids:
        for i in range(0, len(curr_google_ids), 500):
            chunk = curr_google_ids[i:i+500]
            rows = paginate_query(
                lambda c=chunk: (
                    sb.table("order_items")
                    .select("id, order_id, name, sku, quantity, line_total")
                    .in_("order_id", c)
                )
            )
            for it in rows:
                items_by_order.setdefault(it["order_id"], []).append(it)

    prod_by_camp: dict = {}
    for o in curr_google:
        cam   = o.get("utm_campaign") or "(sem campanha)"
        items = items_by_order.get(o["id"], [])
        prod_map = prod_by_camp.setdefault(cam, {})
        for it in items:
            name = it.get("name") or "—"
            p    = prod_map.setdefault(name, {"name": name, "sku": it.get("sku"), "units": 0, "revenue": 0.0})
            p["units"]   += int(it.get("quantity") or 1)
            p["revenue"] += float(it.get("line_total") or 0)

    campaigns_out = []
    for cam, e in camp_map.items():
        prev_c  = prev_camp.get(cam, {"orders": 0, "revenue": 0.0})
        rev     = round(e["revenue"], 2)
        prods   = sorted(prod_by_camp.get(cam, {}).values(), key=lambda p: p["revenue"], reverse=True)[:5]
        campaigns_out.append({
            "campaign":      cam,
            "orders":        e["orders"],
            "revenue":       rev,
            "gclid":         e["gclid"],
            "enhanced":      e["enhanced"],
            "cpa":           round(rev / e["orders"], 2) if e["orders"] > 0 else None,
            "revenue_delta": _delta(e["revenue"], prev_c["revenue"]),
            "top_products":  [{"name": p["name"], "sku": p["sku"], "units": p["units"], "revenue": round(p["revenue"], 2)} for p in prods],
        })
    campaigns_out.sort(key=lambda x: x["revenue"], reverse=True)

    # ── Funil (eventos do site) ──────────────────────────────────────────────
    # O exact count em tracking_events (centenas de milhares de linhas) estoura
    # o statement_timeout do PostgREST em janelas longas — o que derrubava o
    # endpoint inteiro com 500 ao trocar de período. Só calculamos em janelas
    # curtas e degradamos com segurança: os KPIs/investimento/campanhas sempre
    # carregam, independente do tamanho do período.
    FUNNEL_MAX_DAYS = 7
    funnel: dict = {"pageview": None, "add_to_cart": None, "begin_checkout": None,
                    "purchases": curr_agg["orders"]}
    funnel_available = False
    if days <= FUNNEL_MAX_DAYS:
        funnel_start = f"{d_start}T00:00:00+00:00"
        funnel_end   = f"{d_end}T23:59:59+00:00"
        try:
            for et in ("pageview", "add_to_cart", "begin_checkout"):
                funnel[et] = (
                    sb.table("tracking_events")
                    .select("id", count="exact")
                    .eq("client_id", client_id)
                    .eq("event_type", et)
                    .neq("device_type", "bot")
                    .gte("created_at", funnel_start)
                    .lte("created_at", funnel_end)
                    .execute()
                ).count or 0
            funnel_available = True
        except Exception as exc:
            logger.warning("google_overview: funil indisponível (%s, %sd): %s", pixel_id, days, exc)

    # ── Campanhas reais do Google Ads (live via API, todas as campanhas) ──────
    # Métricas por campanha + grupos de anúncios (hierarquia 2 níveis).
    # Server-side (pedidos/receita/produtos) mesclado por nome de campanha.
    # Best-effort: [] se faltar credencial ou a API falhar (não derruba o resto).
    platform_campaigns: list[dict] = []
    if c.get("google_ads_customer_id") and c.get("google_ads_refresh_token"):
        try:
            from ..services import google_ads

            # Grupos de anúncios indexados por campaign_id (string)
            adgroups_by_camp: dict = {}
            try:
                for ag in google_ads.fetch_adgroup_insights(
                    customer_id   = c["google_ads_customer_id"],
                    refresh_token = c["google_ads_refresh_token"],
                    start_date    = str(d_start),
                    end_date      = str(d_end),
                    manager_id    = c.get("google_ads_login_customer_id"),
                ):
                    cid = ag.pop("campaign_id", "")
                    adgroups_by_camp.setdefault(cid, []).append(ag)
            except Exception as exc:
                logger.warning("google_overview: ad groups (%s): %s", pixel_id, exc)

            # Lookup server-side por nome de campanha (lowercase) para mesclar
            server_by_name: dict = {
                e["campaign"].lower(): {
                    "orders":       e["orders"],
                    "revenue":      e["revenue"],
                    "gclid":        e["gclid"],
                    "enhanced":     e["enhanced"],
                    "top_products": e["top_products"],
                }
                for e in campaigns_out
            }

            for camp in google_ads.fetch_campaign_insights(
                customer_id   = c["google_ads_customer_id"],
                refresh_token = c["google_ads_refresh_token"],
                start_date    = str(d_start),
                end_date      = str(d_end),
                manager_id    = c.get("google_ads_login_customer_id"),
                limit         = 100,
            ):
                spend    = float(camp.get("spend") or 0)
                clicks   = int(camp.get("clicks") or 0)
                camp_id  = str(camp.get("campaign_id") or "")
                cam_name = camp.get("campaign_name") or "—"
                svr      = server_by_name.get(cam_name.lower(), {})
                platform_campaigns.append({
                    "campaign_id":       camp.get("campaign_id"),
                    "campaign_name":     cam_name,
                    "status":            camp.get("status") or "",
                    "spend":             spend,
                    "impressions":       int(camp.get("impressions") or 0),
                    "clicks":            clicks,
                    "ctr":               camp.get("ctr"),
                    "cpc":               round(spend / clicks, 2) if clicks else None,
                    "conversions":       camp.get("conversions"),
                    "conversions_value": camp.get("conversions_value"),
                    "roas":              camp.get("roas"),
                    "cpa":               camp.get("cpa"),
                    "ad_groups":         adgroups_by_camp.get(camp_id, []),
                    "server_orders":     svr.get("orders", 0),
                    "server_revenue":    svr.get("revenue", 0.0),
                    "server_gclid":      svr.get("gclid", 0),
                    "server_enhanced":   svr.get("enhanced", 0),
                    "top_products":      svr.get("top_products", []),
                })
        except Exception as exc:
            logger.warning("google_overview: platform campaigns indisponíveis (%s): %s", pixel_id, exc)

    # ── Fallback / tracking nativo ─────────────────────────────────────────────
    # Dois casos em que a Google Ads API vira fonte primária dos KPIs:
    #   1. Clientes com tracking_enabled=False (tracking nativo Shopify/GA4)
    #   2. Clientes sem pedidos server-side (webhook não integrado)
    # Em ambos, curr_conv/curr_conv_value do ad_spend já refletem o que o Google
    # reporta — sem precisar de chamada extra a platform_campaigns.
    _api_orders = round(curr_conv) if curr_conv > 0 else (
        round(sum(float(p.get("conversions") or 0) for p in platform_campaigns))
        if platform_campaigns else 0
    )
    _api_rev = curr_conv_value if curr_conv_value > 0 else (
        round(sum(float(p.get("conversions_value") or 0) for p in platform_campaigns), 2)
        if platform_campaigns else 0.0
    )
    if use_api_primary or (curr_agg["orders"] == 0 and (_api_orders > 0 or _api_rev > 0)):
        if _api_orders > 0 or _api_rev > 0:
            totals["orders"]      = _api_orders
            totals["revenue"]     = round(_api_rev, 2)
            totals["roas"]        = round(_api_rev / curr_spend, 2) if curr_spend > 0 else None
            totals["cpa"]         = round(curr_spend / _api_orders, 2) if _api_orders > 0 else None
            totals["avg_ticket"]  = round(_api_rev / _api_orders, 2) if _api_orders > 0 else None
            totals["data_source"] = "google_api"
            deltas["roas"]   = _delta(totals["roas"], prev_roas_google or prev_roas)
            deltas["orders"] = _delta(totals["orders"], round(prev_conv) if prev_conv > 0 else prev_agg["orders"])
            deltas["revenue"]= _delta(totals["revenue"], prev_conv_value if prev_conv_value > 0 else prev_agg["revenue"])

    return {
        "days":        days,
        "start":       str(d_start),
        "end":         str(d_end),
        "prev_start":  str(d_prev_start),
        "prev_end":    str(d_prev_end),
        "has_creds":   has_creds,
        "customer_id": c.get("google_ads_customer_id"),
        "totals":      totals,
        "prev_totals": prev_totals,
        "deltas":      deltas,
        "campaigns":   campaigns_out,
        "platform_campaigns": platform_campaigns,
        "daily":       daily,
        "funnel":      funnel,
        "funnel_available": funnel_available,
    }


# ── GA4 Reporting ─────────────────────────────────────────────────────────────

@router.get("/ga4/{pixel_id}/report", summary="GA4 Data API — sessões e conversões")
def ga4_report(
    pixel_id: str,
    start: Optional[str] = None,
    end:   Optional[str] = None,
    days:  int = 30,
):
    """
    Lê métricas do GA4 via Data API (analytics.readonly scope).
    Retorna sessões, usuários, conversões e receita por canal + série diária.
    Requer ga4_reporting_enabled=true e ga4_property_id configurados.
    """
    from datetime import date as date_type
    sb = get_supabase()

    row = (
        sb.table("clients")
        .select("id, ga4_property_id, ga4_reporting_enabled, google_ads_refresh_token")
        .eq("pixel_id", pixel_id)
        .eq("is_active", True)
        .limit(1)
        .execute()
    )
    if not (row and row.data):
        raise HTTPException(status_code=404, detail="Client not found")

    from ..services import crypto, ga4_reporting
    c = crypto.decrypt_client_secrets(row.data[0])

    if not c.get("ga4_reporting_enabled"):
        raise HTTPException(status_code=403, detail="GA4 reporting not enabled for this client")
    if not c.get("ga4_property_id"):
        raise HTTPException(status_code=400, detail="ga4_property_id not configured")
    if not c.get("google_ads_refresh_token"):
        raise HTTPException(status_code=400, detail="Google OAuth not connected")

    try:
        today = datetime.now(timezone.utc).date()
        if start and end:
            start_dt = date_type.fromisoformat(start)
            end_dt   = min(date_type.fromisoformat(end), today)
        else:
            end_dt   = today - timedelta(days=1)
            start_dt = end_dt - timedelta(days=days - 1)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format — use YYYY-MM-DD")

    result = ga4_reporting.fetch_overview(
        property_id=c["ga4_property_id"],
        refresh_token=c["google_ads_refresh_token"],
        start_date=start_dt,
        end_date=end_dt,
    )

    if "error" in result:
        raise HTTPException(
            status_code=502,
            detail={"error": result["error"], "ga4_detail": result.get("detail", "")},
        )

    return result


# ── GA4 Extended Endpoints ─────────────────────────────────────────────────────

def _get_ga4_creds(pixel_id: str):
    """Shared helper — returns decrypted client dict or raises HTTPException."""
    from ..services import crypto, ga4_reporting as _ga4_mod
    sb  = get_supabase()
    row = (
        sb.table("clients")
        .select("id, ga4_property_id, ga4_reporting_enabled, google_ads_refresh_token")
        .eq("pixel_id", pixel_id)
        .eq("is_active", True)
        .limit(1)
        .execute()
    )
    if not (row and row.data):
        raise HTTPException(status_code=404, detail="Client not found")
    c = crypto.decrypt_client_secrets(row.data[0])
    if not c.get("ga4_reporting_enabled"):
        raise HTTPException(status_code=403, detail="GA4 reporting not enabled")
    if not c.get("ga4_property_id"):
        raise HTTPException(status_code=400, detail="ga4_property_id not configured")
    if not c.get("google_ads_refresh_token"):
        raise HTTPException(status_code=400, detail="Google OAuth not connected")
    return c, _ga4_mod


def _resolve_dates(start: Optional[str], end: Optional[str], days: int):
    from datetime import date as _date, datetime as _dt
    today = _dt.now(timezone.utc).date()
    if start and end:
        try:
            return _date.fromisoformat(start), min(_date.fromisoformat(end), today)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date — use YYYY-MM-DD")
    end_dt   = today - timedelta(days=1)
    start_dt = end_dt - timedelta(days=days - 1)
    return start_dt, end_dt


@router.get("/ga4/{pixel_id}/funnel", summary="GA4 — funil de conversão por canal", tags=["ga4"])
def ga4_funnel(
    pixel_id: str,
    start: Optional[str] = None,
    end:   Optional[str] = None,
    days:  int = 30,
):
    """Sessões → add_to_cart → checkout → purchase segmentado por canal de aquisição."""
    c, ga4 = _get_ga4_creds(pixel_id)
    s, e   = _resolve_dates(start, end, days)
    result  = ga4.fetch_conversion_funnel(c["ga4_property_id"], c["google_ads_refresh_token"], s, e)
    if "error" in result:
        raise HTTPException(status_code=502, detail=result["error"])
    return result


@router.get("/ga4/{pixel_id}/ai-traffic", summary="GA4 — tráfego de ferramentas de IA", tags=["ga4"])
def ga4_ai_traffic(
    pixel_id: str,
    start: Optional[str] = None,
    end:   Optional[str] = None,
    days:  int = 30,
):
    """Sessões vindas de ChatGPT, Perplexity, Gemini, Claude etc."""
    c, ga4 = _get_ga4_creds(pixel_id)
    s, e   = _resolve_dates(start, end, days)
    result  = ga4.fetch_ai_traffic(c["ga4_property_id"], c["google_ads_refresh_token"], s, e)
    if "error" in result:
        raise HTTPException(status_code=502, detail=result["error"])
    return result


@router.get("/ga4/{pixel_id}/top-pages", summary="GA4 — top páginas de produto", tags=["ga4"])
def ga4_top_pages(
    pixel_id: str,
    start:  Optional[str] = None,
    end:    Optional[str] = None,
    days:   int = 30,
    limit:  int = 25,
):
    """Páginas de produto com mais sessões e conversões."""
    c, ga4 = _get_ga4_creds(pixel_id)
    s, e   = _resolve_dates(start, end, days)
    result  = ga4.fetch_top_product_pages(c["ga4_property_id"], c["google_ads_refresh_token"], s, e, limit=limit)
    if "error" in result:
        raise HTTPException(status_code=502, detail=result["error"])
    return result


@router.get("/ga4/{pixel_id}/sources", summary="GA4 — breakdown por source/medium", tags=["ga4"])
def ga4_sources(
    pixel_id: str,
    start: Optional[str] = None,
    end:   Optional[str] = None,
    days:  int = 7,
    limit: int = 20,
):
    """Sessões e conversões agrupadas por sessionSource + sessionMedium."""
    import httpx as _httpx
    c, ga4 = _get_ga4_creds(pixel_id)
    s, e   = _resolve_dates(start, end, days)
    token  = ga4._get_token(c["google_ads_refresh_token"])
    if not token:
        raise HTTPException(status_code=502, detail="token_refresh_failed")

    url  = ga4._GA4_API_URL.format(property_id=c["ga4_property_id"])
    hdrs = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    body = {
        "dateRanges": [{"startDate": s.isoformat(), "endDate": e.isoformat()}],
        "dimensions": [{"name": "sessionSource"}, {"name": "sessionMedium"}],
        "metrics": [
            {"name": "sessions"},
            {"name": "transactions"},
            {"name": "purchaseRevenue"},
        ],
        "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}],
        "limit": limit,
    }
    try:
        resp = _httpx.post(url, json=body, headers=hdrs, timeout=15.0)
        if resp.status_code != 200:
            raise HTTPException(status_code=502, detail=resp.text[:300])
        rows = resp.json().get("rows", [])
        return [
            {
                "source":      r["dimensionValues"][0]["value"],
                "medium":      r["dimensionValues"][1]["value"],
                "sessions":    int(r["metricValues"][0]["value"]),
                "purchases":   int(float(r["metricValues"][1]["value"])),
                "revenue":     round(float(r["metricValues"][2]["value"]), 2),
            }
            for r in rows
        ]
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get("/ga4/{pixel_id}/audience", summary="GA4 — novos vs recorrentes", tags=["ga4"])
def ga4_audience(
    pixel_id: str,
    start: Optional[str] = None,
    end:   Optional[str] = None,
    days:  int = 30,
):
    """Cohorts novos vs recorrentes: usuários, conversões, ticket médio e série diária."""
    c, ga4 = _get_ga4_creds(pixel_id)
    s, e   = _resolve_dates(start, end, days)
    result  = ga4.fetch_new_vs_returning(c["ga4_property_id"], c["google_ads_refresh_token"], s, e)
    if "error" in result:
        raise HTTPException(status_code=502, detail=result["error"])
    return result
