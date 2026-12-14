"""Unit tests for `paginate_query` (>1,000 rows) and static AST guard preventing
new unpaginated PostgREST queries on high-volume tables.
"""

from __future__ import annotations

import ast
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from app.core.collectors.business import collect_business
from app.core.daily_reconciliation import materialize_daily_reconciliation
from app.database import paginate_query
from app.services import ltv_predictor


class _PaginatedTableMock:
    """Simulates Supabase/PostgREST's real 1,000-row default truncation cap."""

    def __init__(self, rows: list[dict], *, captured_upserts: list[dict] | None = None):
        self._rows = list(rows)
        self._captured_upserts = captured_upserts
        self._range: tuple[int, int] | None = None

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def neq(self, *_args, **_kwargs):
        return self

    def gte(self, *_args, **_kwargs):
        return self

    def lte(self, *_args, **_kwargs):
        return self

    def lt(self, *_args, **_kwargs):
        return self

    def in_(self, *_args, **_kwargs):
        return self

    def or_(self, *_args, **_kwargs):
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, n: int):
        self._range = (0, n - 1)
        return self

    def range(self, start: int, end: int):
        self._range = (start, end)
        return self

    def upsert(self, chunk, **_kwargs):
        if self._captured_upserts is not None:
            if isinstance(chunk, list):
                self._captured_upserts.extend(chunk)
            else:
                self._captured_upserts.append(chunk)
        return self

    def execute(self):
        if self._range is None:
            # PostgREST default cap: silently returns at most 1,000 rows!
            return SimpleNamespace(data=self._rows[:1000])
        start, end = self._range
        return SimpleNamespace(data=self._rows[start : end + 1])


class _FakeSB:
    def __init__(self, tables: dict[str, list[dict]]):
        self._tables = tables
        self.upserted: dict[str, list[dict]] = {}

    def table(self, name: str):
        bucket = self.upserted.setdefault(name, [])
        return _PaginatedTableMock(self._tables.get(name, []), captured_upserts=bucket)


def test_ltv_counts_buyers_past_postgrest_cap(monkeypatch):
    rows = [
        {"email": f"synthetic-{i}", "created_at": "2026-11-30T12:00:00+00:00"}
        for i in range(1200)
    ]
    pages = []
    writes = []

    class Orders(_PaginatedTableMock):
        @property
        def not_(self):
            return self

        def is_(self, key, value):
            assert (key, value) == ("email_hash", "null")
            return self

        def order(self, key):
            assert key == "id"
            return self

        def range(self, start, end):
            pages.append((start, end))
            return super().range(start, end)

    class Clients(_PaginatedTableMock):
        def update(self, values):
            writes.append(values)
            return self

    monkeypatch.setattr(
        ltv_predictor, "get_supabase",
        lambda: SimpleNamespace(table=lambda name: Orders(rows) if name == "orders" else Clients([])),
    )
    stats = ltv_predictor.compute_ltv_stats_for_client("test-client")

    assert stats["direct"]["sample_size"] == 1200
    assert pages == [(0, 999), (1000, 1999)]
    assert writes[0]["ltv_stats"] == stats


def test_paginate_query_fetches_all_rows_beyond_1000():
    total = 2350
    all_rows = [{"id": f"row-{i:04d}", "val": i} for i in range(total)]
    sb = _FakeSB({"orders": all_rows})

    # Verify raw unpaginated query would truncate at 1,000
    assert len(sb.table("orders").select("id,val").execute().data) == 1000

    # Verify paginate_query retrieves every single row across 3 pages
    fetched = paginate_query(lambda: sb.table("orders").select("id,val").order("id"))
    assert len(fetched) == total
    assert fetched[0]["id"] == "row-0000"
    assert fetched[-1]["id"] == f"row-{total - 1:04d}"


