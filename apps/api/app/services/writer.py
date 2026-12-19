"""
Structured writers: persist NormalizedEvent to the v2.0 schema tables.

Flow:
  pixel event  → tracking_events  (+ upsert visitors)
  webhook order → orders           (+ upsert visitors + webhook_deliveries)

All functions are best-effort: they log errors but never raise,
so a DB write failure never breaks the HTTP response.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Optional
import json

import os

from ..core.pii import email_hash, pii_fields
from ..database import get_supabase
from ..models.events import NormalizedEvent, EventType

logger = logging.getLogger(__name__)

# Maps our EventType values → tracking_events.event_type CHECK constraint values
_TRACKING_EVENT_TYPE_MAP: dict[str, str] = {
    "page.viewed":          "pageview",
    "product.viewed":       "view_product",
    "cart.created":         "add_to_cart",
    "cart.updated":         "add_to_cart",
    "checkout.started":     "begin_checkout",
    "checkout.completed":   "purchase",
    "order.created":        "purchase",
    "order.paid":           "purchase",
    "order.updated":        "custom",
    "order.cancelled":      "custom",
    "order.fulfilled":      "custom",
    "customer.created":     "custom",
    "custom":               "custom",
}


# ── Client resolution ─────────────────────────────────────────────────────────

# In-process cache: pixel_id → client UUID. Only successful lookups are cached
# so a new/re-activated client is picked up on the very next request.
# The dict is bounded by the number of active clients (tens, not thousands).
_client_uuid_cache: dict[str, str] = {}



# ── Customer PII (LGPD) ───────────────────────────────────────────────────────
# Customers are identified by email_hash / phone_hash (see core/pii.py).
# Raw email/phone are NOT stored unless STORE_RAW_CUSTOMER_PII=true (kept only
# as an emergency rollback switch).

def _store_raw_pii() -> bool:
    return os.environ.get("STORE_RAW_CUSTOMER_PII", "").strip().lower() in ("1", "true", "yes")


def _raw_email(email: Optional[str]) -> Optional[str]:
    return email.strip().lower() if (email and _store_raw_pii()) else None


def _raw_phone(phone: Optional[str]) -> Optional[str]:
    return phone if (phone and _store_raw_pii()) else None

def resolve_client_uuid(pixel_id: str) -> Optional[str]:
    """
    Resolve pixel_id (TEXT passed in the URL) → clients.id (UUID).
    Returns None if the client is not found or inactive.
    """
    if pixel_id in _client_uuid_cache:
        return _client_uuid_cache[pixel_id]
    try:
        result = (
            get_supabase()
            .table("clients")
            .select("id")
            .eq("pixel_id", pixel_id)
            .eq("is_active", True)
            .limit(1)
            .execute()
        )
        if result and result.data:
            uuid = result.data[0]["id"]
            _client_uuid_cache[pixel_id] = uuid
            return uuid
    except Exception as exc:
        logger.debug("resolve_client_uuid(%s): %s", pixel_id, exc)
    return None


def invalidate_client_cache(pixel_id: str) -> None:
    """Remove a client from the in-process cache (call after client updates)."""
    _client_uuid_cache.pop(pixel_id, None)


# ── Visitor upsert ─────────────────────────────────────────────────────────────

def upsert_visitor_by_cookie(
    client_uuid: str,
    visitor_cookie_id: str,
    utm_source: Optional[str] = None,
    utm_medium: Optional[str] = None,
    utm_campaign: Optional[str] = None,
    first_platform: str = "pixel",
    gclid: Optional[str] = None,
    fbclid: Optional[str] = None,
    fbp: Optional[str] = None,
    fbc: Optional[str] = None,
    cart_token: Optional[str] = None,
    ga_client_id: Optional[str] = None,
    ttclid: Optional[str] = None,
    ttp: Optional[str] = None,
    epik: Optional[str] = None,
) -> Optional[str]:
    """
    Upsert visitor keyed on (client_id, visitor_id).
    Also persists gclid/fbclid/ttclid/ttp/epik for Google Ads / Meta / TikTok / Pinterest attribution.
    Returns the visitor UUID or None on failure.
    """
    if not visitor_cookie_id:
        return None
    try:
        sb = get_supabase()
        existing = (
            sb.table("visitors")
            .select("id,total_pageviews,gclid,fbclid,fbp,fbc,cart_token,ga_client_id,ttclid,ttp,epik,utm_history")
            .eq("client_id", client_uuid)
            .eq("visitor_id", visitor_cookie_id)
            .limit(1)
            .execute()
        )
        if existing and existing.data:
            row = existing.data[0]
            update: dict = {
                "last_seen_at": "now()",
                "total_pageviews": (row.get("total_pageviews") or 0) + 1,
            }
            # First touch wins for attribution identifiers
            if gclid        and not row.get("gclid"):        update["gclid"]        = gclid
            if fbclid       and not row.get("fbclid"):       update["fbclid"]       = fbclid
            if fbp          and not row.get("fbp"):          update["fbp"]          = fbp
            if fbc          and not row.get("fbc"):          update["fbc"]          = fbc
            if cart_token   and not row.get("cart_token"):   update["cart_token"]   = cart_token
            if ga_client_id and not row.get("ga_client_id"): update["ga_client_id"] = ga_client_id
            if ttclid       and not row.get("ttclid"):       update["ttclid"]       = ttclid
            if ttp          and not row.get("ttp"):          update["ttp"]          = ttp
            if epik         and not row.get("epik"):         update["epik"]         = epik
            # Append to utm_history for multi-touch attribution
            if utm_source:
                history = row.get("utm_history") or []
                if not isinstance(history, list):
                    history = []
                last_source = history[-1].get("source") if history else None
                last_campaign = history[-1].get("campaign") if history else None
                if utm_source != last_source or utm_campaign != last_campaign:
                    history.append({
                        "ts":       datetime.now(timezone.utc).isoformat(),
                        "source":   utm_source,
                        "medium":   utm_medium,
                        "campaign": utm_campaign,
                    })
                    update["utm_history"] = history[-20:]  # keep last 20 touches
            sb.table("visitors").update(update).eq("id", row["id"]).execute()
            return row["id"]

        # New visitor
        insert_row: dict = {
            "client_id": client_uuid,
            "visitor_id": visitor_cookie_id,
            "first_utm_source": utm_source,
            "first_utm_medium": utm_medium,
            "first_utm_campaign": utm_campaign,
            "first_platform": first_platform,
            "total_pageviews": 1,
        }
        if gclid:        insert_row["gclid"]        = gclid
        if fbclid:       insert_row["fbclid"]       = fbclid
        if fbp:          insert_row["fbp"]          = fbp
        if fbc:          insert_row["fbc"]          = fbc
        if cart_token:   insert_row["cart_token"]   = cart_token
        if ga_client_id: insert_row["ga_client_id"] = ga_client_id
        if ttclid:       insert_row["ttclid"]       = ttclid
        if ttp:          insert_row["ttp"]          = ttp
        if epik:         insert_row["epik"]         = epik

        insert_result = sb.table("visitors").insert(insert_row).execute()
        if insert_result and insert_result.data:
            return insert_result.data[0]["id"]
    except Exception as exc:
        logger.warning("upsert_visitor_by_cookie: %s", exc)
    return None


def upsert_visitor_by_email(
    client_uuid: str,
    email: Optional[str],
    phone: Optional[str] = None,
    platform_customer_id: Optional[str] = None,
    platform: str = "shopify",
    cart_token: Optional[str] = None,
    visitor_cookie_id: Optional[str] = None,
    fbp: Optional[str] = None,
    fbc: Optional[str] = None,
    gclid: Optional[str] = None,
    ga_client_id: Optional[str] = None,
    ttclid: Optional[str] = None,
    ttp: Optional[str] = None,
    epik: Optional[str] = None,
) -> Optional[str]:
    """
    Find or create a visitor from an order's customer email/phone.

    Lookup priority (highest match-quality first):
      1. visitor_cookie_id (_etv injected as cart attribute) — direct link to
         the exact browse session, so we inherit fbp/fbc/UTM. This is the
         strongest signal and works even when the customer is redirected to
         an external payment gateway (PIX, Mercado Pago) and never returns
         to the Shopify thank-you page.
      2. Email match — visitor already linked (e.g. previous purchase).
      3. cart_token match — fallback for the legacy flow when checkout_started
         pixel event captured the cart but the cookie wasn't injected as
         note_attribute.
      4. Create new visitor — last resort, no browse signal will be inherited.

    On match, attaches any new identifiers (email/phone/fbp/fbc/...) using
    first-touch-wins semantics — never overwrites an existing non-null value.
    """
    if not (email or platform_customer_id or cart_token or visitor_cookie_id):
        return None
    try:
        sb = get_supabase()

        # ── 1. Lookup by visitor_cookie_id (_etv) ─────────────────────────
        if visitor_cookie_id and client_uuid:
            by_cookie = (
                sb.table("visitors")
                .select("id, email_hash, phone_hash, fbp, fbc, gclid, ga_client_id, platform_customer_id")
                .eq("client_id", client_uuid)
                .eq("visitor_id", visitor_cookie_id)
                .limit(1)
                .execute()
            )
            if by_cookie and by_cookie.data:
                row = by_cookie.data[0]
                update: dict = {"last_seen_at": "now()"}
                pii = pii_fields(email, phone)
                if pii.get("email_hash") and not row.get("email_hash"):
                    update.update({k: v for k, v in pii.items() if k != "phone_hash"})
                    if _raw_email(email):
                        update["email"] = _raw_email(email)
                if pii.get("phone_hash") and not row.get("phone_hash"):
                    update["phone_hash"] = pii["phone_hash"]
                    if _raw_phone(phone):
                        update["phone"] = _raw_phone(phone)
                if platform_customer_id and not row.get("platform_customer_id"):
                    update["platform_customer_id"] = platform_customer_id
                # Backfill identifiers if the visitor row is missing any
                if fbp and not row.get("fbp"):                   update["fbp"]          = fbp
                if fbc and not row.get("fbc"):                   update["fbc"]          = fbc
                if gclid and not row.get("gclid"):               update["gclid"]        = gclid
                if ga_client_id and not row.get("ga_client_id"): update["ga_client_id"] = ga_client_id
                if ttclid and not row.get("ttclid"):             update["ttclid"]       = ttclid
                if ttp and not row.get("ttp"):                   update["ttp"]          = ttp
                if epik and not row.get("epik"):                 update["epik"]         = epik
                sb.table("visitors").update(update).eq("id", row["id"]).execute()
                logger.debug("visitor %s matched by _etv cookie", row["id"])
                return row["id"]

        # ── 2. Lookup by email (hash) ─────────────────────────────────────
        if email_hash(email):
            existing = (
                sb.table("visitors")
                .select("id, fbp, fbc, gclid, ga_client_id, platform_customer_id")
                .eq("client_id", client_uuid)
                .eq("email_hash", email_hash(email))
                .limit(1)
                .execute()
            )
            if existing and existing.data:
                row = existing.data[0]
                update = {"last_seen_at": "now()"}
                if platform_customer_id and not row.get("platform_customer_id"):
                    update["platform_customer_id"] = platform_customer_id
                # Late-arriving identifiers from cart_attributes can backfill
                if fbp and not row.get("fbp"):                   update["fbp"]          = fbp
                if fbc and not row.get("fbc"):                   update["fbc"]          = fbc
                if gclid and not row.get("gclid"):               update["gclid"]        = gclid
                if ga_client_id and not row.get("ga_client_id"): update["ga_client_id"] = ga_client_id
                if ttclid and not row.get("ttclid"):             update["ttclid"]       = ttclid
                if ttp and not row.get("ttp"):                   update["ttp"]          = ttp
                if epik and not row.get("epik"):                 update["epik"]         = epik
                sb.table("visitors").update(update).eq("id", row["id"]).execute()
                return row["id"]

        # ── 3. Lookup by cart_token (legacy fallback) ─────────────────────
        if cart_token and client_uuid:
            by_cart = (
                sb.table("visitors")
                .select("id, email_hash, phone_hash, fbp, fbc, gclid, ga_client_id")
                .eq("client_id", client_uuid)
                .eq("cart_token", cart_token)
                .limit(1)
                .execute()
            )
            if by_cart and by_cart.data:
                row = by_cart.data[0]
                update = {"last_seen_at": "now()"}
                pii = pii_fields(email, phone)
                if pii.get("email_hash") and not row.get("email_hash"):
                    update.update({k: v for k, v in pii.items() if k != "phone_hash"})
                    if _raw_email(email):
                        update["email"] = _raw_email(email)
                if pii.get("phone_hash") and not row.get("phone_hash"):
                    update["phone_hash"] = pii["phone_hash"]
                    if _raw_phone(phone):
                        update["phone"] = _raw_phone(phone)
                if platform_customer_id:
                    update["platform_customer_id"] = platform_customer_id
                if fbp and not row.get("fbp"):                   update["fbp"]          = fbp
                if fbc and not row.get("fbc"):                   update["fbc"]          = fbc
                if gclid and not row.get("gclid"):               update["gclid"]        = gclid
                if ga_client_id and not row.get("ga_client_id"): update["ga_client_id"] = ga_client_id
                if ttclid and not row.get("ttclid"):             update["ttclid"]       = ttclid
                if ttp and not row.get("ttp"):                   update["ttp"]          = ttp
                sb.table("visitors").update(update).eq("id", row["id"]).execute()
                logger.debug("visitor %s found by cart_token, email linked", row["id"])
                return row["id"]

        # ── 4. Create new visitor from order ──────────────────────────────
        insert_row: dict = {
            "client_id": client_uuid,
            "visitor_id": visitor_cookie_id or f"order_{platform_customer_id or email_hash(email)}",
            "email": _raw_email(email),
            "phone": _raw_phone(phone),
            **pii_fields(email, phone),
            "platform_customer_id": platform_customer_id,
            "first_platform": platform,
            "total_orders": 0,
        }
        if fbp:          insert_row["fbp"]          = fbp
        if fbc:          insert_row["fbc"]          = fbc
        if gclid:        insert_row["gclid"]        = gclid
        if ga_client_id: insert_row["ga_client_id"] = ga_client_id
        if cart_token:   insert_row["cart_token"]   = cart_token
        if ttclid:       insert_row["ttclid"]       = ttclid
        if ttp:          insert_row["ttp"]          = ttp
        if epik:         insert_row["epik"]         = epik
        insert_result = sb.table("visitors").insert(insert_row).execute()
        if insert_result and insert_result.data:
            return insert_result.data[0]["id"]
    except Exception as exc:
        logger.warning("upsert_visitor_by_email: %s", exc)
    return None


# ── tracking_events ────────────────────────────────────────────────────────────

def write_tracking_event(
    client_uuid: Optional[str],
    visitor_uuid: Optional[str],
    event: NormalizedEvent,
) -> None:
    """Insert a pixel event into tracking_events."""
    utm = event.utm
    event_type_mapped = _TRACKING_EVENT_TYPE_MAP.get(event.event_type.value, "custom")
    row = {
        "event_type": event_type_mapped,
        "visitor_cookie_id": event.visitor_id,
        "session_id": event.session_id,
        "url": event.page_url,
        "referrer": event.referrer,
        "utm_source":   utm.source   if utm else None,
        "utm_medium":   utm.medium   if utm else None,
        "utm_campaign": utm.campaign if utm else None,
        "utm_content":  utm.content  if utm else None,
        "utm_term":     utm.term     if utm else None,
        "properties": event.metadata or {},
        "processed": False,
    }
    if client_uuid:
        row["client_id"] = client_uuid
    if visitor_uuid:
        row["visitor_id"] = visitor_uuid
    # product fields
    if event.metadata:
        for field in ("product_id", "product_name", "product_sku",
                      "product_price", "product_quantity", "product_category"):
            if field in event.metadata:
                row[field] = event.metadata[field]
        # device_type is computed by the pixel router; surface it as a top-level
        # column so dashboards can filter without a JSONB scan.
        if event.metadata.get("device_type"):
            row["device_type"] = event.metadata["device_type"]
    try:
        get_supabase().table("tracking_events").insert(row).execute()
        logger.debug("tracking_events insert OK — %s", event.event_id)
    except Exception as exc:
        logger.error("write_tracking_event failed: %s", exc)


# ── cart_events ────────────────────────────────────────────────────────────────

# Maps pixel event_type → cart_events.action CHECK constraint value.
_CART_ACTION_MAP = {
    "cart.created":     "add",
    "cart.updated":     "update_quantity",
    "checkout.started": "begin_checkout",
}


def write_cart_event(
    client_uuid: Optional[str],
    visitor_uuid: Optional[str],
    event: NormalizedEvent,
) -> None:
    """
    Insert a cart_events row when the pixel reports cart activity.
    Powers cart-abandonment analytics and recovery flows downstream.
    """
    action = _CART_ACTION_MAP.get(event.event_type.value)
    if not action:
        return

    meta = event.metadata or {}
    row: dict = {
        "action":         action,
        "session_id":     event.session_id,
        "cart_items":     meta.get("cart_items"),
        "cart_total":     meta.get("cart_total") if meta.get("cart_total") is not None else meta.get("product_price"),
        "cart_currency":  meta.get("currency") or "BRL",
        "item_count":     meta.get("item_count"),
        "product_id":     meta.get("product_id"),
        "product_name":   meta.get("product_name"),
        "product_price":  meta.get("product_price"),
    }
    if client_uuid:
        row["client_id"] = client_uuid
    if visitor_uuid:
        row["visitor_id"] = visitor_uuid
    # Drop keys whose values are None — keeps the insert payload clean.
    row = {k: v for k, v in row.items() if v is not None}
    try:
        get_supabase().table("cart_events").insert(row).execute()
        logger.debug("cart_events insert OK — action=%s visitor=%s", action, visitor_uuid)
    except Exception as exc:
        logger.warning("write_cart_event failed: %s", exc)



# ── orders ────────────────────────────────────────────────────────────────────

_ORDER_LIFECYCLE_EVENTS = frozenset({
    EventType.ORDER_CREATED,
    EventType.ORDER_UPDATED,
    EventType.ORDER_PAID,
    EventType.ORDER_CANCELLED,
})

# Statuses that represent terminal cancellations/full reversals — a stale
# orders/updated or shopify_sync payload must NEVER downgrade these back to paid.
_CANCELLED_OR_REVERSED_STATUSES = frozenset({"voided", "refunded", "cancelled"})
_PAID_OR_PARTIAL_STATUSES = frozenset({"paid", "partially_refunded"})
_MIGRATION_089_COLS = ("order_source_name", "paid_at", "cancelled_at")
_MIGRATION_096_ORDER_COLS = (
    "subtotal_price",
    "total_discounts",
    "total_shipping",
    "total_tax",
    "current_subtotal_price",
    "current_total_price",
)


def _optional_money(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return round(float(value), 2)
    except (ValueError, TypeError):
        return None


def _normalize_source_name(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    s = str(raw).strip().lower()
    return s or None


def _parse_outstanding(raw: Any) -> Optional[float]:
    """Parse Shopify `total_outstanding` balance into float (None when absent/invalid)."""
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (ValueError, TypeError):
        return None


def _blocks_partial_refund_promotion(
    source_financial_status: Optional[str],
    total_outstanding: Optional[float],
) -> bool:
    """Return True when an order must NOT be promoted to `partially_refunded`.

    Shopify orders with `financial_status == 'partially_paid'` or open balance
    (`total_outstanding > 0`) are not fully settled sales and must stay excluded
    from net-revenue `ELIGIBLE_FINANCIAL_STATUSES = {'paid', 'partially_refunded'}`.
    """
    if (source_financial_status or "").strip().lower() == "partially_paid":
        return True
    if total_outstanding is not None and total_outstanding > 0:
        return True
    return False


def sync_order_refunds(
    client_uuid: str,
    order_uuid: str,
    original_total: float,
    currency: str,
    raw_refunds: list[dict],
    *,
    source_financial_status: Optional[str] = None,
    total_outstanding: Optional[float] = None,
) -> int:
    """
    Idempotently persist Shopify order `refunds[]` entries into `public.refunds`.
    Deduplicates by `(client_id, order_id, platform_refund_id)`. Returns inserted count.
    """
    if not client_uuid or not order_uuid or not raw_refunds:
        return 0

    sb = get_supabase()
    existing_ids: set[str] = set()
    try:
        ex = (
            sb.table("refunds")
            .select("platform_refund_id")
            .eq("client_id", client_uuid)
            .eq("order_id", order_uuid)
            .execute()
        )
        for r in (ex.data or []):
            if r.get("platform_refund_id"):
                existing_ids.add(str(r["platform_refund_id"]))
    except Exception as exc:
        logger.debug("sync_order_refunds: existing lookup failed for %s: %s", order_uuid, exc)

    inserted = 0
    cumulative_refund = 0.0
    for ref in raw_refunds:
        if not isinstance(ref, dict):
            continue
        rid = str(ref.get("id") or "").strip() or None
        txs = ref.get("transactions") or []
        amount = 0.0
        ref_currency = currency or "BRL"
        for tx in txs:
            if not isinstance(tx, dict):
                continue
            if tx.get("kind") == "refund" and tx.get("status") == "success":
                try:
                    amount += float(tx.get("amount") or 0)
                except (ValueError, TypeError):
                    pass
                ref_currency = tx.get("currency") or ref_currency
        if amount <= 0:
            # Fallback for non-gateway / store-credit refunds where transactions[] is empty
            for li in (ref.get("refund_line_items") or []):
                if not isinstance(li, dict):
                    continue
                try:
                    amount += float(li.get("subtotal") or 0) + float(li.get("total_tax") or 0)
                except (ValueError, TypeError):
                    pass
        if amount <= 0:
            continue
        cumulative_refund += amount
        if rid and rid in existing_ids:
            continue

        row = {
            "client_id":          client_uuid,
            "order_id":           order_uuid,
            "platform_refund_id": rid,
            "amount":             round(amount, 2),
            "currency":           ref_currency,
            "reason":             (ref.get("note") or None),
            "is_partial":         original_total > 0 and amount < original_total,
        }
        try:
            sb.table("refunds").insert(row).execute()
            inserted += 1
            if rid:
                existing_ids.add(rid)
        except Exception as exc:
            logger.warning("sync_order_refunds: insert failed order=%s refund=%s: %s", order_uuid, rid, exc)

    if cumulative_refund > 0:
        is_full_refund = original_total > 0 and cumulative_refund >= original_total - 0.01
        if is_full_refund:
            new_fin: Optional[str] = "refunded"
        elif _blocks_partial_refund_promotion(source_financial_status, total_outstanding):
            # Never promote a partially_paid order (or one with open balance) into
            # `partially_refunded` — keep it excluded from net-revenue Business Truth.
            new_fin = None
        else:
            new_fin = "partially_refunded"
        if new_fin is not None:
            try:
                sb.table("orders").update({"financial_status": new_fin}).eq("id", order_uuid).execute()
            except Exception as exc:
                logger.debug("sync_order_refunds: status update failed for %s: %s", order_uuid, exc)

    return inserted


def write_order(
    client_uuid: Optional[str],
    visitor_uuid: Optional[str],
    event: NormalizedEvent,
) -> Optional[str]:
    """
    Upsert an order into the orders table.
    Skips non-order events (e.g. CUSTOM, ORDER_REFUNDED) so they never pollute
    or overwrite order rows. Persists real Shopify `order_source_name`, `paid_at`,
    `cancelled_at`, and syncs inline `refunds[]` idempotently.
    Returns the order UUID or None.
    """
    if event.event_type not in _ORDER_LIFECYCLE_EVENTS:
        return None
    order = event.order
    if not order or not order.id:
        return None

    utm = event.utm
    customer = event.customer
    sb = get_supabase()

    # ── Determine first vs repeat purchase ───────────────────────────────────
    is_first = True
    if client_uuid and customer and email_hash(customer.email):
        try:
            prior = (
                sb.table("orders")
                .select("*", count="exact")
                .eq("client_id", client_uuid)
                .eq("email_hash", email_hash(customer.email))
                .eq("financial_status", "paid")
                .neq("platform_order_id", order.id)
                .limit(0)
                .execute()
            )
            is_first = (prior.count or 0) == 0
        except Exception as exc:
            logger.debug("first_purchase check failed: %s", exc)

    # Inherit UTM from visitor pixel session when webhook carries no UTM
    effective_utm_source   = utm.source   if utm else None
    effective_utm_medium   = utm.medium   if utm else None
    effective_utm_campaign = utm.campaign if utm else None
    effective_utm_content  = utm.content  if utm else None

    if visitor_uuid and not effective_utm_source:
        try:
            vis = (
                sb.table("visitors")
                .select("first_utm_source,first_utm_medium,first_utm_campaign,gclid,fbclid")
                .eq("id", visitor_uuid)
                .limit(1)
                .execute()
            )
            if vis and vis.data:
                v = vis.data[0]
                effective_utm_source   = v.get("first_utm_source")
                effective_utm_medium   = v.get("first_utm_medium")
                effective_utm_campaign = v.get("first_utm_campaign")
        except Exception as exc:
            logger.debug("utm inheritance from visitor failed: %s", exc)

    # Last-resort: rescue attribution from attribution_cookies. Triggered when
    # the order has no UTM and the visitor record also has none (typical for
    # guest checkouts via PIX gateways that bypass the Shopify thank-you page).
    rescued_cookie_id: Optional[str] = None
    if client_uuid and not effective_utm_source:
        meta_ev = event.metadata or {}
        cookie = lookup_attribution_cookie(
            client_uuid=client_uuid,
            visitor_cookie_id=meta_ev.get("visitor_cookie_id"),
            email=customer.email if customer else None,
            visitor_uuid=visitor_uuid,
        )
        if cookie:
            effective_utm_source   = cookie.get("utm_source")
            effective_utm_medium   = cookie.get("utm_medium")
            effective_utm_campaign = cookie.get("utm_campaign")
            effective_utm_content  = cookie.get("utm_content")
            rescued_cookie_id      = cookie.get("id")

    # Cross-device / cross-cookie recovery: if the customer's email matches a
    # prior visitor row that DID capture UTMs, inherit the earliest one as
    # first-touch attribution. Covers the common case of browsing on mobile
    # via an Instagram ad, then completing the purchase from a clean desktop
    # the next day — without this the order would fall back to "direct".
    if (
        client_uuid
        and not effective_utm_source
        and customer and email_hash(customer.email)
    ):
        try:
            prior = (
                sb.table("visitors")
                .select("first_utm_source,first_utm_medium,first_utm_campaign,first_utm_content,first_seen_at")
                .eq("client_id", client_uuid)
                .eq("email_hash", email_hash(customer.email))
                .not_.is_("first_utm_source", "null")
                .order("first_seen_at")  # earliest = first-touch
                .limit(1)
                .execute()
            )
            if prior and prior.data:
                v = prior.data[0]
                effective_utm_source   = v.get("first_utm_source")
                effective_utm_medium   = v.get("first_utm_medium")
                effective_utm_campaign = v.get("first_utm_campaign")
                effective_utm_content  = v.get("first_utm_content")
                logger.info("writer: cross-device UTM recovered — first-touch from prior visit")
        except Exception as exc:
            logger.debug("cross-device UTM inheritance failed: %s", exc)

    meta = event.metadata or {}

    # Predicted LTV — computed here so it's available for both DB persistence
    # and downstream CAPI/Google Ads conversion-value override.
    predicted_ltv_value: Optional[float] = None
    if client_uuid and order.total:
        try:
            from . import ltv_predictor
            predicted_ltv_value = ltv_predictor.predict_ltv(
                client_uuid=client_uuid,
                total_price=float(order.total),
                utm_source=effective_utm_source,
                utm_medium=effective_utm_medium,
            )
        except Exception as exc:
            logger.debug("predict_ltv failed: %s", exc)

    cust_addr = customer.address if customer and customer.address else None

    # ── Status & lifecycle field preservation ────────────────────────────────
    # 1. Cancelled / voided / refunded orders MUST NEVER be downgraded back to
    #    paid by a stale orders/updated webhook or hourly sync.
    # 2. Paid orders must not be downgraded to pending/authorized by stale create.
    # 3. Existing paid_at, cancelled_at, order_source_name, and capi_sent are preserved.
    existing_status: Optional[str] = None
    existing_capi_sent: bool = False
    existing_paid_at: Optional[str] = None
    existing_cancelled_at: Optional[str] = None
    existing_source_name: Optional[str] = None
    if client_uuid and order.id:
        try:
            exists = (
                sb.table("orders")
                .select("financial_status, capi_sent, paid_at, cancelled_at, order_source_name")
                .eq("client_id", client_uuid)
                .eq("platform_order_id", order.id)
                .limit(1)
                .execute()
            )
            if exists and exists.data:
                ex0 = exists.data[0]
                existing_status = ex0.get("financial_status")
                existing_capi_sent = bool(ex0.get("capi_sent"))
                existing_paid_at = ex0.get("paid_at")
                existing_cancelled_at = ex0.get("cancelled_at")
                existing_source_name = ex0.get("order_source_name")
        except Exception as exc:
            if any(c in str(exc).lower() for c in _MIGRATION_089_COLS) or "42703" in str(exc):
                try:
                    exists = (
                        sb.table("orders")
                        .select("financial_status, capi_sent")
                        .eq("client_id", client_uuid)
                        .eq("platform_order_id", order.id)
                        .limit(1)
                        .execute()
                    )
                    if exists and exists.data:
                        existing_status = exists.data[0].get("financial_status")
                        existing_capi_sent = bool(exists.data[0].get("capi_sent"))
                except Exception as exc2:
                    logger.debug("order existence check fallback failed: %s", exc2)
            else:
                logger.debug("order existence check failed: %s", exc)

    incoming_status = (order.status or "").strip().lower() or None
    existing_status_norm = (existing_status or "").strip().lower() or None
    incoming_outstanding = _parse_outstanding(
        meta.get("total_outstanding")
        if meta.get("total_outstanding") is not None
        else (event.raw_payload or {}).get("total_outstanding")
    )
    incoming_cancelled_at = (
        meta.get("cancelled_at")
        or (event.raw_payload or {}).get("cancelled_at")
        or (datetime.now(timezone.utc).isoformat() if event.event_type == EventType.ORDER_CANCELLED else None)
    )
    effective_cancelled_at = existing_cancelled_at or incoming_cancelled_at

    if event.event_type == EventType.ORDER_CANCELLED or effective_cancelled_at:
        effective_status = "refunded" if incoming_status == "refunded" else (
            existing_status_norm if existing_status_norm in _CANCELLED_OR_REVERSED_STATUSES else "voided"
        )
    elif existing_status_norm in _CANCELLED_OR_REVERSED_STATUSES:
        effective_status = existing_status_norm
    elif incoming_status == "partially_paid":
        # Shopify explicitly reports an open balance (`partially_paid`) — never keep
        # a stale `paid` or `partially_refunded` status that would inflate net revenue.
        effective_status = "partially_paid"
    elif existing_status_norm in _PAID_OR_PARTIAL_STATUSES and incoming_status not in (
        _PAID_OR_PARTIAL_STATUSES | _CANCELLED_OR_REVERSED_STATUSES
    ):
        effective_status = existing_status_norm
    else:
        effective_status = incoming_status

    # Defensive guard: never insert a brand-new phantom zero-value order with no
    # financial_status (historical root cause of fulfillments/create ghost rows).
    if existing_status is None and effective_status is None and float(order.total or 0) == 0:
        logger.warning(
            "write_order: refusing to insert phantom order without financial_status and total=0 "
            "(client=%s platform_order_id=%s event=%s)",
            client_uuid,
            order.id,
            event.event_type.value,
        )
        return None

    incoming_source_name = _normalize_source_name(
        meta.get("source_name") or (event.raw_payload or {}).get("source_name")
    )
    effective_source_name = incoming_source_name or _normalize_source_name(existing_source_name)

    incoming_paid_at = None
    if (
        event.event_type == EventType.ORDER_PAID
        or effective_status in ("paid", "partially_refunded", "refunded")
    ):
        incoming_paid_at = (
            meta.get("paid_at")
            or meta.get("processed_at")
            or (event.raw_payload or {}).get("processed_at")
            or event.timestamp.isoformat()
        )
    effective_paid_at = existing_paid_at or incoming_paid_at

    row = {
        "platform_order_id":     order.id,
        "platform_order_number": order.number,
        "platform_source":       event.platform,
        "platform":              event.platform,
        "order_source_name":     effective_source_name,
        "paid_at":               effective_paid_at,
        "cancelled_at":          effective_cancelled_at,
        "email":                 _raw_email(customer.email) if customer else None,
        "phone":                 _raw_phone(customer.phone) if customer else None,
        **(pii_fields(customer.email, customer.phone) if customer else {}),
        "first_name":            customer.first_name if customer else None,
        "last_name":             customer.last_name  if customer else None,
        "total_price":           order.total,
        "currency":              order.currency or "BRL",
        "financial_status":      effective_status,
        # Shopify order creation time — critical for correct date filtering in dashboard.
        # Without this the DB default (NOW()) is used, grouping bulk-synced orders under
        # the sync run date instead of the actual purchase date.
        "created_at":            event.timestamp.isoformat(),
        "utm_source":   effective_utm_source,
        "utm_medium":   effective_utm_medium,
        "utm_campaign": effective_utm_campaign,
        "utm_content":  effective_utm_content,
        "is_first_purchase":  is_first,
        "is_repeat_purchase": not is_first,
        "predicted_ltv": predicted_ltv_value,
        # Shipping geo — extracted by adapter, used for dashboard filters
        "shipping_country": meta.get("shipping_country") or (cust_addr.country if cust_addr else None),
        "shipping_state":   meta.get("shipping_state")   or (cust_addr.state   if cust_addr else None),
        "shipping_city":    meta.get("shipping_city")    or (cust_addr.city    if cust_addr else None),
        # Zip code and browser identifiers for rich CAPI retry
        "zip_code":   cust_addr.zip_code if cust_addr else None,
        "browser_ip": meta.get("ip"),
        "browser_ua": meta.get("user_agent"),
    }
    # Persist financial breakdown columns (migration 096) only when explicitly
    # present in the event metadata/payload — never fabricate 0.0 when absent.
    raw_p = event.raw_payload or {}
    raw_ship = ((raw_p.get("total_shipping_price_set") or {}).get("shop_money") or {}).get("amount")
    breakdown = {
        "subtotal_price":         _optional_money(meta.get("subtotal_price") if "subtotal_price" in meta else raw_p.get("subtotal_price")),
        "total_discounts":        _optional_money(meta.get("total_discounts") if "total_discounts" in meta else raw_p.get("total_discounts")),
        "total_shipping":         _optional_money(meta.get("total_shipping") if "total_shipping" in meta else raw_ship),
        "total_tax":              _optional_money(meta.get("total_tax") if "total_tax" in meta else raw_p.get("total_tax")),
        "current_subtotal_price": _optional_money(meta.get("current_subtotal_price") if "current_subtotal_price" in meta else raw_p.get("current_subtotal_price")),
        "current_total_price":    _optional_money(meta.get("current_total_price") if "current_total_price" in meta else raw_p.get("current_total_price")),
    }
    for col, val in breakdown.items():
        if val is not None:
            row[col] = val

    # Only initialize capi_sent=False for brand new orders. Existing orders
    # that already had capi_sent=true must NOT be reset by a later webhook.
    if not existing_capi_sent:
        row["capi_sent"] = False
    if client_uuid:
        row["client_id"] = client_uuid
    if visitor_uuid:
        row["visitor_id"] = visitor_uuid

    try:
        try:
            result = (
                sb.table("orders")
                .upsert(row, on_conflict="client_id,platform_order_id" if client_uuid else None)
                .execute()
            )
        except Exception as exc_ins:
            err_l = str(exc_ins).lower()
            optional_cols = _MIGRATION_089_COLS + _MIGRATION_096_ORDER_COLS
            if any(c in err_l for c in optional_cols) or "42703" in err_l:
                fallback_row = {k: v for k, v in row.items() if k not in optional_cols}
                result = (
                    sb.table("orders")
                    .upsert(fallback_row, on_conflict="client_id,platform_order_id" if client_uuid else None)
                    .execute()
                )
            else:
                raise
        if result.data:
            order_uuid = result.data[0]["id"]
            logger.debug("orders upsert OK — %s (first=%s)", order_uuid, is_first)

            # Sync inline Shopify refunds[] when present (orders/updated, shopify_sync)
            raw_refunds = meta.get("refunds") or (event.raw_payload or {}).get("refunds") or []
            if client_uuid and isinstance(raw_refunds, list) and raw_refunds:
                try:
                    sync_order_refunds(
                        client_uuid,
                        order_uuid,
                        float(order.total or 0),
                        order.currency or "BRL",
                        raw_refunds,
                        source_financial_status=effective_status,
                        total_outstanding=incoming_outstanding,
                    )
                except Exception as exc_ref:
                    logger.warning("sync_order_refunds failed for order %s: %s", order_uuid, exc_ref)

            # Flag the attribution cookie as consumed so it's not reused on a
            # subsequent order from the same visitor.
            if rescued_cookie_id:
                mark_attribution_cookie_used(rescued_cookie_id, order_uuid)

            # ── Update visitor totals ─────────────────────────────────────────
            if visitor_uuid and order.total:
                _update_visitor_totals(visitor_uuid, float(order.total))

            # ── Persist line items + compute gross profit ────────────────────
            # Uses product_costs lookup. Best-effort: never fails the write_order.
            if client_uuid and order.items:
                try:
                    from . import profitability
                    profitability.persist_items_and_margin(client_uuid, order_uuid, event)
                except Exception as exc:
                    logger.warning("profitability calc failed for order %s: %s", order_uuid, exc)

            return order_uuid
    except Exception as exc:
        logger.error("write_order failed: %s", exc)
    return None


def _update_visitor_totals(visitor_uuid: str, order_total: float) -> None:
    """Increment visitor total_orders, total_revenue and ltv after a new order."""
    try:
        sb = get_supabase()
        existing = (
            sb.table("visitors")
            .select("total_orders,total_revenue,ltv")
            .eq("id", visitor_uuid)
            .limit(1)
            .execute()
        )
        if not (existing and existing.data):
            return
        row = existing.data[0]
        new_orders  = (row.get("total_orders")  or 0) + 1
        new_revenue = float(row.get("total_revenue") or 0) + order_total
        sb.table("visitors").update({
            "total_orders":  new_orders,
            "total_revenue": round(new_revenue, 2),
            "ltv":           round(new_revenue, 2),  # ltv = lifetime revenue
        }).eq("id", visitor_uuid).execute()
        logger.debug("visitor totals updated — %s orders=%d ltv=%.2f",
                     visitor_uuid, new_orders, new_revenue)
    except Exception as exc:
        logger.warning("_update_visitor_totals failed: %s", exc)


# ── Visitor email merge ────────────────────────────────────────────────────────

def set_visitor_email(
    visitor_uuid: str,
    email: str,
    phone: Optional[str] = None,
) -> None:
    """
    Write email (and optionally phone) onto a cookie-based visitor after checkout.

    Called when the browser pixel fires checkout_completed with customer_email.
    This links the anonymous browsing session to the real customer, so that
    upsert_visitor_by_email (called later by the webhook) finds the same record
    instead of creating a duplicate.
    """
    if not visitor_uuid or not email:
        return
    try:
        update: dict = pii_fields(email, phone)
        if _raw_email(email):
            update["email"] = _raw_email(email)
        if _raw_phone(phone):
            update["phone"] = _raw_phone(phone)
        if not update:
            return
        get_supabase().table("visitors").update(update).eq("id", visitor_uuid).execute()
        logger.debug("visitor %s → email linked", visitor_uuid)
    except Exception as exc:
        logger.warning("set_visitor_email failed: %s", exc)


# ── attribution_cookies ───────────────────────────────────────────────────────
#
# Persisted record of (visitor_cookie_id → UTMs) captured by the pixel. Acts as
# a server-side backup of the _eta cookie so we can rescue attribution when the
# order webhook arrives without UTMs and the visitor row was created fresh from
# the webhook (no cart-token bridge, no _etv attribute).

def write_attribution_cookie(
    client_uuid: Optional[str],
    visitor_cookie_id: Optional[str],
    event: NormalizedEvent,
) -> None:
    """
    Persist the visitor's attribution context when the pixel sees UTMs or click
    IDs. Idempotent-ish: writes a new row per pageview so we keep history; the
    lookup function below always picks the freshest. Skips when there's no
    actual attribution to record.
    """
    utm = event.utm
    meta = event.metadata or {}
    has_utm = utm and (utm.source or utm.medium or utm.campaign or utm.content or utm.term)
    has_clickid = meta.get("fbclid") or meta.get("gclid")
    if not (has_utm or has_clickid):
        return
    if not (client_uuid and visitor_cookie_id):
        return

    row = {
        "client_id":         client_uuid,
        "visitor_cookie_id": visitor_cookie_id,
        "utm_source":        utm.source   if utm else None,
        "utm_medium":        utm.medium   if utm else None,
        "utm_campaign":      utm.campaign if utm else None,
        "utm_content":       utm.content  if utm else None,
        "utm_term":          utm.term     if utm else None,
        "fbclid":            meta.get("fbclid"),
        "gclid":             meta.get("gclid"),
        "referrer":          event.referrer,
        "landing_url":       event.page_url,
    }
    row = {k: v for k, v in row.items() if v is not None}
    try:
        get_supabase().table("attribution_cookies").insert(row).execute()
    except Exception as exc:
        logger.debug("write_attribution_cookie failed: %s", exc)


def lookup_attribution_cookie(
    client_uuid: str,
    visitor_cookie_id: Optional[str] = None,
    email: Optional[str] = None,
    visitor_uuid: Optional[str] = None,
) -> Optional[dict]:
    """
    Find the freshest unused attribution cookie for a buyer. Used by write_order
    as a last-resort fallback when neither the webhook payload nor the visitor
    record carry UTMs. Returns the matching row or None.

    Lookup priority:
      1. visitor_cookie_id (exact _etv match — strongest)
      2. visitor_uuid → resolve visitor.visitor_id (the cookie text) and match
      3. email (least specific, but works when neither cookie is known)
    """
    if not client_uuid or not (visitor_cookie_id or email or visitor_uuid):
        return None
    sb = get_supabase()

    # Resolve visitor_uuid → visitor_cookie_id when the caller has only the UUID
    if not visitor_cookie_id and visitor_uuid:
        try:
            v = (
                sb.table("visitors")
                .select("visitor_id")
                .eq("id", visitor_uuid)
                .limit(1)
                .execute()
            )
            if v and v.data:
                visitor_cookie_id = v.data[0].get("visitor_id")
        except Exception as exc:
            logger.debug("visitor cookie resolve failed: %s", exc)

    try:
        q = (
            sb.table("attribution_cookies")
            .select("id, utm_source, utm_medium, utm_campaign, utm_content, fbclid, gclid")
            .eq("client_id", client_uuid)
            .is_("used_in_order_id", "null")
            .gte("expires_at", datetime.now(timezone.utc).isoformat())
            .not_.is_("utm_source", "null")
            .order("created_at", desc=True)
            .limit(1)
        )
        if visitor_cookie_id:
            q = q.eq("visitor_cookie_id", visitor_cookie_id)
        elif email_hash(email):
            q = q.eq("email_hash", email_hash(email))
        rows = q.execute().data or []
    except Exception as exc:
        logger.debug("lookup_attribution_cookie failed: %s", exc)
        return None
    return rows[0] if rows else None


def mark_attribution_cookie_used(cookie_id: str, order_uuid: str) -> None:
    """Flag an attribution_cookies row as consumed by an order so it's not re-used."""
    if not (cookie_id and order_uuid):
        return
    try:
        get_supabase().table("attribution_cookies").update({
            "used_in_order_id": order_uuid,
            "used_at":          datetime.now(timezone.utc).isoformat(),
        }).eq("id", cookie_id).execute()
    except Exception as exc:
        logger.debug("mark_attribution_cookie_used failed: %s", exc)


