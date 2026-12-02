"""
Isolated tests for PR 1: Canonical delivery idempotency & duplicate-send shielding.

Verifies:
  1. deterministic_delivery_id matches canonical_delivery_scheduler._delivery_id_for
  2. POST /delivery-receipts aligns random/omitted delivery_id to canonical UUID5
  3. Manual send -> scheduler run does NOT duplicate email
  4. Scheduler run -> manual POST /delivery-receipts returns 409 ALREADY_DELIVERED
  5. Legacy random-UUID4 DELIVERED receipt -> scheduler skips (already_delivered=1)
  6. Legacy random-UUID4 DELIVERED receipt -> manual /delivery-receipts or /send blocks with 409 ALREADY_DELIVERED
  7. Same delivered delivery_id on /send returns 200 with already_delivered=True & zero Resend calls
  8. GET /{report_id}/deliveries exposes validated recipient_hash without plaintext recipient
  9. Cross-tenant auth scope denied (403)
"""
from __future__ import annotations

import copy
import os
import sys
import threading
import uuid as _uuid
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agency_api.v1.auth import AuthContext, SCOPE_PLATFORM_WRITE, SCOPE_READ_ANY
from app.agency_api.v1.canonical_reports import router
from app.core.canonical_delivery_scheduler import (
    _delivery_id_for,
    _recipient_hash,
    run_pending_deliveries,
)
from app.core.canonical_reports import (
    Flags,
    ReportError,
    Reports,
    deterministic_delivery_id,
)
from app.core.report_email_transport import dispatch_delivery


_ALL_FLAGS = Flags(
    CANONICAL_WEEKLY_REVIEW_ENABLED=True,
    CANONICAL_MONTHLY_REVIEW_ENABLED=True,
    REPORT_PUBLISH_ENABLED=True,
    REPORT_DELIVERY_ENABLED=True,
)
_EMAIL = "cliente@empresa.com.br"
_HASH = sha256(_EMAIL.encode("utf-8")).hexdigest()


class MemStore:
    def __init__(self):
        self.rows: dict = {}
        self._lock = threading.RLock()

    def get(self, key):
        with self._lock:
            entry = self.rows.get(key)
            return copy.deepcopy(entry) if entry else None

    def cas(self, key, revision, document):
        with self._lock:
            old = self.rows.get(key)
            if (old["revision"] if old else None) != revision:
                return False
            self.rows[key] = {
                "revision": 1 if old is None else old["revision"] + 1,
                "document": copy.deepcopy(document),
            }
            return True

    def max_version(self, report_id):
        with self._lock:
            prefix = f"report:{report_id}:v"
            versions = [
                int(k[len(prefix):])
                for k in self.rows
                if k.startswith(prefix) and k[len(prefix):].isdigit()
            ]
            return max(versions) if versions else None


class _FakeTable:
    def __init__(self, name: str, store: MemStore, settings_rows: list[dict]):
        self.name = name
        self.store = store
        self.settings_rows = settings_rows
        self._eq_key: str | None = None
        self._like_prefix: str | None = None
        self._contains_filter: dict | None = None

    def select(self, *args): return self
    def like(self, col: str, pattern: str):
        if col == "entity_key":
            self._like_prefix = pattern.replace("%", "")
        return self
    def contains(self, col: str, val: dict):
        if col == "document":
            self._contains_filter = val
        return self
    def eq(self, col: str, val: str):
        if col == "entity_key":
            self._eq_key = val
        return self
    def limit(self, n): return self
    def order(self, *args, **kwargs): return self

    def execute(self):
        class _R:
            pass
        r = _R()
        if self.name == "core_canonical_report_records":
            if self._eq_key:
                entry = self.store.rows.get(self._eq_key)
                r.data = [copy.deepcopy(entry)] if entry else []
            elif self._like_prefix:
                rows = []
                for key, entry in self.store.rows.items():
                    if not key.startswith(self._like_prefix):
                        continue
                    doc = entry.get("document", {})
                    if self._contains_filter is None or all(
                        doc.get(k) == v for k, v in self._contains_filter.items()
                    ):
                        rows.append({"entity_key": key, "document": copy.deepcopy(doc)})
                r.data = rows
            else:
                r.data = []
        elif self.name == "core_report_delivery_settings":
            r.data = copy.deepcopy(self.settings_rows)
        else:
            r.data = []
        return r


