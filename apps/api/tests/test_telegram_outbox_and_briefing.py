"""
Isolated unit tests for PR 2:
  - Unified Telegram Outbox (`core_telegram_outbox`):
      * 24h dedupe_key prevents duplicate sends (same day & rolling 24h across midnight BRT)
      * Permanent HTTP 4xx errors (400 group_upgraded_to_supergroup, 401, 403) fail fast on attempt 1
      * Transient errors (5xx / 429 / network_error) retry up to max_attempts=3 then stop
      * Quiet hours (22:00-07:59 BRT) suppress non-exhausted critical alerts; ACCOUNT_BALANCE_EXHAUSTED bypasses 24/7
      * alerts.silenced_until in the future suppresses immediate dispatch
  - balance_notifier:
      * ACCOUNT_BALANCE_LOW is silenced from immediate Telegram
      * ACCOUNT_BALANCE_CRITICAL respects quiet hours; ACCOUNT_BALANCE_EXHAUSTED sends 24/7
  - pacing_notifier:
      * Only REVENUE_DROP (HIGH), CONVERSIONS_DROP (HIGH), NEW SOURCE_ERROR (HIGH), TOKEN_EXPIRED (HIGH) send immediately
      * Chronic SOURCE_ERROR (occurrence_count > 1 and old created_at) is suppressed
      * MEDIUM / pacing / target alerts (BUDGET_PACING_HIGH, PROJECTED_OVERSPEND, SPEND_DROP, etc.) are suppressed
  - morning_briefing:
      * Consolidates D-1 performance across active clients (null != 0, GA4 fallback tagged)
      * Lists ONLY latest active version of READY_FOR_REVIEW reports (never older/superseded versions)
      * Groups open non-silenced alerts + pending recommendations & learning candidates + Action Center link
      * Idempotent daily dedupe_key = "morning_briefing:YYYY-MM-DD" (second run is deduped)
  - scheduler_setup:
      * Registers `morning_briefing_brt` at 11:00 UTC (08:00 BRT) with max_instances=1
  - admin endpoint:
      * POST /agency/v1/admin/telegram/morning-briefing enforces SCOPE_ADMIN_ONLY (401/403)
"""
from __future__ import annotations

import copy
import sys
import uuid as _uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import settings
from app.core import balance_notifier, morning_briefing, pacing_notifier, telegram_outbox
from app.core.scheduler_setup import build_scheduler
from app.main import app


# ── In-memory Fake Supabase ───────────────────────────────────────────────────

class _FakeNot:
    def __init__(self, q: "_FakeQuery"):
        self._q = q

    def is_(self, col: str, val: str):
        self._q._not_null.append(col)
        return self._q


