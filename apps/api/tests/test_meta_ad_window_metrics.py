"""Isolated unit tests for Meta Ads daily reach/frequency/ctr + 7d/30d window metrics (PR #114)."""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.core.scheduler_setup import build_scheduler
from app.services import creative_sync, meta_attribution_sync


class _FakeTable:
    def __init__(self, name: str, store: dict):
        self.name = name
        self.store = store
        self._op = None
        self._payload = None
        self._on_conflict = None
        self._lt_filter = None

    def select(self, *_args, **_kwargs):
        self._op = "select"
        return self

    def eq(self, *_args, **_kwargs):
        return self

    @property
    def not_(self):
        return self

    def is_(self, *_args, **_kwargs):
        return self

    def upsert(self, payload, on_conflict=None):
        self._op = "upsert"
        self._payload = payload
        self._on_conflict = on_conflict
        return self

    def delete(self):
        self._op = "delete"
        return self

    def lt(self, col, val):
        self._lt_filter = (col, val)
        return self

    def execute(self):
        if self._op == "select" and self.name == "clients":
            return SimpleNamespace(data=self.store.get("clients", []))
        if self._op == "upsert":
            self.store.setdefault("upserts", []).append(
                {"table": self.name, "on_conflict": self._on_conflict, "rows": list(self._payload)}
            )
            return SimpleNamespace(data=self._payload)
        if self._op == "delete":
            self.store.setdefault("deletes", []).append(
                {"table": self.name, "lt": self._lt_filter}
            )
            return SimpleNamespace(data=self.store.get("deleted_rows", [{"id": "old-1"}]))
        return SimpleNamespace(data=[])


class _FakeSupabase:
    def __init__(self, store: dict):
        self.store = store

    def table(self, name: str):
        return _FakeTable(name, self.store)


def test_daily_and_window_fetches_use_bearer_header_never_query_token():
    captured_calls = []

    def fake_get(url, params=None, headers=None, timeout=None):
        captured_calls.append({"url": url, "params": params, "headers": headers})
        # Simulate Meta paging.next leaking access_token in URL on first daily call only
        if len(captured_calls) == 1:
            return SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "data": [{
                        "date_start": "2026-12-10",
                        "ad_id": "111",
                        "impressions": "1000",
                        "reach": "800",
                        "frequency": "1.25",
                        "clicks": "40",
                        "ctr": "4.0",
                        "spend": "50.00",
                    }],
                    "paging": {
                        "next": "https://graph.facebook.com/v22.0/act_123/insights?after=abc&access_token=LEAKED_TOKEN"
                    },
                },
                text="",
            )
        return SimpleNamespace(status_code=200, json=lambda: {"data": []}, text="")

    with patch.object(meta_attribution_sync.httpx, "get", side_effect=fake_get):
        rows = meta_attribution_sync._fetch_daily_ad_insights("act_123", "SECRET_META_TOKEN", days=7)

    assert len(rows) == 1
    assert len(captured_calls) == 2
    # First call: fields include reach, frequency, ctr; token ONLY in Authorization header
    first = captured_calls[0]
    assert "reach" in first["params"]["fields"]
    assert "frequency" in first["params"]["fields"]
    assert "ctr" in first["params"]["fields"]
    assert "access_token" not in first["params"]
    assert "SECRET_META_TOKEN" not in first["url"]
    assert first["headers"] == {"Authorization": "Bearer SECRET_META_TOKEN"}

    # Second (paginated) call: access_token stripped from paging.next URL, header preserved
    second = captured_calls[1]
    assert "access_token" not in second["url"]
    assert "LEAKED_TOKEN" not in second["url"]
    assert "after=abc" in second["url"]
    assert second["headers"] == {"Authorization": "Bearer SECRET_META_TOKEN"}


def test_creative_sync_uses_bearer_header_never_query_token():
    captured_calls = []

    def fake_get(url, params=None, headers=None, timeout=None):
        captured_calls.append({"url": url, "params": params, "headers": headers})
        return SimpleNamespace(status_code=200, json=lambda: {"data": []}, text="")

    with patch.object(creative_sync.httpx, "get", side_effect=fake_get):
        creative_sync._fetch_ads_with_creatives("act_999", "SECRET_CREATIVE_TOKEN")

    assert len(captured_calls) == 1
    assert "access_token" not in (captured_calls[0]["params"] or {})
    assert "SECRET_CREATIVE_TOKEN" not in captured_calls[0]["url"]
    assert captured_calls[0]["headers"] == {"Authorization": "Bearer SECRET_CREATIVE_TOKEN"}


