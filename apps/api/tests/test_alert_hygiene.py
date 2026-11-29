"""
Isolated unit tests for alert hygiene:
  1. Non-contracted platforms (e.g., VNDA, clinics, auctions) record source_state='NOT_CONTRACTED'
     in core_data_sources and health['business']='NOT_CONTRACTED' (keeping GA4 fallback intact).
  2. alert_evaluator ignores NOT_CONTRACTED and adapter_missing:* sources when creating SOURCE_ERROR,
     and auto-resolves legacy open SOURCE_ERROR alerts for those ghost connectors without deleting rows.
  3. Contracted sources with real ERROR / ACCESS_MISSING / PERMISSION_DENIED / MISSING failures
     still trigger SOURCE_ERROR.
  4. budget_pacing_evaluator auto-resolves OPEN BUDGET_PACING_HIGH / PROJECTED_OVERSPEND /
     BUDGET_PACING_LOW / PROJECTED_UNDERSPEND alerts from closed prior months even when
     early_month or no_budget_config applies to the current month, without deleting history.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.core import alert_evaluator, budget_pacing_evaluator, pipeline


# ── 1. Pipeline non-Shopify platform -> NOT_CONTRACTED ────────────────────────

def test_pipeline_marks_vnda_client_business_source_not_contracted():
    upserted_sources: list[tuple[str, str, str, str | None, bool]] = []
    written_snapshots: list[dict] = []

    class _FakeTable:
        def __init__(self, name: str):
            self._name = name

        def select(self, *_a, **_kw):
            return self

        def eq(self, *_a, **_kw):
            return self

        def order(self, *_a, **_kw):
            return self

        def limit(self, *_a, **_kw):
            return self

        def single(self):
            return self

        def execute(self):
            if self._name == "clients":
                return SimpleNamespace(
                    data={
                        "id": "84585b15-acdf-4d07-91b8-e5ae51d22ff5",
                        "client_id": "dipua",
                        "currency": "BRL",
                        "timezone": "America/Sao_Paulo",
                        "ecommerce_platform": "vnda",
                        "shopify_health": "unknown",
                    }
                )
            return SimpleNamespace(data=[])

    class _FakeDB:
        def table(self, name: str):
            return _FakeTable(name)

    def _capture_upsert(client_id, src_key, state, err, has_data):
        upserted_sources.append((client_id, src_key, state, err, has_data))

    def _capture_write(**kwargs):
        written_snapshots.append(kwargs)
        return "snap-vnda-1"

    with (
        patch.object(pipeline, "get_supabase", return_value=_FakeDB()),
        patch.object(pipeline.crypto, "decrypt_client_secrets", lambda c: c),
        patch.object(pipeline, "_upsert_source_state", side_effect=_capture_upsert),
        patch.object(pipeline, "write_snapshot", side_effect=_capture_write),
    ):
        res = pipeline.run_pipeline("dipua", date(2026, 11, 28), date(2026, 11, 28))

    assert res.error is None
    assert res.health["business"] == "NOT_CONTRACTED"
    assert ("dipua", "shopify:dipua", "NOT_CONTRACTED", "adapter_missing:vnda", False) in upserted_sources
    rev = next(m for m in res.metrics if m["metric_key"] == "revenue_business")
    assert rev["value"] is None
    assert rev["value_status"] == "NOT_APPLICABLE"


# ── 2. Alert evaluator ignores NOT_CONTRACTED / adapter_missing and resolves ──

def test_alert_evaluator_ignores_non_contracted_and_resolves_ghost_shopify_alert():
    updates: list[tuple[str, dict]] = []
    inserts: list[dict] = []
    call_idx = [0]

    open_ghost = {
        "id": "46da735a-a362-4ad1-a2bb-8982172b6497",
        "type": "SOURCE_ERROR",
        "fingerprint": "SOURCE_ERROR:uuid-dipua:shopify:dipua",
        "occurrence_count": 57,
    }
    sources = [
        {
            "source_key": "shopify:dipua",
            "source_system": "shopify",
            "source_state": "MISSING",
            "reconciliation_state": None,
            "last_data_at": None,
            "last_error": "adapter_missing:vnda",
        },
        {
            "source_key": "shopify:clinica",
            "source_system": "shopify",
            "source_state": "NOT_CONTRACTED",
            "reconciliation_state": None,
            "last_data_at": None,
            "last_error": "adapter_missing:unknown",
        },
        {
            "source_key": "ga4:341882547",
            "source_system": "ga4",
            "source_state": "READY",
            "reconciliation_state": "OK",
            "last_data_at": "2026-11-29T07:15:00+00:00",
            "last_error": None,
        },
    ]

    def _table(_name: str):
        m = MagicMock()
        for method in ("select", "eq", "in_", "like", "gte", "lte", "order", "limit", "is_"):
            getattr(m, method).return_value = m

        def _exec():
            idx = call_idx[0]
            call_idx[0] += 1
            responses = [
                SimpleNamespace(data=[{"id": "uuid-dipua"}]),
                SimpleNamespace(data=[open_ghost]),
                SimpleNamespace(data=sources),
                SimpleNamespace(data=[]),
                SimpleNamespace(data=[]),
            ]
            return responses[idx] if idx < len(responses) else SimpleNamespace(data=[])

        def _update(payload):
            upd = MagicMock()
            def _eq(_col, val):
                updates.append((val, payload))
                return SimpleNamespace(execute=lambda: SimpleNamespace(data=[]))
            upd.eq.side_effect = _eq
            return upd

        def _insert(payload):
            inserts.append(payload)
            return SimpleNamespace(execute=lambda: SimpleNamespace(data=[{"id": "new"}]))

        m.execute.side_effect = _exec
        m.update.side_effect = _update
        m.insert.side_effect = _insert
        return m

    sb = MagicMock()
    sb.table.side_effect = _table

    with patch("app.database.get_supabase", return_value=sb):
        res = alert_evaluator.evaluate_operational_alerts("dipua")

    assert res["created"] == 0
    assert res["resolved"] == 1
    assert inserts == []
    assert len(updates) == 1
    assert updates[0][0] == "46da735a-a362-4ad1-a2bb-8982172b6497"
    assert updates[0][1]["status"] == "RESOLVED"
    assert updates[0][1]["resolved_at"] is not None


def test_is_non_contracted_source_helper_boundaries():
    assert alert_evaluator._is_non_contracted_source("NOT_CONTRACTED", None) is True
    assert alert_evaluator._is_non_contracted_source("MISSING", "adapter_missing:vnda") is True
    assert alert_evaluator._is_non_contracted_source("MISSING", "adapter_missing:unknown") is True
    assert alert_evaluator._is_non_contracted_source("MISSING", None) is False
    assert alert_evaluator._is_non_contracted_source("ERROR", "http_500") is False
    assert alert_evaluator._is_non_contracted_source("ACCESS_MISSING", "shopify_health:invalid") is False


# ── 3. Budget pacing auto-resolves closed prior months without deleting ───────

class _FakePacingDB:
    def __init__(self, alerts: list[dict], configs: list[dict]):
        self.alerts = [dict(a) for a in alerts]
        self.configs = list(configs)
        self.updates: list[tuple[str, dict]] = []
        self.deletes: list[str] = []

    def table(self, name: str):
        db = self

        class _Q:
            def __init__(self):
                self._filters: list[tuple[str, str, object]] = []
                self._upd: dict | None = None

            def select(self, *_a, **_kw):
                return self

            def eq(self, col, val):
                self._filters.append(("eq", col, val))
                return self

            def in_(self, col, vals):
                self._filters.append(("in", col, set(vals)))
                return self

            def is_(self, col, val):
                self._filters.append(("is", col, val))
                return self

            def gte(self, *_a, **_kw):
                return self

            def lt(self, *_a, **_kw):
                return self

            def limit(self, *_a, **_kw):
                return self

            def update(self, payload):
                self._upd = payload
                return self

            def delete(self):
                db.deletes.append(name)
                return self

            def execute(self):
                if name == "clients":
                    return SimpleNamespace(data=[{"id": "uuid-dipua"}])
                if name == "core_budget_config":
                    return SimpleNamespace(data=db.configs)
                if name == "alerts":
                    if self._upd is not None:
                        target_id = next((v for op, c, v in self._filters if op == "eq" and c == "id"), None)
                        for row in db.alerts:
                            if row["id"] == target_id:
                                row.update(self._upd)
                        db.updates.append((str(target_id), dict(self._upd)))
                        return SimpleNamespace(data=[])
                    rows = []
                    for r in db.alerts:
                        ok = True
                        for op, c, v in self._filters:
                            if op == "eq" and r.get(c) != v:
                                ok = False
                            elif op == "in" and r.get(c) not in v:
                                ok = False
                            elif op == "is" and v == "null" and r.get(c) is not None:
                                ok = False
                        if ok:
                            rows.append(dict(r))
                    return SimpleNamespace(data=rows)
                return SimpleNamespace(data=[])

        return _Q()


def test_budget_pacing_resolves_closed_month_alerts_even_without_current_month_config():
    """Dipua has Oct/2026 OPEN pacing alerts and no Nov/2026 config -> Oct alerts auto-resolve."""
    alerts = [
        {
            "id": "oct-meta-high",
            "client_id": "uuid-dipua",
            "type": "BUDGET_PACING_HIGH",
            "status": "OPEN",
            "resolved_at": None,
            "fingerprint": "BUDGET_PACING_HIGH:uuid-dipua:meta:2026-10",
            "data": {"period_label": "2026-10"},
        },
        {
            "id": "oct-google-over",
            "client_id": "uuid-dipua",
            "type": "PROJECTED_OVERSPEND",
            "status": "OPEN",
            "resolved_at": None,
            "fingerprint": "PROJECTED_OVERSPEND:uuid-dipua:google:2026-10",
            "data": {"period_label": "2026-10"},
        },
        {
            "id": "nov-meta-high",
            "client_id": "uuid-dipua",
            "type": "BUDGET_PACING_HIGH",
            "status": "OPEN",
            "resolved_at": None,
            "fingerprint": "BUDGET_PACING_HIGH:uuid-dipua:meta:2026-11",
            "data": {"period_label": "2026-11"},
        },
    ]
    fake_db = _FakePacingDB(alerts=alerts, configs=[])

    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 29, 14, 0, 0, tzinfo=tz or timezone.utc)

    with (
        patch("app.database.get_supabase", return_value=fake_db),
        patch.object(budget_pacing_evaluator, "datetime", _FixedDatetime),
    ):
        res = budget_pacing_evaluator.evaluate_budget_pacing("dipua")

    assert res["skipped"] == "no_budget_config"
    assert res["resolved"] == 2
    assert fake_db.deletes == []
    by_id = {a["id"]: a for a in fake_db.alerts}
    assert by_id["oct-meta-high"]["status"] == "RESOLVED"
    assert by_id["oct-meta-high"]["resolved_at"] is not None
    assert by_id["oct-google-over"]["status"] == "RESOLVED"
    # Current-month (2026-11) alert is NOT touched by closed-month cleanup
    assert by_id["nov-meta-high"]["status"] == "OPEN"


def test_budget_pacing_resolves_closed_month_alerts_on_day_1_early_month():
    """On Nov 1 (early_month guard), Oct/2026 pacing alerts still auto-resolve immediately."""
    alerts = [
        {
            "id": "oct-1",
            "client_id": "uuid-dipua",
            "type": "BUDGET_PACING_HIGH",
            "status": "OPEN",
            "resolved_at": None,
            "fingerprint": "BUDGET_PACING_HIGH:uuid-dipua:meta:2026-10",
            "data": {},
        },
    ]
    fake_db = _FakePacingDB(alerts=alerts, configs=[])

    class _FixedNov1(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 1, 7, 15, 0, tzinfo=tz or timezone.utc)

    with (
        patch("app.database.get_supabase", return_value=fake_db),
        patch.object(budget_pacing_evaluator, "datetime", _FixedNov1),
    ):
        res = budget_pacing_evaluator.evaluate_budget_pacing("dipua")

    assert res["skipped"] == "early_month"
    assert res["resolved"] == 1
    assert fake_db.alerts[0]["status"] == "RESOLVED"
