"""Isolated unit tests for Shopify `partially_paid` / `total_outstanding > 0` handling in writer.py.

Ensures partially_paid orders with open balance are NEVER promoted to `partially_refunded`
(nor kept as stale `paid`), keeping net revenue strictly aligned with Shopify Business Truth.
Zero external network or DB calls.
"""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from app.models.events import EventType, NormalizedEvent, OrderData
from app.services import shopify_sync, writer
from app.services.adapters.shopify_adapter import ShopifyAdapter


class _FakeTable:
    def __init__(self, db: "_FakeDB", name: str):
        self._db = db
        self._name = name
        self._op = "select"
        self._payload = None
        self._filters: dict[str, object] = {}

    def select(self, *_a, **_kw):
        self._op = "select"
        return self

    def insert(self, row: dict):
        self._op = "insert"
        self._payload = dict(row)
        return self

    def upsert(self, row: dict, **_kw):
        self._op = "upsert"
        self._payload = dict(row)
        return self

    def update(self, patch_data: dict):
        self._op = "update"
        self._payload = dict(patch_data)
        return self

    def eq(self, col: str, val: object):
        self._filters[col] = val
        return self

    def neq(self, *_a, **_kw):
        return self

    def limit(self, *_a, **_kw):
        return self

    def execute(self):
        if self._name == "orders":
            if self._op == "select":
                rows = [
                    r for r in self._db.orders
                    if all(r.get(k) == v for k, v in self._filters.items())
                ]
                return SimpleNamespace(data=rows, count=len(rows))
            if self._op == "upsert":
                existing = next(
                    (
                        r for r in self._db.orders
                        if r.get("client_id") == self._payload.get("client_id")
                        and r.get("platform_order_id") == self._payload.get("platform_order_id")
                    ),
                    None,
                )
                if existing is not None:
                    existing.update(self._payload)
                    return SimpleNamespace(data=[dict(existing)])
                new_row = {"id": f"ord-uuid-{len(self._db.orders) + 1}", **self._payload}
                self._db.orders.append(new_row)
                return SimpleNamespace(data=[dict(new_row)])
            if self._op == "update":
                updated = []
                for r in self._db.orders:
                    if all(r.get(k) == v for k, v in self._filters.items()):
                        r.update(self._payload)
                        self._db.order_status_updates.append(dict(self._payload))
                        updated.append(dict(r))
                return SimpleNamespace(data=updated)

        if self._name == "refunds":
            if self._op == "select":
                rows = [
                    r for r in self._db.refunds
                    if all(r.get(k) == v for k, v in self._filters.items())
                ]
                return SimpleNamespace(data=rows)
            if self._op == "insert":
                new_ref = {"id": f"ref-uuid-{len(self._db.refunds) + 1}", **self._payload}
                self._db.refunds.append(new_ref)
                return SimpleNamespace(data=[dict(new_ref)])

        return SimpleNamespace(data=[])


class _FakeDB:
    def __init__(self, orders=None, refunds=None):
        self.orders: list[dict] = list(orders or [])
        self.refunds: list[dict] = list(refunds or [])
        self.order_status_updates: list[dict] = []

    def table(self, name: str):
        return _FakeTable(self, name)


def _shopify_order_payload(
    *,
    order_id: int = 7895791173854,
    financial_status: str = "partially_paid",
    total_price: str = "3220.77",
    total_outstanding: str | None = "0.01",
    refunds: list[dict] | None = None,
) -> dict:
    payload = {
        "id": order_id,
        "name": "#1410010",
        "order_number": 10010,
        "total_price": total_price,
        "currency": "BRL",
        "financial_status": financial_status,
        "source_name": "web",
        "created_at": "2026-11-28T15:00:00-03:00",
        "processed_at": "2026-11-28T15:00:00-03:00",
        "cancelled_at": None,
        "refunds": refunds if refunds is not None else [],
    }
    if total_outstanding is not None:
        payload["total_outstanding"] = total_outstanding
    return payload


def test_partially_paid_with_inline_refund_and_open_balance_never_promoted():
    raw = _shopify_order_payload(
        financial_status="partially_paid",
        total_price="3220.77",
        total_outstanding="0.01",
        refunds=[
            {
                "id": 9001,
                "transactions": [{"kind": "refund", "status": "success", "amount": "949.99", "currency": "BRL"}],
            }
        ],
    )
    ev = ShopifyAdapter().normalize(raw, client_id="uuid-lk", headers={"x-shopify-topic": "orders/updated"})
    assert ev.metadata.get("total_outstanding") == "0.01"

    db = _FakeDB()
    with patch.object(writer, "get_supabase", return_value=db):
        order_uuid = writer.write_order("uuid-lk", None, ev)

    assert order_uuid is not None
    # Refund row IS still persisted for auditability
    assert len(db.refunds) == 1
    assert db.refunds[0]["amount"] == 949.99
    # Order financial_status MUST remain partially_paid (never promoted to partially_refunded)
    assert db.orders[0]["financial_status"] == "partially_paid"
    assert db.order_status_updates == []


