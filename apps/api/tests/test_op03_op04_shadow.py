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


def test_evaluate_op03_suspended_when_median_atc_below_half_pct():
    items = [
        {"product_id": "p1", "title": "Item A", "views": 500, "add_to_carts": 1, "purchases": 1, "revenue": 300.0},  # 0.2%
        {"product_id": "p2", "title": "Item B", "views": 600, "add_to_carts": 0, "purchases": 0, "revenue": 0.0},    # 0.0%
    ]
    stats = {}
    rows = evaluate_op03_page_conversion("client-uuid", items, stats_out=stats)
    assert rows == []
    assert stats["suspended_low_atc_signal"] is True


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
        {"source_product_id": "p1", "ads_impressions": 2000, "ads_clicks": 60, "ads_cost": 100.0, "units_sold": 3, "revenue_v2": 900.0, "price": 600.0},
        {"source_product_id": "p2", "ads_impressions": 2000, "ads_clicks": 60, "ads_cost": 100.0, "units_sold": 3, "revenue_v2": 900.0, "price": 600.0},
        {"source_product_id": "p4", "ads_impressions": 2000, "ads_clicks": 60, "ads_cost": 100.0, "units_sold": 3, "revenue_v2": 900.0, "price": 600.0},
        {"source_product_id": "p3", "ads_impressions": 5000, "ads_clicks": 25, "ads_cost": 80.0, "units_sold": 1, "revenue_v2": 300.0, "price": 600.0},
    ]
    meta = {
        pid: {"title": f"Tênis Nike Modelo {pid}", "category": "tenis", "brand": "Nike", "price": 600.0}
        for pid in ("p1", "p2", "p4")
    }
    meta["p3"] = {"title": "Tênis Simples", "category": "tenis", "brand": "Nike", "price": 600.0}
    rows = evaluate_op08_weak_feed_title(
        "client-uuid",
        facts,
        product_titles={"p3": "Tênis Simples"},
        product_meta=meta,
        op06_pids={"p3"},
    )
    assert len(rows) == 1
    assert rows[0]["rule_code"] == "OP-08"
    assert rows[0]["subject_id"] == "p3"
    ev = rows[0]["evidence"]
    assert ev["peer_scope"] == "categoria_faixa_preco"
    assert ev["prioritize_op06"] is True
    assert "marca" in ev["missing_attributes"]
    assert "cor" in ev["missing_attributes"]


def test_command_center_atc_task_and_op04_auto_promotion():
    from app.core.command_center import build_grouped_tasks

    tasks = build_grouped_tasks(
        [],
        tracking_status={
            "ga4_atc_item_missing": True,
            "ga4_atc_median_pct": 0.19,
            "op04_alerts": [
                {
                    "subject_id": "all",
                    "title": "Queda no checkout (all: 8.0% vs 15.0%)",
                    "evidence": {"current_rate_pct": 8.0, "baseline_mean_pct": 15.0, "current_checkouts_7d": 100, "current_purchases_7d": 8},
                }
            ],
        },
        account_meta={"ga4_property_id": "348553567"},
    )
    by_key = {t["group_key"]: t for t in tasks}
    assert "ga4_atc_missing_items" in by_key
    assert by_key["ga4_atc_missing_items"]["title"] == "add_to_cart do GA4 sem dados de produto"
    assert "op04_checkout_drop_all" in by_key
