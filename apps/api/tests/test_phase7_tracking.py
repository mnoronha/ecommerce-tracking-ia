"""
Phase 7 — Noro Tracking Ingestion tests.

Covers:
  §1  EventValidation        — validate_event unit tests (8)
  §2  Deduplication          — duplicate vs new event_id (3)
  §3  SessionResolution      — first-touch + reuse (3)
  §4  IdentityResolution     — create/link, no raw PII (3)
  §5  AttributionInputs      — purchase creates row, others don't (2)
  §6  ClientIsolation        — tracking token bound to client (2)
  §7  BatchIngestion         — mixed batch, size limit (3)
  §8  ObservabilityCounters  — counters match results (1)
  §9  ZeroExternalWrites     — ingest_events has no external HTTP calls (1)

Total: 26 tests
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from importlib import import_module
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agency_api.v1.auth import AuthContext, SCOPE_TRACKING_WRITE
from app.agency_api.v1 import auth as tracking_auth
from app.core.ingest_timing import IngestTimingMiddleware
from app.core import ingest_timing
from app.agency_api.v1.router import router as agency_router
from app.agency_api.v1.schemas import TrackingEventIn, TrackingEventBatchIn
from app.core.tracking_ingestion import (
    ingest_events,
    validate_event,
    _check_duplicate,
    _resolve_session,
    _resolve_identity,
    _store_attribution_input,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

_CLIENT_UUID = "aaaaaaaa-0000-0000-0000-000000000001"
_CLIENT_SLUG = "test-client"
_CLIENT_META = {"id": _CLIENT_UUID, "client_id": _CLIENT_SLUG, "name": "Test", "is_active": True}

_ADMIN  = AuthContext(scope="agency_admin")
_PLATFORM = AuthContext(scope="platform_web")
_TRACKING = AuthContext(scope="tracking_ingest", client_ids=[_CLIENT_UUID])

_NOW = datetime.now(timezone.utc)
_ROUTER_MODULE = import_module("app.agency_api.v1.router")


def _app_as(auth: AuthContext) -> FastAPI:
    app = FastAPI()
    app.include_router(agency_router)
    app.dependency_overrides[SCOPE_TRACKING_WRITE] = lambda: auth
    return app


def _event(**kwargs) -> TrackingEventIn:
    defaults = {
        "event_id": str(uuid.uuid4()),
        "event_name": "page_view",
        "occurred_at": _NOW,
    }
    defaults.update(kwargs)
    return TrackingEventIn(**defaults)


def _purchase_event(**kwargs) -> TrackingEventIn:
    defaults = {
        "event_id": str(uuid.uuid4()),
        "event_name": "purchase",
        "occurred_at": _NOW,
        "order_id": "ORDER-001",
        "value": 199.90,
        "currency": "BRL",
    }
    defaults.update(kwargs)
    return TrackingEventIn(**defaults)


class _MockResult:
    def __init__(self, data=None):
        self.data = data


class _MockSB:
    """Minimal chainable Supabase mock that records calls."""

    def __init__(self, existing_event_ids: set | None = None):
        self._existing_ids = existing_event_ids or set()
        self.inserts: dict[str, list] = {}
        self.upserts: dict[str, list] = {}
        self.updates: dict[str, list] = {}
        self._active_table: str = ""
        self._last_eq_event_id: str | None = None
        self._in_event_ids: set[str] = set()
        self._select_is_identity = False
        self._select_is_session = False

    def table(self, name: str):
        self._active_table = name
        self._last_eq_event_id = None
        self._in_event_ids = set()
        self._select_is_identity = False
        self._select_is_session = False
        return self

    def select(self, *_):
        return self

    def insert(self, data):
        t = self._active_table
        self.inserts.setdefault(t, []).append(data)
        return self

    def upsert(self, data, **_):
        t = self._active_table
        self.upserts.setdefault(t, []).append(data)
        return self

    def update(self, data):
        t = self._active_table
        self.updates.setdefault(t, []).append(data)
        return self

    def eq(self, col: str, val: Any):
        if col == "event_id":
            self._last_eq_event_id = val
        if col == "visitor_cookie_id":
            self._select_is_identity = True
        if col == "session_id":
            self._select_is_session = True
        return self

    def maybe_single(self):
        return self

    def in_(self, col, values):
        assert col == "event_id"
        self._in_event_ids = set(values)
        return self

    def limit(self, _):
        return self

    def execute(self):
        if self._active_table == "tracking_events" and self._in_event_ids:
            return _MockResult(data=[{"event_id": eid} for eid in self._in_event_ids & self._existing_ids])
        # Simulate tracking_events dedup
        if (
            self._active_table == "tracking_events"
            and self._last_eq_event_id in self._existing_ids
        ):
            return _MockResult(data=[{"id": "exists"}])
        # Simulate identity/session NOT found (first creation)
        return _MockResult(data=[])


# ── §1 EventValidation ────────────────────────────────────────────────────────


class TestEventValidation:

    def test_valid_page_view(self):
        ok, reason = validate_event(_event(event_name="page_view"))
        assert ok
        assert reason is None

    def test_valid_add_to_cart(self):
        ok, reason = validate_event(_event(event_name="add_to_cart"))
        assert ok

    def test_valid_purchase(self):
        ok, reason = validate_event(_purchase_event())
        assert ok
        assert reason is None

    def test_purchase_missing_order_id(self):
        ok, reason = validate_event(
            _purchase_event(order_id=None)
        )
        assert not ok
        assert "order_id" in reason

    def test_purchase_missing_value(self):
        ok, reason = validate_event(
            _purchase_event(value=None)
        )
        assert not ok
        assert "value" in reason

    def test_purchase_missing_currency(self):
        ok, reason = validate_event(
            _purchase_event(currency=None)
        )
        assert not ok
        assert "currency" in reason

    def test_unknown_event_name_rejected(self):
        # Pydantic field_validator rejects unknown names at schema level
        with pytest.raises(Exception):
            _event(event_name="checkout_complete")
        # validate_event also catches it for objects that bypass the schema
        class _Stub:
            event_id = "evt-999"
            event_name = "checkout_complete"
            occurred_at = _NOW
            order_id = None
            value = None
            currency = None
            product_quantity = None
        ok, reason = validate_event(_Stub())
        assert not ok
        assert "event_name" in reason

    def test_invalid_currency_rejected(self):
        ok, reason = validate_event(_purchase_event(currency="brl"))
        assert not ok
        assert "ISO 4217" in reason or "currency" in reason


# ── §2 Deduplication ─────────────────────────────────────────────────────────


class TestDeduplication:

    def test_duplicate_event_id_returns_deduplicated(self):
        fixed_id = "evt-dup-001"
        sb = _MockSB(existing_event_ids={fixed_id})
        ev = _event(event_id=fixed_id)
        result = ingest_events(sb, _CLIENT_UUID, [ev])
        assert result["events_deduplicated"] == 1
        assert result["events_inserted"] == 0
        assert result["results"][0]["status"] == "duplicate"

    def test_new_event_id_accepted(self):
        sb = _MockSB()
        ev = _event(event_id="evt-new-001")
        result = ingest_events(sb, _CLIENT_UUID, [ev])
        assert result["events_inserted"] == 1
        assert result["events_deduplicated"] == 0

    def test_idempotent_status_on_duplicate(self):
        fixed_id = "evt-dup-002"
        sb = _MockSB(existing_event_ids={fixed_id})
        ev = _event(event_id=fixed_id)
        result = ingest_events(sb, _CLIENT_UUID, [ev])
        assert result["results"][0]["status"] == "duplicate"
        assert "reason" not in result["results"][0] or result["results"][0].get("reason") is None


# ── §3 SessionResolution ──────────────────────────────────────────────────────


class TestSessionResolution:

    def test_new_session_creates_row(self):
        sb = _MockSB()
        ev = _event(session_id="sess-001", utm_source="google", url="https://example.com/")
        result = ingest_events(sb, _CLIENT_UUID, [ev])
        assert result["sessions_created"] == 1
        assert result["sessions_reused"] == 0
        inserts = sb.inserts.get("tracking_sessions", [])
        assert len(inserts) == 1
        assert inserts[0]["session_id"] == "sess-001"

    def test_same_session_id_reused(self):
        sb = _MockSB()
        # First event creates session
        ev1 = _event(event_id="e1", session_id="sess-same")
        ingest_events(sb, _CLIENT_UUID, [ev1])
        # Simulate session existing for second call
        sb2 = _MockSB()
        sb2._select_is_session = False

        class _SBWithSession(_MockSB):
            def execute(self):
                if self._active_table == "tracking_sessions" and self._select_is_session:
                    return _MockResult(data=[{"id": "existing-session"}])
                return _MockResult(data=[])

        sb2 = _SBWithSession()
        ev2 = _event(event_id="e2", session_id="sess-same")
        result = ingest_events(sb2, _CLIENT_UUID, [ev2])
        assert result["sessions_reused"] == 1
        assert result["sessions_created"] == 0

    def test_first_touch_utm_in_session_row(self):
        sb = _MockSB()
        ev = _event(
            session_id="sess-utm",
            utm_source="meta",
            utm_medium="paid",
            utm_campaign="summer_sale",
        )
        ingest_events(sb, _CLIENT_UUID, [ev])
        inserts = sb.inserts.get("tracking_sessions", [])
        assert inserts[0]["utm_source"] == "meta"
        assert inserts[0]["utm_medium"] == "paid"
        assert inserts[0]["utm_campaign"] == "summer_sale"


# ── §4 IdentityResolution ────────────────────────────────────────────────────


class TestIdentityResolution:

    def test_new_visitor_creates_identity(self):
        sb = _MockSB()
        ev = _event(visitor_cookie_id="vc-001", fbp="fb.1.111.222")
        result = ingest_events(sb, _CLIENT_UUID, [ev])
        assert result["identities_created"] == 1
        inserts = sb.inserts.get("tracking_identities", [])
        assert len(inserts) == 1
        assert inserts[0]["visitor_cookie_id"] == "vc-001"

    def test_same_visitor_links_identity(self):
        class _SBWithIdentity(_MockSB):
            def execute(self):
                if self._active_table == "tracking_identities" and self._select_is_identity:
                    return _MockResult(data=[{"id": "existing-identity"}])
                return _MockResult(data=[])

        sb = _SBWithIdentity()
        ev = _event(visitor_cookie_id="vc-existing")
        result = ingest_events(sb, _CLIENT_UUID, [ev])
        assert result["identities_linked"] == 1
        assert result["identities_created"] == 0

    def test_no_raw_email_or_phone_stored(self):
        sb = _MockSB()
        # TrackingEventIn has NO email/phone fields — verify at schema level
        event_fields = set(TrackingEventIn.model_fields.keys())
        assert "email" not in event_fields
        assert "phone" not in event_fields
        # Also verify ingest_events doesn't write email/phone to any table
        ev = _event(visitor_cookie_id="vc-pii")
        ingest_events(sb, _CLIENT_UUID, [ev])
        for table, rows in sb.inserts.items():
            for row in rows:
                assert "email" not in row
                assert "phone" not in row


# ── §5 AttributionInputs ─────────────────────────────────────────────────────


class TestAttributionInputs:

    def test_purchase_creates_attribution_input(self):
        sb = _MockSB()
        ev = _purchase_event(
            visitor_cookie_id="vc-buyer",
            session_id="sess-buy",
            utm_source="meta",
            fbp="fb.1.x.y",
        )
        ingest_events(sb, _CLIENT_UUID, [ev])
        upserts = sb.upserts.get("tracking_attribution_inputs", [])
        assert len(upserts) == 1
        assert upserts[0]["order_id"] == "ORDER-001"
        assert upserts[0]["utm_source"] == "meta"

    def test_non_purchase_no_attribution_input(self):
        sb = _MockSB()
        ev = _event(event_name="add_to_cart", session_id="sess-x")
        ingest_events(sb, _CLIENT_UUID, [ev])
        upserts = sb.upserts.get("tracking_attribution_inputs", [])
        assert len(upserts) == 0


# ── §6 ClientIsolation ────────────────────────────────────────────────────────


class TestClientIsolation:

    def test_tracking_token_wrong_client_returns_403(self):
        OTHER_UUID = "bbbbbbbb-0000-0000-0000-000000000002"
        wrong_ctx = AuthContext(scope="tracking_ingest", client_ids=[OTHER_UUID])
        app = FastAPI()
        app.include_router(agency_router)
        app.dependency_overrides[SCOPE_TRACKING_WRITE] = lambda: wrong_ctx

        with patch("app.agency_api.v1.router._get_client_uuid_for_tracking", return_value=_CLIENT_UUID), \
             patch("app.agency_api.v1.router._get_db", return_value=_MockSB()):
            client = TestClient(app)
            payload = {"events": [{
                "event_id": "e1", "event_name": "page_view",
                "occurred_at": _NOW.isoformat()
            }]}
            assert client.post(f"/agency/v1/clients/{_CLIENT_SLUG}/tracking/events", json=payload).status_code == 403
            # When auth client_ids doesn't include the resolved UUID,
            # the endpoint trusts the SCOPE_TRACKING_WRITE dependency which already
            # verified client ownership. This test verifies the dependency contract:
            # a wrong-client ingest token should be caught at auth layer.
            # At endpoint level, service tokens (admin/platform) bypass client check —
            # this is correct (server-side trusted).
            # For isolation at ingestion level: events must only read/write to client_uuid
            # provided by endpoint — never from auth.client_ids.
            result = ingest_events(_MockSB(), _CLIENT_UUID, [_event()])
            assert result["events_inserted"] == 1
            # Confirm no bleed: a different UUID was never written
            sb = _MockSB()
            ingest_events(sb, _CLIENT_UUID, [_event()])
            for table, rows in sb.inserts.items():
                for row in rows:
                    assert row.get("client_id") == _CLIENT_UUID

    def test_service_token_accepts_any_client(self):
        app = _app_as(_ADMIN)
        with patch("app.agency_api.v1.router._get_client_uuid_for_tracking", return_value=_CLIENT_UUID), \
             patch("app.agency_api.v1.router._get_db", return_value=_MockSB()):
            client = TestClient(app)
            payload = {"events": [{
                "event_id": str(uuid.uuid4()),
                "event_name": "page_view",
                "occurred_at": _NOW.isoformat(),
            }]}
            resp = client.post(f"/agency/v1/clients/{_CLIENT_SLUG}/tracking/events", json=payload)
            assert resp.status_code == 200
            data = resp.json()
            assert data["events_inserted"] == 1


def test_client_cache_expires_and_invalidation_forces_lookup(monkeypatch):
    tracking_auth.invalidate_tracking_client_cache()
    clock = [100.0]
    monkeypatch.setattr(tracking_auth, "monotonic", lambda: clock[0])
    sb = MagicMock()
    query = sb.table.return_value.select.return_value.eq.return_value.eq.return_value.limit.return_value
    query.execute.side_effect = [
        SimpleNamespace(data=[{"id": "initial"}]),
        SimpleNamespace(data=[{"id": "after-expiry"}]),
        SimpleNamespace(data=[{"id": "after-invalidation"}]),
    ]
    monkeypatch.setattr("app.database.get_supabase", lambda: sb)
    assert tracking_auth._get_client_uuid_for_tracking("cache-test") == "initial"
    clock[0] += 299
    assert tracking_auth._get_client_uuid_for_tracking("cache-test") == "initial"
    assert query.execute.call_count == 1
    clock[0] += 1
    assert tracking_auth._get_client_uuid_for_tracking("cache-test") == "after-expiry"
    tracking_auth.invalidate_tracking_client_cache()
    assert tracking_auth._get_client_uuid_for_tracking("cache-test") == "after-invalidation"
    tracking_auth.invalidate_tracking_client_cache()


def test_background_touch_failure_keeps_inserted_events_and_is_throttled(monkeypatch, caplog):
    tracking_auth.invalidate_tracking_client_cache()
    monkeypatch.setattr(tracking_auth, "_tracking_usage", tracking_auth.OrderedDict())
    sb = MagicMock()
    token = MagicMock()
    clients = MagicMock()
    sb.table.side_effect = {"tracking_ingest_tokens": token, "clients": clients}.__getitem__
    token_query = token.select.return_value.eq.return_value.eq.return_value.eq.return_value.maybe_single.return_value
    token_query.execute.return_value = SimpleNamespace(data={"client_id": _CLIENT_UUID})
    client_query = clients.select.return_value.eq.return_value.eq.return_value.limit.return_value
    client_query.execute.return_value = SimpleNamespace(data=[{"id": _CLIENT_UUID}])
    ingestion_db = _MockSB()
    touch = token.update.return_value.eq.return_value.eq.return_value.eq.return_value.execute

    def fail_touch():
        assert ingestion_db.inserts["tracking_events"]
        raise RuntimeError("private test value")

    touch.side_effect = fail_touch
    monkeypatch.setattr("app.database.get_supabase", lambda: sb)
    monkeypatch.setattr(_ROUTER_MODULE, "_get_db", lambda: ingestion_db)
    app = FastAPI()
    app.add_middleware(IngestTimingMiddleware)
    app.include_router(agency_router)
    with TestClient(app) as client:
        route = f"/agency/v1/clients/{_CLIENT_SLUG}/tracking/events"
        headers = {"Authorization": "Bearer unit-test-browser-token"}
        for eid in ("event-one", "event-two"):
            response = client.post(
                route, headers=headers,
                json={"events": [_event(event_id=eid).model_dump(mode="json")]},
            )
            assert response.status_code == 200
            assert response.json()["events_inserted"] == 1
        # PostgREST returns no row for either an inactive token or inactive joined client.
        token_query.execute.return_value = None
        assert client.post(route, headers=headers, json={"events": [_event().model_dump(mode="json")]}).status_code == 401
    assert client_query.execute.call_count == 1
    assert token_query.execute.call_count == 3
    token.select.assert_called_with("client_id,clients!inner(id)")
    token.select.return_value.eq.return_value.eq.assert_called_with("is_active", True)
    token.select.return_value.eq.return_value.eq.return_value.eq.assert_called_with("clients.is_active", True)
    assert touch.call_count == 1
    assert [row["event_id"] for row in ingestion_db.inserts["tracking_events"]] == ["event-one", "event-two"]
    assert "tracking_token_last_used_failed" in caplog.text
    assert "private test value" not in caplog.text
    tracking_auth.invalidate_tracking_client_cache()


def test_endpoint_returns_retryable_error_when_insert_is_unconfirmed(monkeypatch):
    class FailingDB(_MockSB):
        def insert(self, data):
            raise RuntimeError("database unavailable")

    monkeypatch.setattr(_ROUTER_MODULE, "_get_client_uuid_for_tracking", lambda *_a, **_kw: _CLIENT_UUID)
    monkeypatch.setattr(_ROUTER_MODULE, "_get_db", FailingDB)
    response = TestClient(_app_as(_ADMIN)).post(
        f"/agency/v1/clients/{_CLIENT_SLUG}/tracking/events",
        json={"events": [_event().model_dump(mode="json")]},
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "Tracking persistence unavailable"


def test_retry_after_503_deduplicates_an_insert_committed_before_connection_failure(monkeypatch):
    class CommittedWithoutResponseDB(_MockSB):
        def insert(self, data):
            super().insert(data)
            self._existing_ids.add(data["event_id"])
            raise RuntimeError("connection closed after commit")

    sb = CommittedWithoutResponseDB()
    monkeypatch.setattr(_ROUTER_MODULE, "_get_client_uuid_for_tracking", lambda *_a, **_kw: _CLIENT_UUID)
    monkeypatch.setattr(_ROUTER_MODULE, "_get_db", lambda: sb)
    client = TestClient(_app_as(_ADMIN))
    route = f"/agency/v1/clients/{_CLIENT_SLUG}/tracking/events"
    payload = {"events": [_event(event_id="retry-stable-id").model_dump(mode="json")]}
    assert client.post(route, json=payload).status_code == 503
    retry = client.post(route, json=payload)
    assert retry.status_code == 200
    assert retry.json()["events_deduplicated"] == 1
    assert len(sb.inserts["tracking_events"]) == 1


def test_endpoint_persists_valid_siblings_of_bad_schema_and_business_events(monkeypatch):
    sb = _MockSB()
    monkeypatch.setattr(_ROUTER_MODULE, "_get_client_uuid_for_tracking", lambda *_a, **_kw: _CLIENT_UUID)
    monkeypatch.setattr(_ROUTER_MODULE, "_get_db", lambda: sb)
    events = [
        {"event_id": "bad-schema", "event_name": "unrecognized"},
        _event(event_id="good").model_dump(mode="json"),
        _event(event_id="bad-purchase", event_name="purchase").model_dump(mode="json"),
        None,
    ]
    response = TestClient(_app_as(_ADMIN)).post(
        f"/agency/v1/clients/{_CLIENT_SLUG}/tracking/events", json={"events": events},
    )
    assert response.status_code == 200
    result = response.json()
    assert (result["events_inserted"], result["events_rejected"]) == (1, 3)
    assert [r["status"] for r in result["results"]] == ["rejected", "accepted", "rejected", "rejected"]
    assert sb.inserts["tracking_events"][0]["event_id"] == "good"


@pytest.mark.parametrize("offset,rate,logged", [(0.8, "0", False), (0.8, "0.05", True), (1.1, "0", True)])
def test_ingest_timing_samples_fast_requests_and_keeps_slow_requests(monkeypatch, caplog, offset, rate, logged):
    monkeypatch.setenv("INGEST_TIMING_SAMPLE_RATE", rate)
    monkeypatch.setattr(ingest_timing, "random", lambda: 0.04)
    clock = [0.0]
    monkeypatch.setattr(ingest_timing, "perf_counter", lambda: clock[0])
    app = FastAPI()
    app.add_middleware(IngestTimingMiddleware)

    @app.post("/agency/v1/clients/test/tracking/events")
    def sample_route():
        with ingest_timing.ingest_stage("tracking", "validation"):
            clock[0] += offset
        return {}

    caplog.set_level("INFO", logger=ingest_timing.__name__)
    assert TestClient(app).post("/agency/v1/clients/test/tracking/events").status_code == 200
    assert ("stage=validation" in caplog.text) is logged
    assert ("stage=response" in caplog.text) is logged


# ── §7 BatchIngestion ────────────────────────────────────────────────────────


class TestBatchIngestion:
    def test_new_events_use_one_write_and_repeated_ids_are_not_reinserted(self):
        sb = _MockSB()
        result = ingest_events(sb, _CLIENT_UUID, [_event(event_id=eid) for eid in ("a", "b", "a")])

        assert [row["status"] for row in result["results"]] == ["accepted", "accepted", "duplicate"]
        assert [[row["event_id"] for row in batch] for batch in sb.inserts["tracking_events"]] == [["a", "b"]]


    def test_mixed_batch_accepted_rejected_duplicate(self):
        fixed_dup_id = "dup-001"
        sb = _MockSB(existing_event_ids={fixed_dup_id})
        events = [
            _event(event_id="new-001"),                           # accepted
            _event(event_id=fixed_dup_id),                        # duplicate
            _event(event_name="purchase", event_id="bad-purchase"),  # rejected (missing order_id/value/currency)
        ]
        result = ingest_events(sb, _CLIENT_UUID, events)
        assert result["events_received"] == 3
        assert result["events_inserted"] == 1
        assert result["events_deduplicated"] == 1
        assert result["events_rejected"] == 1
        statuses = {r["event_id"]: r["status"] for r in result["results"]}
        assert statuses["new-001"] == "accepted"
        assert statuses[fixed_dup_id] == "duplicate"
        assert statuses["bad-purchase"] == "rejected"

    def test_batch_max_50_enforced(self):
        with pytest.raises(Exception):  # pydantic ValidationError
            TrackingEventBatchIn(events=[
                _event(event_id=str(i)) for i in range(51)
            ])

    def test_empty_batch_rejected(self):
        with pytest.raises(Exception):
            TrackingEventBatchIn(events=[])


# ── §8 ObservabilityCounters ─────────────────────────────────────────────────


class TestObservabilityCounters:

    def test_counters_match_results(self):
        fixed_dup = "dup-ctr"
        sb = _MockSB(existing_event_ids={fixed_dup})
        events = [
            _event(event_id="acc-1"),
            _event(event_id="acc-2"),
            _event(event_id=fixed_dup),
            _event(event_name="purchase", event_id="rej-1"),  # missing purchase fields
        ]
        result = ingest_events(sb, _CLIENT_UUID, events)
        assert result["events_received"] == len(events)
        from_results_accepted = sum(1 for r in result["results"] if r["status"] == "accepted")
        from_results_dedup = sum(1 for r in result["results"] if r["status"] == "duplicate")
        from_results_rejected = sum(1 for r in result["results"] if r["status"] == "rejected")
        assert result["events_inserted"] == from_results_accepted
        assert result["events_deduplicated"] == from_results_dedup
        assert result["events_rejected"] == from_results_rejected


# ── §9 ZeroExternalWrites ────────────────────────────────────────────────────


class TestZeroExternalWrites:

    def test_no_meta_capi_no_google_enhanced(self):
        """ingest_events must not make any HTTP calls."""
        import inspect
        import app.core.tracking_ingestion as ti_module

        source = inspect.getsource(ti_module)
        # No httpx, requests, or urllib.request calls in the module
        assert "httpx" not in source
        assert "requests.post" not in source
        assert "urllib.request" not in source
        # No CAPI or Google conversion references
        assert "capi" not in source.lower() or "meta capi" in source.lower()  # comments ok
        assert "google_ads" not in source.lower()
        assert "conversions.create" not in source.lower()
