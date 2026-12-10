"""
Shopify API Sync — importa pedidos pagos via Admin API (polling).

Usado para clientes que querem dados de receita no dashboard mas não
instalam webhooks nem o pixel de tracking. Roda a cada hora via APScheduler
para clientes com shopify_sync_enabled = true.

A tabela orders tem UNIQUE(client_id, platform_order_id), então rodar o sync
múltiplas vezes é seguro — pedidos já importados são atualizados (upsert).
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import parse_qs, urlparse

import httpx

from ..database import get_supabase
from ..core import send_guard, tracking_reconciliation
from ..services import crypto, ga4 as ga4_svc, meta_capi, writer
from ..services.adapters.shopify_adapter import ShopifyAdapter

logger = logging.getLogger(__name__)

_SHOPIFY_API_VERSION = "2024-10"

# POS and draft sources that never go to Meta CAPI
_OFFLINE_SOURCE_NAMES = frozenset({"pos", "iphone", "android", "shopify_draft_order"})
_PAGE_SIZE           = 250
_ORDER_FIELDS        = (
    "id,name,order_number,email,phone,total_price,subtotal_price,total_discounts,"
    "total_shipping_price_set,total_tax,current_subtotal_price,current_total_price,"
    "total_outstanding,currency,financial_status,fulfillment_status,"
    "created_at,updated_at,processed_at,cancelled_at,source_name,landing_site,referring_site,"
    "line_items,refunds,customer,shipping_address,billing_address,note_attributes,"
    "browser_ip,client_details,checkout_token,cart_token,test,order_status_url"
)



def _cancel_voided_in_meta(client: dict) -> int:
    """Poll recently-voided Shopify orders and send $0 CAPI to Meta.

    When a customer abandons a PIX/boleto payment the Shopify browser pixel
    has already fired Purchase on the thank-you page. This function sends a
    matching CAPI event with value=0 using the same order_id as event_id so
    Meta replaces the false R$X conversion with R$0.

    Returns the number of cancellation events successfully sent.
    """
    client_uuid = client["id"]
    if send_guard.sends_blocked(client_uuid, "meta_cancel_sync"):
        return 0
    domain      = (client.get("shopify_domain") or "").strip().rstrip("/")
    token       = client.get("shopify_access_token") or ""
    pixel_id    = client.get("meta_pixel_id") or ""
    capi_token  = client.get("meta_access_token") or ""

    if not all([domain, token, pixel_id, capi_token]):
        return 0

    since = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    url = f"https://{domain}/admin/api/{_SHOPIFY_API_VERSION}/orders.json"
    params = {
        "financial_status": "voided",
        "status":           "any",
        "limit":            50,
        "fields": (
            "id,name,source_name,landing_site,note_attributes,"
            "total_price,currency,email,phone,customer,line_items,created_at"
        ),
        "updated_at_min": since,
    }
    headers = {"X-Shopify-Access-Token": token}

    try:
        resp = httpx.get(url, headers=headers, params=params, timeout=20.0)
        resp.raise_for_status()
        orders = resp.json().get("orders", [])
    except Exception as exc:
        logger.warning("_cancel_voided_in_meta: Shopify fetch failed for %s: %s", client_uuid, exc)
        return 0

    adapter   = ShopifyAdapter()
    cancelled = 0

    for order in orders:
        source_name = (order.get("source_name") or "").lower()
        if source_name in _OFFLINE_SOURCE_NAMES:
            continue

        # Only cancel orders that originated from Meta channels
        attrs   = {a["name"]: a["value"] for a in (order.get("note_attributes") or [])}
        landing = order.get("landing_site") or ""
        has_meta_signal = (
            attrs.get("_fbp")
            or attrs.get("_fbc")
            or attrs.get("_fbclid")
            or "fbclid=" in landing
            or "facebook.com" in landing
            or "instagram.com" in landing
        )
        if not has_meta_signal:
            continue

        try:
            event = adapter.normalize(
                payload=order,
                client_id=client_uuid,
                headers={"x-shopify-topic": "orders/paid"},
            )
            ok, err = meta_capi.send_purchase(
                pixel_id, capi_token, event, value_override=0.0
            )
            if ok:
                cancelled += 1
                logger.info(
                    "shopify_sync: voided order %s — $0 CAPI sent to Meta",
                    order.get("id"),
                )
            else:
                logger.warning(
                    "shopify_sync: $0 CAPI failed for voided order %s: %s",
                    order.get("id"), err,
                )
        except Exception as exc:
            logger.warning(
                "shopify_sync: error processing voided order %s: %s",
                order.get("id"), exc,
            )

    return cancelled


def _dispatch_ga4_purchase(
    raw_order: dict,
    event: "writer.NormalizedEvent",  # type: ignore[name-defined]
    measurement_id: str,
    api_secret: str,
) -> None:
    """
    Send a GA4 Measurement Protocol purchase event for an order.

    Skips orders older than 72h (GA4 rejects stale events).
    Extracts _ga cookie relayed by the GTM snippet via cart note_attribute
    so GA4 can link the server-side event to the original browser session.
    GA4 deduplicates purchase events by transaction_id, so credit-card orders
    that already fired client-side on the thank-you page are not double-counted.
    PIX orders (customer leaves the site before thank-you loads) are captured
    exclusively by this server-side dispatch.
    """
    if send_guard.sends_blocked(getattr(event, "client_id", None), "shopify_sync_ga4"):
        return
    # GA4 rejects events older than 72h — skip historical backfill rows
    paid_at = raw_order.get("processed_at") or raw_order.get("created_at") or ""
    if paid_at:
        try:
            order_dt = datetime.fromisoformat(paid_at.replace("Z", "+00:00"))
            if (datetime.now(timezone.utc) - order_dt).total_seconds() > 72 * 3600:
                return
        except Exception:
            pass

    # _ga cookie relayed by GTM snippet in cart note_attributes → "_ga": "GA1.2.xxx.yyy"
    attrs = {a["name"]: a["value"] for a in (raw_order.get("note_attributes") or [])}
    ga_raw = attrs.get("_ga") or ""
    ga_client_id = None
    if ga_raw.startswith("GA1."):
        parts = ga_raw.split(".")
        if len(parts) >= 4:
            # GA4 MP client_id format: "1234567890.9876543210"
            ga_client_id = ".".join(parts[2:])

    try:
        ga4_svc.send_purchase(measurement_id, api_secret, event, ga_client_id=ga_client_id)
        logger.info(
            "shopify_sync: GA4 purchase sent for order %s (ga_client_id=%s)",
            raw_order.get("id"), ga_client_id or "synthetic",
        )
    except Exception as exc:
        logger.warning("shopify_sync: GA4 dispatch failed for order %s: %s", raw_order.get("id"), exc)


def _parse_next_link(link_header: str) -> Optional[str]:
    """Extract the `next` page URL from a Shopify Link header."""
    for part in link_header.split(","):
        url_part, *rel_parts = part.strip().split(";")
        if any("next" in r for r in rel_parts):
            return url_part.strip().strip("<>")
    return None


_RECONCILE_LOOKBACK_DAYS = 7


def _topic_for_shopify_order(order: dict) -> str:
    """Choose the canonical Shopify topic that preserves lifecycle semantics on upsert."""
    fin = (order.get("financial_status") or "").strip().lower()
    if order.get("cancelled_at") or fin in ("voided", "refunded"):
        return "orders/cancelled"
    if fin in ("paid", "partially_refunded"):
        return "orders/paid"
    return "orders/updated"


def sync_client(
    client: dict,
    since: Optional[datetime] = None,
    *,
    until: Optional[datetime] = None,
    full_backfill: bool = False,
    reconcile_days: int = _RECONCILE_LOOKBACK_DAYS,
    date_filter_field: str = "updated_at",
    page_pause_seconds: float = 0.0,
    update_last_sync_at: bool = True,
) -> dict:
    """
    Pull orders (all financial & lifecycle statuses) from Shopify Admin API and
    reconcile them continuously into `orders` and `public.refunds`.

    Guarantees Business Truth integrity even if a real-time webhook fails:
      - Rolling 7-day reconciliation window (`reconcile_days=7` by default on hourly runs)
      - Updates `order_source_name` (separating POS/offline from digital sales)
      - Updates `paid_at`, `cancelled_at`, and `financial_status` (paid/partially_refunded/refunded/voided)
      - Syncs inline `refunds[]` idempotently into `public.refunds`
      - Dispatches GA4 server-side purchase ONLY for online, paid, non-cancelled orders

    Returns:
        {"imported": int, "cancelled_updated": int, "refunds_synced": int, "errors": int, "since": str}
    """
    domain = (
        (client.get("shopify_domain") or client.get("shopify_store_domain") or "")
        .strip()
        .replace("https://", "")
        .replace("http://", "")
        .rstrip("/")
    )
    token  = client.get("shopify_access_token") or ""
    client_uuid = client["id"]

    # GA4 Measurement Protocol — optional, captures PIX purchases server-side
    ga4_mid    = client.get("ga4_measurement_id") or ""
    ga4_secret = client.get("ga4_api_secret") or ""

    if not domain or not token:
        logger.warning("shopify_sync: client %s has no domain/token — skipping", client_uuid)
        return {"imported": 0, "cancelled_updated": 0, "refunds_synced": 0, "errors": 0, "skipped": True}

    # Determine time window: on scheduled hourly runs, always look back at least
    # `reconcile_days` (default 7 days) so cancellations, refunds, and source_name
    # updates are healed continuously even if a webhook failed.
    now_utc = datetime.now(timezone.utc)
    if full_backfill:
        since_dt = None
    elif since:
        since_dt = since
    else:
        rolling_floor = now_utc - timedelta(days=max(1, int(reconcile_days)))
        since_dt = rolling_floor
        raw = client.get("shopify_last_sync_at")
        if raw:
            try:
                last_dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00")) - timedelta(minutes=5)
                if last_dt < rolling_floor:
                    since_dt = last_dt
            except Exception:
                since_dt = rolling_floor

    adapter           = ShopifyAdapter()
    imported          = 0
    cancelled_updated = 0
    refunds_synced    = 0
    errors            = 0
    next_url: Optional[str] = (
        f"https://{domain}/admin/api/{_SHOPIFY_API_VERSION}/orders.json"
    )
    # Fetch ALL statuses (paid, partially_refunded, refunded, voided, cancelled, pending)
    # so cancellations and refunds are never missed by the reconciliation pass.
    params: Optional[dict] = {
        "status": "any",
        "limit":  _PAGE_SIZE,
        "fields": _ORDER_FIELDS,
    }
    min_key = "created_at_min" if date_filter_field == "created_at" else "updated_at_min"
    max_key = "created_at_max" if date_filter_field == "created_at" else "updated_at_max"
    if since_dt:
        params[min_key] = since_dt.isoformat()
    if until:
        params[max_key] = until.isoformat()

    headers = {"X-Shopify-Access-Token": token}

    while next_url:
        try:
            resp = httpx.get(
                next_url,
                headers=headers,
                params=params,
                timeout=30.0,
            )
            params = None  # pagination URL already carries params

            if resp.status_code == 429:
                # Shopify rate limit — back off and retry once
                import time; time.sleep(2)
                resp = httpx.get(next_url, headers=headers, timeout=30.0)

            if resp.status_code != 200:
                logger.error(
                    "shopify_sync: HTTP %s for client %s: %s",
                    resp.status_code, client_uuid, resp.text[:200],
                )
                break

            orders = resp.json().get("orders", [])
            for order in orders:
                try:
                    topic = _topic_for_shopify_order(order)
                    fin = (order.get("financial_status") or "").strip().lower()
                    src = (order.get("source_name") or "").strip().lower()
                    is_cancelled = bool(order.get("cancelled_at")) or fin in ("voided", "refunded")
                    raw_refunds = order.get("refunds") or []

                    event = adapter.normalize(
                        payload=order,
                        client_id=client_uuid,
                        headers={"x-shopify-topic": topic},
                    )
                    # write_order persists order_source_name, paid_at, cancelled_at,
                    # financial_status AND syncs inline refunds[] idempotently.
                    order_uuid = writer.write_order(client_uuid, None, event)
                    imported += 1

                    if is_cancelled:
                        cancelled_updated += 1
                    if isinstance(raw_refunds, list) and raw_refunds:
                        refunds_synced += len(raw_refunds)

                    # Noro Tracking v4.3 — order↔visit reconciliation (shadow mode; never raises).
                    if not is_cancelled and src not in _OFFLINE_SOURCE_NAMES:
                        tracking_reconciliation.record_from_webhook(client_uuid, event, order_uuid)

                    # GA4 server-side purchase — ONLY for online, paid, non-cancelled orders.
                    if (
                        ga4_mid
                        and ga4_secret
                        and fin == "paid"
                        and not order.get("cancelled_at")
                        and src not in _OFFLINE_SOURCE_NAMES
                    ):
                        _dispatch_ga4_purchase(order, event, ga4_mid, ga4_secret)

                except Exception as exc:
                    logger.warning(
                        "shopify_sync: failed to import order %s: %s",
                        order.get("id"), exc,
                    )
                    errors += 1

            next_url = _parse_next_link(resp.headers.get("Link", ""))
            if next_url and page_pause_seconds > 0:
                import time
                time.sleep(page_pause_seconds)

        except Exception as exc:
            logger.error("shopify_sync: page fetch error for client %s: %s", client_uuid, exc)
            break

    # Persist last sync timestamp only on successful run
    if update_last_sync_at and (imported > 0 or errors == 0):
        try:
            get_supabase().table("clients").update({
                "shopify_last_sync_at": datetime.now(timezone.utc).isoformat(),
            }).eq("id", client_uuid).execute()
        except Exception as exc:
            logger.warning("shopify_sync: failed to update last_sync_at: %s", exc)

    logger.info(
        "shopify_sync: client %s — imported=%d cancelled=%d refunds=%d errors=%d since=%s",
        client_uuid, imported, cancelled_updated, refunds_synced, errors,
        since_dt.isoformat() if since_dt else "all-time",
    )
    return {
        "imported":          imported,
        "cancelled_updated": cancelled_updated,
        "refunds_synced":    refunds_synced,
        "errors":            errors,
        "since":             since_dt.isoformat() if since_dt else "all-time",
    }


def _client_needs_revenue_backfill(client_uuid: str, lookback_days: int = 60) -> bool:
    """Return True if the client has orders in the last `lookback_days` missing `subtotal_price`."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, int(lookback_days)))).isoformat()
    try:
        res = (
            get_supabase()
            .table("orders")
            .select("id")
            .eq("client_id", client_uuid)
            .gte("created_at", cutoff)
            .is_("subtotal_price", "null")
            .limit(1)
            .execute()
        )
        return bool(res and res.data)
    except Exception as exc:
        logger.debug("shopify_sync: backfill probe warning for %s: %s", client_uuid, exc)
        return False