def test_materialize_daily_reconciliation_handles_over_1000_orders_with_zero_diff():
    # Mirror Enutri's real 30d case: 1,250 paid orders across 2026-11-11..2026-12-10
    orders = []
    expected_total = 0.0
    for i in range(1250):
        day = 11 + (i % 20)  # Nov 11..30
        amt = round(100.0 + (i % 7) * 13.5, 2)
        expected_total += amt
        orders.append({
            "id": f"ord-{i:04d}",
            "total_price": amt + 15.0,
            "subtotal_price": amt,
            "current_subtotal_price": amt,
            "current_total_price": amt + 15.0,
            "total_discounts": 0.0,
            "total_shipping": 15.0,
            "total_tax": 0.0,
            "order_source_name": "web",
            "platform_source": "shopify",
            "financial_status": "paid",
            "paid_at": f"2026-11-{day:02d}T15:00:00+00:00",
            "created_at": f"2026-11-{day:02d}T15:00:00+00:00",
            "cancelled_at": None,
        })

    sb = _FakeSB({
        "clients": [{"id": "enutri-uuid", "google_ads_customer_id": "123", "google_ads_refresh_token": "tok"}],
        "orders": orders,
        "refunds": [],
        "ad_spend": [],
        "webhook_deliveries": [],
    })
    target_dates = [date(2026, 11, d) for d in range(11, 31)]
    res = materialize_daily_reconciliation(
        client_uuid="enutri-uuid",
        client_id="enutri",
        target_dates=target_dates,
        client_timezone="America/Sao_Paulo",
        sb=sb,
    )
    assert res["rows_written"] == 20
    upserted = sb.upserted["core_daily_reconciliation"]
    summed_orders = sum(r["orders_count"] for r in upserted)
    summed_v2 = round(sum(r["net_merchandise_revenue_v2"] for r in upserted), 2)

    assert summed_orders == 1250
    assert summed_v2 == round(expected_total, 2)


def test_collect_business_handles_over_1000_orders_with_zero_diff(monkeypatch):
    orders = []
    expected_total = 0.0
    for i in range(1250):
        day = 11 + (i % 20)
        amt = 250.50
        expected_total += amt
        orders.append({
            "id": f"ord-{i:04d}",
            "total_price": amt + 10.0,
            "subtotal_price": amt,
            "current_subtotal_price": amt,
            "current_total_price": amt + 10.0,
            "total_discounts": 0.0,
            "total_shipping": 10.0,
            "total_tax": 0.0,
            "currency": "BRL",
            "order_source_name": "web",
            "platform_source": "shopify",
            "financial_status": "paid",
            "paid_at": f"2026-11-{day:02d}T15:00:00+00:00",
            "created_at": f"2026-11-{day:02d}T15:00:00+00:00",
            "cancelled_at": None,
        })

    sb = _FakeSB({"orders": orders, "refunds": []})
    monkeypatch.setattr("app.core.collectors.business.get_supabase", lambda: sb)

    col = collect_business(
        client_uuid="enutri-uuid",
        client_id="enutri",
        period_start=date(2026, 11, 11),
        period_end=date(2026, 11, 30),
        client_timezone="America/Sao_Paulo",
    )
    assert col.aggregates["orders_count"] == 1250
    assert round(col.aggregates["revenue_business"], 2) == round(expected_total, 2)


# ── Static AST Guard: Block Any NEW Unpaginated High-Volume PostgREST Query ──

_HIGH_VOLUME_TABLES = frozenset({
    "merchant_product_statuses",
    "merchant_products",
    "merchant_product_issues",
    "merchant_price_benchmarks",
    "events",
    "visitors",
    "tracking_events",
    "tracking_sessions",
    "tracking_identities",
    "attribution_cookies",
    "search_console_performance",
    "meta_ad_attributions",
    "webhook_deliveries",
    "order_attributions",
    "sessions",
    "order_items",
    "ad_campaigns",
    "core_change_log",
    "orders",
    "ad_creatives",
    "cart_events",
    "tracking_order_matches",
    "google_ads_search_terms",
    "meta_ad_window_metrics",
})

_SAFE_PAGINATION_TOKENS = (
    "paginate_query(",
    "_fetch_all_paginated(",
    ".range(",
    ".limit(",
    ".offset(",
    ".single(",
    ".maybe_single(",
    "head=True",
    'count="exact"',
    "count='exact'",
)

