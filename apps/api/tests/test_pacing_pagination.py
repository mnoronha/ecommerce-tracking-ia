from datetime import datetime, timezone
from types import SimpleNamespace

from tests.test_postgrest_pagination_guard import _FakeSB, _PaginatedTableMock
from app.routers import pacing

def test_pacing_uses_orders_after_first_page(monkeypatch):
    monkeypatch.setattr(_PaginatedTableMock, "gt", _PaginatedTableMock.gte, raising=False)
    rows = [{"total_price": 1, "created_at": datetime.now(timezone.utc).isoformat()}
            for _ in range(1200)]
    sb = _FakeSB({"clients": [{"id": "test-client"}], "orders": rows})
    monkeypatch.setattr(pacing, "get_supabase", lambda: sb)
    assert pacing.get_pacing("test-client")["mtd_orders"] == 1200