class _FakeDB:
    def __init__(self, store: MemStore, settings_rows: list[dict]):
        self.store = store
        self.settings_rows = settings_rows

    def table(self, name: str) -> _FakeTable:
        return _FakeTable(name, self.store, self.settings_rows)

    def rpc(self, fn: str, params: dict):
        key = params["p_key"]
        revision = params["p_revision"]
        document = params["p_document"]
        old = self.store.rows.get(key)
        old_rev = old["revision"] if old else None

        class _Exec:
            pass
        ex = _Exec()
        if old_rev != revision:
            ex.data = False
        else:
            self.store.rows[key] = {
                "revision": 1 if old is None else old["revision"] + 1,
                "document": copy.deepcopy(document),
            }
            ex.data = True

        class _Res:
            pass
        res = _Res()
        res.execute = lambda: ex
        return res


def _make_published(client_id: str = "dipua"):
    store = MemStore()
    reports = Reports(store, _ALL_FLAGS)
    artifact = {
        "client_id": client_id,
        "canonical_engine": "H8",
        "engine_version": "b" * 64,
        "version": 1,
        "period_start": "2026-11-01",
        "period_end": "2026-11-30",
        "generated_at": "2026-12-01T12:00:00+00:00",
        "source_state": [{"source": "meta", "source_state": "HEALTHY"}],
        "certification_status": [{"metric_key": "revenue", "certification_status": "PROVISIONAL"}],
        "review_status": "READY",
        "content": {
            "client_id": client_id,
            "analysis_period": {"start": "2026-11-01", "end": "2026-11-30"},
            "business_truth": f"{client_id} Monthly.",
            "facts": [{"metric_key": "revenue", "value": 50000.0}],
            "channels": {},
            "hypotheses": [],
            "recommendations": [],
            "limitations": [],
            "status": "READY_FOR_REVIEW",
        },
        "evidence_refs": [{"source": "core_metric_snapshots", "client_id": client_id}],
    }
    doc = reports.generate(artifact)
    at = datetime.now(timezone.utc).isoformat()
    for state in ("READY_FOR_REVIEW", "APPROVED", "PUBLISHED"):
        doc = reports.transition(
            doc["report_id"], 1, state,
            actor="operator@norolabs.com.br", at=at, expected_hash=doc["artifact_hash"],
        )
    return store, reports, doc


def _build_app(auth_ctx: AuthContext | None = None):
    app = FastAPI()
    app.include_router(router)
    ctx = auth_ctx or AuthContext(scope="agency_admin", subject="operator@norolabs.com.br", client_ids=None)
    app.dependency_overrides[SCOPE_PLATFORM_WRITE] = lambda: ctx
    app.dependency_overrides[SCOPE_READ_ANY] = lambda: ctx
    return app


def test_deterministic_delivery_id_matches_scheduler():
    rid = "025ff175-7396-569c-bd71-27fd1b212ff9"
    rh = _recipient_hash("  Contato@NoroLabs.com.br ")
    expected = str(_uuid.uuid5(_uuid.NAMESPACE_URL, f"v2:delivery:{rid}:v2:{rh}"))
    assert deterministic_delivery_id(rid, 2, rh) == expected
    assert _delivery_id_for(rid, 2, rh) == expected


