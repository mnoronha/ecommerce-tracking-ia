"""Isolated unit tests for Shopify fulfillment webhook hardening & webhook routing (PR 1).

Verifies:
  1. `fulfillments/create` and `fulfillments/update` parse `order_id` (never fulfillment `id`),
     set `EventType.ORDER_FULFILLED`, produce zero line items / `paid_at=None`, and NEVER
     insert/upsert a phantom row into `public.orders`.
  2. `orders/fulfilled` updates `fulfillment_status` only on an existing order via pure UPDATE,
     never creating a phantom order row.
  3. `writer.write_order` refuses `ORDER_FULFILLED` and brand-new zero-value orders with
     `financial_status IS NULL`.
  4. `orders/updated` and `refunds/create` validate HMAC-SHA256 cleanly and dispatch to
     `writer.write_order` and `writer.write_refund` respectively (invalid HMAC -> 401).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.models.events import EventType, NormalizedEvent, OrderData
from app.routers import ecommerce_webhooks
from app.services import writer
from app.services.adapters.shopify_adapter import ShopifyAdapter


def _shopify_hmac(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def _make_test_app() -> FastAPI:
    app = FastAPI()
    app.include_router(ecommerce_webhooks.router)
    return app


# ── Adapter tests ─────────────────────────────────────────────────────────────


def test_shopify_adapter_fulfillments_create_uses_order_id_not_fulfillment_id():
    adapter = ShopifyAdapter()
    payload = {
        "id": 999888777666,            # fulfillment_id — MUST NOT become order.id
        "order_id": 6543210987654,     # real Shopify order_id
        "status": "success",
        "shipment_status": None,
        "created_at": "2026-12-10T10:00:00-03:00",
        "line_items": [
            {"id": 111, "product_id": 222, "variant_id": 333, "title": "Sneaker X", "price": "599.90", "quantity": 1}
        ],
    }
    ev = adapter.normalize(
        payload,
        client_id="lk-sneakers",
        headers={"X-Shopify-Topic": "fulfillments/create", "X-Shopify-Shop-Domain": "lk.myshopify.com"},
    )
    assert ev.event_type == EventType.ORDER_FULFILLED
    assert ev.order is not None
    assert ev.order.id == "6543210987654"
    assert ev.order.id != "999888777666"
    assert ev.order.status == "fulfilled"
    assert ev.order.total == 0.0
    assert ev.order.items == []
    assert ev.metadata["fulfillment_id"] == "999888777666"
    assert ev.metadata["fulfillment_status"] == "fulfilled"
    assert ev.metadata["paid_at"] is None


def test_shopify_adapter_fulfillments_update_prefers_shipment_status():
    adapter = ShopifyAdapter()
    payload = {
        "id": 999888777667,
        "order_id": 6543210987654,
        "status": "success",
        "shipment_status": "in_transit",
        "updated_at": "2026-12-10T12:00:00-03:00",
    }
    ev = adapter.normalize(
        payload,
        client_id="lk-sneakers",
        headers={"X-Shopify-Topic": "fulfillments/update"},
    )
    assert ev.event_type == EventType.ORDER_FULFILLED
    assert ev.order is not None
    assert ev.order.id == "6543210987654"
    assert ev.order.status == "in_transit"
    assert ev.metadata["fulfillment_status"] == "in_transit"


def test_shopify_adapter_fulfillments_create_missing_order_id_returns_none_order():
    adapter = ShopifyAdapter()
    ev = adapter.normalize(
        {"id": 999888777668, "status": "success"},
        client_id="lk-sneakers",
        headers={"X-Shopify-Topic": "fulfillments/create"},
    )
    assert ev.event_type == EventType.ORDER_FULFILLED
    assert ev.order is None


# ── Writer guard tests ────────────────────────────────────────────────────────


def test_write_order_refuses_order_fulfilled_event():
    sb = MagicMock()
    ev = NormalizedEvent(
        event_id="ev-1",
        event_type=EventType.ORDER_FULFILLED,
        platform="shopify",
        client_id="lk-sneakers",
        timestamp=datetime.now(timezone.utc),
        order=OrderData(id="6543210987654", status="fulfilled", total=0.0),
    )
    with patch.object(writer, "get_supabase", return_value=sb):
        res = writer.write_order("client-uuid-1", None, ev)
    assert res is None
    sb.table.assert_not_called()


def test_write_order_refuses_brand_new_phantom_null_status_zero_total():
    sb = MagicMock()
    # Order existence lookup returns empty (order does not exist yet)
    chain = sb.table.return_value
    chain.select.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value = SimpleNamespace(
        data=[]
    )
    ev = NormalizedEvent(
        event_id="ev-2",
        event_type=EventType.ORDER_UPDATED,
        platform="shopify",
        client_id="lk-sneakers",
        timestamp=datetime.now(timezone.utc),
        order=OrderData(id="999999", status=None, total=0.0),
    )
    with patch.object(writer, "get_supabase", return_value=sb):
        res = writer.write_order("client-uuid-1", None, ev)
    assert res is None
    chain.upsert.assert_not_called()


def test_update_order_fulfillment_pure_update_existing_vs_missing():
    sb = MagicMock()
    update_exec = (
        sb.table.return_value.update.return_value.eq.return_value.eq.return_value.execute
    )

    # Case 1: order exists -> returns existing order UUID
    update_exec.return_value = SimpleNamespace(data=[{"id": "order-uuid-existing"}])
    with patch.object(writer, "get_supabase", return_value=sb):
        got = writer.update_order_fulfillment("client-uuid-1", "6543210987654", "fulfilled")
    assert got == "order-uuid-existing"
    sb.table.return_value.insert.assert_not_called()
    sb.table.return_value.upsert.assert_not_called()

    # Case 2: order absent -> returns None, never inserts
    update_exec.return_value = SimpleNamespace(data=[])
    with patch.object(writer, "get_supabase", return_value=sb):
        got_missing = writer.update_order_fulfillment("client-uuid-1", "0000000000", "fulfilled")
    assert got_missing is None
    sb.table.return_value.insert.assert_not_called()
    sb.table.return_value.upsert.assert_not_called()


# ── Router end-to-end tests ───────────────────────────────────────────────────


def test_webhook_fulfillments_create_never_calls_write_order_and_links_existing_order():
    app = _make_test_app()
    client = TestClient(app)
    secret = "test-lk-webhook-secret"
    payload = {
        "id": 7777777777,
        "order_id": 6543210987654,
        "status": "success",
        "created_at": "2026-12-10T10:00:00-03:00",
    }
    raw = json.dumps(payload).encode("utf-8")
    sig = _shopify_hmac(raw, secret)

    with (
        patch.object(ecommerce_webhooks.settings, "DEBUG", False),
        patch.object(ecommerce_webhooks, "_get_client_secrets", return_value=[secret]),
        patch.object(ecommerce_webhooks, "_store_event"),
        patch.object(writer, "resolve_client_uuid", return_value="client-uuid-lk"),
        patch.object(writer, "upsert_visitor_by_email", return_value=None),
        patch.object(writer, "write_order") as mock_write_order,
        patch.object(writer, "update_order_fulfillment", return_value="order-uuid-real") as mock_upd_fulf,
        patch.object(writer, "write_webhook_delivery") as mock_wh_deliv,
        patch.object(ecommerce_webhooks.tracking_reconciliation, "record_from_webhook"),
    ):
        resp = client.post(
            "/webhook/shopify/lk-sneakers",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Shopify-Topic": "fulfillments/create",
                "X-Shopify-Hmac-Sha256": sig,
            },
        )

    assert resp.status_code == 200
    assert resp.json()["event_type"] == "order.fulfilled"
    mock_write_order.assert_not_called()
    mock_upd_fulf.assert_called_once_with("client-uuid-lk", "6543210987654", "fulfilled")
    # webhook_deliveries links to existing real order UUID
    assert mock_wh_deliv.call_args.args[3] == "order-uuid-real"


def test_webhook_fulfillments_create_missing_order_records_null_order_id():
    app = _make_test_app()
    client = TestClient(app)
    secret = "test-lk-webhook-secret"
    payload = {
        "id": 8888888888,
        "order_id": 1111111111,
        "status": "success",
    }
    raw = json.dumps(payload).encode("utf-8")
    sig = _shopify_hmac(raw, secret)

    with (
        patch.object(ecommerce_webhooks.settings, "DEBUG", False),
        patch.object(ecommerce_webhooks, "_get_client_secrets", return_value=[secret]),
        patch.object(ecommerce_webhooks, "_store_event"),
        patch.object(writer, "resolve_client_uuid", return_value="client-uuid-lk"),
        patch.object(writer, "upsert_visitor_by_email", return_value=None),
        patch.object(writer, "write_order") as mock_write_order,
        patch.object(writer, "update_order_fulfillment", return_value=None) as mock_upd_fulf,
        patch.object(writer, "write_webhook_delivery") as mock_wh_deliv,
        patch.object(ecommerce_webhooks.tracking_reconciliation, "record_from_webhook"),
    ):
        resp = client.post(
            "/webhook/shopify/lk-sneakers",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Shopify-Topic": "fulfillments/create",
                "X-Shopify-Hmac-Sha256": sig,
            },
        )

    assert resp.status_code == 200
    mock_write_order.assert_not_called()
    mock_upd_fulf.assert_called_once_with("client-uuid-lk", "1111111111", "fulfilled")
    assert mock_wh_deliv.call_args.args[3] is None


def test_webhook_orders_fulfilled_never_calls_write_order():
    app = _make_test_app()
    client = TestClient(app)
    secret = "test-lk-webhook-secret"
    payload = {
        "id": 6543210987654,
        "order_number": 1001,
        "fulfillment_status": "fulfilled",
        "financial_status": "paid",
        "total_price": "599.90",
        "currency": "BRL",
    }
    raw = json.dumps(payload).encode("utf-8")
    sig = _shopify_hmac(raw, secret)

    with (
        patch.object(ecommerce_webhooks.settings, "DEBUG", False),
        patch.object(ecommerce_webhooks, "_get_client_secrets", return_value=[secret]),
        patch.object(ecommerce_webhooks, "_store_event"),
        patch.object(writer, "resolve_client_uuid", return_value="client-uuid-lk"),
        patch.object(writer, "upsert_visitor_by_email", return_value=None),
        patch.object(writer, "write_order") as mock_write_order,
        patch.object(writer, "update_order_fulfillment", return_value="order-uuid-real") as mock_upd_fulf,
        patch.object(writer, "write_webhook_delivery"),
        patch.object(ecommerce_webhooks.tracking_reconciliation, "record_from_webhook"),
    ):
        resp = client.post(
            "/webhook/shopify/lk-sneakers",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Shopify-Topic": "orders/fulfilled",
                "X-Shopify-Hmac-Sha256": sig,
            },
        )

    assert resp.status_code == 200
    mock_write_order.assert_not_called()
    mock_upd_fulf.assert_called_once_with("client-uuid-lk", "6543210987654", "fulfilled")


def test_webhook_orders_updated_and_refunds_create_hmac_and_dispatch():
    app = _make_test_app()
    client = TestClient(app)
    secret = "test-lk-webhook-secret"

    # 1. Invalid HMAC -> 401
    bad_body = json.dumps({"id": 123}).encode("utf-8")
    with (
        patch.object(ecommerce_webhooks.settings, "DEBUG", False),
        patch.object(ecommerce_webhooks, "_get_client_secrets", return_value=[secret]),
    ):
        r_bad = client.post(
            "/webhook/shopify/lk-sneakers",
            content=bad_body,
            headers={
                "Content-Type": "application/json",
                "X-Shopify-Topic": "orders/updated",
                "X-Shopify-Hmac-Sha256": "invalid-sig",
            },
        )
    assert r_bad.status_code == 401

    # 2. Valid orders/updated -> calls write_order
    upd_payload = {
        "id": 6543210987654,
        "order_number": 1001,
        "financial_status": "paid",
        "total_price": "599.90",
        "subtotal_price": "579.90",
        "total_discounts": "20.00",
        "currency": "BRL",
        "created_at": "2026-12-10T09:00:00-03:00",
    }
    upd_raw = json.dumps(upd_payload).encode("utf-8")
    with (
        patch.object(ecommerce_webhooks.settings, "DEBUG", False),
        patch.object(ecommerce_webhooks, "_get_client_secrets", return_value=[secret]),
        patch.object(ecommerce_webhooks, "_store_event"),
        patch.object(writer, "resolve_client_uuid", return_value="client-uuid-lk"),
        patch.object(writer, "upsert_visitor_by_email", return_value=None),
        patch.object(writer, "write_order", return_value="order-uuid-real") as mock_write_order,
        patch.object(writer, "write_webhook_delivery"),
        patch.object(ecommerce_webhooks.tracking_reconciliation, "record_from_webhook"),
    ):
        r_upd = client.post(
            "/webhook/shopify/lk-sneakers",
            content=upd_raw,
            headers={
                "Content-Type": "application/json",
                "X-Shopify-Topic": "orders/updated",
                "X-Shopify-Hmac-Sha256": _shopify_hmac(upd_raw, secret),
            },
        )
    assert r_upd.status_code == 200
    assert r_upd.json()["event_type"] == "order.updated"
    mock_write_order.assert_called_once()

    # 3. Valid refunds/create -> calls write_refund (NOT write_order)
    ref_payload = {
        "id": 444555666,
        "order_id": 6543210987654,
        "note": "Troca de numeração",
        "created_at": "2026-12-10T11:00:00-03:00",
        "transactions": [
            {"kind": "refund", "status": "success", "amount": "599.90", "currency": "BRL"}
        ],
    }
    ref_raw = json.dumps(ref_payload).encode("utf-8")
    with (
        patch.object(ecommerce_webhooks.settings, "DEBUG", False),
        patch.object(ecommerce_webhooks, "_get_client_secrets", return_value=[secret]),
        patch.object(ecommerce_webhooks, "_store_event"),
        patch.object(writer, "resolve_client_uuid", return_value="client-uuid-lk"),
        patch.object(writer, "upsert_visitor_by_email", return_value=None),
        patch.object(writer, "write_order") as mock_write_order_ref,
        patch.object(writer, "write_refund", return_value="order-uuid-real") as mock_write_refund,
        patch.object(writer, "write_webhook_delivery"),
        patch.object(ecommerce_webhooks, "_dispatch_refund_capi"),
        patch.object(ecommerce_webhooks, "_recompute_order_profit_after_refund"),
        patch.object(ecommerce_webhooks.tracking_reconciliation, "record_from_webhook"),
    ):
        r_ref = client.post(
            "/webhook/shopify/lk-sneakers",
            content=ref_raw,
            headers={
                "Content-Type": "application/json",
                "X-Shopify-Topic": "refunds/create",
                "X-Shopify-Hmac-Sha256": _shopify_hmac(ref_raw, secret),
            },
        )
    assert r_ref.status_code == 200
    assert r_ref.json()["event_type"] == "order.refunded"
    mock_write_order_ref.assert_not_called()
    mock_write_refund.assert_called_once()
    ref_event = mock_write_refund.call_args.args[1]
    assert ref_event.order.id == "6543210987654"
    assert ref_event.order.total == 599.90
