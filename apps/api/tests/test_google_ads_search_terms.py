"""Isolated unit tests for read-only Google Ads Search Terms & PMax Categories collector (PR #115)."""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from app.core.scheduler_setup import build_scheduler
from app.services import google_ads_search_terms as st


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
            return SimpleNamespace(data=[{"id": "expired-1"}])
        return SimpleNamespace(data=[])


class _FakeSupabase:
    def __init__(self, store: dict):
        self.store = store

    def table(self, name: str):
        return _FakeTable(name, self.store)


def test_fetch_search_terms_filters_clicks_or_cost_and_uses_readonly_search_stream():
    posts = []

    def fake_post(url, json=None, headers=None, timeout=None):
        posts.append({"url": url, "json": json, "headers": headers})
        return SimpleNamespace(
            status_code=200,
            json=lambda: [
                {
                    "results": [
                        # Kept: clicks >= 1
                        {
                            "segments": {"date": "2026-12-09"},
                            "campaign": {"id": "1001", "name": "Search Institucional", "advertisingChannelType": "SEARCH"},
                            "adGroup": {"id": "2001"},
                            "searchTermView": {"searchTerm": "tenis nike dunk", "status": "NONE"},
                            "metrics": {"impressions": "120", "clicks": "4", "costMicros": "12500000", "conversions": "1", "conversionsValue": "899.9"},
                        },
                        # Kept: 0 clicks but cost_micros > 0
                        {
                            "segments": {"date": "2026-12-09"},
                            "campaign": {"id": "1001", "name": "Search Institucional", "advertisingChannelType": "SEARCH"},
                            "adGroup": {"id": "2001"},
                            "searchTermView": {"searchTerm": "tenis jordan", "status": "ADDED"},
                            "metrics": {"impressions": "15", "clicks": "0", "costMicros": "500000", "conversions": "0", "conversionsValue": "0"},
                        },
                        # Dropped: 0 clicks AND 0 cost
                        {
                            "segments": {"date": "2026-12-09"},
                            "campaign": {"id": "1001", "name": "Search Institucional", "advertisingChannelType": "SEARCH"},
                            "adGroup": {"id": "2001"},
                            "searchTermView": {"searchTerm": "tenis barato sem clique", "status": "NONE"},
                            "metrics": {"impressions": "50", "clicks": "0", "costMicros": "0", "conversions": "0", "conversionsValue": "0"},
                        },
                    ]
                }
            ],
            text="",
        )

    with patch.object(st, "_get_token_for_client", return_value="GOOGLE_ACCESS_TOKEN"), \
         patch.object(st.httpx, "post", side_effect=fake_post), \
         patch.object(st.settings, "GOOGLE_ADS_DEVELOPER_TOKEN", "DEV_TOK"):
        rows = st.fetch_search_terms_for_client(
            client_uuid="00000000-0000-0000-0000-000000000001",
            customer_id="123-456-7890",
            refresh_token="REF_TOK",
            start_date=date(2026, 12, 8),
            end_date=date(2026, 12, 10),
            login_customer_id="999-888-7777",
        )

    assert len(posts) == 1
    assert posts[0]["url"].endswith("/customers/1234567890/googleAds:searchStream")
    assert "mutate" not in posts[0]["url"].lower()
    # GAQL must NOT contain OR in WHERE clause
    assert " OR " not in posts[0]["json"]["query"].upper()
    assert posts[0]["headers"]["Authorization"] == "Bearer GOOGLE_ACCESS_TOKEN"
    assert posts[0]["headers"]["login-customer-id"] == "9998887777"

    assert len(rows) == 2
    by_term = {r["search_term"]: r for r in rows}
    assert "tenis barato sem clique" not in by_term
    assert by_term["tenis nike dunk"]["source_type"] == "search_term_view"
    assert by_term["tenis nike dunk"]["cost"] == 12.50
    assert by_term["tenis nike dunk"]["clicks"] == 4
    assert by_term["tenis jordan"]["cost"] == 0.50


