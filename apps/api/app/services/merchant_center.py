"""
Google Merchant Center service.

Coleta diária via Merchant API v1. Stores products, approval statuses,
issues, price benchmarks, and performance.
Calcula feed_health_score e gera alertas pós-coleta.

Scope OAuth: https://www.googleapis.com/auth/content
Credenciais: GOOGLE_ADS_OAUTH_CLIENT_ID/SECRET compartilhados (Railway env)
             merchant_center_refresh_token por cliente (clients table, encrypted)
"""

from __future__ import annotations

from hashlib import sha256
import logging
import re
from collections import defaultdict
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

import httpx

from ..config import settings
from ..database import get_supabase
from ..services import crypto

logger = logging.getLogger(__name__)

_TOKEN_URL = "https://oauth2.googleapis.com/token"
_MC_API    = "https://merchantapi.googleapis.com"
_PAGE_SIZE = 250

# Access token cache (mesmo padrão do google_ads.py)
_token_cache: dict = {}


# ── Auth ──────────────────────────────────────────────────────────────────────

def _get_access_token(refresh_token: str) -> Optional[str]:
    """Retorna access token válido, refrescando se necessário."""
    now       = time.time()
    cache_key = sha256(refresh_token.encode()).digest()
    cached    = _token_cache.get(cache_key, {})
    if cached.get("token") and cached.get("expires_at", 0) > now + 60:
        return cached["token"]

    try:
        resp = httpx.post(
            _TOKEN_URL,
            data={
                "client_id":     settings.GOOGLE_ADS_OAUTH_CLIENT_ID,
                "client_secret": settings.GOOGLE_ADS_OAUTH_CLIENT_SECRET,
                "refresh_token": refresh_token,
                "grant_type":    "refresh_token",
            },
            timeout=10.0,
        )
        if resp.status_code == 200:
            data = resp.json()
            _token_cache[cache_key] = {
                "token":      data["access_token"],
                "expires_at": now + data.get("expires_in", 3600),
            }
            return _token_cache[cache_key]["token"]
        logger.warning("merchant_center token refresh HTTP %s", resp.status_code)
    except Exception as exc:
        logger.error("merchant_center _get_access_token: %s", type(exc).__name__)
    return None


def _headers(access_token: str) -> dict:
    return {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}


# ── Merchant API v1 collection ───────────────────────────────────────────────

_BATCH_SIZE = 500
_DESTINATIONS = {
    "SHOPPING_ADS": "shopping",
    "DISPLAY_ADS": "displayads",
    "FREE_LISTINGS": "surfacesacrossgoogle",
    "FREE_LOCAL_LISTINGS": "localsurfacesacrossgoogle",
    "LOCAL_INVENTORY_ADS": "localinventoryads",
}
_PERFORMANCE_DESTINATIONS = {"ADS": "shopping_ads", "ORGANIC": "free_listings"}
_STORE_CHANNELS = {"ONLINE_STORE": "online", "LOCAL_STORES": "local"}


class MerchantRequestError(Exception):
    def __init__(self, operation: str, status: int | None = None):
        self.status = status
        super().__init__(f"{operation}: " + (f"HTTP {status}" if status else "invalid or unavailable response"))


def _account_path(merchant_id: str) -> str:
    if not re.fullmatch(r"[0-9]+", merchant_id):
        raise ValueError("invalid Merchant Center account ID")
    return f"accounts/{merchant_id}"


def _request(method: str, path: str, access_token: str, operation: str, **kwargs) -> dict:
    try:
        response = httpx.request(method, f"{_MC_API}/{path}", headers=_headers(access_token), timeout=30, **kwargs)
        response.raise_for_status()
        payload = response.json()
    except httpx.HTTPStatusError as exc:
        raise MerchantRequestError(operation, exc.response.status_code) from None
    except (httpx.RequestError, ValueError):
        raise MerchantRequestError(operation) from None
    if not isinstance(payload, dict):
        raise MerchantRequestError(operation)
    return payload