def backfill_client_batched(
    client: dict,
    *,
    days: int = 60,
    batch_days: int = 10,
    page_pause_seconds: float = 0.25,
) -> dict:
    """
    Backfill a client's Shopify orders over `[now - days, now]` in small `batch_days`
    windows (`created_at_min`/`created_at_max`), populating the 6 migration-096
    financial breakdown columns and healing missing orders without overloading the DB.
    """
    now_utc = datetime.now(timezone.utc)
    start_utc = now_utc - timedelta(days=max(1, int(days)))
    step = timedelta(days=max(1, int(batch_days)))

    total_imported = 0
    total_cancelled = 0
    total_refunds = 0
    total_errors = 0
    batches_run = 0

    cursor = start_utc
    while cursor < now_utc:
        window_end = min(cursor + step, now_utc)
        res = sync_client(
            client,
            since=cursor,
            until=window_end,
            date_filter_field="created_at",
            page_pause_seconds=page_pause_seconds,
            update_last_sync_at=False,
        )
        total_imported += int(res.get("imported") or 0)
        total_cancelled += int(res.get("cancelled_updated") or 0)
        total_refunds += int(res.get("refunds_synced") or 0)
        total_errors += int(res.get("errors") or 0)
        batches_run += 1
        cursor = window_end

    if total_imported > 0 or total_errors == 0:
        try:
            get_supabase().table("clients").update({
                "shopify_last_sync_at": datetime.now(timezone.utc).isoformat(),
            }).eq("id", client["id"]).execute()
        except Exception as exc:
            logger.warning("shopify_sync: backfill last_sync_at update failed: %s", exc)

    return {
        "imported": total_imported,
        "cancelled_updated": total_cancelled,
        "refunds_synced": total_refunds,
        "errors": total_errors,
        "batches": batches_run,
        "days": days,
    }