def test_partially_paid_overwrites_stale_paid_or_partially_refunded_row():
    db = _FakeDB(
        orders=[
            {
                "id": "ord-existing-1",
                "client_id": "uuid-lk",
                "platform_order_id": "7870153916638",
                "financial_status": "paid",
                "capi_sent": True,
                "paid_at": "2026-11-20T12:00:00Z",
                "cancelled_at": None,
                "order_source_name": "web",
            }
        ]
    )
    raw = _shopify_order_payload(
        order_id=7870153916638,
        financial_status="partially_paid",
        total_price="5099.98",
        total_outstanding="2599.99",
        refunds=[],
    )
    ev = ShopifyAdapter().normalize(raw, client_id="uuid-lk", headers={"x-shopify-topic": "orders/updated"})

    with patch.object(writer, "get_supabase", return_value=db):
        writer.write_order("uuid-lk", None, ev)

    assert db.orders[0]["financial_status"] == "partially_paid"


def test_stale_pending_webhook_still_does_not_downgrade_paid_order():
    db = _FakeDB(
        orders=[
            {
                "id": "ord-existing-2",
                "client_id": "uuid-lk",
                "platform_order_id": "7870000000001",
                "financial_status": "paid",
                "capi_sent": False,
                "paid_at": "2026-11-20T12:00:00Z",
                "cancelled_at": None,
                "order_source_name": "web",
            }
        ]
    )
    raw = _shopify_order_payload(
        order_id=7870000000001,
        financial_status="pending",
        total_price="1000.00",
        total_outstanding="1000.00",
    )
    ev = ShopifyAdapter().normalize(raw, client_id="uuid-lk", headers={"x-shopify-topic": "orders/create"})

    with patch.object(writer, "get_supabase", return_value=db):
        writer.write_order("uuid-lk", None, ev)

    assert db.orders[0]["financial_status"] == "paid"


def test_paid_order_with_partial_refund_and_zero_outstanding_becomes_partially_refunded():
    raw = _shopify_order_payload(
        order_id=7890000000002,
        financial_status="paid",
        total_price="1000.00",
        total_outstanding="0.00",
        refunds=[
            {
                "id": 9002,
                "transactions": [{"kind": "refund", "status": "success", "amount": "200.00", "currency": "BRL"}],
            }
        ],
    )
    ev = ShopifyAdapter().normalize(raw, client_id="uuid-lk", headers={"x-shopify-topic": "orders/paid"})

    db = _FakeDB()
    with patch.object(writer, "get_supabase", return_value=db):
        writer.write_order("uuid-lk", None, ev)

    assert len(db.refunds) == 1
    assert db.orders[0]["financial_status"] == "partially_refunded"


def test_partially_paid_order_with_full_refund_becomes_refunded():
    raw = _shopify_order_payload(
        order_id=7890000000003,
        financial_status="partially_paid",
        total_price="1000.00",
        total_outstanding="100.00",
        refunds=[
            {
                "id": 9003,
                "transactions": [{"kind": "refund", "status": "success", "amount": "1000.00", "currency": "BRL"}],
            }
        ],
    )
    ev = ShopifyAdapter().normalize(raw, client_id="uuid-lk", headers={"x-shopify-topic": "orders/updated"})

    db = _FakeDB()
    with patch.object(writer, "get_supabase", return_value=db):
        writer.write_order("uuid-lk", None, ev)

    assert db.orders[0]["financial_status"] == "refunded"


def test_write_refund_webhook_does_not_promote_partially_paid_order():
    db = _FakeDB(
        orders=[
            {
                "id": "ord-pp-1",
                "client_id": "uuid-lk",
                "platform_order_id": "7865231540446",
                "total_price": 8999.97,
                "financial_status": "partially_paid",
            }
        ]
    )
    ev = NormalizedEvent(
        event_id="evt-ref-1",
        event_type=EventType.ORDER_REFUNDED,
        platform="shopify",
        client_id="uuid-lk",
        timestamp=datetime.now(timezone.utc),
        order=OrderData(id="7865231540446", total=1500.0, currency="BRL"),
        raw_payload={"id": 88001, "order_id": 7865231540446, "total_outstanding": "1500.00"},
        metadata={"refund_id": "88001", "refund_reason": "partial edit"},
    )
    with patch.object(writer, "get_supabase", return_value=db):
        out = writer.write_refund("uuid-lk", ev)

    assert out == "ord-pp-1"
    assert len(db.refunds) == 1
    assert db.orders[0]["financial_status"] == "partially_paid"
    assert db.order_status_updates == []


def test_shopify_sync_order_fields_includes_total_outstanding():
    assert "total_outstanding" in shopify_sync._ORDER_FIELDS.split(",")