def _pages(method: str, path: str, token: str, operation: str, field: str, **filters):
    page_token = None
    seen = set()
    while True:
        payload = {"pageSize": _PAGE_SIZE, **filters}
        if page_token:
            payload["pageToken"] = page_token
        kwargs = {"params" if method == "GET" else "json": payload}
        page = _request(method, path, token, operation, **kwargs)
        yield from page.get(field, [])
        page_token = page.get("nextPageToken")
        if not page_token:
            return
        if page_token in seen:
            raise MerchantRequestError(operation)
        seen.add(page_token)


def _batch_upsert(sb, table: str, rows: list[dict], on_conflict: str) -> int:
    for start in range(0, len(rows), _BATCH_SIZE):
        sb.table(table).upsert(rows[start:start + _BATCH_SIZE], on_conflict=on_conflict).execute()
    return len(rows)


def _price(value: dict | None) -> float | None:
    micros = (value or {}).get("amountMicros")
    return None if micros is None else float(Decimal(micros) / 1_000_000)


def _product_key(channel: str, language: str, feed_label: str, offer_id: str) -> str:
    if not all((channel, language, feed_label, offer_id)):
        raise ValueError("Merchant product is missing its identity")
    return f"{channel}:{language}:{feed_label}:{offer_id}"


def _catalog_payload(client_id: str, snapshot_date: date, items):
    products, statuses, issues = {}, {}, {}
    for item in items:
        channel = "local" if item.get("legacyLocal") else "online"
        language, feed_label, offer_id = (item.get(k) for k in ("contentLanguage", "feedLabel", "offerId"))
        product_id = _product_key(channel, language, feed_label, offer_id)
        base = {"client_id": client_id, "snapshot_date": snapshot_date.isoformat(), "product_id": product_id}
        attrs = item.get("productAttributes") or {}
        price = attrs.get("price") or {}
        gtins = attrs.get("gtins") or []
        availability = attrs.get("availability")
        products[product_id] = {
            **base, "offer_id": offer_id, "channel": channel, "language": language, "feed_label": feed_label,
            "title": attrs.get("title"), "description": (attrs.get("description") or "")[:500] or None,
            "link": attrs.get("link"), "image_link": attrs.get("imageLink"), "brand": attrs.get("brand"),
            "gtin": gtins[0] if gtins else None, "mpn": attrs.get("mpn"),
            "product_type": (attrs.get("productTypes") or [None])[0],
            "google_product_category": attrs.get("googleProductCategory"),
            "price": _price(price), "sale_price": _price(attrs.get("salePrice")),
            "currency": price.get("currencyCode"),
            "availability": availability.lower() if availability and availability != "AVAILABILITY_UNSPECIFIED" else None,
            **{f"custom_label_{i}": attrs.get(f"customLabel{i}") for i in range(5)},
            "shipping_country": "BR",
            "raw_data": {key: attrs[key] for key in ("color", "size", "material") if attrs.get(key)} or None,
        }
        product_status = item.get("productStatus") or {}
        for dest in product_status.get("destinationStatuses", []):
            context = dest.get("reportingContext") or ""
            destination = _DESTINATIONS.get(context, context.lower())
            approved, pending, disapproved = (dest.get(k) for k in (
                "approvedCountries", "pendingCountries", "disapprovedCountries"))
            by_country = (("disapproved", disapproved), ("pending", pending), ("approved", approved))
            approval = next((state for state, countries in by_country if countries and "BR" in countries), None)
            if not approval:
                approval = next((state for state, countries in by_country if countries), "undeclared")
            statuses[(product_id, destination)] = {
                **base, "destination": destination, "approval_status": approval,
                "approved_countries": approved, "pending_countries": pending, "disapproved_countries": disapproved,
                "servability": {"approved": "eligible", "disapproved": "not_eligible"}.get(approval),
            }

        for issue in product_status.get("itemLevelIssues", []):
            context = issue.get("reportingContext") or ""
            destination = _DESTINATIONS.get(context, context.lower())
            code = issue.get("code") or "unknown"
            severity = {"DISAPPROVED": "error", "DEMOTED": "warning", "NOT_IMPACTED": "warning"}.get(
                issue.get("severity"), "info")
            key = (product_id, code, destination)
            row = {
                **base, "code": code, "destination": destination, "severity": severity,
                "description": issue.get("description"), "attribute_name": issue.get("attribute"),
                "documentation_url": issue.get("documentation"), "affected_countries": issue.get("applicableCountries"),
                "resolution": issue.get("resolution"), "is_resolved": False,
            }
            if key in issues:
                previous = issues[key]
                row["affected_countries"] = sorted(
                    set(previous["affected_countries"] or []) | set(row["affected_countries"] or [])
                ) or None
                if previous["severity"] == "error" or previous["severity"] == "warning" and severity == "info":
                    row["severity"] = previous["severity"]
            issues[key] = row

    return list(products.values()), list(statuses.values()), list(issues.values())