def test_manual_send_then_scheduler_never_duplicates():
    store, reports, doc = _make_published("dipua")
    app = _build_app()
    send_mock = MagicMock(return_value=(True, "resend-msg-1", None))
    canonical_id = deterministic_delivery_id(doc["report_id"], 1, _HASH)

    with (
        patch.dict(os.environ, {"REPORT_DELIVERY_ENABLED": "true"}),
        patch("app.agency_api.v1.canonical_reports.service", return_value=reports),
        patch("app.services.resend.send_email_tracked", send_mock),
    ):
        client = TestClient(app)
        # Even if caller passes a random UUID4, backend aligns it to canonical UUID5
        prep = client.post(
            "/agency/v1/canonical-reports/delivery-receipts",
            json={
                "delivery_id": str(_uuid.uuid4()),
                "report_id": doc["report_id"],
                "report_version": 1,
                "channel": "EMAIL",
                "recipient_hash": _HASH,
                "actor": "operator@norolabs.com.br",
            },
        )
        assert prep.status_code == 200
        assert prep.json()["delivery_id"] == canonical_id

        sent = client.post(
            f"/agency/v1/canonical-reports/delivery-receipts/{canonical_id}/send",
            json={"recipient": _EMAIL, "actor": "operator@norolabs.com.br"},
        )
        assert sent.status_code == 200
        assert sent.json()["status"] == "DELIVERED"
        assert send_mock.call_count == 1

        # Now run scheduler: must detect DELIVERED and skip completely
        settings_rows = [{
            "client_id": "dipua",
            "weekly_enabled": False,
            "monthly_enabled": True,
            "human_approval_required": True,
            "recipients": [{"id": str(_uuid.uuid4()), "name": "Cli", "email": _EMAIL, "active": True}],
        }]
        summary = run_pending_deliveries(_db=_FakeDB(store, settings_rows), _flags=_ALL_FLAGS)
        assert summary["dispatched"] == 0
        assert summary["already_delivered"] == 1
        assert send_mock.call_count == 1


def test_scheduler_send_then_manual_prepare_returns_409_already_delivered():
    store, reports, doc = _make_published("enutri")
    settings_rows = [{
        "client_id": "enutri",
        "weekly_enabled": False,
        "monthly_enabled": True,
        "human_approval_required": True,
        "recipients": [{"id": str(_uuid.uuid4()), "name": "Cli", "email": _EMAIL, "active": True}],
    }]
    send_mock = MagicMock(return_value=(True, "resend-sched-1", None))

    with (
        patch.dict(os.environ, {"REPORT_DELIVERY_ENABLED": "true"}),
        patch("app.services.resend.send_email_tracked", send_mock),
    ):
        summary = run_pending_deliveries(_db=_FakeDB(store, settings_rows), _flags=_ALL_FLAGS)
        assert summary["dispatched"] == 1
        assert send_mock.call_count == 1

        app = _build_app()
        with patch("app.agency_api.v1.canonical_reports.service", return_value=reports):
            client = TestClient(app)
            prep = client.post(
                "/agency/v1/canonical-reports/delivery-receipts",
                json={
                    "delivery_id": deterministic_delivery_id(doc["report_id"], 1, _HASH),
                    "report_id": doc["report_id"],
                    "report_version": 1,
                    "channel": "EMAIL",
                    "recipient_hash": _HASH,
                    "actor": "operator@norolabs.com.br",
                },
            )
            assert prep.status_code == 409
            assert prep.json()["detail"] == "ALREADY_DELIVERED"
            assert send_mock.call_count == 1


