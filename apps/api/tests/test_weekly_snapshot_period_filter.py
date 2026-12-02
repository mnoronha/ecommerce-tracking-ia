"""
Isolated unit tests for weekly_review._load_snapshot period_start filtering.

Regression guard for the 1-day vs 7-day snapshot bug:
core_pipeline_daily writes a 7-day snapshot (period_end - 6d .. period_end) and
a few seconds later writes a 1-day snapshot (period_end .. period_end) with a
newer computed_at. _load_snapshot MUST always filter by period_start so it
never selects the 1-day snapshot in place of the 7-day weekly window.
"""
from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

from app.core.weekly_review import _load_snapshot, build_weekly_review_contract


class _FakeSnapshotsQuery:
    """In-memory PostgREST query simulator for core_metric_snapshots."""

    def __init__(self, rows: list[dict]):
        self._rows = list(rows)
        self.eq_filters: dict[str, str] = {}
        self._order_col: str | None = None
        self._order_desc: bool = False
        self._limit: int | None = None

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, col: str, val: str):
        self.eq_filters[col] = val
        return self

    def order(self, col: str, desc: bool = False):
        self._order_col = col
        self._order_desc = desc
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def execute(self):
        matched = [
            r for r in self._rows
            if all(str(r.get(k)) == str(v) for k, v in self.eq_filters.items())
        ]
        if self._order_col:
            matched.sort(key=lambda r: r.get(self._order_col) or "", reverse=self._order_desc)
        if self._limit is not None:
            matched = matched[: self._limit]
        res = MagicMock()
        res.data = matched
        return res


class _FakeSupabase:
    def __init__(self, rows: list[dict]):
        self._rows = rows
        self.queries: list[_FakeSnapshotsQuery] = []

    def table(self, name: str):
        assert name == "core_metric_snapshots"
        q = _FakeSnapshotsQuery(self._rows)
        self.queries.append(q)
        return q


def _sample_rows() -> list[dict]:
    """Mirrors production 2026-11-30 07:16 UTC: 1-day snapshot is 6s newer than 7-day."""
    return [
        {
            "id": "snap-7d-w48",
            "client_id": "dipua",
            "period_start": "2026-11-23",
            "period_end": "2026-11-29",
            "computed_at": "2026-11-30T07:16:07+00:00",
            "metrics": [{"metric_key": "meta_spend", "value": 13791.02}],
            "health": {"meta_ads": "READY"},
        },
        {
            "id": "snap-1d-nov29",
            "client_id": "dipua",
            "period_start": "2026-11-29",
            "period_end": "2026-11-29",
            "computed_at": "2026-11-30T07:16:13+00:00",
            "metrics": [{"metric_key": "meta_spend", "value": 3743.61}],
            "health": {"meta_ads": "READY"},
        },
    ]


class TestWeeklyLoadSnapshotPeriodFilter:
    def test_selects_7d_snapshot_even_when_1d_snapshot_is_newer(self):
        sb = _FakeSupabase(_sample_rows())
        snap = _load_snapshot(sb, "dipua", date(2026, 11, 29), period_start=date(2026, 11, 23))

        assert snap is not None
        assert snap["id"] == "snap-7d-w48"
        assert snap["period_start"] == "2026-11-23"
        assert sb.queries[0].eq_filters == {
            "client_id": "dipua",
            "period_start": "2026-11-23",
            "period_end": "2026-11-29",
        }

    def test_default_period_start_derives_7d_window_and_never_returns_1d(self):
        sb = _FakeSupabase(_sample_rows())
        # Legacy 3-argument call must still enforce period_end - 6 days
        snap = _load_snapshot(sb, "dipua", date(2026, 11, 29))

        assert snap is not None
        assert snap["id"] == "snap-7d-w48"
        assert sb.queries[0].eq_filters["period_start"] == "2026-11-23"

    def test_returns_none_when_only_1d_snapshot_exists(self):
        only_1d = [r for r in _sample_rows() if r["id"] == "snap-1d-nov29"]
        sb = _FakeSupabase(only_1d)

        snap = _load_snapshot(sb, "dipua", date(2026, 11, 29), period_start=date(2026, 11, 23))
        assert snap is None

    def test_build_weekly_review_passes_exact_period_start_for_current_and_prior(self):
        seen_calls: list[tuple[str, date, date | None]] = []

        def fake_load(sb, client_id, period_end, period_start=None):
            seen_calls.append((client_id, period_end, period_start))
            return None

        with (
            patch("app.core.weekly_review._get_db", return_value=MagicMock()),
            patch(
                "app.core.weekly_review._load_client",
                return_value={"id": "uuid-dipua", "client_id": "dipua", "name": "Dipua", "business_model": "ecommerce"},
            ),
            patch("app.core.weekly_review._load_snapshot", side_effect=fake_load),
            patch("app.core.weekly_review._load_target_truth", return_value={}),
            patch("app.core.weekly_review._load_active_alerts", return_value=[]),
            patch("app.core.actions_loader.load_executed_actions", return_value=[]),
            patch("app.core.actions_loader.load_open_recommendations", return_value=[]),
            patch("app.core.actions_loader.load_manual_changes", return_value=[]),
        ):
            build_weekly_review_contract("dipua", date(2026, 11, 23), date(2026, 11, 29))

        assert seen_calls == [
            ("dipua", date(2026, 11, 29), date(2026, 11, 23)),
            ("dipua", date(2026, 11, 22), date(2026, 11, 16)),
        ]