def _performance_payload(client_id: str, report_date: date, results, products: list[dict], currency: str | None):
    ids = defaultdict(set)
    for product in products:
        ids[product["channel"], product["offer_id"]].add(product["product_id"])
    rows, incomplete_keys, skipped = {}, set(), 0
    for result in results:
        item = result["productPerformanceView"]
        destination = _PERFORMANCE_DESTINATIONS.get(item.get("marketingMethod"))
        if not destination:
            continue
        channel = _STORE_CHANNELS.get(item.get("storeType"))
        candidates = ids.get((channel, item.get("offerId")), set())
        if len(candidates) != 1:
            skipped += 1
            continue
        product_id = next(iter(candidates))
        value = item.get("conversionValue") or {}
        conversion_value = _price(value)
        key = (product_id, destination)
        required = ("impressions", "clicks", "conversions")
        report_currency = value.get("currencyCode")
        currency_matches = bool(currency and report_currency == currency)
        organic_zero = destination == "free_listings" and conversion_value == 0 and not report_currency
        if (any(item.get(field) is None for field in required)
                or conversion_value is None or not (currency_matches or organic_zero)):
            # The legacy table requires these fields and carries no currency.
            # Omit incomplete groups instead of publishing partial totals or fake zeros.
            incomplete_keys.add(key)
            skipped += 1
            continue
        row = rows.setdefault(key, {
            "client_id": client_id, "product_id": product_id, "date": report_date.isoformat(),
            "destination": destination, "impressions": 0, "clicks": 0, "ctr": None, "click_share": None,
            "conversions": 0, "conversion_value": 0,
        })
        row["impressions"] += int(item["impressions"])
        row["clicks"] += int(item["clicks"])
        row["conversions"] += float(item["conversions"])
        row["conversion_value"] += conversion_value
    for key in incomplete_keys:
        rows.pop(key, None)
    reported = [row for row in rows.values() if row["impressions"] > 0]
    for row in reported:
        row["ctr"] = row["clicks"] / row["impressions"]
    return reported, skipped


def _benchmark_payload(client_id: str, report_date: date, results):
    rows = []
    for result in results:
        item = result["priceCompetitivenessProductView"]
        # Reports can return an explicit legacy channel or the current three-part REST ID.
        identity = item["id"]
        channel = "online"
        if identity.startswith(("online~", "local~")):
            channel, identity = identity.split("~", 1)
        language, label, offer_id = identity.split("~", 2)
        product_id = _product_key(channel, language, label, offer_id)
        price, benchmark = item.get("price") or {}, item.get("benchmarkPrice") or {}
        current = _price(price)
        if current is None:
            continue
        market = _price(benchmark) if price.get("currencyCode") == benchmark.get("currencyCode") else None
        diff = round((current - market) / market * 100, 2) if market and market > 0 else None
        status = None
        if diff is not None:
            status = "above_market" if diff > 10 else "below_market" if diff < -10 else "competitive"
        rows.append({
            "client_id": client_id, "product_id": product_id, "snapshot_date": report_date.isoformat(),
            "product_price": current, "benchmark_price": market, "price_difference_pct": diff,
            "competitive_status": status, "country": item["reportCountryCode"],
        })
    return rows


def register_developer(merchant_id: str, access_token: str, developer_email: str) -> None:
    """Explicit, one-time operator action. Never called by the collector."""
    path = f"accounts/v1/{_account_path(merchant_id)}/developerRegistration:registerGcp"
    _request("POST", path, access_token, "registerGcp", json={"developerEmail": developer_email})


# ── Feed health snapshot ──────────────────────────────────────────────────────