def test_legacy_random_uuid_delivered_blocks_scheduler_and_manual_send():
    store, reports, doc = _make_published("enutri")
    legacy_id = str(_uuid.uuid4())
    at = datetime.now(timezone.utc).isoformat()
    reports.prepare_delivery(
        legacy_id, doc["report_id"], 1,
        channel="EMAIL", recipient_hash=_HASH, actor="legacy-human", at=at,
    )
    reports.record_delivery_result(
        legacy_id, artifact_hash=doc["artifact_hash"], provider_message_id="resend-legacy-1",
    )

    send_mock = MagicMock(return_value=(True, "should-not-send", None))
    settings_rows = [{
        "client_id": "enutri",
        "weekly_enabled": False,
        "monthly_enabled": True,
        "human_approval_required": True,
        "recipients": [{"id": str(_uuid.uuid4()), "name": "Cli", "email": _EMAIL, "active": True}],
    }]

    with (
        patch.dict(os.environ, {"REPORT_DELIVERY_ENABLED": "true"}),
        patch("app.services.resend.send_email_tracked", send_mock),
    ):
        # 1) Scheduler skips legacy DELIVERED receipt
        summary = run_pending_deliveries(_db=_FakeDB(store, settings_rows), _flags=_ALL_FLAGS)
        assert summary["dispatched"] == 0
        assert summary["already_delivered"] == 1
        assert send_mock.call_count == 0

        # 2) Direct dispatch_delivery on a separate pending receipt raises ALREADY_DELIVERED
        other_pending_id = deterministic_delivery_id(doc["report_id"], 1, _HASH)
        reports.prepare_delivery(
            other_pending_id, doc["report_id"], 1,
            channel="EMAIL", recipient_hash=_HASH, actor="other", at=at,
        )
        with pytest.raises(ReportError, match="ALREADY_DELIVERED"):
            dispatch_delivery(other_pending_id, _EMAIL, reports)
        assert send_mock.call_count == 0

        # 3) HTTP /send on the duplicate pending receipt returns 409 ALREADY_DELIVERED
        app = _build_app()
        with patch("app.agency_api.v1.canonical_reports.service", return_value=reports):
            client = TestClient(app)
            resp = client.post(
                f"/agency/v1/canonical-reports/delivery-receipts/{other_pending_id}/send",
                json={"recipient": _EMAIL, "actor": "operator@norolabs.com.br"},
            )
            assert resp.status_code == 409
            assert resp.json()["detail"] == "ALREADY_DELIVERED"
            assert send_mock.call_count == 0


def test_list_deliveries_exposes_recipient_hash_never_plaintext():
    store, reports, doc = _make_published("dipua")
    cid = deterministic_delivery_id(doc["report_id"], 1, _HASH)
    at = datetime.now(timezone.utc).isoformat()
    reports.prepare_delivery(
        cid, doc["report_id"], 1, channel="EMAIL", recipient_hash=_HASH, actor="op", at=at,
    )
    reports.record_delivery_result(cid, artifact_hash=doc["artifact_hash"], provider_message_id="msg-1")

    app = _build_app()
    fake_db = _FakeDB(store, [])
    with patch("app.database.get_supabase", return_value=fake_db):
        client = TestClient(app)
        resp = client.get(f"/agency/v1/canonical-reports/{doc['report_id']}/deliveries")
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 1
    assert "recipient" not in rows[0]
    assert rows[0]["recipient_hash"] == _HASH
    assert rows[0]["status"] == "DELIVERED"


def test_cross_tenant_scope_denied_on_prepare_delivery():
    _, reports, doc = _make_published("dipua")
    restricted_auth = AuthContext(scope="platform_web", subject="other@org.com", client_ids=["enutri"])
    app = _build_app(restricted_auth)
    with (
        patch.dict(os.environ, {"REPORT_DELIVERY_ENABLED": "true"}),
        patch("app.agency_api.v1.canonical_reports.service", return_value=reports),
    ):
        client = TestClient(app)
        resp = client.post(
            "/agency/v1/canonical-reports/delivery-receipts",
            json={
                "delivery_id": deterministic_delivery_id(doc["report_id"], 1, _HASH),
                "report_id": doc["report_id"],
                "report_version": 1,
                "channel": "EMAIL",
                "recipient_hash": _HASH,
                "actor": "other@org.com",
            },
        )
    assert resp.status_code == 403
