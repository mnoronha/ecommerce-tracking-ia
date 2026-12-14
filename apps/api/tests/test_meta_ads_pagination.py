from datetime import datetime, timezone
from types import SimpleNamespace

from tests.test_postgrest_pagination_guard import _FakeSB, _PaginatedTableMock
from app.routers import meta_ads

def test_meta_uses_all_order_and_funnel_pages(monkeypatch):
    monkeypatch.setattr(_PaginatedTableMock, "gt", _PaginatedTableMock.gte, raising=False)
    rows = [{"total_price": 1, "utm_campaign": "fixture", "event_type": "pageview"} for _ in range(1200)]
    sb = _FakeSB({"clients": [{"id": "test-client"}], "orders": rows, "tracking_events": rows})
    monkeypatch.setattr(meta_ads, "get_supabase", lambda: sb)
    paginate = meta_ads.paginate_query
    counts = []
    def observe(build):
        result = paginate(build)
        counts.append(len(result))
        return result
    monkeypatch.setattr(meta_ads, "paginate_query", observe)
    meta_ads.get_roas("test-client")
    meta_ads.get_overview("test-client")
    assert counts == [1200, 1200, 1200, 1200]