def _snapshot_rows(sb, table: str, fields: str, filters: dict, *, product_range=None):
    offset = 0
    while True:
        query = sb.table(table).select(fields).order("id")
        for key, value in filters.items():
            query = query.eq(key, value)
        if product_range:
            lower, upper = product_range
            if lower is not None:
                query = query.gt("product_id", lower)
            if upper is not None:
                query = query.lte("product_id", upper)
        page = query.range(offset, offset + _BATCH_SIZE - 1).execute().data or []
        if not page:
            return
        yield from page
        offset += len(page)


def _feed_product_ranges(sb, base: dict):
    """Bound detail queries by product ID using the existing tenant/product indexes."""
    lower = None
    while True:
        query = (
            sb.table("merchant_products").select("product_id")
            .eq("client_id", base["client_id"]).eq("snapshot_date", base["snapshot_date"])
            .order("product_id").limit(250)
        )
        if lower is not None:
            query = query.gt("product_id", lower)
        page = query.execute().data or []
        if not page:
            yield lower, None
            return
        upper = page[-1]["product_id"]
        yield lower, upper
        lower = upper


def _feed_detail_rows(sb, table: str, fields: str, filters: dict, ranges):
    for bounds in ranges:
        yield from _snapshot_rows(sb, table, fields, filters, product_range=bounds)


def calculate_feed_health_snapshot(client_id: str, snapshot_date: date) -> int:
    """Agrega dados do dia e calcula Feed Health Score (0-100)."""
    sb  = get_supabase()
    iso = snapshot_date.isoformat()

    def _count(table: str, filters: dict, count_col: str = "product_id") -> int:
        q = sb.table(table).select(count_col, count="exact")
        for k, v in filters.items():
            q = q.eq(k, v)
        return q.limit(1).execute().count or 0

    def _count_in(table: str, filters: dict, col: str, values: list) -> int:
        q = sb.table(table).select(col, count="exact")
        for k, v in filters.items():
            q = q.eq(k, v)
        return q.in_(col, values).limit(1).execute().count or 0

    base = {"client_id": client_id, "snapshot_date": iso}

    total        = _count("merchant_products", base)
    out_of_stock = _count_in("merchant_products", base, "availability", ["out_of_stock", "preorder"])

    ranges = list(_feed_product_ranges(sb, base))
    status_rows = _feed_detail_rows(sb, "merchant_product_statuses", "product_id,approval_status", base, ranges)
    by_status = defaultdict(set)
    for row in status_rows:
        by_status[row["approval_status"]].add(row["product_id"])
    approved, disapproved, pending = (len(by_status[key]) for key in ("approved", "disapproved", "pending"))
    issues = list(_feed_detail_rows(
        sb, "merchant_product_issues", "product_id,code,severity", {**base, "is_resolved": False}, ranges,
    ))

    errors         = [i for i in issues if i.get("severity") == "error"]
    warnings       = [i for i in issues if i.get("severity") == "warning"]
    prods_w_errors = len({i["product_id"] for i in errors})
    prods_w_warns  = len({i["product_id"] for i in warnings})

    code_counts: dict[str, int] = {}
    for i in issues:
        c = i.get("code") or "unknown"
        code_counts[c] = code_counts.get(c, 0) + 1
    top_codes = sorted(code_counts.items(), key=lambda x: -x[1])[:5]
    top_codes_json = [{"code": c, "count": n} for c, n in top_codes]

    benchmarks = list(_snapshot_rows(sb, "merchant_price_benchmarks", "competitive_status", base))

    above_market = sum(1 for b in benchmarks if b.get("competitive_status") == "above_market")
    below_market = sum(1 for b in benchmarks if b.get("competitive_status") == "below_market")

    # Feed Health Score (0-100)
    score = 0
    if total > 0:
        # 40% aprovação
        approval_rate = approved / total
        score += int(approval_rate * 40)
        # 25% ausência de errors
        error_rate = prods_w_errors / total
        score += int(max(0, 1 - error_rate * 2) * 25)
        # 20% preço competitivo
        if benchmarks:
            competitive = sum(1 for b in benchmarks if b.get("competitive_status") == "competitive")
            score += int((competitive / len(benchmarks)) * 20)
        else:
            score += 15   # sem benchmark = não penaliza
        # 15% estoque (itens em estoque)
        stock_rate = (total - out_of_stock) / total
        score += int(stock_rate * 15)

    score = min(100, max(0, score))

    sb.table("merchant_feed_health_snapshots").upsert({
        "client_id":                 client_id,
        "snapshot_date":             iso,
        "total_products":            total,
        "approved_products":         approved,
        "pending_products":          pending,
        "disapproved_products":      disapproved,
        "out_of_stock_products":     out_of_stock,
        "products_with_warnings":    prods_w_warns,
        "products_with_errors":      prods_w_errors,
        "total_warnings":            len(warnings),
        "total_errors":              len(errors),
        "unique_issue_codes":        len(code_counts),
        "top_issue_codes":           top_codes_json,
        "products_above_market_price": above_market,
        "products_below_market_price": below_market,
        "feed_health_score":         score,
    }, on_conflict="client_id,snapshot_date").execute()

    logger.info("merchant_center: feed health score=%d for %s on %s", score, client_id, iso)
    return score


