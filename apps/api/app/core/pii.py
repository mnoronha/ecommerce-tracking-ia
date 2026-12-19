"""
Customer PII helpers (LGPD).

The platform identifies customers by hash, never by raw email/phone:

- email_hash  = sha256(lower(trim(email)))          — same as Meta / Google spec
- phone_hash  = sha256(digits only)                  — same as meta_audiences
- email_masked = "ma***@gmail.com"                   — for display only

These hashes are also what ad platforms accept as pre-hashed identifiers,
so audiences and conversions keep working without storing raw values.
The SQL backfill in migration 069 uses the exact same normalization.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def normalize_email(email: Optional[str]) -> Optional[str]:
    if not email or not isinstance(email, str):
        return None
    e = email.strip().lower()
    return e if "@" in e else None


def email_hash(email: Optional[str]) -> Optional[str]:
    e = normalize_email(email)
    return hashlib.sha256(e.encode("utf-8")).hexdigest() if e else None


def email_hmac(email: Optional[str], *, secret: Optional[str] = None) -> Optional[str]:
    """Keyed HMAC-SHA256 for internal LGPD pseudonymization (`PII_HMAC_SECRET`)."""
    sec = secret if secret is not None else os.getenv("PII_HMAC_SECRET", "").strip()
    if not sec:
        return None
    e = normalize_email(email)
    if not e:
        return None
    return hmac.new(sec.encode("utf-8"), e.encode("utf-8"), hashlib.sha256).hexdigest()


def phone_digits(phone: Optional[str]) -> Optional[str]:
    if not phone or not isinstance(phone, str):
        return None
    d = "".join(c for c in phone if c.isdigit())
    return d or None


def phone_hash(phone: Optional[str]) -> Optional[str]:
    d = phone_digits(phone)
    return hashlib.sha256(d.encode("utf-8")).hexdigest() if d else None


def phone_hmac(phone: Optional[str], *, secret: Optional[str] = None) -> Optional[str]:
    """Keyed HMAC-SHA256 for internal LGPD phone pseudonymization (`PII_HMAC_SECRET`)."""
    sec = secret if secret is not None else os.getenv("PII_HMAC_SECRET", "").strip()
    if not sec:
        return None
    d = phone_digits(phone)
    if not d:
        return None
    return hmac.new(sec.encode("utf-8"), d.encode("utf-8"), hashlib.sha256).hexdigest()


def mask_email(email: Optional[str]) -> Optional[str]:
    e = normalize_email(email)
    if not e:
        return None
    local, _, domain = e.partition("@")
    return f"{local[:2]}***@{domain}"


def pii_fields(email: Optional[str], phone: Optional[str]) -> dict:
    """Non-null hash/mask columns for a row (empty dict when nothing to store)."""
    out = {
        "email_hash":   email_hash(email),
        "phone_hash":   phone_hash(phone),
        "email_masked": mask_email(email),
    }
    return {k: v for k, v in out.items() if v}


# ── D-13: Webhook payload sanitization (LGPD) ─────────────────────────────────

_AD_CLICK_ID_PARAMS = frozenset({
    "gclid", "gbraid", "wbraid", "fbclid", "ttclid", "msclkid",
    "epik", "fbp", "fbc", "yclid", "dclid", "twclid", "li_fat_id",
    "sclid", "mc_cid", "mc_eid", "gad_source", "srsltid",
})

_SAFE_NOTE_ATTRIBUTE_KEYS = frozenset({
    "origem", "campanha", "cupom",
})


def sanitize_url_strip_ad_ids(url: Optional[str]) -> Optional[str]:
    """Keep scheme/host/path and `utm_*` query parameters; drop ad click IDs and non-UTM params."""
    if not url or not isinstance(url, str):
        return None
    raw = url.strip()
    if not raw:
        return None
    parts = urlsplit(raw)
    if not parts.query:
        return raw
    kept = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower().startswith("utm_") and k.lower() not in _AD_CLICK_ID_PARAMS
    ]
    new_query = urlencode(kept)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, ""))


def sanitize_note_attributes(note_attributes: Any) -> list[dict[str, Any]]:
    """Allowlist only safe attribution keys (`utm_*`, `origem`, `campanha`, `cupom`); drop CPF/phone/names/notes."""
    if not note_attributes:
        return []
    out: list[dict[str, Any]] = []
    items = (
        [{"name": k, "value": v} for k, v in note_attributes.items()]
        if isinstance(note_attributes, dict)
        else (note_attributes if isinstance(note_attributes, list) else [])
    )
    for item in items:
        if not isinstance(item, dict):
            continue
        k = str(item.get("name") or "").strip()
        kl = k.lower()
        if kl.startswith("utm_") or kl in _SAFE_NOTE_ATTRIBUTE_KEYS:
            out.append({"name": k, "value": item.get("value")})
    return out


_ALLOWED_TOP_WEBHOOK_FIELDS = (
    "id", "order_number", "name", "created_at", "updated_at",
    "cancelled_at", "cancel_reason", "financial_status", "fulfillment_status",
    "currency", "total_price", "subtotal_price", "current_subtotal_price",
    "current_total_price", "total_discounts", "total_tax",
    "total_shipping_price_set", "source_name", "payment_gateway_names",
    "cart_token", "checkout_token",
)

_ALLOWED_LINE_ITEM_FIELDS = (
    "id", "product_id", "variant_id", "sku", "title", "name",
    "quantity", "price", "total_discount", "total",
)


def sanitize_webhook_payload(raw_payload: Any, *, hmac_secret: Optional[str] = None) -> dict[str, Any]:
    """D-13: Reduce a processed webhook payload to non-PII operational fields + hashes.

    Preserves everything needed by reconciliation (`tracking_reconciliation.py`),
    profitability (`profitability.py`) and Revenue v2 (`daily_reconciliation.py`),
    while stripping names, emails, phones, addresses, IPs, user-agents and ad click IDs.
    """
    if not isinstance(raw_payload, dict) or not raw_payload:
        return {}

    cust = raw_payload.get("customer") if isinstance(raw_payload.get("customer"), dict) else {}
    raw_email = (
        raw_payload.get("email")
        or raw_payload.get("contact_email")
        or cust.get("email")
    )
    raw_phone = (
        raw_payload.get("phone")
        or cust.get("phone")
        or (raw_payload.get("shipping_address") or {}).get("phone")
        or (raw_payload.get("billing_address") or {}).get("phone")
    )

    out: dict[str, Any] = {}
    for k in _ALLOWED_TOP_WEBHOOK_FIELDS:
        if k in raw_payload and raw_payload[k] is not None:
            out[k] = raw_payload[k]

    if raw_payload.get("landing_site"):
        out["landing_site"] = sanitize_url_strip_ad_ids(raw_payload.get("landing_site"))
    if raw_payload.get("referring_site"):
        out["referring_site"] = sanitize_url_strip_ad_ids(raw_payload.get("referring_site"))

    safe_notes = sanitize_note_attributes(raw_payload.get("note_attributes"))
    if safe_notes:
        out["note_attributes"] = safe_notes

    raw_items = raw_payload.get("line_items")
    if isinstance(raw_items, list):
        out["line_items"] = [
            {fk: it[fk] for fk in _ALLOWED_LINE_ITEM_FIELDS if fk in it and it[fk] is not None}
            for it in raw_items
            if isinstance(it, dict)
        ]

    raw_refunds = raw_payload.get("refunds")
    if isinstance(raw_refunds, list) and raw_refunds:
        out["refunds"] = [
            {
                "id": rf.get("id"),
                "created_at": rf.get("created_at"),
                "refund_line_items": [
                    {
                        "line_item_id": rli.get("line_item_id"),
                        "quantity": rli.get("quantity"),
                        "subtotal": rli.get("subtotal"),
                    }
                    for rli in (rf.get("refund_line_items") or [])
                    if isinstance(rli, dict)
                ],
            }
            for rf in raw_refunds
            if isinstance(rf, dict)
        ]

    if cust.get("id") is not None:
        out["customer_id"] = cust.get("id")

    ship = raw_payload.get("shipping_address") if isinstance(raw_payload.get("shipping_address"), dict) else {}
    if ship.get("province_code"):
        out["shipping_state"] = ship.get("province_code")
    if ship.get("country_code"):
        out["shipping_country"] = ship.get("country_code")

    # Preserve existing hashes if already sanitized; otherwise compute SHA-256 (transition) + HMAC-SHA256
    eh = raw_payload.get("customer_email_hash") or email_hash(raw_email)
    ph = raw_payload.get("customer_phone_hash") or phone_hash(raw_phone)
    eh_hmac = raw_payload.get("customer_email_hmac") or email_hmac(raw_email, secret=hmac_secret)
    ph_hmac = raw_payload.get("customer_phone_hmac") or phone_hmac(raw_phone, secret=hmac_secret)
    if eh:
        out["customer_email_hash"] = eh
    if ph:
        out["customer_phone_hash"] = ph
    if eh_hmac:
        out["customer_email_hmac"] = eh_hmac
    if ph_hmac:
        out["customer_phone_hmac"] = ph_hmac

    out["_sanitized_v"] = 1
    return out