def _load_sync_enabled_clients() -> list[dict]:
    sb = get_supabase()
    return (
        sb.table("clients")
        .select(
            "id, client_id, shopify_domain, shopify_store_domain, shopify_access_token, "
            "shopify_last_sync_at, shopify_sync_enabled, "
            "meta_pixel_id, meta_access_token, "
            "ga4_measurement_id, ga4_api_secret"
        )
        .eq("is_active", True)
        .eq("shopify_sync_enabled", True)
        .execute()
    ).data or []


def run_hourly_for_all_clients() -> dict:
    """APScheduler entry point: sync all clients with shopify_sync_enabled = true."""
    rows = _load_sync_enabled_clients()
    total_imported = 0
    errors: list[str] = []

    for row in rows:
        slug = row.get("client_id") or row.get("id")
        try:
            client = crypto.decrypt_client_secrets(row)
            res = sync_client(client)
            total_imported += int(res.get("imported") or 0)
            if res.get("errors"):
                errors.append(f"{slug}: {res['errors']} order error(s)")
            cancelled = _cancel_voided_in_meta(client)
            if cancelled:
                logger.info(
                    "shopify_sync: %d voided order(s) cancelled in Meta for client %s",
                    cancelled, row.get("id"),
                )
        except Exception as exc:
            logger.error("shopify_sync: error for client %s: %s", slug, exc)
            errors.append(f"{slug}: {type(exc).__name__}")

    return {"clients": len(rows), "rows": total_imported, "errors": errors}