def detect_resolved_issues(client_id: str, snapshot_date: date) -> None:
    """Marca issues do dia anterior que não apareceram hoje como resolvidas."""
    sb           = get_supabase()
    today_iso    = snapshot_date.isoformat()
    previous_iso = (snapshot_date - timedelta(days=1)).isoformat()

    yesterday = list(_snapshot_rows(
        sb, "merchant_product_issues", "id,product_id,code,destination",
        {"client_id": client_id, "snapshot_date": previous_iso, "is_resolved": False},
    ))
    if not yesterday:
        return
    today_keys = {
        (r["product_id"], r["code"], r.get("destination") or "")
        for r in _feed_detail_rows(
            sb, "merchant_product_issues", "product_id,code,destination",
            {"client_id": client_id, "snapshot_date": today_iso},
            _feed_product_ranges(sb, {"client_id": client_id, "snapshot_date": today_iso}),
        )
    }

    resolved_now = datetime.now(timezone.utc).isoformat()
    for row in yesterday:
        key = (row["product_id"], row["code"], row.get("destination") or "")
        if key not in today_keys:
            try:
                sb.table("merchant_product_issues").update({
                    "is_resolved": True,
                    "resolved_at": resolved_now,
                }).eq("id", row["id"]).execute()
            except Exception as exc:
                logger.warning("merchant_center resolve issue failed: %s", type(exc).__name__)


# ── Full daily sync ───────────────────────────────────────────────────────────

