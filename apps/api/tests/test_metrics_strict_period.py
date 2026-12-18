"""
Isolated unit tests for strict period resolution in GET /agency/v1/clients/{client_id}/metrics
and daily 1d ('Ontem') + 7d snapshot materialization in core_scheduler.py.

Invariants verified:
  1. When `period` is explicitly provided (e.g. Ontem `2026-11-28:2026-11-28`),
     get_metrics NEVER falls back to a 7d/30d snapshot from another period.
  2. When an exact 1d snapshot exists for `2026-11-28:2026-11-28`, get_metrics returns
     strictly the 1d metrics and period (never mixing with 7d).
  3. When `period` is omitted, fallback to the most recent snapshot is allowed AND
     the response reports the snapshot's actual `period_start`/`period_end`.
  4. run_core_pipeline_all_clients materializes BOTH closed 7d (`yesterday-6..yesterday`)
     and closed 1d (`yesterday..yesterday`, persist_campaign_rows=False) snapshots.
"""
from __future__ import annotations

from datetime import date
import importlib
from types import SimpleNamespace
from unittest.mock import patch

from app.core import core_scheduler

v1_router = importlib.import_module("app.agency_api.v1.router")


class _FakeQuery:
    def __init__(self, rows: list[dict]):
        self._rows = list(rows)
        self._filters: list[tuple[str, object]] = []
        self._order_col: str | None = None
        self._order_desc = False
        self._limit: int | None = None

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, col: str, val: object):
        self._filters.append((col, val))
        return self

    def order(self, col: str, desc: bool = False):
        self._order_col = col
        self._order_desc = desc
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def execute(self):
        out = [
            r for r in self._rows
            if all(r.get(c) == v for c, v in self._filters)
        ]
        if self._order_col:
            out.sort(key=lambda r: str(r.get(self._order_col) or ""), reverse=self._order_desc)
        if self._limit is not None:
            out = out[: self._limit]
        return SimpleNamespace(data=out)


class _FakeDB:
    def __init__(self, snapshots: list[dict]):
        self._snapshots = snapshots

    def table(self, name: str):
        if name == "core_metric_snapshots":
            return _FakeQuery(self._snapshots)
        return _FakeQuery([])


_DIPUA_META = {
    "client_id": "dipua",
    "business_model": "ecommerce",
    "timezone": "America/Sao_Paulo",
    "currency": "BRL",
}

_SNAP_7D = {
    "id": "99bf0f8b-67bb-4125-aa7e-eae837a7a334",
    "client_id": "dipua",
    "period_start": "2026-11-22",
    "period_end": "2026-11-28",
    "view": "live",
    "computed_at": "2026-11-29T07:15:07+00:00",
    "client_truth_version": 1,
    "target_truth_version": 1,
    "conversion_map_version": 1,
    "metrics": [
        {"metric_key": "ga4_revenue", "value": 236748.05, "value_status": "OK", "currency": "BRL"},
        {"metric_key": "ga4_purchases", "value": 737, "value_status": "OK"},
        {"metric_key": "ga4_sessions", "value": 25851, "value_status": "OK"},
        {"metric_key": "meta_spend", "value": 11694.06, "value_status": "OK", "currency": "BRL"},
    ],
    "health": {"business": "MISSING", "ga4": "READY", "meta_ads": "READY"},
}

_SNAP_1D = {
    "id": "11111111-2222-3333-4444-555555555555",
    "client_id": "dipua",
    "period_start": "2026-11-28",
    "period_end": "2026-11-28",
    "view": "live",
    "computed_at": "2026-11-29T07:16:00+00:00",
    "client_truth_version": 1,
    "target_truth_version": 1,
    "conversion_map_version": 1,
    "metrics": [
        {"metric_key": "ga4_revenue", "value": 59731.38, "value_status": "OK", "currency": "BRL"},
        {"metric_key": "ga4_purchases", "value": 185, "value_status": "OK"},
        {"metric_key": "ga4_sessions", "value": 5213, "value_status": "OK"},
        {"metric_key": "meta_spend", "value": 2811.32, "value_status": "OK", "currency": "BRL"},
        {"metric_key": "google_spend", "value": 1637.20, "value_status": "OK", "currency": "BRL"},
    ],
    "health": {"business": "MISSING", "ga4": "READY", "meta_ads": "READY", "google_ads": "READY"},
}