def test_fetch_pmax_categories_sets_cost_none_and_queries_per_campaign():
    posts = []

    def fake_post(url, json=None, headers=None, timeout=None):
        posts.append({"url": url, "query": json["query"]})
        if "FROM campaign " in json["query"]:
            return SimpleNamespace(
                status_code=200,
                json=lambda: [{"results": [{"campaign": {"id": "777001", "name": "PMax Calçados"}}]}],
                text="",
            )
        return SimpleNamespace(
            status_code=200,
            json=lambda: [
                {
                    "results": [
                        {
                            "campaignSearchTermInsight": {"campaignId": "777001", "categoryLabel": "air force 1"},
                            "metrics": {"impressions": "3200", "clicks": "180", "conversions": "7.5", "conversionsValue": "5400.0"},
                        }
                    ]
                }
            ],
            text="",
        )

    with patch.object(st, "_get_token_for_client", return_value="GOOGLE_ACCESS_TOKEN"), \
         patch.object(st.httpx, "post", side_effect=fake_post), \
         patch.object(st.settings, "GOOGLE_ADS_DEVELOPER_TOKEN", "DEV_TOK"):
        rows = st.fetch_pmax_categories_for_client(
            client_uuid="00000000-0000-0000-0000-000000000001",
            customer_id="123-456-7890",
            refresh_token="REF_TOK",
            window_start=date(2026, 11, 11),
            window_end=date(2026, 12, 10),
        )

    assert len(posts) == 2
    assert all(p["url"].endswith("/googleAds:searchStream") for p in posts)
    assert "campaign_search_term_insight.campaign_id = 777001" in posts[1]["query"]
    assert len(rows) == 1
    row = rows[0]
    assert row["source_type"] == "pmax_category"
    assert row["campaign_id"] == "777001"
    assert row["campaign_name"] == "PMax Calçados"
    assert row["ad_group_id"] == ""
    assert row["channel_type"] == "PERFORMANCE_MAX"
    assert row["search_term"] == "air force 1"
    assert row["cost"] is None  # NEVER fabricate 0 for PMax categories
    assert row["clicks"] == 180
    assert row["conversions"] == 7.5


def test_cron_runners_retention_and_scheduler_registration():
    store = {
        "clients": [
            {
                "id": "00000000-0000-0000-0000-000000000001",
                "pixel_id": "lk-sneakers",
                "google_ads_customer_id": "123-456-7890",
                "google_ads_refresh_token": "enc:v1:dummy",
                "google_ads_login_customer_id": "999-888-7777",
            }
        ]
    }
    sample_row = {
        "client_id": "00000000-0000-0000-0000-000000000001",
        "source_type": "search_term_view",
        "campaign_id": "1001",
        "campaign_name": "Search",
        "ad_group_id": "2001",
        "channel_type": "SEARCH",
        "search_term": "nike dunk",
        "term_status": "NONE",
        "window_start": "2026-12-10",
        "window_end": "2026-12-10",
        "impressions": 100,
        "clicks": 5,
        "cost": 10.0,
        "conversions": 1.0,
        "conversions_value": 500.0,
        "synced_at": "now()",
    }

    with patch.object(st, "get_supabase", return_value=_FakeSupabase(store)), \
         patch.object(st.crypto, "decrypt_client_secrets", side_effect=lambda c: c), \
         patch.object(st, "fetch_search_terms_for_client", return_value=[sample_row]):
        res_daily = st.run_daily_search_terms_all_clients(lookback_days=3)

    assert res_daily["clients"] == 1
    assert res_daily["rows"] == 1
    assert res_daily["errors"] == 0
    assert store["upserts"][0]["table"] == "google_ads_search_terms"
    assert store["upserts"][0]["on_conflict"] == st._UPSERT_CONFLICT

    with patch.object(st, "get_supabase", return_value=_FakeSupabase(store)):
        purge_res = st.purge_old_search_terms(retention_days=90)

    expected_cutoff = (datetime.now(timezone.utc).date() - timedelta(days=90)).isoformat()
    assert purge_res["cutoff_date"] == expected_cutoff
    assert purge_res["rows"] == 1
    assert store["deletes"][0] == {
        "table": "google_ads_search_terms",
        "lt": ("window_end", expected_cutoff),
    }

    scheduler, _ = build_scheduler()
    job_ids = {j.id for j in scheduler.get_jobs()}
    assert "google_ads_search_terms_daily" in job_ids
    assert "google_ads_pmax_search_categories" in job_ids
    assert "google_ads_search_terms_retention" in job_ids