def sync_client(client_id: str) -> dict:
    """Sync completo de um cliente. Retorna resumo."""
    sb = get_supabase()
    row = (
        sb.table("clients")
        .select("id,pixel_id,merchant_center_id,merchant_center_refresh_token,currency")
        .eq("id", client_id)
        .limit(1)
        .execute()
    ).data
    if not row:
        return {"error": "client not found"}
    c = crypto.decrypt_client_secrets(row[0])

    merchant_id   = c.get("merchant_center_id")
    refresh_token = c.get("merchant_center_refresh_token")
    pixel         = c.get("pixel_id") or client_id

    if not (merchant_id and refresh_token):
        logger.debug("merchant_center: %s not configured", pixel)
        return {"skipped": True, "reason": "not configured"}

    if not (settings.GOOGLE_ADS_OAUTH_CLIENT_ID and settings.GOOGLE_ADS_OAUTH_CLIENT_SECRET):
        return {"error": "missing GOOGLE_ADS_OAUTH_CLIENT_ID/SECRET in env"}

    access_token = _get_access_token(refresh_token)
    if not access_token:
        logger.error("merchant_center: could not get access token for %s", pixel)
        return {"error": "token_refresh_failed"}

    # Collect yesterday (data completa do dia fechado)
    yesterday = date.today() - timedelta(days=1)

    try:
        account = _account_path(merchant_id)
        products_rows, status_rows, issue_rows = _catalog_payload(
            client_id, yesterday,
            _pages("GET", f"products/v1/{account}/products", access_token, "list products", "products"),
        )
        reports_path = f"reports/v1/{account}/reports:search"
        performance_query = f"""
            SELECT offer_id, store_type, marketing_method, impressions, clicks, conversions, conversion_value
            FROM product_performance_view
            WHERE date = '{yesterday.isoformat()}'
        """
        performance_rows, incomplete_performance = _performance_payload(
            client_id, yesterday,
            _pages("POST", reports_path, access_token, "product performance", "results", query=performance_query),
            products_rows, c.get("currency"),
        )
        benchmark_query = """
            SELECT id, price, benchmark_price, report_country_code
            FROM price_competitiveness_product_view
            WHERE report_country_code = 'BR'
        """
        benchmark_rows = _benchmark_payload(
            client_id, yesterday,
            _pages("POST", reports_path, access_token, "price competitiveness", "results", query=benchmark_query),
        )

        # Complete upstream pagination and adaptation before changing any snapshot table.
        products = _batch_upsert(sb, "merchant_products", products_rows, "client_id,product_id,snapshot_date")
        statuses = _batch_upsert(sb, "merchant_product_statuses", status_rows, "client_id,product_id,destination,snapshot_date")
        issues = _batch_upsert(sb, "merchant_product_issues", issue_rows, "client_id,product_id,code,destination,snapshot_date")
        performance = _batch_upsert(sb, "merchant_product_performance", performance_rows, "client_id,product_id,destination,date")
        benchmarks = _batch_upsert(sb, "merchant_price_benchmarks", benchmark_rows, "client_id,product_id,country,snapshot_date")
        detect_resolved_issues(client_id, yesterday)
        score          = calculate_feed_health_snapshot(client_id, yesterday)

        sb.table("clients").update({
            "merchant_center_last_sync_at": datetime.now(timezone.utc).isoformat(),
        }).eq("id", client_id).execute()

    except MerchantRequestError as exc:
        logger.warning("merchant_center: sync failed for %s: %s", pixel, exc)
        if exc.status in (401, 403):
            return {"error": "unauthorized", "detail": str(exc)}
        return {"error": "merchant_api_failed", "detail": str(exc)}
    except Exception as exc:
        logger.error("merchant_center: sync failed for %s: %s", pixel, type(exc).__name__)
        return {"error": "merchant_sync_failed"}

    if incomplete_performance:
        logger.warning("merchant_center: %d incompatible performance rows for %s", incomplete_performance, pixel)

    return {
        "client_id": client_id,
        "date":      yesterday.isoformat(),
        "products":  products,
        "statuses":  statuses,
        "issues":    issues,
        "performance": performance,
        "performance_rows_skipped": incomplete_performance,
        "benchmarks": benchmarks,
        "feed_health_score": score,
    }


def run_daily_sync_all_clients() -> dict:
    """Cron entry-point: sync de todos os clientes com Merchant Center configurado."""
    sb = get_supabase()
    clients = (
        sb.table("clients")
        .select("id,pixel_id")
        .not_.is_("merchant_center_id", "null")
        .not_.is_("merchant_center_refresh_token", "null")
        .eq("is_active", True)
        .execute()
    ).data or []

    logger.info("merchant_center: starting daily sync for %d clients", len(clients))
    total_rows = 0
    errors: list[str] = []
    for c in clients:
        try:
            result = sync_client(c["id"])
            logger.info("merchant_center: %s → %s", c.get("pixel_id"), result)
            if isinstance(result, dict):
                if result.get("error"):
                    errors.append(f"{c.get('pixel_id')}: {result.get('error')}")
                else:
                    total_rows += int(result.get("products") or 0)
        except Exception as exc:
            errors.append(f"{c.get('pixel_id')}: {type(exc).__name__}")
            logger.error("merchant_center: sync failed for %s: %s", c.get("pixel_id"), exc)
        time.sleep(5)   # espaça clientes para não bater rate limit global

    return {"clients": len(clients), "rows": total_rows, "errors": errors}


# ── Dashboard queries ─────────────────────────────────────────────────────────

def get_feed_health(client_id: str, days: int = 30) -> list[dict]:
    """Histórico do Feed Health Score para o gráfico."""
    sb     = get_supabase()
    since  = (date.today() - timedelta(days=days)).isoformat()
    return (
        sb.table("merchant_feed_health_snapshots")
        .select("snapshot_date,feed_health_score,total_products,approved_products,disapproved_products,total_errors,total_warnings,products_above_market_price,top_issue_codes")
        .eq("client_id", client_id)
        .gte("snapshot_date", since)
        .order("snapshot_date")
        .execute()
    ).data or []