# Existing legacy call sites tracked for prioritized cleanup (shrink-only allowlist).
# Any NEW unpaginated query on a high-volume table — or regression in core modules —
# fails CI immediately.
_LEGACY_UNPAGINATED_ALLOWLIST = frozenset({
    ("app/core/tracking_ingestion.py", "_batch_duplicates", "tracking_events"),
    ("app/routers/cogs.py", "coverage_report", "orders"),
    ("app/routers/creatives.py", "list_creatives", "ad_creatives"),
    ("app/routers/creatives.py", "list_creatives", "meta_ad_attributions"),
    ("app/routers/diagnostics.py", "get_diagnostics", "orders"),
    ("app/routers/google_ads_dashboard.py", "google_overview", "order_items"),
    ("app/routers/insights.py", "get_campaign_products", "orders"),
    ("app/routers/journey.py", "_fetch_paid_orders_with_items", "order_items"),
    ("app/routers/journey.py", "_fetch_paid_orders_with_items", "orders"),
    ("app/routers/journey.py", "by_ad", "ad_creatives"),
    ("app/routers/journey.py", "by_declared_source", "orders"),
    ("app/routers/journey.py", "by_meta_attribution", "meta_ad_attributions"),
    ("app/routers/journey.py", "by_meta_attribution", "orders"),
    ("app/routers/pinterest_ads.py", "pinterest_overview", "orders"),
    ("app/routers/shopify_revenue.py", "shopify_revenue", "order_items"),
    ("app/routers/tiktok_ads.py", "tiktok_overview", "orders"),
    ("app/services/ai_analyst.py", "_collect_metrics", "orders"),
    ("app/services/alert_engine.py", "_eval_cpa_over_target", "orders"),
    ("app/services/alert_engine.py", "_eval_high_ticket_anomaly", "orders"),
    ("app/services/alert_engine.py", "_eval_revenue_drop", "orders"),
    ("app/services/alert_engine.py", "_eval_roas_drop_channel", "orders"),
    ("app/services/alert_engine.py", "_eval_utm_null_ratio", "orders"),
    ("app/services/alert_engine.py", "_period_roas", "orders"),
    ("app/services/alert_engine.py", "_q", "orders"),
    ("app/services/alert_engine.py", "_revenue_mtd", "orders"),
    ("app/services/alert_engine.py", "_spend_mtd", "meta_ad_attributions"),
    ("app/services/anomalies.py", "_check_capi_health_one_client", "orders"),
    ("app/services/anomalies.py", "_check_one_client", "orders"),
    ("app/services/attribution_engine.py", "get_summary", "order_attributions"),
    ("app/services/attribution_engine.py", "recompute_for_client", "visitors"),
    ("app/services/capi_retry.py", "retry_failed_capi", "orders"),
    ("app/services/cart_abandonment.py", "_mark_abandoned", "orders"),
    ("app/services/cart_abandonment.py", "_mark_recovered", "orders"),
    ("app/services/creative_intelligence.py", "_fetch_ad_performance", "ad_creatives"),
    ("app/services/creative_intelligence.py", "_fetch_ad_performance", "meta_ad_attributions"),
    ("app/services/health_monitor.py", "_collect_orders_health", "orders"),
    ("app/services/health_monitor.py", "_collect_visitor_coverage", "visitors"),
    ("app/services/meta_attribution_sync.py", "probabilistic_match", "meta_ad_attributions"),
    ("app/services/meta_attribution_sync.py", "probabilistic_match", "orders"),
    ("app/services/profitability.py", "backfill_items_from_events", "order_items"),
    ("app/services/profitability.py", "backfill_items_from_events", "orders"),
    ("app/services/profitability.py", "recompute_all_orders", "order_items"),
    ("app/services/report_builder.py", "_fetch_meta_creatives", "ad_creatives"),
    ("app/services/shopify_sync.py", "_fetch_existing_orders_map", "orders"),
})


def _scan_unpaginated_high_volume_queries(api_root: Path) -> set[tuple[str, str, str]]:
    found: set[tuple[str, str, str]] = set()
    app_dir = api_root / "app"
    for py in sorted(app_dir.rglob("*.py")):
        src = py.read_text(encoding="utf-8")
        lines = src.splitlines()
        tree = ast.parse(src, filename=str(py))
        rel = py.relative_to(api_root).as_posix()
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(func):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "table"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                ):
                    tbl = node.args[0].value
                    if tbl not in _HIGH_VOLUME_TABLES:
                        continue
                    w_start = max(0, node.lineno - 6)
                    w_end = min(len(lines), node.lineno + 18)
                    window = "\n".join(lines[w_start:w_end])
                    after_window = "\n".join(
                        lines[max(0, node.lineno - 1) : min(len(lines), node.lineno + 10)]
                    )
                    if ".select(" not in after_window:
                        continue
                    if any(tok in window for tok in _SAFE_PAGINATION_TOKENS):
                        continue
                    if '.eq("id",' in after_window or ".eq('id'," in after_window:
                        continue
                    found.add((rel, func.name, tbl))
    return found


def test_no_new_unpaginated_high_volume_postgrest_queries():
    api_root = Path(__file__).resolve().parents[1]
    detected = _scan_unpaginated_high_volume_queries(api_root)
    violations = sorted(detected - _LEGACY_UNPAGINATED_ALLOWLIST)
    assert not violations, (
        "New unpaginated PostgREST select(s) detected on high-volume tables! "
        "Wrap with `paginate_query(...)` from `app.database` (or `.limit()` / `.range()`):\n"
        + "\n".join(f"  - {rel} :: {fn} -> {tbl}" for rel, fn, tbl in violations)
    )