class _FakeQuery:
    def __init__(self, db: "_FakeDB", table: str):
        self.db = db
        self.table = table
        self._op = "select"
        self._payload = None
        self._eq: list[tuple[str, object]] = []
        self._in: list[tuple[str, list]] = []
        self._is_null: list[str] = []
        self._not_null: list[str] = []
        self._gte: list[tuple[str, str]] = []
        self._like: list[tuple[str, str]] = []
        self._order_col: str | None = None
        self._order_desc: bool = False
        self._limit: int | None = None
        self.not_ = _FakeNot(self)

    def select(self, *_a, **_kw):
        self._op = "select"
        return self

    def insert(self, payload: dict):
        self._op = "insert"
        self._payload = copy.deepcopy(payload)
        return self

    def update(self, payload: dict):
        self._op = "update"
        self._payload = copy.deepcopy(payload)
        return self

    def eq(self, col: str, val):
        self._eq.append((col, val))
        return self

    def in_(self, col: str, vals: list):
        self._in.append((col, list(vals)))
        return self

    def is_(self, col: str, val: str):
        if val == "null":
            self._is_null.append(col)
        return self

    def gte(self, col: str, val: str):
        self._gte.append((col, str(val)))
        return self

    def like(self, col: str, pattern: str):
        self._like.append((col, pattern.replace("%", "")))
        return self

    def order(self, col: str, desc: bool = False):
        self._order_col = col
        self._order_desc = desc
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def _matches(self, row: dict) -> bool:
        for c, v in self._eq:
            if row.get(c) != v:
                return False
        for c, vals in self._in:
            if row.get(c) not in vals:
                return False
        for c in self._is_null:
            if row.get(c) is not None:
                return False
        for c in self._not_null:
            if row.get(c) is None:
                return False
        for c, v in self._gte:
            rv = row.get(c)
            if rv is None or str(rv) < v:
                return False
        for c, prefix in self._like:
            if not str(row.get(c) or "").startswith(prefix):
                return False
        return True

    def execute(self):
        rows = self.db.tables.setdefault(self.table, [])
        if self._op == "select":
            matched = [copy.deepcopy(r) for r in rows if self._matches(r)]
            if self._order_col:
                matched.sort(key=lambda r: str(r.get(self._order_col) or ""), reverse=self._order_desc)
            if self._limit is not None:
                matched = matched[:self._limit]
            return SimpleNamespace(data=matched)
        if self._op == "insert":
            rec = copy.deepcopy(self._payload)
            rec.setdefault("id", str(_uuid.uuid4()))
            if self.table == "core_telegram_outbox":
                dk = rec.get("dedupe_key")
                st = rec.get("status")
                if st in ("pending", "sent", "failed_permanent") and any(
                    r.get("dedupe_key") == dk and r.get("status") in ("pending", "sent", "failed_permanent")
                    for r in rows
                ):
                    raise RuntimeError("duplicate key violates uq_core_telegram_outbox_dedupe_active (23505)")
            rows.append(rec)
            return SimpleNamespace(data=[copy.deepcopy(rec)])
        if self._op == "update":
            updated = []
            for r in rows:
                if self._matches(r):
                    r.update(copy.deepcopy(self._payload))
                    updated.append(copy.deepcopy(r))
            return SimpleNamespace(data=updated)
        return SimpleNamespace(data=[])


class _FakeDB:
    def __init__(self, initial: dict[str, list[dict]] | None = None):
        self.tables: dict[str, list[dict]] = {
            "clients": [],
            "alerts": [],
            "core_telegram_outbox": [],
            "core_notification_deliveries": [],
            "core_metric_snapshots": [],
            "core_canonical_report_records": [],
            "core_recommendations": [],
            "core_learning_candidates": [],
        }
        if initial:
            for k, v in initial.items():
                self.tables[k] = copy.deepcopy(v)

    def table(self, name: str) -> _FakeQuery:
        return _FakeQuery(self, name)


# Daytime BRT = 10:00 BRT = 13:00 UTC
_DAYTIME_UTC = datetime(2026, 12, 2, 13, 0, 0, tzinfo=timezone.utc)
# Quiet hours BRT = 23:30 BRT = 02:30 UTC next day
_QUIET_UTC = datetime(2026, 12, 3, 2, 30, 0, tzinfo=timezone.utc)


# ── 1. Outbox Dedup, Fail-Fast 4xx, Max Attempts & Quiet Hours ────────────────