def get_latest_snapshot(client_id: str) -> Optional[dict]:
    rows = (
        get_supabase()
        .table("merchant_feed_health_snapshots")
        .select("*")
        .eq("client_id", client_id)
        .order("snapshot_date", desc=True)
        .limit(1)
        .execute()
    ).data
    return rows[0] if rows else None


def get_products(
    client_id: str,
    snapshot_date: str,
    status_filter: Optional[str] = None,
    availability_filter: Optional[str] = None,
    page: int = 1,
    per_page: int = 50,
) -> dict:
    sb  = get_supabase()
    offset = (page - 1) * per_page

    q = (
        sb.table("merchant_products")
        .select("product_id,title,brand,price,availability,image_link,google_product_category")
        .eq("client_id", client_id)
        .eq("snapshot_date", snapshot_date)
    )
    if availability_filter:
        q = q.eq("availability", availability_filter)

    products = q.offset(offset).limit(per_page).execute().data or []

    if status_filter and products:
        product_ids = [p["product_id"] for p in products]
        statuses = (
            sb.table("merchant_product_statuses")
            .select("product_id,approval_status")
            .eq("client_id", client_id)
            .eq("snapshot_date", snapshot_date)
            .in_("product_id", product_ids)
            .execute()
        ).data or []
        status_map = {s["product_id"]: s["approval_status"] for s in statuses}
        if status_filter != "all":
            products = [p for p in products if status_map.get(p["product_id"]) == status_filter]
        for p in products:
            p["approval_status"] = status_map.get(p["product_id"])

    return {"products": products, "page": page, "per_page": per_page}


def get_top_issues(client_id: str, snapshot_date: str, limit: int = 20) -> list[dict]:
    from ..database import paginate_query

    sb = get_supabase()
    issues = paginate_query(
        lambda: (
            sb.table("merchant_product_issues")
            .select("code,severity,description,product_id,documentation_url,resolution")
            .eq("client_id", client_id)
            .eq("snapshot_date", snapshot_date)
            .eq("is_resolved", False)
            .order("id")
        )
    )

    grouped: dict[str, dict] = {}
    for i in issues:
        k = (i["code"], i.get("severity", "warning"))
        if k not in grouped:
            grouped[k] = {
                "code":             i["code"],
                "severity":         i.get("severity"),
                "description":      i.get("description"),
                "documentation_url": i.get("documentation_url"),
                "resolution":       i.get("resolution"),
                "affected_products": [],
            }
        grouped[k]["affected_products"].append(i["product_id"])

    result = []
    for v in sorted(grouped.values(), key=lambda x: (x["severity"] != "error", -len(x["affected_products"]))):
        result.append({**v, "count": len(v["affected_products"])})
    return result[:limit]


def get_price_summary(client_id: str, snapshot_date: str) -> dict:
    from ..database import paginate_query

    sb = get_supabase()
    rows = paginate_query(
        lambda: (
            sb.table("merchant_price_benchmarks")
            .select("product_id,product_price,benchmark_price,price_difference_pct,competitive_status")
            .eq("client_id", client_id)
            .eq("snapshot_date", snapshot_date)
            .order("id")
        )
    )

    total        = len(rows)
    competitive  = sum(1 for r in rows if r.get("competitive_status") == "competitive")
    above_market = sum(1 for r in rows if r.get("competitive_status") == "above_market")
    below_market = sum(1 for r in rows if r.get("competitive_status") == "below_market")
    diffs        = [r["price_difference_pct"] for r in rows if r.get("price_difference_pct") is not None]
    avg_diff     = round(sum(diffs) / len(diffs), 2) if diffs else None

    top_above = sorted(
        [r for r in rows if r.get("competitive_status") == "above_market"],
        key=lambda x: -(x.get("price_difference_pct") or 0)
    )[:10]

    return {
        "total_with_benchmark": total,
        "competitive": competitive,
        "above_market": above_market,
        "below_market": below_market,
        "competitive_pct": round(competitive / total * 100, 1) if total else None,
        "avg_price_difference_pct": avg_diff,
        "top_above_market": top_above,
    }
