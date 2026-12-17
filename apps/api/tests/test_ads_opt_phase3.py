from __future__ import annotations

from types import SimpleNamespace

from app.core.ads_optimizations import (
    filter_google_recommendations_phase3,
    promote_phase3_to_action_queue,
)
from app.core.command_center import build_grouped_tasks, normalize_action_queue_item


def test_filter_google_recommendations_discards_budget_and_bidding_bloat():
    raw = [
        {"resource_name": "r/1", "type": "CAMPAIGN_BUDGET", "campaign": "c/1", "dismissed": False},
        {"resource_name": "r/2", "type": "USE_BROAD_MATCH_KEYWORD", "campaign": "c/1", "dismissed": False},
        {"resource_name": "r/3", "type": "TARGET_ROAS_OPT_IN", "campaign": "c/1", "dismissed": False},
        {"resource_name": "r/4", "type": "SITELINK_ASSET", "campaign": "c/1", "dismissed": False},
        {"resource_name": "r/5", "type": "SHOPPING_ADD_GTIN", "campaign": "c/2", "dismissed": False},
        {"resource_name": "r/6", "type": "RESPONSIVE_SEARCH_AD_IMPROVE_AD_STRENGTH", "campaign": "c/1", "dismissed": True},
    ]
    res = filter_google_recommendations_phase3(raw)
    assert res["ads_write"] is False
    assert res["kept_count"] == 2
    assert res["discarded_count"] == 3
    assert [x["type"] for x in res["kept"]] == ["SITELINK_ASSET", "SHOPPING_ADD_GTIN"]


def test_promote_phase3_and_group_in_command_center():
    store: list[dict] = []

    class _FakeTbl:
        def __init__(self):
            self._upsert = None
        def select(self, *_a, **_k): return self
        def eq(self, *_a, **_k): return self
        def limit(self, *_a, **_k): return self
        def upsert(self, rows, **_k):
            self._upsert = rows
            return self
        def execute(self):
            if self._upsert is not None:
                store.clear()
                store.extend(self._upsert)
                return SimpleNamespace(data=self._upsert)
            return SimpleNamespace(data=[])

    class _FakeSB:
        def table(self, _name):
            return _FakeTbl()

    p3 = filter_google_recommendations_phase3([
        {"resource_name": "r/1", "type": "CAMPAIGN_BUDGET", "campaign": "c/1", "dismissed": False},
        {"resource_name": "r/4", "type": "SITELINK_ASSET", "campaign": "c/1", "dismissed": False},
    ])
    prom = promote_phase3_to_action_queue("uuid-lk", "lk-sneakers", p3, sb=_FakeSB())
    assert prom["promoted_count"] == 1

    norm = normalize_action_queue_item(store[0])
    assert norm["rules"] == ["ADS_GOOGLE_RECOMMENDATION"]
    tasks = build_grouped_tasks([norm])
    rec_tasks = [t for t in tasks if t["group_key"] == "ads_opt_google_recommendations"]
    other_tasks = [t for t in tasks if t["group_key"] == "other_adjustments"]
    assert len(rec_tasks) == 1
    assert other_tasks == []