def test_explicit_yesterday_period_never_leaks_7d_snapshot():
    """Requesting period=2026-11-28:2026-11-28 when only 7d exists must return empty metrics."""
    db = _FakeDB([_SNAP_7D])
    with (
        patch.object(v1_router, "_load_client_meta", return_value=_DIPUA_META),
        patch.object(v1_router, "_get_db", return_value=db),
    ):
        res = v1_router.get_metrics(
            client_id="dipua",
            period="2026-11-28:2026-11-28",
            view="live",
        )

    assert res.period.start == date(2026, 11, 28)
    assert res.period.end == date(2026, 11, 28)
    assert res.metrics == []
    assert res.health == {}


def test_explicit_yesterday_period_returns_exact_1d_snapshot_when_present():
    """When both 7d and 1d snapshots exist, period=2026-11-28:2026-11-28 returns strictly 1d."""
    db = _FakeDB([_SNAP_7D, _SNAP_1D])
    with (
        patch.object(v1_router, "_load_client_meta", return_value=_DIPUA_META),
        patch.object(v1_router, "_get_db", return_value=db),
    ):
        res = v1_router.get_metrics(
            client_id="dipua",
            period="2026-11-28:2026-11-28",
            view="live",
        )

    assert res.period.start == date(2026, 11, 28)
    assert res.period.end == date(2026, 11, 28)
    by_key = {m.metric_key: m.value for m in res.metrics}
    assert by_key["ga4_revenue"] == 59731.38
    assert by_key["ga4_purchases"] == 185
    assert by_key["ga4_sessions"] == 5213
    assert by_key["meta_spend"] == 2811.32
    assert by_key["google_spend"] == 1637.20


def test_omitted_period_fallback_reports_actual_snapshot_dates():
    """When period is omitted, fallback to latest snapshot reports the snapshot's real period."""
    db = _FakeDB([_SNAP_7D])
    with (
        patch.object(v1_router, "_load_client_meta", return_value=_DIPUA_META),
        patch.object(v1_router, "_get_db", return_value=db),
    ):
        res = v1_router.get_metrics(
            client_id="dipua",
            period=None,
            view="live",
        )

    assert res.period.start == date(2026, 11, 22)
    assert res.period.end == date(2026, 11, 28)
    assert len(res.metrics) == 4


def test_daily_core_scheduler_materializes_both_7d_and_1d_closed_windows():
    """run_core_pipeline_all_clients runs both closed 7d and closed 1d ('Ontem') per client."""
    calls: list[tuple[str, date, date, bool]] = []
    job_keys: list[str] = []

    class _ClientsTable:
        def select(self, *_a, **_kw):
            return self

        def eq(self, *_a, **_kw):
            return self

        def execute(self):
            return SimpleNamespace(data=[{"client_id": "dipua"}])

    class _JobRunsTable:
        def insert(self, payload):
            job_keys.append(payload["run_key"])
            self._id = payload["id"]
            return self

        def update(self, _payload):
            return self

        def eq(self, *_a, **_kw):
            return self

        def execute(self):
            return SimpleNamespace(data=[{"id": getattr(self, "_id", "job-1")}])

    class _SchedulerDB:
        def table(self, name: str):
            if name == "clients":
                return _ClientsTable()
            return _JobRunsTable()

    def _fake_run_one(cid: str, ps: date, pe: date, *, persist_campaign_rows: bool = True, capture_campaign_period: bool = False):
        calls.append((cid, ps, pe, persist_campaign_rows))
        return "SUCCEEDED", None

    class _FixedDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 11, 29)

    with (
        patch.object(core_scheduler, "date", _FixedDate),
        patch("app.database.get_supabase", return_value=_SchedulerDB()),
        patch.object(core_scheduler, "_run_one", side_effect=_fake_run_one),
        patch("app.core.alert_evaluator.evaluate_operational_alerts", return_value=None),
        patch("app.core.performance_alert_evaluator.evaluate_performance_alerts", return_value=None),
        patch("app.core.budget_pacing_evaluator.evaluate_budget_pacing", return_value=None),
        patch("app.core.target_pacing_evaluator.evaluate_target_pacing", return_value=None),
        patch("app.core.pacing_notifier.dispatch_pacing_notifications", return_value=None),
    ):
        core_scheduler.run_core_pipeline_all_clients()

    assert calls == [
        ("dipua", date(2026, 11, 22), date(2026, 11, 28), True),
        ("dipua", date(2026, 11, 28), date(2026, 11, 28), False),
    ]
    assert job_keys == [
        "core_pipeline:dipua:2026-11-28",
        "core_pipeline:dipua:2026-11-28:1d",
    ]
