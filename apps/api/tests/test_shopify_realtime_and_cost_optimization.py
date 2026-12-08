"""
Isolated unit tests for Front 1 (Shopify realtime HMAC + 7d continuous reconciliation)
and Front 2 (Hermes artifact_hash dedup, LLM complexity routing, DB pool calibration
and weekly idempotent 90-day tracking_events retention).

Strictly isolated: zero production DB writes, zero external network calls.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.config import settings
from app.core.analysis_layer import build_hermes_handoff_from_artifact
from app.core.canonical_reports import Flags, Reports
from app.core.model_router import get_task_tier, select_model
from app.core.scheduler_setup import build_scheduler
from app.database import get_worker_pool_config
from app.routers import ecommerce_webhooks as wh
from app.services import retention, shopify_sync


def _sign_shopify(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


# ══════════════════════════════════════════════════════════════════════════════
# Front 1A — Shopify Webhook HMAC Multi-Secret & Slug Resolution
# ══════════════════════════════════════════════════════════════════════════════


class _FakeClientsTable:
    def __init__(self, rows: list[dict]):
        self._rows = rows
        self._filters: list[tuple[str, object]] = []

    def select(self, *_a, **_kw):
        return self

    def eq(self, col: str, val: object):
        self._filters.append((col, val))
        return self

    def maybe_single(self):
        return self

    def execute(self):
        for r in self._rows:
            if all(r.get(c) == v for c, v in self._filters):
                return SimpleNamespace(data=r)
        return SimpleNamespace(data=None)


class _FakeWebhookDB:
    def __init__(self, rows: list[dict]):
        self._rows = rows

    def table(self, name: str):
        assert name == "clients"
        return _FakeClientsTable(self._rows)


class TestShopifyWebhookHmacHardening:
    def setup_method(self):
        wh._SECRET_CACHE.clear()

    def test_verification_reasons_log_without_header_values(self, monkeypatch, caplog):
        monkeypatch.setattr(settings, "DEBUG", False)
        monkeypatch.setattr(wh, "_get_client_secrets", lambda *_: ["fixture-secret"])
        caplog.set_level("INFO")
        payload = {"id": 1}
        raw = json.dumps(payload).encode()
        for headers in ({}, {"x-shopify-hmac-sha256": "invalid-fixture-hmac"}):
            with pytest.raises(HTTPException) as error:
                wh._verify_webhook("shopify", "fixture-client", raw, payload, headers)
            assert error.value.status_code == 401
        monkeypatch.setattr(wh, "_SHOP_DOMAIN_CACHE", {"fixture-client": ("expected.myshopify.com", float("inf"))})
        wh._verify_webhook("shopify", "fixture-client", raw, payload, {
            "x-shopify-hmac-sha256": _sign_shopify(raw, "fixture-secret"),
            "x-shopify-shop-domain": "other.myshopify.com",
            "x-shopify-topic": "fake-topic",
        })
        assert "outcome=hmac_missing" in caplog.text
        assert "outcome=hmac_mismatch" in caplog.text
        assert "topic=unknown shop=mismatch" in caplog.text
        for value in ("fixture-client", "fixture-secret", "invalid-fixture-hmac", "other.myshopify.com", "fake-topic"):
            assert value not in caplog.text

    def test_accepts_app_client_secret_and_slug_lookup(self, monkeypatch):
        monkeypatch.setattr(settings, "DEBUG", False)
        rows = [
            {
                "client_id": "enutri",
                "pixel_id": "enutri-4sph",
                "is_active": True,
                "shopify_webhook_secret": "admin-secret-old",
                "shopify_app_client_secret": "custom-app-secret-active",
            }
        ]
        payload = {"id": 99001, "name": "#1001", "total_price": "199.90", "currency": "BRL", "financial_status": "paid"}
        raw = json.dumps(payload).encode("utf-8")
        headers = {
            "x-shopify-topic": "orders/paid",
            "x-shopify-hmac-sha256": _sign_shopify(raw, "custom-app-secret-active"),
        }

        with (
            patch.object(wh, "get_supabase", return_value=_FakeWebhookDB(rows)),
            patch.object(wh.crypto, "decrypt_secret", side_effect=lambda v: v),
        ):
            # Look up by canonical slug 'enutri' even though pixel_id is 'enutri-4sph'
            ev = wh._verify_webhook("shopify", "enutri", raw, payload, headers)

        assert ev.order is not None
        assert ev.order.id == "99001"

    def test_accepts_env_shopify_webhook_secret_fallback_and_rejects_bad_hmac(self, monkeypatch):
        monkeypatch.setattr(settings, "DEBUG", False)
        rows = [
            {
                "client_id": "lk-sneakers",
                "pixel_id": "lk-sneakers",
                "is_active": True,
                "shopify_webhook_secret": "stale-db-secret",
                "shopify_app_client_secret": None,
            }
        ]
        monkeypatch.setattr(settings, "SHOPIFY_WEBHOOK_SECRET", "env-fallback-secret")
        payload = {"id": 99002, "name": "#1002", "total_price": "450.00", "currency": "BRL", "financial_status": "paid"}
        raw = json.dumps(payload).encode("utf-8")

        with (
            patch.object(wh, "get_supabase", return_value=_FakeWebhookDB(rows)),
            patch.object(wh.crypto, "decrypt_secret", side_effect=lambda v: v),
        ):
            ok_headers = {
                "x-shopify-topic": "orders/paid",
                "x-shopify-hmac-sha256": _sign_shopify(raw, "env-fallback-secret"),
            }
            ev = wh._verify_webhook("shopify", "lk-sneakers", raw, payload, ok_headers)
            assert ev.order.id == "99002"

            bad_headers = {
                "x-shopify-topic": "orders/paid",
                "x-shopify-hmac-sha256": _sign_shopify(raw, "wrong-secret"),
            }
            with pytest.raises(HTTPException) as exc_info:
                wh._verify_webhook("shopify", "lk-sneakers", raw, payload, bad_headers)
            assert exc_info.value.status_code == 401


# ══════════════════════════════════════════════════════════════════════════════
# Front 1B — Hourly shopify_api_sync Continuous 7-Day Reconciliation
# ══════════════════════════════════════════════════════════════════════════════


class TestShopifySyncContinuousReconciliation:
    def test_hourly_sync_fetches_all_statuses_over_7d_and_filters_ga4_to_online_paid(self):
        now = datetime.now(timezone.utc)
        client_row = {
            "id": "uuid-lk-1",
            "shopify_domain": "lk-sneakerss.myshopify.com",
            "shopify_access_token": "tok-shop",
            "shopify_last_sync_at": (now - timedelta(hours=1)).isoformat(),
            "ga4_measurement_id": "G-TEST",
            "ga4_api_secret": "sec-ga4",
        }
        shopify_orders = [
            # 1) Online paid order → MUST write_order AND dispatch GA4
            {
                "id": 1001,
                "name": "#1001",
                "total_price": "500.00",
                "currency": "BRL",
                "financial_status": "paid",
                "source_name": "web",
                "created_at": now.isoformat(),
                "processed_at": now.isoformat(),
                "cancelled_at": None,
                "refunds": [],
            },
            # 2) POS offline paid order → MUST write_order (with source_name=pos), MUST NOT dispatch GA4
            {
                "id": 1002,
                "name": "#1002",
                "total_price": "800.00",
                "currency": "BRL",
                "financial_status": "paid",
                "source_name": "pos",
                "created_at": now.isoformat(),
                "processed_at": now.isoformat(),
                "cancelled_at": None,
                "refunds": [],
            },
            # 3) Cancelled/refunded order with inline refund → MUST write_order with orders/cancelled, MUST NOT dispatch GA4
            {
                "id": 1003,
                "name": "#1003",
                "total_price": "300.00",
                "currency": "BRL",
                "financial_status": "refunded",
                "source_name": "web",
                "created_at": now.isoformat(),
                "processed_at": now.isoformat(),
                "cancelled_at": now.isoformat(),
                "refunds": [
                    {
                        "id": 55501,
                        "transactions": [{"kind": "refund", "status": "success", "amount": "300.00", "currency": "BRL"}],
                    }
                ],
            },
        ]

        captured_params: dict = {}
        written_events: list = []
        ga4_order_ids: list = []

        def _fake_get(url, headers=None, params=None, timeout=30.0):
            if params is not None:
                captured_params.update(params)
            resp = MagicMock()
            resp.status_code = 200
            resp.headers = {}
            resp.json.return_value = {"orders": shopify_orders}
            return resp

        def _fake_write_order(client_uuid, visitor_uuid, event):
            written_events.append(event)
            return f"ord-{event.order.id}"

        def _fake_ga4(raw_order, event, mid, secret):
            ga4_order_ids.append(raw_order["id"])

        fake_sb = MagicMock()
        with (
            patch.object(shopify_sync.httpx, "get", side_effect=_fake_get),
            patch.object(shopify_sync.writer, "write_order", side_effect=_fake_write_order),
            patch.object(shopify_sync.tracking_reconciliation, "record_from_webhook"),
            patch.object(shopify_sync, "_dispatch_ga4_purchase", side_effect=_fake_ga4),
            patch.object(shopify_sync, "get_supabase", return_value=fake_sb),
        ):
            res = shopify_sync.sync_client(client_row)

        # Must fetch status=any WITHOUT restricting to financial_status=paid
        assert captured_params.get("status") == "any"
        assert "financial_status" not in captured_params
        # Rolling floor must be >= ~7 days ago even though last_sync was 1h ago
        since_dt = datetime.fromisoformat(captured_params["updated_at_min"])
        assert (now - since_dt) >= timedelta(days=6, hours=23)

        assert res["imported"] == 3
        assert res["cancelled_updated"] == 1
        assert res["refunds_synced"] == 1
        assert res["errors"] == 0

        # Check persisted event semantics
        by_id = {ev.order.id: ev for ev in written_events}
        assert by_id["1002"].metadata.get("source_name") == "pos"
        assert by_id["1003"].event_type.value == "order.cancelled"
        assert by_id["1003"].metadata.get("cancelled_at") is not None

        # GA4 purchase fired ONLY for online paid order #1001
        assert ga4_order_ids == [1001]


# ══════════════════════════════════════════════════════════════════════════════
# Front 2A — Hermes Deduplication by artifact_hash
# ══════════════════════════════════════════════════════════════════════════════


class _DedupMemStore:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    def get(self, key: str):
        entry = self.rows.get(key)
        return copy.deepcopy(entry) if entry else None

    def cas(self, key: str, revision, document: dict) -> bool:
        old = self.rows.get(key)
        if (old["revision"] if old else None) != revision:
            return False
        self.rows[key] = {
            "revision": 1 if old is None else old["revision"] + 1,
            "document": copy.deepcopy(document),
        }
        return True

    def find_completed_analysis_by_hash(self, artifact_hash: str, *, source_snapshot_id=None, client_id=None):
        for k, entry in self.rows.items():
            if not k.startswith("analysis-request:"):
                continue
            doc = entry["document"]
            if doc.get("status") != "COMPLETED":
                continue
            if doc.get("artifact_hash") != artifact_hash:
                continue
            if client_id and doc.get("client_id") != client_id:
                continue
            return copy.deepcopy(doc)
        return None


class TestHermesHashDeduplication:
    def test_write_analysis_request_skips_when_same_artifact_hash_already_completed(self):
        store = _DedupMemStore()
        reports = Reports(store, Flags(CANONICAL_MONTHLY_REVIEW_ENABLED=True))

        # Seed a COMPLETED analysis request for artifact_hash='abc123'
        store.rows["analysis-request:req-old"] = {
            "revision": 2,
            "document": {
                "analysis_request_id": "req-old",
                "client_id": "lk-sneakers",
                "artifact_hash": "abc123hash",
                "source_snapshot_id": "snap-01",
                "status": "COMPLETED",
            },
        }

        handoff = build_hermes_handoff_from_artifact(
            analysis_request_id="req-new",
            report_id="rep-1",
            report_version=2,
            artifact={
                "client_id": "lk-sneakers",
                "report_type": "monthly",
                "period_start": "2026-11-01",
                "period_end": "2026-11-30",
                "artifact_hash": "abc123hash",
                "content": {"source_snapshot_id": "snap-01", "facts": []},
            },
            period_type="monthly",
        )
        assert handoff["artifact_hash"] == "abc123hash"
        assert handoff["source_snapshot_id"] == "snap-01"
        assert handoff["recommended_model_tier"] == "strategic"

        with patch("app.core.hermes_webhook.trigger_hermes_analysis_webhook_async") as mock_wh:
            result = reports.write_analysis_request("req-new", handoff)

        assert result["status"] == "COMPLETED"
        assert result["deduplicated_by_hash"] is True
        assert result["analysis_request_id"] == "req-old"
        # Must NOT persist a new PENDING record nor trigger Hermes webhook
        assert "analysis-request:req-new" not in store.rows
        mock_wh.assert_not_called()


# ══════════════════════════════════════════════════════════════════════════════
# Front 2B — LLM Complexity Model Routing
# ══════════════════════════════════════════════════════════════════════════════


class TestModelRouter:
    def test_routes_lightweight_tasks_to_fast_model_and_strategic_to_primary(self, monkeypatch):
        monkeypatch.setattr(settings, "ANTHROPIC_MODEL", "claude-sonnet-4-6")
        monkeypatch.setattr(settings, "ANTHROPIC_MODEL_FAST", "claude-haiku-4-5-20251001")

        for fast_task in ("alert_triage", "daily_insights", "classification", "seo_meta", "factcheck", "ai_visibility_summary"):
            assert get_task_tier(fast_task) == "fast"
            assert select_model(fast_task) == "claude-haiku-4-5-20251001"

        for strategic_task in ("canonical_weekly_report", "canonical_monthly_report", "strategic_diagnosis", "creative_intelligence", "meeting_analysis"):
            assert get_task_tier(strategic_task) == "strategic"
            assert select_model(strategic_task) == "claude-sonnet-4-6"


# ══════════════════════════════════════════════════════════════════════════════
# Front 2C — DB Pool Calibration & Weekly Idempotent 90d Retention
# ══════════════════════════════════════════════════════════════════════════════


class TestPoolCalibrationAndRetention:
    def test_worker_pool_config_stays_lean_for_supabase_pooler(self, monkeypatch):
        monkeypatch.setattr(settings, "DB_POOL_SIZE", 2)
        monkeypatch.setattr(settings, "DB_MAX_OVERFLOW", 2)
        cfg = get_worker_pool_config()
        assert cfg["pool_size"] == 2
        assert cfg["max_overflow"] == 2
        assert cfg["pool_pre_ping"] is True
        assert cfg["pool_recycle"] >= 60

        # Clamps accidental huge env values to avoid saturating Supavisor
        monkeypatch.setattr(settings, "DB_POOL_SIZE", 99)
        monkeypatch.setattr(settings, "DB_MAX_OVERFLOW", 99)
        clamped = get_worker_pool_config()
        assert clamped["pool_size"] <= 10
        assert clamped["max_overflow"] <= 10

    def test_postgrest_purge_caps_batch_size_and_touches_only_tracking_events(self):
        touched_tables: list[str] = []
        limit_seen: list[int] = []

        class _FakeTrackingQuery:
            def __init__(self, table_name: str):
                touched_tables.append(table_name)
                self._mode = "select"

            def select(self, *_a, **_kw):
                self._mode = "select"
                return self

            def lt(self, *_a, **_kw):
                return self

            def limit(self, n: int):
                limit_seen.append(n)
                return self

            def delete(self):
                self._mode = "delete"
                return self

            def in_(self, _col: str, ids: list):
                assert len(ids) <= retention.POSTGREST_SAFE_BATCH
                return self

            def execute(self):
                if self._mode == "select":
                    return SimpleNamespace(data=[{"id": f"id-{i}"} for i in range(50)])
                return SimpleNamespace(data=[])

        class _FakeSB:
            def table(self, name: str):
                return _FakeTrackingQuery(name)

        with patch.object(retention, "get_supabase", return_value=_FakeSB()):
            res = retention.purge_old_tracking_events(days=90, batch=5000, use_direct_pg=False)

        assert res["engine"] == "postgrest"
        assert res["deleted"] == 50
        assert limit_seen == [retention.POSTGREST_SAFE_BATCH]
        assert set(touched_tables) == {"tracking_events"}

    def test_weekly_retention_job_is_idempotent_per_iso_week(self):
        job_runs: list[dict] = []

        class _JobRunsQ:
            def __init__(self):
                self._op = "select"
                self._filters: dict[str, object] = {}
                self._payload = None

            def select(self, *_a, **_kw):
                self._op = "select"
                return self

            def insert(self, payload: dict):
                self._op = "insert"
                self._payload = payload
                return self

            def update(self, payload: dict):
                self._op = "update"
                self._payload = payload
                return self

            def eq(self, col: str, val: object):
                self._filters[col] = val
                return self

            def limit(self, _n: int):
                return self

            def execute(self):
                if self._op == "select":
                    matched = [r for r in job_runs if all(r.get(k) == v for k, v in self._filters.items())]
                    return SimpleNamespace(data=matched)
                if self._op == "insert":
                    job_runs.append(dict(self._payload))
                    return SimpleNamespace(data=[self._payload])
                if self._op == "update":
                    for r in job_runs:
                        if all(r.get(k) == v for k, v in self._filters.items()):
                            r.update(self._payload)
                    return SimpleNamespace(data=[])
                return SimpleNamespace(data=[])

        class _SB:
            def table(self, name: str):
                assert name == "core_job_runs"
                return _JobRunsQ()

        fixed_now = datetime(2026, 12, 6, 4, 0, tzinfo=timezone.utc)
        with (
            patch.object(retention, "get_supabase", return_value=_SB()),
            patch.object(retention, "purge_old_tracking_events", return_value={"deleted": 1200, "batches": 1, "cutoff": "2026-09-07"}) as mock_purge,
        ):
            first = retention.run_weekly_tracking_events_retention(days=90, now=fixed_now)
            second = retention.run_weekly_tracking_events_retention(days=90, now=fixed_now)

        assert first["status"] == "SUCCEEDED"
        assert first["deleted"] == 1200
        assert second["skipped"] is True
        assert second["reason"] == "ALREADY_SUCCEEDED"
        assert mock_purge.call_count == 1

    def test_scheduler_registers_weekly_tracking_events_retention_job(self):
        sched, _ = build_scheduler()
        job_ids = {j.id for j in sched.get_jobs()}
        assert "tracking_events_retention_weekly" in job_ids
        assert "shopify_api_sync" in job_ids
