from app.core.product_daily_facts import (
    evaluate_op03_page_conversion,
    evaluate_op04_checkout_drop,
    evaluate_op08_weak_feed_title,
)


def test_evaluate_op03_page_conversion_excludes_op01():
    items = [
        {"product_id": "p1", "title": "Bom A", "views": 500, "add_to_carts": 50, "purchases": 10, "revenue": 3000.0},   # 10%
        {"product_id": "p2", "title": "Bom B", "views": 400, "add_to_carts": 40, "purchases": 8, "revenue": 2400.0},    # 10%
        {"product_id": "p3", "title": "Ruim C", "views": 600, "add_to_carts": 12, "purchases": 1, "revenue": 300.0},    # 2% < 5%
        {"product_id": "p4", "title": "Grade Quebrada D", "views": 700, "add_to_carts": 7, "purchases": 0, "revenue": 0.0},  # excluded by OP-01
    ]
    stats = {}
    rows = evaluate_op03_page_conversion(
        "client-uuid",
        items,
        excluded_op01_pids={"p4"},
        stats_out=stats,
    )
    assert len(rows) == 1
    assert rows[0]["rule_code"] == "OP-03"
    assert rows[0]["subject_id"] == "p3"
    assert stats["excluded_op01_count"] == 1


def test_evaluate_op04_checkout_drop_and_incomplete_guard():
    weeks_drop = [
        {"begin_checkout": 100, "purchases": 50, "revenue": 15000.0, "source": "pixel_visitor_cookie_id"},
        {"begin_checkout": 100, "purchases": 52, "revenue": 15600.0, "source": "pixel_visitor_cookie_id"},
        {"begin_checkout": 100, "purchases": 48, "revenue": 14400.0, "source": "pixel_visitor_cookie_id"},
        {"begin_checkout": 100, "purchases": 50, "revenue": 15000.0, "source": "pixel_visitor_cookie_id"},
        {"begin_checkout": 80, "purchases": 20, "revenue": 6000.0, "source": "pixel_visitor_cookie_id"},
    ]
    status_ok = {}
    rows = evaluate_op04_checkout_drop("client-uuid", {"all": weeks_drop}, status_out=status_ok)
    assert len(rows) == 1
    assert status_ok["all"] == "queda_detectada"

    weeks_missing = [
        {"begin_checkout": 100, "purchases": 50, "revenue": 15000.0},
        {"begin_checkout": 100, "purchases": 52, "revenue": 15600.0},
        {"begin_checkout": 100, "purchases": 48, "revenue": 14400.0},
        {"begin_checkout": 100, "purchases": 50, "revenue": 15000.0},
        {"begin_checkout": 80, "purchases": 0, "revenue": 0.0},  # missing purchase event -> incomplete!
    ]
    status_inc = {}
    rows_inc = evaluate_op04_checkout_drop("client-uuid", {"all": weeks_missing}, status_out=status_inc)
    assert len(rows_inc) == 0
    assert status_inc["all"] == "sem dados suficientes"


def test_evaluate_op08_weak_feed_title():
    facts = [
        {"source_product_id": "p1", "ads_impressions": 2000, "ads_clicks": 60, "ads_cost": 100.0, "units_sold": 3, "revenue_v2": 900.0},   # 3.0%
        {"source_product_id": "p2", "ads_impressions": 2000, "ads_clicks": 60, "ads_cost": 100.0, "units_sold": 3, "revenue_v2": 900.0},   # 3.0%
        {"source_product_id": "p3", "ads_impressions": 5000, "ads_clicks": 25, "ads_cost": 80.0, "units_sold": 1, "revenue_v2": 300.0},    # 0.5% < 1.5%
    ]
    rows = evaluate_op08_weak_feed_title("client-uuid", facts, product_titles={"p3": "Tênis Título Fraco"})
    assert len(rows) == 1
    assert rows[0]["rule_code"] == "OP-08"
    assert rows[0]["subject_id"] == "p3"
    assert rows[0]["title"] == "Tênis Título Fraco"
    assert rows[0]["estimated_impact_brl"] is not None
    assert rows[0]["estimated_impact_brl"] > 0
