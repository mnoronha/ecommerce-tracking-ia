"""
Core Web Vitals — integrates with Google PageSpeed Insights API.
Checks LCP, FID/INP, CLS, TTFB for mobile + desktop.
"""

import logging
from typing import Optional
from urllib.parse import urlsplit

import httpx

from ..config import settings
from ..database import get_supabase

logger = logging.getLogger(__name__)
_PSI_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
_TIMEOUT = 30
_UNKNOWN_HTTP_STATUSES = frozenset({401, 403, 429})


def _score_category(score: Optional[float]) -> str:
    if score is None:
        return "unknown"
    if score >= 0.9:
        return "good"
    if score >= 0.5:
        return "needs_improvement"
    return "poor"


def _normalize_site_url(candidate: Optional[str]) -> str:
    raw = (candidate or "").strip()
    if not raw:
        return ""
    if raw.startswith("sc-domain:"):
        raw = raw.removeprefix("sc-domain:").strip()
    if "://" not in raw:
        raw = f"https://{raw}"
    parsed = urlsplit(raw)
    if not parsed.hostname:
        return ""
    scheme = parsed.scheme if parsed.scheme in ("http", "https") else "https"
    return f"{scheme}://{parsed.hostname}".rstrip("/")


def _resolve_client_url(client: dict, site_url: Optional[str] = None) -> str:
    """
    Resolve the public site URL for a client across platforms (Shopify, VNDA,
    WordPress), preferring explicit override and public domain over *.myshopify.com.
    """
    candidates = (
        site_url,
        client.get("woo_store_url"),
        client.get("search_console_site_url"),
        client.get("shopify_store_domain"),
        client.get("shopify_domain"),
    )
    fallback_myshopify = ""
    for candidate in candidates:
        url = _normalize_site_url(candidate)
        if not url:
            continue
        host = (urlsplit(url).hostname or "").lower()
        if host.endswith(".myshopify.com"):
            if not fallback_myshopify:
                fallback_myshopify = url
            continue
        return url
    return fallback_myshopify


def check_page(url: str, strategy: str = "mobile") -> dict:
    """
    Calls PageSpeed Insights API for a single URL.
    strategy: 'mobile' | 'desktop'
    """
    api_key = getattr(settings, "PAGESPEED_API_KEY", "") or ""
    params: dict = {"url": url, "strategy": strategy}
    if api_key:
        params["key"] = api_key

    try:
        r = httpx.get(_PSI_URL, params=params, timeout=_TIMEOUT)
        if r.status_code != 200:
            return {
                "error": f"PageSpeed API returned {r.status_code}",
                "http_status": r.status_code,
                "url": url,
            }
        data = r.json()
    except Exception as exc:
        return {"error": str(exc)[:200], "url": url}

    cats  = data.get("lighthouseResult", {}).get("categories", {})
    audits = data.get("lighthouseResult", {}).get("audits", {})

    perf_score = cats.get("performance", {}).get("score")
    seo_score  = cats.get("seo", {}).get("score")

    def audit_val(key: str) -> Optional[float]:
        a = audits.get(key, {})
        return a.get("numericValue")

    def audit_display(key: str) -> Optional[str]:
        return audits.get(key, {}).get("displayValue")

    metrics = {
        "lcp":  {"value": audit_val("largest-contentful-paint"),  "display": audit_display("largest-contentful-paint")},
        "cls":  {"value": audit_val("cumulative-layout-shift"),   "display": audit_display("cumulative-layout-shift")},
        "fid":  {"value": audit_val("max-potential-fid"),         "display": audit_display("max-potential-fid")},
        "ttfb": {"value": audit_val("server-response-time"),      "display": audit_display("server-response-time")},
        "fcp":  {"value": audit_val("first-contentful-paint"),    "display": audit_display("first-contentful-paint")},
        "tbt":  {"value": audit_val("total-blocking-time"),       "display": audit_display("total-blocking-time")},
        "speed_index": {"value": audit_val("speed-index"),        "display": audit_display("speed-index")},
    }

    return {
        "url":           url,
        "strategy":      strategy,
        "performance":   perf_score,
        "seo":           seo_score,
        "perf_category": _score_category(perf_score),
        "metrics":       metrics,
        "opportunities": [
            {
                "id":          a["id"],
                "title":       a.get("title", ""),
                "description": a.get("description", "")[:200],
                "savings_ms":  a.get("details", {}).get("overallSavingsMs"),
            }
            for a in audits.values()
            if a.get("score") is not None and a.get("score", 1) < 0.9
            and a.get("details", {}).get("type") == "opportunity"
        ][:5],
    }


