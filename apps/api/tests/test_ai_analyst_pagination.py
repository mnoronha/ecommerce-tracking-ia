from datetime import datetime, timezone
from types import SimpleNamespace

from tests.test_postgrest_pagination_guard import _FakeSB, _PaginatedTableMock
from app.services import ai_analyst

def test_analyst_collects_every_page_and_cohort_batch(monkeypatch):
    rows = [
        {"total_price": 1, "email_hash": f"synthetic-{i}", "created_at": datetime.now(timezone.utc).isoformat(),
         "event_type": "pageview", "visitor_id": str(i)}
        for i in range(1200)
    ]
    counts = []
    paginate = ai_analyst.paginate_query
    def observe(build):
        result = paginate(build)
        counts.append(len(result))
        return result
    monkeypatch.setattr(ai_analyst, "paginate_query", observe)
    execute = _PaginatedTableMock.execute
    def with_count(self):
        return SimpleNamespace(data=execute(self).data, count=1200)
    monkeypatch.setattr(_PaginatedTableMock, "execute", with_count)
    sb = _FakeSB({table: rows for table in ("orders", "tracking_events", "visitors")})
    def rpc(name, params):
        assert name == "ai_analyst_tracking_summary"
        assert params["p_client_id"] == "test-client"
        return SimpleNamespace(execute=lambda: SimpleNamespace(data={
            "funnel": {"pageviews": 1200, "product_views": 0, "add_to_cart": 0, "checkout": 0, "purchase_visitors": 12},
            "top_products": [{"name": "Fixture", "views": 1100, "cart": 15}],
        }))
    monkeypatch.setattr(sb, "rpc", rpc, raising=False)
    monkeypatch.setattr(ai_analyst, "get_supabase", lambda: sb)
    result = ai_analyst._collect_metrics("test-client")
    assert counts == [1200] * (3 + 3 * (1 + 6))
    assert result["periodo"]["30d"]["pedidos"] == 1200
    assert result["funil_7d"]["pageviews"] == 1200
    assert result["funil_7d"]["purchase_visitors"] == 12
    assert result["funil_7d"]["purchases"] == 1200
    assert result["cohort_retencao"][0]["recompraram_pct"] == 100


    assert result["top_produtos_7d"] == [{"produto": "Fixture", "views": 1100, "carrinho": 15}]