# ── refunds ───────────────────────────────────────────────────────────────────

def write_refund(
    client_uuid: Optional[str],
    event: NormalizedEvent,
) -> Optional[str]:
    """
    Persist a refund into the refunds table.

    The adapter packs the refund this way:
      event.order.id     = original platform order_id (NOT the refund_id)
      event.order.total  = refund amount (positive number)
      event.metadata.refund_id = the platform's refund_id

    Returns the order_uuid we resolved (so the caller can pass it to CAPI senders).
    """
    if not client_uuid or not event.order or not event.order.id:
        return None
    platform_order_id = str(event.order.id)
    refund_amount     = float(event.order.total or 0)
    if refund_amount <= 0:
        logger.debug("write_refund: skipping zero/negative refund for order %s", platform_order_id)
        return None

    refund_id = (event.metadata or {}).get("refund_id")
    refund_reason = (event.metadata or {}).get("refund_reason") or (event.raw_payload or {}).get("note")
    sb = get_supabase()

    try:
        ord_row = (
            sb.table("orders")
            .select("id, total_price, financial_status")
            .eq("client_id", client_uuid)
            .eq("platform_order_id", platform_order_id)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.warning("write_refund: order lookup failed for %s: %s", platform_order_id, exc)
        return None

    if not (ord_row and ord_row.data):
        logger.info("write_refund: original order %s not found — refund dropped", platform_order_id)
        return None
    order = ord_row.data[0]
    order_uuid = order["id"]
    original_total = float(order.get("total_price") or 0)
    is_partial = original_total > 0 and refund_amount < original_total

    # Idempotency guard: skip duplicate webhook deliveries for the same platform_refund_id
    if refund_id:
        try:
            dup = (
                sb.table("refunds")
                .select("id")
                .eq("client_id", client_uuid)
                .eq("order_id", order_uuid)
                .eq("platform_refund_id", str(refund_id))
                .limit(1)
                .execute()
            )
            if dup and isinstance(dup.data, list) and dup.data:
                logger.info("write_refund: duplicate refund %s for order %s — skipping", refund_id, platform_order_id)
                return order_uuid
        except Exception as exc:
            logger.debug("write_refund: dedup check failed for %s: %s", refund_id, exc)

    row = {
        "client_id":          client_uuid,
        "order_id":           order_uuid,
        "platform_refund_id": str(refund_id) if refund_id else None,
        "amount":             round(refund_amount, 2),
        "currency":           event.order.currency or "BRL",
        "reason":             refund_reason,
        "is_partial":         is_partial,
    }
    try:
        sb.table("refunds").insert(row).execute()
        logger.info("refund persisted — order=%s amount=%.2f partial=%s",
                    platform_order_id, refund_amount, is_partial)
    except Exception as exc:
        logger.warning("write_refund insert failed for %s: %s", platform_order_id, exc)

    # Update order financial_status without mutating original total_price
    try:
        all_refs = (
            sb.table("refunds")
            .select("amount")
            .eq("client_id", client_uuid)
            .eq("order_id", order_uuid)
            .execute()
        )
        total_refunded = sum(float(r.get("amount") or 0) for r in (all_refs.data or [])) or refund_amount
        existing_fin = (order.get("financial_status") or "").strip().lower() or None
        raw_meta = event.metadata or {}
        incoming_outstanding = _parse_outstanding(
            raw_meta.get("total_outstanding")
            if raw_meta.get("total_outstanding") is not None
            else (event.raw_payload or {}).get("total_outstanding")
        )
        is_full_refund = original_total > 0 and total_refunded >= original_total - 0.01
        if is_full_refund:
            new_status: Optional[str] = "refunded"
        elif _blocks_partial_refund_promotion(existing_fin, incoming_outstanding):
            new_status = None
        else:
            new_status = "partially_refunded"
        if new_status is not None:
            sb.table("orders").update({"financial_status": new_status}).eq("id", order_uuid).execute()
    except Exception as exc:
        logger.debug("write_refund: status update failed for %s: %s", order_uuid, exc)

    return order_uuid


def mark_refund_capi_sent(order_uuid: str, refund_id: Optional[str]) -> None:
    """Mark a refund row as CAPI-sent once Meta acknowledges the negative-value Purchase."""
    if not order_uuid:
        return
    try:
        q = (
            get_supabase().table("refunds")
            .update({
                "capi_sent":    True,
                "capi_sent_at": datetime.now(timezone.utc).isoformat(),
            })
            .eq("order_id", order_uuid)
        )
        if refund_id:
            q = q.eq("platform_refund_id", refund_id)
        q.execute()
    except Exception as exc:
        logger.debug("mark_refund_capi_sent failed: %s", exc)


# ── fulfillment_status update ─────────────────────────────────────────────────

def update_order_fulfillment(
    client_uuid: str,
    platform_order_id: str,
    fulfillment_status: str,
) -> Optional[str]:
    """Update fulfillment_status on an existing order after fulfillments/create or orders/fulfilled.

    Pure UPDATE only — NEVER inserts/upserts a new order row when the order is absent.
    Returns the updated order UUID if the order exists, else None.
    """
    if not client_uuid or not platform_order_id:
        return None
    try:
        res = (
            get_supabase()
            .table("orders")
            .update({"fulfillment_status": fulfillment_status})
            .eq("client_id", client_uuid)
            .eq("platform_order_id", str(platform_order_id))
            .execute()
        )
        rows = res.data if res and isinstance(res.data, list) else []
        if rows:
            order_uuid = rows[0].get("id")
            logger.debug(
                "fulfillment_status=%s for order %s (uuid=%s)",
                fulfillment_status,
                platform_order_id,
                order_uuid,
            )
            return order_uuid
        logger.debug(
            "update_order_fulfillment: order %s not found for client %s — skipping without creating row",
            platform_order_id,
            client_uuid,
        )
        return None
    except Exception as exc:
        logger.warning("update_order_fulfillment failed: %s", exc)
        return None


def update_order_financial_status(
    client_uuid: str,
    platform_order_id: str,
    financial_status: str,
    *,
    cancelled_at: Optional[str] = None,
) -> None:
    """
    Update financial_status (and optionally cancelled_at) on an existing order.
    Used by orders/cancelled so Business Truth and CAPI retry exclude cancelled orders.
    """
    if not client_uuid or not platform_order_id:
        return
    patch: dict[str, Any] = {"financial_status": financial_status}
    if cancelled_at is not None:
        patch["cancelled_at"] = cancelled_at
    try:
        get_supabase().table("orders").update(patch).eq("client_id", client_uuid).eq(
            "platform_order_id", platform_order_id
        ).execute()
        logger.debug(
            "financial_status=%s cancelled_at=%s for order %s",
            financial_status,
            cancelled_at,
            platform_order_id,
        )
    except Exception as exc:
        if cancelled_at is not None and ("cancelled_at" in str(exc).lower() or "42703" in str(exc)):
            try:
                get_supabase().table("orders").update(
                    {"financial_status": financial_status}
                ).eq("client_id", client_uuid).eq("platform_order_id", platform_order_id).execute()
                return
            except Exception as exc2:
                logger.warning("update_order_financial_status fallback failed: %s", exc2)
                return
        logger.warning("update_order_financial_status failed: %s", exc)


# ── Lead quality score ────────────────────────────────────────────────────────

_LEAD_SCORE_MAP: dict[str, int] = {
    "product.viewed":     1,
    "cart.created":       3,
    "cart.updated":       3,
    "checkout.started":   5,
    "checkout.completed": 10,
    "order.paid":         10,
}

# Retargeting score: intent to buy without completing purchase
# High score = prime candidate for retargeting campaign
_RETARGETING_SCORE_MAP: dict[str, int] = {
    "product.viewed":   5,
    "cart.created":     20,
    "cart.updated":     20,
    "checkout.started": 35,
}


def update_lead_score(visitor_uuid: str, event_type: EventType) -> None:
    """Increment visitor lead_score and retargeting_score based on engagement event."""
    lead_pts = _LEAD_SCORE_MAP.get(event_type.value, 0)
    retarg_pts = _RETARGETING_SCORE_MAP.get(event_type.value, 0)
    if not (lead_pts or retarg_pts) or not visitor_uuid:
        return
    try:
        sb = get_supabase()
        existing = (
            sb.table("visitors")
            .select("lead_score, retargeting_score")
            .eq("id", visitor_uuid)
            .limit(1)
            .execute()
        )
        if not (existing and existing.data):
            return
        row = existing.data[0]
        update: dict = {}
        if lead_pts:
            update["lead_score"] = (row.get("lead_score") or 0) + lead_pts
        if retarg_pts:
            update["retargeting_score"] = min((row.get("retargeting_score") or 0) + retarg_pts, 100)
        # Track last cart interaction for audience segmentation
        if event_type.value in ("cart.created", "cart.updated"):
            update["last_cart_at"] = datetime.now(timezone.utc).isoformat()
        sb.table("visitors").update(update).eq("id", visitor_uuid).execute()
        logger.debug("scores updated for visitor %s: lead+%d retarg+%d",
                     visitor_uuid, lead_pts, retarg_pts)
    except Exception as exc:
        logger.warning("update_lead_score failed: %s", exc)


def reset_retargeting_score(visitor_uuid: str) -> None:
    """Reset retargeting_score to 0 after purchase — visitor converted."""
    if not visitor_uuid:
        return
    try:
        get_supabase().table("visitors").update({
            "retargeting_score": 0,
            "last_purchase_at": datetime.now(timezone.utc).isoformat(),
        }).eq("id", visitor_uuid).execute()
    except Exception as exc:
        logger.warning("reset_retargeting_score failed: %s", exc)


# ── Mark CAPI sent ─────────────────────────────────────────────────────────────

def mark_capi_sent(order_uuid: str) -> None:
    """Mark an order as successfully sent to Meta CAPI. Clears any stale
    capi_last_error from earlier failed attempts."""
    try:
        get_supabase().table("orders").update({
            "capi_sent":       True,
            "capi_sent_at":    datetime.now(timezone.utc).isoformat(),
            "capi_last_error": None,
        }).eq("id", order_uuid).execute()
        logger.debug("capi_sent=true for order %s", order_uuid)
    except Exception as exc:
        logger.warning("mark_capi_sent failed: %s", exc)


# ── webhook_deliveries ────────────────────────────────────────────────────────

def write_webhook_delivery(
    client_uuid: Optional[str],
    event: NormalizedEvent,
    raw_headers: dict,
    order_uuid: Optional[str],
    visitor_uuid: Optional[str],
) -> None:
    """Record processed webhook delivery with LGPD-sanitized payload (D-13)."""
    from ..core.pii import sanitize_webhook_payload

    row = {
        "platform": event.platform,
        "platform_event_id": event.event_id,
        "event_topic": (event.metadata or {}).get("topic", event.event_type.value),
        "payload": sanitize_webhook_payload(event.raw_payload or {}),
        "headers": {k: v for k, v in raw_headers.items()
                    if k.lower().startswith(("x-shopify", "x-wc", "x-nuvemshop"))},
        "signature_valid": True,
        "status": "processed",
        "result_order_id": order_uuid,
        "result_visitor_id": visitor_uuid,
    }
    if client_uuid:
        row["client_id"] = client_uuid
    try:
        get_supabase().table("webhook_deliveries").insert(row).execute()
    except Exception as exc:
        logger.error("write_webhook_delivery failed: %s", exc)