def test_sync_window_metrics_makes_two_calls_per_client_and_is_idempotent():
    calls = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        preset = (params or {}).get("date_preset")
        if preset == "last_7d":
            data = [{
                "ad_id": "ad-1",
                "ad_name": "Criativo A",
                "adset_id": "as-1",
                "adset_name": "Publico 1",
                "campaign_id": "camp-1",
                "campaign_name": "Campanha 1",
                "impressions": "4500",
                "reach": "3000",
                "frequency": "1.5",
                "clicks": "120",
                "ctr": "2.6667",
                "spend": "210.50",
            }]
        else:
            data = [{
                "ad_id": "ad-1",
                "ad_name": "Criativo A",
                "adset_id": "as-1",
                "adset_name": "Publico 1",
                "campaign_id": "camp-1",
                "campaign_name": "Campanha 1",
                "impressions": "18000",
                "reach": "7200",
                "frequency": "2.5",
                "clicks": "410",
                "ctr": "2.2778",
                "spend": "890.00",
            }]
        return SimpleNamespace(status_code=200, json=lambda: {"data": data}, text="")

    store = {}
    with patch.object(meta_attribution_sync.httpx, "get", side_effect=fake_get), \
         patch.object(meta_attribution_sync, "get_supabase", return_value=_FakeSupabase(store)):
        res = meta_attribution_sync.sync_window_metrics_for_client(
            client_uuid="00000000-0000-0000-0000-000000000001",
            account_id="act_555",
            access_token="TOKEN_XYZ",
            snapshot_date=date(2026, 12, 11),
        )

    assert len(calls) == 2
    assert [c["params"]["date_preset"] for c in calls] == ["last_7d", "last_30d"]
    assert all("time_increment" not in c["params"] for c in calls)
    assert all("access_token" not in c["params"] for c in calls)
    assert all(c["headers"] == {"Authorization": "Bearer TOKEN_XYZ"} for c in calls)

    assert res["synced"] == 2
    assert res["rows_7d"] == 1
    assert res["rows_30d"] == 1
    assert res["errors"] == 0

    upsert_call = store["upserts"][0]
    assert upsert_call["table"] == "meta_ad_window_metrics"
    assert upsert_call["on_conflict"] == "client_id,snapshot_date,window_days,ad_id"
    by_win = {r["window_days"]: r for r in upsert_call["rows"]}
    assert by_win[7]["reach"] == 3000
    assert by_win[7]["frequency"] == 1.5
    assert by_win[30]["reach"] == 7200
    assert by_win[30]["frequency"] == 2.5


def test_nightly_sync_and_90d_retention_and_scheduler_registration():
    store = {
        "clients": [
            {
                "id": "00000000-0000-0000-0000-000000000001",
                "pixel_id": "lk-sneakers",
                "meta_ad_account_id": "act_123",
                "meta_access_token": "enc:v1:dummy",
            }
        ]
    }
    with patch.object(meta_attribution_sync, "get_supabase", return_value=_FakeSupabase(store)), \
         patch.object(meta_attribution_sync.crypto, "decrypt_secret", return_value="RAW_TOKEN"), \
         patch.object(meta_attribution_sync, "sync_for_client", return_value={"synced": 10}) as m_daily, \
         patch.object(meta_attribution_sync, "sync_window_metrics_for_client", return_value={"synced": 4, "errors": 0}) as m_win:
        summary = meta_attribution_sync.run_nightly_sync_with_windows()

    assert summary == {"clients": 1, "rows": 14, "daily_rows": 10, "window_rows": 4, "errors": 0}
    m_daily.assert_called_once()
    m_win.assert_called_once()

    # Retention 90d cutoff check
    with patch.object(meta_attribution_sync, "get_supabase", return_value=_FakeSupabase(store)):
        purge_res = meta_attribution_sync.purge_old_window_metrics(retention_days=90)

    expected_cutoff = (datetime.now(timezone.utc).date() - timedelta(days=90)).isoformat()
    assert purge_res["cutoff_date"] == expected_cutoff
    assert purge_res["rows"] == 1
    assert store["deletes"][0] == {
        "table": "meta_ad_window_metrics",
        "lt": ("snapshot_date", expected_cutoff),
    }

    # Scheduler registers nightly, daily, and retention jobs
    scheduler, _ = build_scheduler()
    job_ids = {j.id for j in scheduler.get_jobs()}
    assert "meta_attribution_sync_night" in job_ids
    assert "meta_attribution_sync" in job_ids
    assert "meta_ad_window_metrics_retention" in job_ids