class TestTelegramOutbox:
    def test_dedupe_24h_same_day_and_rolling_across_midnight(self):
        db = _FakeDB()
        sender = MagicMock(return_value=(True, {"reason": "sent", "http_status": 200, "message_id": 101}))

        t1 = datetime(2026, 12, 2, 23, 0, 0, tzinfo=timezone.utc)  # 20:00 BRT Dec 2
        dk1 = telegram_outbox.build_critical_dedupe_key("enutri", "REVENUE_DROP", "business", t1)
        r1 = telegram_outbox.send_with_outbox(
            db, dedupe_key=dk1, category=telegram_outbox.CATEGORY_CRITICAL,
            text="Drop!", client_id="enutri", alert_type="REVENUE_DROP", severity="HIGH",
            now_utc=t1, send_fn=sender,
        )
        assert r1["outcome"] == "sent"
        assert sender.call_count == 1

        # Same day -> deduped by exact dedupe_key
        r2 = telegram_outbox.send_with_outbox(
            db, dedupe_key=dk1, category=telegram_outbox.CATEGORY_CRITICAL,
            text="Drop!", client_id="enutri", alert_type="REVENUE_DROP", severity="HIGH",
            now_utc=t1 + timedelta(hours=1), send_fn=sender,
        )
        assert r2["outcome"] == "deduped"
        assert sender.call_count == 1

        # Next BRT day but still within 24h (09:00 BRT Dec 3 = 12:00 UTC Dec 3, 13h later) -> deduped
        t3 = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)
        # Align sent_at to t1 for deterministic rolling check
        db.tables["core_telegram_outbox"][0]["sent_at"] = t1.isoformat()
        dk3 = telegram_outbox.build_critical_dedupe_key("enutri", "REVENUE_DROP", "business", t3)
        r3 = telegram_outbox.send_with_outbox(
            db, dedupe_key=dk3, category=telegram_outbox.CATEGORY_CRITICAL,
            text="Drop!", client_id="enutri", alert_type="REVENUE_DROP", severity="HIGH",
            now_utc=t3, send_fn=sender,
        )
        assert r3["outcome"] == "deduped"
        assert sender.call_count == 1

    def test_permanent_4xx_group_upgraded_fails_fast_zero_retries(self):
        db = _FakeDB()
        sender = MagicMock(return_value=(False, {
            "reason": "group_upgraded_to_supergroup",
            "http_status": 400,
            "tg_description": "Bad Request: group chat was upgraded to a supergroup chat",
        }))
        dk = telegram_outbox.build_critical_dedupe_key("enutri", "ACCOUNT_BALANCE_EXHAUSTED", "google", _DAYTIME_UTC)

        r1 = telegram_outbox.send_with_outbox(
            db, dedupe_key=dk, category=telegram_outbox.CATEGORY_CRITICAL,
            text="Exhausted", client_id="enutri", alert_type="ACCOUNT_BALANCE_EXHAUSTED",
            now_utc=_DAYTIME_UTC, send_fn=sender,
        )
        assert r1["outcome"] == "failed_permanent"
        assert r1["attempt_count"] == 1
        assert sender.call_count == 1

        # Subsequent ticks MUST NOT call Telegram again
        r2 = telegram_outbox.send_with_outbox(
            db, dedupe_key=dk, category=telegram_outbox.CATEGORY_CRITICAL,
            text="Exhausted", client_id="enutri", alert_type="ACCOUNT_BALANCE_EXHAUSTED",
            now_utc=_DAYTIME_UTC + timedelta(hours=1), send_fn=sender,
        )
        assert r2["outcome"] == "skipped_permanent_failure"
        assert sender.call_count == 1

    def test_transient_5xx_retries_up_to_max_attempts_then_stops(self):
        db = _FakeDB()
        sender = MagicMock(return_value=(False, {"reason": "http_502", "http_status": 502}))
        dk = telegram_outbox.build_critical_dedupe_key("dipua", "CONVERSIONS_DROP", "meta", _DAYTIME_UTC)

        r1 = telegram_outbox.send_with_outbox(
            db, dedupe_key=dk, category=telegram_outbox.CATEGORY_CRITICAL,
            text="Drop", client_id="dipua", alert_type="CONVERSIONS_DROP",
            now_utc=_DAYTIME_UTC, send_fn=sender,
        )
        r2 = telegram_outbox.send_with_outbox(
            db, dedupe_key=dk, category=telegram_outbox.CATEGORY_CRITICAL,
            text="Drop", client_id="dipua", alert_type="CONVERSIONS_DROP",
            now_utc=_DAYTIME_UTC, send_fn=sender,
        )
        r3 = telegram_outbox.send_with_outbox(
            db, dedupe_key=dk, category=telegram_outbox.CATEGORY_CRITICAL,
            text="Drop", client_id="dipua", alert_type="CONVERSIONS_DROP",
            now_utc=_DAYTIME_UTC, send_fn=sender,
        )
        r4 = telegram_outbox.send_with_outbox(
            db, dedupe_key=dk, category=telegram_outbox.CATEGORY_CRITICAL,
            text="Drop", client_id="dipua", alert_type="CONVERSIONS_DROP",
            now_utc=_DAYTIME_UTC, send_fn=sender,
        )
        assert r1["outcome"] == "failed_retryable"
        assert r2["outcome"] == "failed_retryable"
        assert r3["outcome"] == "failed_permanent"
        assert r4["outcome"] == "skipped_permanent_failure"
        assert sender.call_count == 3

    def test_quiet_hours_rules(self):
        assert telegram_outbox.is_quiet_hours_brt(_QUIET_UTC) is True
        assert telegram_outbox.is_quiet_hours_brt(_DAYTIME_UTC) is False
        # Only ACCOUNT_BALANCE_EXHAUSTED bypasses quiet hours
        assert telegram_outbox.should_suppress_for_quiet_hours("ACCOUNT_BALANCE_EXHAUSTED", _QUIET_UTC) is False
        assert telegram_outbox.should_suppress_for_quiet_hours("ACCOUNT_BALANCE_CRITICAL", _QUIET_UTC) is True
        assert telegram_outbox.should_suppress_for_quiet_hours("REVENUE_DROP", _QUIET_UTC) is True


