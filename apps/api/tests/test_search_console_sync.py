"""Isolated tests for Search Console searchAppearance query fix (no network/DB)."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.services import search_console_sync


def test_sync_client_queries_search_appearance_alone(monkeypatch):
    captured_dim_sets: list[list[str]] = []
    upserted_payloads: list[list[dict]] = []

    monkeypatch.setattr(search_console_sync, "_get_token", lambda rt: "tok-test")

    def fake_collect(site_url, token, start, end, dimensions):
        captured_dim_sets.append(list(dimensions))
        if dimensions == ["query", "page"]:
            return [
                {
                    "query": "tenis adidas",
                    "page": "https://lksneakers.com.br/p/1",
                    "impressions": 100,
                    "clicks": 10,
                    "ctr": 0.1,
                    "position": 5.0,
                    "country": None,
                    "device": None,
                    "search_appearance": None,
                }
            ]
        if dimensions == ["searchAppearance"]:
            return [
                {
                    "query": None,
                    "page": None,
                    "impressions": 40,
                    "clicks": 4,
                    "ctr": 0.1,
                    "position": 2.0,
                    "country": None,
                    "device": None,
                    "search_appearance": "MERCHANT_LISTINGS",
                }
            ]
        raise AssertionError(f"Unexpected dimensions combination: {dimensions}")

    def fake_upsert(client_id, target_date, records):
        upserted_payloads.append(records)
        return len(records)

    monkeypatch.setattr(search_console_sync, "_collect_dimension_set", fake_collect)
    monkeypatch.setattr(search_console_sync, "_upsert_performance", fake_upsert)
    monkeypatch.setattr(search_console_sync, "_build_snapshot", lambda cid, d: None)
    monkeypatch.setattr(search_console_sync, "_update_piece_performance", lambda cid, d: None)
    monkeypatch.setattr(search_console_sync, "_identify_opportunities", lambda cid: 0)

    res = search_console_sync.sync_client(
        client_id="client-1",
        pixel_id="lk-sneakers",
        site_url="sc-domain:lksneakers.com.br",
        refresh_token="rt",
        start=date(2026, 12, 8),
        end=date(2026, 12, 8),
    )

    assert captured_dim_sets == [["query", "page"], ["searchAppearance"]]
    assert res["rows_saved"] == 2
    # searchAppearance rows must use non-null empty string sentinels for idempotent upsert
    sa_batch = upserted_payloads[1]
    assert sa_batch[0]["query"] == ""
    assert sa_batch[0]["page"] == ""
    assert sa_batch[0]["search_appearance"] == "MERCHANT_LISTINGS"


def test_build_snapshot_does_not_double_count_search_appearance_rows(monkeypatch):
    perf_rows_today = [
        {"impressions": 100, "clicks": 10, "ctr": 0.1, "position": 5.0, "query": "q1", "page": "https://a/1", "search_appearance": "WEB"},
        {"impressions": 50, "clicks": 5, "ctr": 0.1, "position": 7.0, "query": "q2", "page": "https://a/2", "search_appearance": "WEB"},
        # Aggregate searchAppearance-only rows (must NOT inflate total_impressions / total_clicks)
        {"impressions": 80, "clicks": 8, "ctr": 0.1, "position": 2.0, "query": "", "page": "", "search_appearance": "MERCHANT_LISTINGS"},
        {"impressions": 12, "clicks": 2, "ctr": 0.16, "position": 1.5, "query": "", "page": "", "search_appearance": "AI_OVERVIEW"},
        {"impressions": 7, "clicks": 1, "ctr": 0.14, "position": 1.0, "query": "", "page": "", "search_appearance": "FEATURED_SNIPPET"},
    ]
    saved_snapshots: list[dict] = []

    class FakeQuery:
        def __init__(self, table_name):
            self.table_name = table_name
            self._date = None

        def select(self, *_a, **_kw):
            return self

        def eq(self, col, val):
            if col == "date":
                self._date = val
            return self

        def upsert(self, payload, **_kw):
            if self.table_name == "search_console_daily_snapshots":
                saved_snapshots.append(payload)
            return self

        def execute(self):
            if self.table_name == "search_console_performance" and self._date == "2026-12-08":
                return SimpleNamespace(data=perf_rows_today)
            return SimpleNamespace(data=[])

    fake_sb = MagicMock()
    fake_sb.table.side_effect = lambda name: FakeQuery(name)
    monkeypatch.setattr(search_console_sync, "get_supabase", lambda: fake_sb)

    search_console_sync._build_snapshot("client-1", date(2026, 12, 8))

    assert len(saved_snapshots) == 1
    snap = saved_snapshots[0]
    assert snap["total_impressions"] == 150
    assert snap["total_clicks"] == 15
    assert snap["unique_queries"] == 2
    assert snap["unique_pages"] == 2
    assert snap["ai_overview_appearances"] == 12
    assert snap["ai_overview_clicks"] == 2
    assert snap["featured_snippet_impressions"] == 7
