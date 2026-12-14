from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.services import alert_engine

NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)


@pytest.mark.parametrize(("function", "args", "queries"), [
    ("_spend_mtd", ("test-client", "meta_ads"), 1),
    ("_revenue_mtd", ("test-client",), 1),
    ("_eval_cpa_over_target", ({}, {"id": "test-client"}), 2),
    ("_eval_revenue_drop", ({}, {"id": "test-client"}), 2),
    ("_eval_google_conversion_drop", ({}, {"id": "test-client"}), 1),
    ("_eval_high_ticket_anomaly", ({}, {"id": "test-client"}), 2),
    ("_eval_roas_drop_channel", ({}, {"id": "test-client"}), 2),
    ("_eval_utm_null_ratio", ({}, {"id": "test-client"}), 1),
    ("_eval_nonpaid_spike", ({}, {"id": "test-client"}), 1),
])
def test_alert_queries_fetch_past_postgrest_cap(monkeypatch, function, args, queries):
    pages = []
    records = [
        {"id": str(i), "total_price": 100, "spend": 100, "utm_source": "facebook",
         "created_at": NOW.isoformat(), "financial_status": "paid"}
        for i in range(1200)
    ]

    class Query:
        def __init__(self, table):
            self.table = table
            self.window = (0, 999)

        def select(self, *_args, **_kwargs):
            return self

        eq = gt = gte = lt = lte = limit = select

        def order(self, key):
            assert key == "id"
            return self

        def range(self, start, end):
            self.window = (start, end)
            pages.append(self.window)
            return self

        def execute(self):
            start, end = self.window
            rows = [{"cpa_target": 1}] if self.table == "goals" else records
            return SimpleNamespace(data=rows[start:end + 1], count=len(rows))

    monkeypatch.setattr(alert_engine, "get_supabase", lambda: SimpleNamespace(table=Query))
    monkeypatch.setattr(alert_engine, "_now", lambda: NOW)

    result = getattr(alert_engine, function)(*args)

    assert pages == [(0, 999), (1000, 1999)] * queries
    if function in ("_spend_mtd", "_revenue_mtd"):
        assert result == 120000