# ── 2. Balance Notifier Policy ────────────────────────────────────────────────

class TestBalanceNotifierPolicy:
    def test_low_silenced_critical_respects_quiet_hours_exhausted_bypasses(self):
        client_uuid = str(_uuid.uuid4())
        db = _FakeDB({
            "clients": [{"id": client_uuid, "client_id": "enutri"}],
            "alerts": [
                {
                    "id": str(_uuid.uuid4()), "client_id": client_uuid,
                    "type": "ACCOUNT_BALANCE_LOW", "severity": "MEDIUM", "status": "OPEN",
                    "resolved_at": None, "silenced_until": None,
                    "data": {"client_id": "enutri", "platform": "google", "balance": 150.0},
                },
                {
                    "id": str(_uuid.uuid4()), "client_id": client_uuid,
                    "type": "ACCOUNT_BALANCE_CRITICAL", "severity": "HIGH", "status": "OPEN",
                    "resolved_at": None, "silenced_until": None,
                    "data": {"client_id": "enutri", "platform": "google", "balance": 60.0},
                },
                {
                    "id": str(_uuid.uuid4()), "client_id": client_uuid,
                    "type": "ACCOUNT_BALANCE_EXHAUSTED", "severity": "HIGH", "status": "OPEN",
                    "resolved_at": None, "silenced_until": None,
                    "data": {"client_id": "enutri", "platform": "meta", "balance": 0.0},
                },
            ],
        })
        sender = MagicMock(return_value=(True, {"reason": "sent", "http_status": 200, "message_id": 1}))

        # During quiet hours: LOW excluded from query, CRITICAL suppressed, EXHAUSTED sent
        res_quiet = balance_notifier.dispatch_balance_notifications(
            "enutri", _db=db, now_utc=_QUIET_UTC, send_fn=sender,
        )
        assert res_quiet["sent"] == 1
        assert res_quiet["suppressed"] == 1
        assert sender.call_count == 1
        assert "Saldo esgotado" in sender.call_args[0][0]

        # During daytime: CRITICAL now sends, EXHAUSTED already deduped (within 24h)
        db.tables["core_telegram_outbox"][0]["sent_at"] = _QUIET_UTC.isoformat()
        res_day = balance_notifier.dispatch_balance_notifications(
            "enutri", _db=db, now_utc=_QUIET_UTC + timedelta(hours=10), send_fn=sender,
        )
        assert res_day["sent"] == 1
        assert res_day["skipped"] == 1
        assert sender.call_count == 2


# ── 3. Pacing / Critical Notifier Policy ──────────────────────────────────────

