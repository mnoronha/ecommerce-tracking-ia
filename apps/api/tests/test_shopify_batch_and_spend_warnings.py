"""Isolated unit tests for batched shopify_sync reconciliation and spend_sync inactive optional channels."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.core.job_run_tracker import run_tracked_job
from app.services import shopify_sync, spend_sync


def test_build_existing_order_reconcile_row_skips_unchanged_and_detects_diffs():
    existing = {
        "id": "ord-uuid-1",
        "platform_order_id": "1001",
        "platform_source": "shopify",
        "financial_status": "paid",
        "paid_at": "2026-12-01T12:00:00+00:00",
        "cancelled_at": None,
        "order_source_name": "web",
        "total_price": 500.0,
        "subtotal_price": 480.0,
        "total_discounts": 20.0,
        "total_shipping": 20.0,
        "total_tax": 0.0,
        "current_subtotal_price": 480.0,
        "current_total_price": 500.0,
    }
    raw_same = {
        "id": 1001,
        "financial_status": "paid",
        "processed_at": "2026-12-01T12:00:00Z",
        "cancelled_at": None,
        "source_name": "web",
        "currency": "BRL",
        "total_price": "500.00",
        "subtotal_price": "480.00",
        "total_discounts": "20.00",
        "total_shipping_price_set": {"shop_money": {"amount": "20.00"}},
        "total_tax": "0.00",
        "current_subtotal_price": "480.00",
        "current_total_price": "500.00",
        "refunds": [],
    }
    row, refs, trans = shopify_sync._build_existing_order_reconcile_row("c1", raw_same, existing, set())
    assert row is None
    assert refs == []
    assert trans is False

    # Now simulate a partial refund arriving
    raw_refunded = {
        **raw_same,
        "financial_status": "partially_refunded",
        "current_subtotal_price": "280.00",
        "current_total_price": "300.00",
        "refunds": [
            {
                "id": 9001,
                "note": "Troca parcial",
                "transactions": [{"kind": "refund", "status": "success", "amount": "200.00", "currency": "BRL"}],
            }
        ],
    }
    row2, refs2, trans2 = shopify_sync._build_existing_order_reconcile_row("c1", raw_refunded, existing, set())
    assert row2 is not None
    assert row2["financial_status"] == "partially_refunded"
    assert row2["current_subtotal_price"] == 280.0
    assert row2["platform_source"] == "shopify"
    assert len(refs2) == 1
    assert refs2[0]["platform_refund_id"] == "9001"
    assert refs2[0]["amount"] == 200.0
    assert trans2 is False

    # Never promote partially_paid with open balance into partially_refunded
    raw_pp = {
        **raw_same,
        "financial_status": "partially_paid",
        "total_outstanding": "100.00",
        "refunds": [
            {
                "id": 9002,
                "transactions": [{"kind": "refund", "status": "success", "amount": "50.00", "currency": "BRL"}],
            }
        ],
    }
    row3, refs3, _ = shopify_sync._build_existing_order_reconcile_row("c1", raw_pp, existing, set())
    assert row3 is not None
    assert row3["financial_status"] == "partially_paid"
    assert len(refs3) == 1


def test_sync_client_batches_existing_orders_and_only_calls_write_order_for_new():
    """1 unchanged existing + 1 changed existing + 1 brand new -> 1 batch upsert, 1 write_order."""
    page_orders = [
        # Existing unchanged
        {
            "id": 1001, "financial_status": "paid", "processed_at": "2026-12-01T10:00:00Z",
            "cancelled_at": None, "source_name": "web", "currency": "BRL",
            "total_price": "100.00", "subtotal_price": "100.00", "total_discounts": "0.00",
            "total_shipping_price_set": {"shop_money": {"amount": "0.00"}},
            "total_tax": "0.00", "current_subtotal_price": "100.00", "current_total_price": "100.00",
            "refunds": [],
        },
        # Existing changed (subtotal_price was NULL)
        {
            "id": 1002, "financial_status": "paid", "processed_at": "2026-12-02T10:00:00Z",
            "cancelled_at": None, "source_name": "pos", "currency": "BRL",
            "total_price": "200.00", "subtotal_price": "200.00", "total_discounts": "0.00",
            "total_shipping_price_set": {"shop_money": {"amount": "0.00"}},
            "total_tax": "0.00", "current_subtotal_price": "200.00", "current_total_price": "200.00",
            "refunds": [],
        },
        # Brand new
        {
            "id": 1003, "name": "#1003", "order_number": 1003, "financial_status": "paid",
            "created_at": "2026-12-10T10:00:00Z", "processed_at": "2026-12-10T10:00:00Z",
            "cancelled_at": None, "source_name": "web", "currency": "BRL",
            "total_price": "300.00", "subtotal_price": "300.00", "total_discounts": "0.00",
            "total_shipping_price_set": {"shop_money": {"amount": "0.00"}},
            "total_tax": "0.00", "current_subtotal_price": "300.00", "current_total_price": "300.00",
            "line_items": [], "refunds": [],
        },
    ]

    existing_rows = [
        {
            "id": "u-1001", "platform_order_id": "1001", "platform_source": "shopify",
            "financial_status": "paid", "paid_at": "2026-12-01T10:00:00+00:00",
            "cancelled_at": None, "order_source_name": "web", "total_price": 100.0,
            "subtotal_price": 100.0, "total_discounts": 0.0, "total_shipping": 0.0,
            "total_tax": 0.0, "current_subtotal_price": 100.0, "current_total_price": 100.0,
        },
        {
            "id": "u-1002", "platform_order_id": "1002", "platform_source": "shopify",
            "financial_status": "paid", "paid_at": "2026-12-02T10:00:00+00:00",
            "cancelled_at": None, "order_source_name": "pos", "total_price": 200.0,
            "subtotal_price": None, "total_discounts": None, "total_shipping": None,
            "total_tax": None, "current_subtotal_price": None, "current_total_price": None,
        },
    ]

    sb = MagicMock()
    upsert_batches: list[list[dict]] = []

    def _table(name: str):
        t = MagicMock()
        if name == "orders":
            t.select.return_value.eq.return_value.in_.return_value.execute.return_value = SimpleNamespace(data=existing_rows)

            def _upsert(payload, on_conflict=None):
                if isinstance(payload, list):
                    upsert_batches.append(payload)
                m = MagicMock()
                m.execute.return_value = SimpleNamespace(data=payload if isinstance(payload, list) else [payload])
                return m

            t.upsert.side_effect = _upsert
        elif name == "clients":
            t.update.return_value.eq.return_value.execute.return_value = SimpleNamespace(data=[])
        return t

    sb.table.side_effect = _table

    fake_resp = MagicMock(status_code=200, headers={})
    fake_resp.json.return_value = {"orders": page_orders}

    with (
        patch.object(shopify_sync, "get_supabase", return_value=sb),
        patch.object(shopify_sync.httpx, "get", return_value=fake_resp),
        patch.object(shopify_sync.writer, "write_order", return_value="u-1003") as m_write,
        patch.object(shopify_sync.tracking_reconciliation, "record_from_webhook") as m_rec,
    ):
        res = shopify_sync.sync_client(
            {"id": "client-1", "shopify_domain": "lk.myshopify.com", "shopify_access_token": "tok"},
            since=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )

    assert res["new_orders"] == 1
    assert res["updated_orders"] == 1
    assert res["skipped_unchanged"] == 1
    assert res["errors"] == 0
    assert m_write.call_count == 1
    assert m_rec.call_count == 1
    assert len(upsert_batches) == 1
    assert len(upsert_batches[0]) == 1
    assert upsert_batches[0][0]["platform_order_id"] == "1002"
    assert upsert_batches[0][0]["subtotal_price"] == 200.0


def test_spend_sync_daily_marks_inactive_tiktok_pinterest_as_warning_and_job_succeeds():
    client_row = {
        "id": "lk-uuid",
        "client_id": "lk-sneakers",
        "pixel_id": "lk-sneakers",
        "meta_ad_account_id": "act_1",
        "meta_access_token": "tok_meta",
        "google_ads_customer_id": "123",
        "google_ads_refresh_token": "tok_gads",
        "google_ads_login_customer_id": None,
        "tiktok_advertiser_id": "tt_1",
        "tiktok_access_token": "tok_tt",
        "pinterest_ad_account_id": "pin_1",
        "pinterest_access_token": "tok_pin",
    }

    sb = MagicMock()

    def _table(name: str):
        t = MagicMock()
        if name == "clients":
            t.select.return_value.eq.return_value.execute.return_value = SimpleNamespace(data=[client_row])
        elif name == "ad_spend":
            # No historical TikTok/Pinterest rows -> inactive optional channels
            t.select.return_value.in_.return_value.gte.return_value.execute.return_value = SimpleNamespace(data=[])
            t.upsert.return_value.execute.return_value = SimpleNamespace(data=[])
        elif name == "core_job_runs":
            t.insert.return_value.execute.return_value = SimpleNamespace(data=[])
            t.update.return_value.eq.return_value.execute.return_value = SimpleNamespace(data=[])
        return t

    sb.table.side_effect = _table

    good_metrics = {"spend": 100.0, "impressions": 1000, "clicks": 50, "conversions": 2, "conversion_value": 500.0}
    with (
        patch.object(spend_sync, "get_supabase", return_value=sb),
        patch("app.core.job_run_tracker.get_supabase", return_value=sb),
        patch.object(spend_sync.crypto, "decrypt_client_secrets", side_effect=lambda c: c),
        patch.object(spend_sync, "_fetch_meta_spend", return_value=good_metrics),
        patch.object(spend_sync, "_fetch_google_spend", return_value=good_metrics),
        patch.object(spend_sync, "_fetch_tiktok_spend", return_value=None) as m_tt,
        patch.object(spend_sync, "_fetch_pinterest_spend", return_value=None) as m_pin,
    ):
        tracked = run_tracked_job("spend_sync_daily", lambda: spend_sync.run_daily_spend_sync(lookback_days=3))

    assert tracked["status"] == "SUCCEEDED"
    assert tracked["errors"] == 0
    assert tracked["warnings"] == 2
    assert tracked["rows"] == 6  # 3 days x (meta + google)
    assert "WARNINGS:" in (tracked["error"] or "")
    # Short-circuited after 1st failed day instead of hitting failing inactive APIs 3x
    assert m_tt.call_count == 1
    assert m_pin.call_count == 1