def run_nightly_reconciliation_all_clients(
    *,
    reconcile_days: int = 30,
    backfill_days: int = 60,
    batch_days: int = 10,
    page_pause_seconds: float = 0.25,
) -> dict:
    """
    Overnight batched reconciliation (04:30 UTC / 01:30 BRT):
      - If a client still has orders in the last 60d missing `subtotal_price`,
        runs a batched 60-day chunked backfill (10-day windows) to populate
        all 6 migration-096 financial breakdown columns and heal missing orders.
      - Otherwise runs a 30-day rolling reconciliation (`updated_at_min`) so
        late cancellations and refunds stay reconciled against Shopify Admin API.
    """
    rows = _load_sync_enabled_clients()
    total_imported = 0
    errors: list[str] = []
    modes: dict[str, str] = {}

    for row in rows:
        slug = row.get("client_id") or row.get("id")
        try:
            client = crypto.decrypt_client_secrets(row)
            if _client_needs_revenue_backfill(client["id"], lookback_days=backfill_days):
                modes[str(slug)] = f"backfill_{backfill_days}d"
                res = backfill_client_batched(
                    client,
                    days=backfill_days,
                    batch_days=batch_days,
                    page_pause_seconds=page_pause_seconds,
                )
            else:
                modes[str(slug)] = f"reconcile_{reconcile_days}d"
                res = sync_client(
                    client,
                    reconcile_days=reconcile_days,
                    page_pause_seconds=page_pause_seconds,
                )
            total_imported += int(res.get("imported") or 0)
            if res.get("errors"):
                errors.append(f"{slug}: {res['errors']} order error(s)")
        except Exception as exc:
            logger.error("shopify_nightly_reconcile: error for client %s: %s", slug, exc)
            errors.append(f"{slug}: {type(exc).__name__}")

    return {"clients": len(rows), "rows": total_imported, "errors": errors, "modes": modes}