class TestPacingNotifierCriticalOnly:
    def test_only_real_critical_alerts_send_and_chronic_source_error_and_medium_suppressed(self):
        client_uuid = str(_uuid.uuid4())
        db = _FakeDB({
            "clients": [{"id": client_uuid, "client_id": "spiti-auction"}],
            "alerts": [
                # Chronic SOURCE_ERROR (occ=57, created 55 days ago) -> MUST NOT send
                {
                    "id": str(_uuid.uuid4()), "client_id": client_uuid,
                    "type": "SOURCE_ERROR", "severity": "HIGH", "status": "OPEN",
                    "title": "Source error: ga4:spiti-auction", "message": "MISSING",
                    "fingerprint": f"SOURCE_ERROR:{client_uuid}:ga4:spiti-auction",
                    "occurrence_count": 57, "silenced_until": None,
                    "created_at": (_DAYTIME_UTC - timedelta(days=55)).isoformat(),
                    "resolved_at": None, "data": {"source_key": "ga4:spiti-auction"},
                },
                # Medium pacing noise -> MUST NOT send
                {
                    "id": str(_uuid.uuid4()), "client_id": client_uuid,
                    "type": "PROJECTED_OVERSPEND", "severity": "MEDIUM", "status": "OPEN",
                    "title": "Overspend", "message": "Over", "fingerprint": "p1",
                    "occurrence_count": 1, "silenced_until": None,
                    "created_at": _DAYTIME_UTC.isoformat(), "resolved_at": None, "data": {},
                },
                # Silenced HIGH REVENUE_DROP -> MUST NOT send
                {
                    "id": str(_uuid.uuid4()), "client_id": client_uuid,
                    "type": "REVENUE_DROP", "severity": "HIGH", "status": "OPEN",
                    "title": "Rev drop silenced", "message": "Drop", "fingerprint": f"REVENUE_DROP:{client_uuid}:business",
                    "occurrence_count": 1,
                    "silenced_until": (_DAYTIME_UTC + timedelta(hours=6)).isoformat(),
                    "created_at": _DAYTIME_UTC.isoformat(), "resolved_at": None, "data": {},
                },
                # Active NEW HIGH CONVERSIONS_DROP -> MUST send once
                {
                    "id": str(_uuid.uuid4()), "client_id": client_uuid,
                    "type": "CONVERSIONS_DROP", "severity": "HIGH", "status": "OPEN",
                    "title": "Queda de conversões Meta", "message": "-52% vs mediana",
                    "fingerprint": f"CONVERSIONS_DROP:{client_uuid}:meta",
                    "occurrence_count": 1, "silenced_until": None,
                    "created_at": _DAYTIME_UTC.isoformat(), "resolved_at": None,
                    "data": {"platform": "meta"},
                },
            ],
        })
        sender = MagicMock(return_value=(True, {"reason": "sent", "http_status": 200, "message_id": 77}))

        res = pacing_notifier.dispatch_pacing_notifications(
            "spiti-auction", _db=db, now_utc=_DAYTIME_UTC, send_fn=sender,
        )
        assert res["sent"] == 1
        assert res["suppressed"] == 2  # chronic SOURCE_ERROR + silenced REVENUE_DROP (PROJECTED_OVERSPEND excluded by query)
        assert sender.call_count == 1
        assert "Queda de conversões Meta" in sender.call_args[0][0]


# ── 4. Morning Briefing 08:00 BRT ─────────────────────────────────────────────

