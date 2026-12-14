import pytest

from app.services import reports
from tests.test_postgrest_pagination_guard import _FakeSB, _PaginatedTableMock


@pytest.mark.parametrize("query", [
    "_money", "_revenue_by_channel", "_meta_revenue_from_attributions",
    "_top_products", "_new_vs_returning", "_weekly_funnel", "_top_campaigns_weekly",
])
def test_report_queries_read_second_page(monkeypatch, query):
    monkeypatch.setattr(_PaginatedTableMock, "gt", _PaginatedTableMock.gte, raising=False)
    rows = [
        {"total_price": 1, "created_at": "2026-12-10", "utm_source": "facebook",
         "is_first_purchase": True, "purchase_value": 1, "purchases": 1,
         "visitor_cookie_id": str(i), "event_type": "pageview",
         "order_items": [{"name": "Fixture", "quantity": 1, "line_total": 1}]}
        for i in range(1200)
    ]
    pages = []
    def record_range(builder, start, end):
        pages.append((start, end))
        builder._range = (start, end)
        return builder
    monkeypatch.setattr(_PaginatedTableMock, "range", record_range)
    sb = _FakeSB({table: rows for table in ("orders", "tracking_events", "meta_ad_attributions")})
    getattr(reports, query)(sb, "test-client", "2026-12-08", "2026-12-15")
    assert pages == [(0, 999), (1000, 1999)]



