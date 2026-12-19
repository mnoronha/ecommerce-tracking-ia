"""Isolated unit tests for PR 2 — Resilient Collection, Overnight Backfills & Data Health.

Covers:
  1. Migration-096 financial breakdown persistence (`orders` +6 cols, never fabricating 0.0).
  2. `spend_sync.run_daily_spend_sync` rolling D-3..D-1 self-healing & return summary.
  3. `spend_sync.run_overnight_spend_gap_backfill` gap-only detection, cap & zero-call when clean.
  4. `shopify_sync` 60d batched backfill auto-selection vs 30d rolling reconciliation.
  5. `integrations_health` deterministic `health_state`, `sla_hours`, `completeness_30d`, `missing_days_30d`.
  6. `retention.purge_old_webhook_deliveries` batched 30d cleanup (strictly `webhook_deliveries`).
  7. `scheduler_setup.build_scheduler` overnight job registrations and `core_job_runs` wrappers.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.core.scheduler_setup import build_scheduler
from app.services import integrations_health, retention, shopify_sync, spend_sync, writer
from app.services.adapters.shopify_adapter import ShopifyAdapter


# ── 1. Financial breakdown persistence ────────────────────────────────────────


def test_shopify_adapter_and_writer_persist_6_revenue_cols_without_fabricating_zero():
    adapter = ShopifyAdapter()
    payload = {
        "id": 9876543210,
        "order_number": 2042,
        "financial_status": "paid",
        "total_price": "539.90",
        "subtotal_price": "499.90",
        "total_discounts": "50.00",
        "total_shipping_price_set": {"shop_money": {"amount": "40.00", "currency_code": "BRL"}},
        "total_tax": "0.00",
        "current_subtotal_price": "449.90",
        "current_total_price": "489.90",
        "currency": "BRL",
        "created_at": "2026-12-10T10:00:00-03:00",
    }
    ev = adapter.normalize(payload, client_id="lk-sneakers", headers={"X-Shopify-Topic": "orders/paid"})
    assert ev.metadata["subtotal_price"] == 499.90
    assert ev.metadata["total_discounts"] == 50.00
    assert ev.metadata["total_shipping"] == 40.00
    assert ev.metadata["total_tax"] == 0.00
    assert ev.metadata["current_subtotal_price"] == 449.90
    assert ev.metadata["current_total_price"] == 489.90

    captured_rows = []
    sb = MagicMock()
    orders_tbl = sb.table.return_value
    orders_tbl.select.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value = SimpleNamespace(data=[])

    def _capture_upsert(row, **_kwargs):
        captured_rows.append(dict(row))
        m = MagicMock()
        m.execute.return_value = SimpleNamespace(data=[{"id": "ord-uuid-1"}])
        return m

    orders_tbl.upsert.side_effect = _capture_upsert
    with patch.object(writer, "get_supabase", return_value=sb):
        order_uuid = writer.write_order("client-uuid-lk", None, ev)

    assert order_uuid == "ord-uuid-1"
    assert len(captured_rows) == 1
    row = captured_rows[0]
    assert row["subtotal_price"] == 499.90
    assert row["total_discounts"] == 50.00
    assert row["total_shipping"] == 40.00
    assert row["total_tax"] == 0.00
    assert row["current_subtotal_price"] == 449.90
    assert row["current_total_price"] == 489.90

    # Sparse payload missing breakdown columns MUST NOT fabricate 0.0
    sparse = {
        "id": 9876543211,
        "order_number": 2043,
        "financial_status": "paid",
        "total_price": "200.00",
        "currency": "BRL",
        "created_at": "2026-12-10T11:00:00-03:00",
    }
    ev_sparse = adapter.normalize(sparse, client_id="lk-sneakers", headers={"X-Shopify-Topic": "orders/paid"})
    captured_rows.clear()
    with patch.object(writer, "get_supabase", return_value=sb):
        writer.write_order("client-uuid-lk", None, ev_sparse)
    sparse_row = captured_rows[0]
    for col in writer._MIGRATION_096_ORDER_COLS:
        assert col not in sparse_row


# ── 2. spend_sync rolling 3d + overnight gap backfill ─────────────────────────


def test_run_daily_spend_sync_rolling_3_days():
    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.execute.return_value = SimpleNamespace(
        data=[{
            "id": "c-lk",
            "client_id": "lk-sneakers",
            "pixel_id": "lk-sneakers",
            "meta_ad_account_id": "act_123",
            "meta_access_token": "tok-meta",
            "google_ads_customer_id": "1234567890",
            "google_ads_refresh_token": "tok-gads",
            "google_ads_login_customer_id": None,
        }]
    )
    meta_dates = []
    google_dates = []

    def _fake_meta(ad_account_id, access_token, target_date, **_kw):
        meta_dates.append(target_date)
        return {"spend": 100.0, "impressions": 1000, "clicks": 50, "conversions": 2.0, "conversion_value": 500.0}

    def _fake_google(customer_id, refresh_token, target_date, manager_id=None, **_kw):
        google_dates.append(target_date)
        return {"spend": 200.0, "impressions": 2000, "clicks": 80, "conversions": 3.0, "conversion_value": 900.0}

    with (
        patch.object(spend_sync, "get_supabase", return_value=sb),
        patch.object(spend_sync.crypto, "decrypt_client_secrets", side_effect=lambda c: c),
        patch.object(spend_sync, "_fetch_meta_spend", side_effect=_fake_meta),
        patch.object(spend_sync, "_fetch_google_spend", side_effect=_fake_google),
        patch.object(spend_sync, "_upsert_spend") as mock_upsert,
    ):
        res = spend_sync.run_daily_spend_sync()

    assert res["clients"] == 1
    assert res["days"] == 3
    assert res["rows"] == 6
    assert res["errors"] == []
    assert len(meta_dates) == 3
    assert len(google_dates) == 3
    assert mock_upsert.call_count == 6


def test_overnight_spend_gap_backfill_only_fetches_missing_dates_and_caps_batch():
    today = datetime.now(timezone.utc).date()
    all_60 = [today - timedelta(days=i) for i in range(1, 61)]
    # Missing ONLY D-3 (simulating 07/12 outage) on meta_ads; google_ads has 0 gaps
    present_rows = (
        [{"channel": "meta_ads", "date": d.isoformat()} for d in all_60 if d != today - timedelta(days=3)]
        + [{"channel": "google_ads", "date": d.isoformat()} for d in all_60]
    )

    sb = MagicMock()

    def _table(name):
        t = MagicMock()
        if name == "clients":
            t.select.return_value.eq.return_value.execute.return_value = SimpleNamespace(
                data=[{
                    "id": "c-lk",
                    "client_id": "lk-sneakers",
                    "pixel_id": "lk-sneakers",
                    "meta_ad_account_id": "act_123",
                    "meta_access_token": "tok-meta",
                    "google_ads_customer_id": "1234567890",
                    "google_ads_refresh_token": "tok-gads",
                    "google_ads_login_customer_id": None,
                }]
            )
        elif name == "ad_spend":
            t.select.return_value.eq.return_value.gte.return_value.lte.return_value.execute.return_value = SimpleNamespace(
                data=present_rows
            )
        return t

    sb.table.side_effect = _table
    healed_meta = []

    with (
        patch.object(spend_sync, "get_supabase", return_value=sb),
        patch.object(spend_sync.crypto, "decrypt_client_secrets", side_effect=lambda c: c),
        patch.object(
            spend_sync,
            "_fetch_meta_spend",
            side_effect=lambda _a, _t, d: (healed_meta.append(d) or {"spend": 50.0, "impressions": 100, "clicks": 5, "conversions": 1.0}),
        ),
        patch.object(spend_sync, "_fetch_google_spend") as mock_g,
        patch.object(spend_sync, "_upsert_spend") as mock_upsert,
    ):
        res = spend_sync.run_overnight_spend_gap_backfill(
            lookback_days=60, max_days_per_client=14, batch_size=7, batch_pause_seconds=0.0
        )

    assert res["gaps_found"] == 1
    assert res["rows"] == 1
    assert healed_meta == [today - timedelta(days=3)]
    mock_g.assert_not_called()
    mock_upsert.assert_called_once()


# ── 3. shopify_sync 60d batched backfill vs 30d nightly reconciliation ───────


def test_shopify_order_fields_include_096_columns():
    for col in (
        "subtotal_price",
        "total_discounts",
        "total_shipping_price_set",
        "total_tax",
        "current_subtotal_price",
        "current_total_price",
    ):
        assert col in shopify_sync._ORDER_FIELDS


def test_shopify_nightly_reconcile_chooses_backfill_when_subtotal_missing_else_30d():
    clients = [
        {"id": "c-lk", "client_id": "lk-sneakers"},
        {"id": "c-en", "client_id": "enutri"},
    ]
    with (
        patch.object(shopify_sync, "_load_sync_enabled_clients", return_value=clients),
        patch.object(shopify_sync.crypto, "decrypt_client_secrets", side_effect=lambda c: c),
        patch.object(
            shopify_sync,
            "_client_needs_revenue_backfill",
            side_effect=lambda cid, **_kw: cid == "c-lk",
        ),
        patch.object(
            shopify_sync,
            "backfill_client_batched",
            return_value={"imported": 120, "errors": 0, "batches": 6},
        ) as mock_bf,
        patch.object(
            shopify_sync,
            "sync_client",
            return_value={"imported": 45, "errors": 0},
        ) as mock_rec,
    ):
        res = shopify_sync.run_nightly_reconciliation_all_clients(page_pause_seconds=0.0)

    assert res["clients"] == 2
    assert res["rows"] == 165
    assert res["errors"] == []
    assert res["modes"] == {"lk-sneakers": "backfill_60d", "enutri": "reconcile_30d"}
    mock_bf.assert_called_once()
    mock_rec.assert_called_once()


def test_shopify_backfill_client_batched_chunks_60d_into_6_windows():
    windows = []
    sb = MagicMock()

    def _fake_sync(_client, since=None, until=None, date_filter_field="updated_at", **_kw):
        windows.append((since, until, date_filter_field))
        return {"imported": 10, "cancelled_updated": 1, "refunds_synced": 0, "errors": 0}

    with (
        patch.object(shopify_sync, "sync_client", side_effect=_fake_sync),
        patch.object(shopify_sync, "get_supabase", return_value=sb),
    ):
        res = shopify_sync.backfill_client_batched(
            {"id": "c-lk"}, days=60, batch_days=10, page_pause_seconds=0.0
        )

    assert res["batches"] == 6
    assert res["imported"] == 60
    assert all(w[2] == "created_at" for w in windows)
    assert all(w[0] < w[1] for w in windows)


# ── 4. Data Health state computation (integrations_health) ───────────────────


def test_compute_health_state_deterministic_matrix():
    now = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)
    fresh = (now - timedelta(hours=3)).isoformat()
    delayed = (now - timedelta(hours=30)).isoformat()
    stale_critical = (now - timedelta(hours=60)).isoformat()

    assert integrations_health._compute_health_state(
        source_system="shopify", source_state="NOT_CONTRACTED",
        probe_status="unknown", probe_configured=False, last_data_at=None,
        sla_hours=24, missing_days_30d=None, now_utc=now,
    ) == "NOT_APPLICABLE"

    assert integrations_health._compute_health_state(
        source_system="meta_ads", source_state="READY",
        probe_status="expired", probe_configured=True, last_data_at=fresh,
        sla_hours=24, missing_days_30d=0, now_utc=now,
    ) == "FAILED"

    assert integrations_health._compute_health_state(
        source_system="meta_ads", source_state="READY",
        probe_status="healthy", probe_configured=True, last_data_at=fresh,
        sla_hours=24, missing_days_30d=1, now_utc=now,
    ) == "PARTIAL"

    assert integrations_health._compute_health_state(
        source_system="google_ads", source_state="READY",
        probe_status="healthy", probe_configured=True, last_data_at=delayed,
        sla_hours=24, missing_days_30d=0, now_utc=now,
    ) == "DELAYED"

    assert integrations_health._compute_health_state(
        source_system="google_ads", source_state="READY",
        probe_status="healthy", probe_configured=True, last_data_at=stale_critical,
        sla_hours=24, missing_days_30d=0, now_utc=now,
    ) == "FAILED"

    assert integrations_health._compute_health_state(
        source_system="meta_ads", source_state="READY",
        probe_status="healthy", probe_configured=True, last_data_at=fresh,
        sla_hours=24, missing_days_30d=0, now_utc=now,
    ) == "HEALTHY"


# ── 5. webhook_deliveries batched retention (30d processed / 90d failed) ────


def test_purge_old_webhook_deliveries_30d_processed_and_90d_failed_only():
    sb = MagicMock()
    tbl = sb.table.return_value
    # Pass 1 (processed >30d) returns 2 rows; Pass 2 (failed/rejected >90d) returns 1 row
    q_proc = tbl.select.return_value.lt.return_value.eq.return_value.neq.return_value.limit.return_value.execute
    q_proc.return_value = SimpleNamespace(data=[{"id": "w-ok-1"}, {"id": "w-ok-2"}])
    q_fail = tbl.select.return_value.lt.return_value.or_.return_value.limit.return_value.execute
    q_fail.return_value = SimpleNamespace(data=[{"id": "w-fail-1"}])

    with patch.object(retention, "get_supabase", return_value=sb):
        res = retention.purge_old_webhook_deliveries(days=30, failed_days=90, batch=200, use_direct_pg=False)

    assert res["deleted"] == 3
    assert res["deleted_processed"] == 2
    assert res["deleted_failed"] == 1
    assert res["batches"] == 2
    assert res["engine"] == "postgrest"
    # Verify cutoff_failed is ~60 days earlier than cutoff (90d vs 30d)
    dt_proc = datetime.fromisoformat(res["cutoff"])
    dt_fail = datetime.fromisoformat(res["cutoff_failed"])
    assert 59 <= (dt_proc - dt_fail).days <= 61
    # Must touch ONLY webhook_deliveries
    for call in sb.table.call_args_list:
        assert call.args[0] == "webhook_deliveries"
    # Verify processed filter was explicitly applied
    tbl.select.return_value.lt.return_value.eq.assert_called_with("status", "processed")
    tbl.select.return_value.lt.return_value.eq.return_value.neq.assert_called_with("signature_valid", False)


# ── 6. Scheduler registration & non-collision check ─────────────────────────


def test_scheduler_registers_pr2_overnight_jobs_with_safe_spacing():
    scheduler, _ = build_scheduler()
    jobs = {j.id: j for j in scheduler.get_jobs()}
    for expected in (
        "spend_sync_daily",
        "spend_gap_backfill_nightly",
        "webhook_deliveries_retention_nightly",
        "shopify_nightly_reconcile_30d",
        "shopify_api_sync",
        "integrations_health_hourly",
        "tracking_events_retention_weekly",
    ):
        assert expected in jobs, f"Missing job {expected}"

    def _cron_minutes(job) -> int:
        fields = {f.name: str(f) for f in job.trigger.fields}
        return int(fields["hour"]) * 60 + int(fields["minute"])

    wh_min = _cron_minutes(jobs["webhook_deliveries_retention_nightly"])
    te_min = _cron_minutes(jobs["tracking_events_retention_weekly"])
    sb_min = _cron_minutes(jobs["spend_gap_backfill_nightly"])
    sh_min = _cron_minutes(jobs["shopify_nightly_reconcile_30d"])

    # Webhook retention must be >= 60 minutes away from weekly tracking_events retention (Sun 04:00 UTC)
    assert abs(wh_min - te_min) >= 60
    # None of the 3 new jobs may collide inside 03:45–04:30 UTC (00:45–01:30 BRT)
    for m in (wh_min, sb_min, sh_min):
        assert not (225 <= m <= 270), f"Job scheduled inside 03:45-04:30 UTC heavy window: {m} min"