class TestMorningBriefing:
    def test_consolidates_d1_latest_ready_reports_and_grouped_alerts_idempotently(self):
        u_lk = str(_uuid.uuid4())
        u_dip = str(_uuid.uuid4())
        db = _FakeDB({
            "clients": [
                {"id": u_lk, "client_id": "lk-sneakers", "name": "LK Sneakers", "is_active": True},
                {"id": u_dip, "client_id": "dipua", "name": "Dipua", "is_active": True},
                {"id": str(_uuid.uuid4()), "client_id": None, "name": "Loja Teste", "is_active": False},
            ],
            "core_metric_snapshots": [
                {
                    "client_id": "lk-sneakers",
                    "period_start": "2026-12-01", "period_end": "2026-12-01",
                    "computed_at": "2026-12-02T07:16:00+00:00",
                    "metrics": [
                        {"metric_key": "revenue_business", "value": 18016.41, "value_status": "OK"},
                        {"metric_key": "orders_count", "value": 12, "value_status": "OK"},
                        {"metric_key": "total_spend", "value": 1761.52, "value_status": "OK"},
                        {"metric_key": "mer", "value": 10.23, "value_status": "OK"},
                    ],
                },
                {
                    "client_id": "dipua",
                    "period_start": "2026-12-01", "period_end": "2026-12-01",
                    "computed_at": "2026-12-02T07:16:00+00:00",
                    "metrics": [
                        {"metric_key": "revenue_business", "value": None, "value_status": "NOT_APPLICABLE"},
                        {"metric_key": "ga4_revenue", "value": 10235.98, "value_status": "OK"},
                        {"metric_key": "ga4_purchases", "value": 45, "value_status": "OK"},
                        {"metric_key": "total_spend", "value": 2025.09, "value_status": "OK"},
                        {"metric_key": "roas_meta", "value": 3.85, "value_status": "OK"},
                    ],
                },
            ],
            "core_canonical_report_records": [
                # Report 1: v1 READY_FOR_REVIEW superseded by v2 PUBLISHED -> MUST NOT appear
                {
                    "entity_key": "report:rep-pub:v1",
                    "document": {"report_id": "rep-pub", "version": 1, "client_id": "dipua",
                                 "report_type": "monthly", "status": "READY_FOR_REVIEW",
                                 "period_start": "2026-11-01", "period_end": "2026-11-30"},
                },
                {
                    "entity_key": "report:rep-pub:v2",
                    "document": {"report_id": "rep-pub", "version": 2, "client_id": "dipua",
                                 "report_type": "monthly", "status": "PUBLISHED",
                                 "period_start": "2026-11-01", "period_end": "2026-11-30"},
                },
                # Report 2: v8 is latest and READY_FOR_REVIEW -> MUST appear
                {
                    "entity_key": "report:rep-lk:v8",
                    "document": {"report_id": "rep-lk", "version": 8, "client_id": "lk-sneakers",
                                 "report_type": "monthly", "status": "READY_FOR_REVIEW",
                                 "period_start": "2026-11-01", "period_end": "2026-11-30"},
                },
            ],
            "alerts": [
                {
                    "id": str(_uuid.uuid4()), "client_id": u_lk, "type": "SPEND_DROP",
                    "severity": "MEDIUM", "status": "OPEN", "resolved_at": None, "silenced_until": None,
                },
                {
                    "id": str(_uuid.uuid4()), "client_id": u_dip, "type": "ACCOUNT_BALANCE_LOW",
                    "severity": "MEDIUM", "status": "OPEN", "resolved_at": None, "silenced_until": None,
                },
            ],
            "core_recommendations": [{"id": "r1", "status": "PROPOSED"}, {"id": "r2", "status": "PROPOSED"}],
            "core_learning_candidates": [{"id": "l1", "status": "PENDING"}],
        })

        # 08:00 BRT Dec 2 = 11:00 UTC Dec 2
        morning_utc = datetime(2026, 12, 2, 11, 0, 0, tzinfo=timezone.utc)
        sender = MagicMock(return_value=(True, {"reason": "sent", "http_status": 200, "message_id": 500}))

        r1 = morning_briefing.run_morning_briefing(_db=db, now_utc=morning_utc, send_fn=sender)
        assert r1["outcome"] == "sent"
        assert r1["dedupe_key"] == "morning_briefing:2026-12-02"
        assert r1["ready_reports_count"] == 1
        assert r1["open_alerts_count"] == 2
        assert r1["pending_recs_count"] == 2
        assert sender.call_count == 1

        msg = r1["text"]
        assert "Briefing Matinal Noro — 02/12/2026 (08:00 BRT)" in msg
        assert "LK Sneakers" in msg and "18.016,41" in msg and "10,23x" in msg
        assert "Dipua" in msg and "Rec (GA4)" in msg and "10.235,98" in msg
        assert "Loja Teste" not in msg
        assert "Mensal (2026-11-01 → 2026-11-30) · v8" in msg
        assert "rep-pub" not in msg
        assert "SPEND_DROP" in msg and "ACCOUNT_BALANCE_LOW" in msg
        assert "/action-center" in msg

        # Second run same day -> deduped, zero extra Telegram calls
        r2 = morning_briefing.run_morning_briefing(_db=db, now_utc=morning_utc + timedelta(minutes=15), send_fn=sender)
        assert r2["outcome"] == "deduped"
        assert sender.call_count == 1

    def test_ready_reports_filtered_to_last_21_days(self):
        u_dip = str(_uuid.uuid4())
        db = _FakeDB({
            "clients": [
                {"id": u_dip, "client_id": "dipua", "name": "Dipua", "is_active": True},
            ],
            "core_canonical_report_records": [
                # Recent W48 (3 days ago) -> INCLUDED
                {
                    "entity_key": "report:rep-w48:v4",
                    "document": {"report_id": "rep-w48", "version": 4, "client_id": "dipua",
                                 "report_type": "weekly", "status": "READY_FOR_REVIEW",
                                 "period_start": "2026-11-23", "period_end": "2026-11-29"},
                },
                # Boundary: exactly 21 days before 2026-12-02 -> 2026-11-11 -> INCLUDED
                {
                    "entity_key": "report:rep-edge:v1",
                    "document": {"report_id": "rep-edge", "version": 1, "client_id": "dipua",
                                 "report_type": "weekly", "status": "READY_FOR_REVIEW",
                                 "period_start": "2026-11-05", "period_end": "2026-11-11"},
                },
                # 22 days old (2026-11-10) -> EXCLUDED
                {
                    "entity_key": "report:rep-old-22d:v2",
                    "document": {"report_id": "rep-old-22d", "version": 2, "client_id": "dipua",
                                 "report_type": "weekly", "status": "READY_FOR_REVIEW",
                                 "period_start": "2026-11-04", "period_end": "2026-11-10"},
                },
                # Historical September report -> EXCLUDED
                {
                    "entity_key": "report:rep-sept:v2",
                    "document": {"report_id": "rep-sept", "version": 2, "client_id": "dipua",
                                 "report_type": "monthly", "status": "READY_FOR_REVIEW",
                                 "period_start": "2026-09-01", "period_end": "2026-09-30"},
                },
                # Missing period_end -> EXCLUDED
                {
                    "entity_key": "report:rep-nope:v1",
                    "document": {"report_id": "rep-nope", "version": 1, "client_id": "dipua",
                                 "report_type": "weekly", "status": "READY_FOR_REVIEW",
                                 "period_start": "2026-11-23", "period_end": None},
                },
            ],
        })
        morning_utc = datetime(2026, 12, 2, 11, 0, 0, tzinfo=timezone.utc)
        payload = morning_briefing.build_morning_briefing_payload(db, now_utc=morning_utc)

        assert payload["ready_reports_count"] == 2
        msg = payload["text"]
        assert "2026-11-23 → 2026-11-29" in msg
        assert "2026-11-05 → 2026-11-11" in msg
        assert "2026-11-10" not in msg
        assert "2026-09-30" not in msg

    def test_zero_activity_clients_grouped_on_single_discreet_line(self):
        db = _FakeDB({
            "clients": [
                {"id": str(_uuid.uuid4()), "client_id": "conta-pausada", "name": "Conta Pausada", "is_active": True},
                {"id": str(_uuid.uuid4()), "client_id": "erro-fonte", "name": "Erro Fonte", "is_active": True},
                {"id": str(_uuid.uuid4()), "client_id": "organico", "name": "Organico Store", "is_active": True},
                {"id": str(_uuid.uuid4()), "client_id": "sem-snap", "name": "Sem Snapshot", "is_active": True},
                {"id": str(_uuid.uuid4()), "client_id": "spiti-auction", "name": "Spiti Auction", "is_active": True},
                {"id": str(_uuid.uuid4()), "client_id": "zipper-galeria", "name": "Zipper Galeria", "is_active": True},
            ],
            "core_metric_snapshots": [
                # Zero spend + zero conversions -> grouped
                {
                    "client_id": "spiti-auction",
                    "period_start": "2026-12-01", "period_end": "2026-12-01",
                    "computed_at": "2026-12-02T07:16:00+00:00",
                    "metrics": [
                        {"metric_key": "google_spend", "value": 0.0, "value_status": "OK"},
                        {"metric_key": "google_conversions", "value": 0.0, "value_status": "OK"},
                    ],
                },
                # Null/0 metrics in snapshot -> grouped
                {
                    "client_id": "conta-pausada",
                    "period_start": "2026-12-01", "period_end": "2026-12-01",
                    "computed_at": "2026-12-02T07:16:00+00:00",
                    "metrics": [
                        {"metric_key": "total_spend", "value": 0.0, "value_status": "OK"},
                        {"metric_key": "revenue_business", "value": 0.0, "value_status": "OK"},
                    ],
                },
                # Snapshot with all MISSING/ERROR metrics (spend is None) -> NOT coerced to zero
                {
                    "client_id": "erro-fonte",
                    "period_start": "2026-12-01", "period_end": "2026-12-01",
                    "computed_at": "2026-12-02T07:16:00+00:00",
                    "metrics": [
                        {"metric_key": "google_spend", "value": None, "value_status": "ERROR"},
                        {"metric_key": "meta_spend", "value": None, "value_status": "MISSING"},
                    ],
                },
                # Spend > 0 with 0 conversions -> stays on normal line
                {
                    "client_id": "zipper-galeria",
                    "period_start": "2026-12-01", "period_end": "2026-12-01",
                    "computed_at": "2026-12-02T07:16:00+00:00",
                    "metrics": [
                        {"metric_key": "total_spend", "value": 90.63, "value_status": "OK"},
                        {"metric_key": "google_conversions", "value": 0.0, "value_status": "OK"},
                    ],
                },
                # Spend == 0 but revenue > 0 -> stays on normal line
                {
                    "client_id": "organico",
                    "period_start": "2026-12-01", "period_end": "2026-12-01",
                    "computed_at": "2026-12-02T07:16:00+00:00",
                    "metrics": [
                        {"metric_key": "total_spend", "value": 0.0, "value_status": "OK"},
                        {"metric_key": "revenue_business", "value": 1250.0, "value_status": "OK"},
                        {"metric_key": "orders_count", "value": 4, "value_status": "OK"},
                    ],
                },
            ],
        })
        morning_utc = datetime(2026, 12, 2, 11, 0, 0, tzinfo=timezone.utc)
        payload = morning_briefing.build_morning_briefing_payload(db, now_utc=morning_utc)
        msg = payload["text"]

        assert "• <b>Zipper Galeria</b>: Conv 0 · Inv R$ 90,63" in msg
        assert "• <b>Organico Store</b>: Rec <b>R$ 1.250,00</b> · Ped 4 · Inv R$ 0,00" in msg
        assert "• <b>Sem Snapshot</b>: sem snapshot D-1" in msg
        assert "• <b>Erro Fonte</b>: sem dados de mídia/receita no período" in msg
        assert "• <i>Sem veiculação ontem: Conta Pausada, Spiti Auction</i>" in msg
        assert "Erro Fonte" not in msg.split("Sem veiculação ontem:")[1]
        assert "• <b>Spiti Auction</b>:" not in msg
        assert "• <b>Conta Pausada</b>:" not in msg