def check_client(client_id: str, site_url: Optional[str] = None) -> dict:
    """
    Runs PageSpeed check for the client's homepage (mobile + desktop)
    and persists to technical_seo_checks.

    Invariants:
    - HTTP 429 / 401 / 403 or unavailable PageSpeed scores NEVER map to 'ok'.
      They return status='unknown' (check_status='UNKNOWN') without creating
      false optimization entries.
    - Persists db_status within technical_seo_checks_status_check ('ok'|'warning'|'error')
      while keeping exact 'unknown' / 'UNKNOWN' inside data JSON.
    """
    sb = get_supabase()
    client = (
        sb.table("clients")
        .select("id,woo_store_url,search_console_site_url,shopify_store_domain,shopify_domain")
        .eq("id", client_id)
        .limit(1)
        .execute()
    ).data
    if not client:
        raise ValueError("client not found")
    client = client[0]

    url = _resolve_client_url(client, site_url=site_url)
    if not url:
        raise ValueError("cliente sem URL configurada")

    mobile  = check_page(url, "mobile")
    desktop = check_page(url, "desktop")

    mob_score  = mobile.get("performance")
    desk_score = desktop.get("performance")
    valid_scores = [s for s in (mob_score, desk_score) if s is not None]

    http_statuses = {
        r.get("http_status")
        for r in (mobile, desktop)
        if r.get("http_status") is not None
    }
    rate_or_auth_blocked = bool(http_statuses & _UNKNOWN_HTTP_STATUSES)

    worst: Optional[float] = min(valid_scores) if valid_scores else None
    if worst is None:
        if rate_or_auth_blocked:
            seo_status = "unknown"
            check_status = "UNKNOWN"
            db_status = "warning"
        else:
            seo_status = "error"
            check_status = "ERROR"
            db_status = "error"
    else:
        cat = _score_category(worst)
        if cat == "good":
            seo_status = "ok"
            check_status = "PASS"
            db_status = "ok"
        elif cat == "needs_improvement":
            seo_status = "warning"
            check_status = "WARN"
            db_status = "warning"
        else:
            seo_status = "error"
            check_status = "FAIL"
            db_status = "error"

    result = {
        "url":          url,
        "mobile":       mobile,
        "desktop":      desktop,
        "status":       seo_status,
        "check_status": check_status,
    }

    sb.table("technical_seo_checks").upsert({
        "client_id":  client_id,
        "check_type": "core_web_vitals",
        "status":     db_status,
        "data":       result,
        "checked_at": "now()",
    }, on_conflict="client_id,check_type").execute()

    # Create optimization ONLY when a real numeric score is poor (< 0.5)
    if worst is not None and worst < 0.5:
        existing = (
            sb.table("technical_optimizations")
            .select("id")
            .eq("client_id", client_id)
            .eq("type", "core_web_vitals")
            .eq("status", "pending")
            .limit(1)
            .execute()
        ).data
        if not existing:
            sb.table("technical_optimizations").insert({
                "client_id":        client_id,
                "type":             "core_web_vitals",
                "title":            f"Performance da página precisa de atenção (mobile: {int((mob_score or 0)*100)}/100)",
                "description":      "Páginas lentas prejudicam SEO, conversão e visibilidade em IA.",
                "severity":         "high" if worst < 0.3 else "medium",
                "estimated_impact": "Alto — LCP < 2.5s melhora posicionamento e UX",
                "estimated_time":   "2-8h dependendo das melhorias",
                "action_data":      {"mobile_score": mob_score, "desktop_score": desk_score,
                                     "opportunities": mobile.get("opportunities", [])},
            }).execute()

    return result
