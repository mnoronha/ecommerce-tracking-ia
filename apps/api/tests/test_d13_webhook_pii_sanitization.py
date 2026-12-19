"""D-13 LGPD tests: webhook_deliveries payload sanitization, allowlists, HMAC-SHA256, and before/after equivalence."""
from __future__ import annotations

from datetime import datetime, timezone

from app.core.pii import (
    email_hash,
    email_hmac,
    sanitize_note_attributes,
    sanitize_url_strip_ad_ids,
    sanitize_webhook_payload,
)
from app.core.tracking_reconciliation import facts_from_event
from app.services.retention import WEBHOOK_DELIVERIES_FAILED_RETENTION_DAYS


def _raw_shopify_order() -> dict:
    return {
        "id": 99001122,
        "order_number": 4521,
        "name": "#4521",
        "created_at": "2026-12-18T14:30:00-03:00",
        "financial_status": "paid",
        "currency": "BRL",
        "total_price": "389.90",
        "subtotal_price": "369.90",
        "total_discounts": "20.00",
        "email": "cliente.teste@example.com",
        "contact_email": "cliente.teste@example.com",
        "phone": "+55 11 99999-8888",
        "browser_ip": "189.40.10.20",
        "order_status_url": "https://loja.com/orders/secret-token",
        "note": "Entregar para Maria, CPF 123.456.789-00",
        "landing_site": "/products/whey?utm_source=google&utm_medium=cpc&utm_campaign=pmax&gclid=EAIa123&gbraid=GB1&wbraid=WB1&fbclid=FB1&ttclid=TT1&msclkid=MS1",
        "referring_site": "https://www.google.com/?utm_source=google&gclid=ABC999",
        "cart_token": "cart-xyz",
        "checkout_token": "chk-xyz",
        "note_attributes": [
            {"name": "utm_source", "value": "google"},
            {"name": "utm_campaign", "value": "brand"},
            {"name": "origem", "value": "site"},
            {"name": "campanha", "value": "natal"},
            {"name": "cupom", "value": "NATAL10"},
            {"name": "cpf", "value": "123.456.789-00"},
            {"name": "telefone", "value": "11999998888"},
            {"name": "data_nascimento", "value": "1990-01-01"},
            {"name": "nome_completo", "value": "Maria Silva"},
            {"name": "recado", "value": "Feliz natal"},
        ],
        "customer": {
            "id": 778899,
            "email": "cliente.teste@example.com",
            "phone": "+55 11 99999-8888",
            "first_name": "Maria",
            "last_name": "Silva",
        },
        "billing_address": {"address1": "Rua X, 100", "zip": "01001-000", "phone": "11999998888"},
        "shipping_address": {"address1": "Rua X, 100", "zip": "01001-000", "province_code": "SP", "country_code": "BR", "name": "Maria Silva"},
        "client_details": {"browser_ip": "189.40.10.20", "user_agent": "Mozilla/5.0"},
        "line_items": [
            {"id": 1, "product_id": 500, "variant_id": 501, "sku": "WHEY-900", "title": "Whey 900g", "quantity": 2, "price": "184.95", "properties": [{"name": "nome", "value": "Maria"}]},
        ],
    }


def test_d13_sanitize_strips_all_pii_and_applies_allowlists_and_hmac():
    raw = _raw_shopify_order()
    san = sanitize_webhook_payload(raw, hmac_secret="test-secret-key-32-bytes-minimum")

    # Zero raw PII keys
    for forbidden in ("email", "contact_email", "phone", "browser_ip", "order_status_url", "note", "customer", "billing_address", "shipping_address", "client_details"):
        assert forbidden not in san

    # Zero raw PII substrings anywhere in serialized output
    blob = str(san)
    for pii_val in ("cliente.teste@example.com", "99999", "123.456.789-00", "Maria", "Rua X", "01001-000", "189.40.10.20", "EAIa123", "GB1", "WB1", "FB1", "TT1", "MS1"):
        assert pii_val not in blob

    # Safe note_attributes allowlist ONLY
    kept_note_keys = {a["name"] for a in san["note_attributes"]}
    assert kept_note_keys == {"utm_source", "utm_campaign", "origem", "campanha", "cupom"}

    # URLs keep path + utm_*, strip all ad click IDs
    assert san["landing_site"] == "/products/whey?utm_source=google&utm_medium=cpc&utm_campaign=pmax"
    assert san["referring_site"] == "https://www.google.com/?utm_source=google"

    # Both transition SHA-256 and HMAC-SHA256 present
    assert san["customer_email_hash"] == email_hash("cliente.teste@example.com")
    assert san["customer_email_hmac"] == email_hmac("cliente.teste@example.com", secret="test-secret-key-32-bytes-minimum")
    assert san["customer_email_hmac"] != san["customer_email_hash"]
    assert san["shipping_state"] == "SP"
    assert san["shipping_country"] == "BR"

    # Line items preserved for profitability
    assert len(san["line_items"]) == 1
    assert san["line_items"][0]["sku"] == "WHEY-900"
    assert "properties" not in san["line_items"][0]


def test_d13_reconciliation_facts_identical_before_and_after_sanitization():
    raw = _raw_shopify_order()
    san = sanitize_webhook_payload(raw, hmac_secret="sec")

    ev_raw = {
        "event_type": "order.paid",
        "timestamp": raw["created_at"],
        "customer": {"email": raw["email"]},
        "order_data": {"id": str(raw["id"]), "number": str(raw["order_number"]), "total": raw["total_price"], "currency": raw["currency"], "status": raw["financial_status"]},
        "utm": {},
        "metadata": {"checkout_token": raw["checkout_token"]},
    }
    ev_san = {
        "event_type": "order.paid",
        "timestamp": san["created_at"],
        "customer": {"email_hash": san["customer_email_hash"]},
        "order_data": {"id": str(san["id"]), "number": str(san["order_number"]), "total": san["total_price"], "currency": san["currency"], "status": san["financial_status"]},
        "utm": {},
        "metadata": {"checkout_token": san["checkout_token"]},
    }
    f_raw = facts_from_event(ev_raw)
    f_san = facts_from_event(ev_san)
    assert f_raw["email_hash"] == f_san["email_hash"]
    assert f_raw["order_id"] == f_san["order_id"]
    assert f_raw["total"] == f_san["total"]
    assert f_raw["checkout_token"] == f_san["checkout_token"]


def test_d13_failed_webhook_retention_capped_at_30_days():
    assert WEBHOOK_DELIVERIES_FAILED_RETENTION_DAYS <= 30