# ── 5. Scheduler Registration & Admin Endpoint Auth ───────────────────────────

def test_scheduler_registers_morning_briefing_at_11_utc():
    sched, _ = build_scheduler()
    jobs = {j.id: j for j in sched.get_jobs()}
    assert "morning_briefing_brt" in jobs
    job = jobs["morning_briefing_brt"]
    assert job.max_instances == 1
    assert "hour='11'" in str(job.trigger) and "minute='0'" in str(job.trigger)


def test_admin_morning_briefing_endpoint_requires_agency_admin(monkeypatch):
    monkeypatch.setattr(settings, "AGENCY_API_ADMIN_KEY", "adm-key-pr2")
    monkeypatch.setattr(settings, "AGENCY_API_PLATFORM_KEY", "plat-key-pr2")
    monkeypatch.setattr(settings, "AGENCY_API_HERMES_KEY", "herm-key-pr2")

    tc = TestClient(app, raise_server_exceptions=False)
    url = "/agency/v1/admin/telegram/morning-briefing?dry_run=true"
    assert tc.post(url).status_code == 401
    assert tc.post(url, headers={"Authorization": "Bearer plat-key-pr2"}).status_code == 403
    assert tc.post(url, headers={"Authorization": "Bearer herm-key-pr2"}).status_code == 403


def test_pipeline_preserves_not_contracted_ga4_source():
    from app.core.pipeline import _is_source_not_contracted

    db = _FakeDB({
        "core_data_sources": [
            {"client_id": "spiti-auction", "source_key": "ga4:spiti-auction", "source_state": "NOT_CONTRACTED"},
            {"client_id": "other-client", "source_key": "ga4:other-client", "source_state": "MISSING"},
        ],
    })
    assert _is_source_not_contracted(db, "spiti-auction", "ga4:spiti-auction") is True
    assert _is_source_not_contracted(db, "other-client", "ga4:other-client") is False
    assert _is_source_not_contracted(db, "unknown", "ga4:unknown") is False
