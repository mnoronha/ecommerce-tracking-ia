from app.core.product_daily_facts import (
    evaluate_op03_page_conversion,
    evaluate_op04_checkout_drop,
)


def test_evaluate_op03_page_conversion_triggers_below_half_median():
    items = [
        {"product_id": "p1", "title": "Bom A", "views": 500, "add_to_carts": 50, "purchases": 10, "revenue": 3000.0},   # 10%
        {"product_id": "p2", "title": "Bom B", "views": 400, "add_to_carts": 40, "purchases": 8, "revenue": 2400.0},    # 10%
        {"product_id": "p3", "title": "Ruim C", "views": 600, "add_to_carts": 12, "purchases": 1, "revenue": 300.0},    # 2% < 5% (half of 10%)
        {"product_id": "p4", "title": "Pouca view", "views": 150, "add_to_carts": 1, "purchases": 0, "revenue": 0.0},   # < 300 views -> ignored
    ]
    rows = evaluate_op03_page_conversion("client-uuid", items)
    assert len(rows) == 1
    assert rows[0]["rule_code"] == "OP-03"
    assert rows[0]["subject_id"] == "p3"
    assert rows[0]["estimated_impact_brl"] is not None
    assert rows[0]["estimated_impact_brl"] > 0


def test_evaluate_op04_checkout_drop_triggers_below_2_stdev():
    weeks = [
        {"begin_checkout": 100, "purchases": 50, "revenue": 15000.0, "source": "pixel_visitor_cookie_id"},  # 50%
        {"begin_checkout": 100, "purchases": 52, "revenue": 15600.0, "source": "pixel_visitor_cookie_id"},  # 52%
        {"begin_checkout": 100, "purchases": 48, "revenue": 14400.0, "source": "pixel_visitor_cookie_id"},  # 48%
        {"begin_checkout": 100, "purchases": 50, "revenue": 15000.0, "source": "pixel_visitor_cookie_id"},  # 50%
        {"begin_checkout": 80, "purchases": 20, "revenue": 6000.0, "source": "pixel_visitor_cookie_id"},    # 25% << 50% - 2*1.63%
    ]
    rows = evaluate_op04_checkout_drop("client-uuid", {"all": weeks})
    assert len(rows) == 1
    assert rows[0]["rule_code"] == "OP-04"
    assert rows[0]["subject_id"] == "all"
    assert rows[0]["estimated_impact_brl"] == 6000.0
    assert rows[0]["evidence"]["source"] == "pixel_visitor_cookie_id"
