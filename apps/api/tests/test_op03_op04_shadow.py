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


def test_op05_reallocation_and_stock_cap():
    from app.core.product_daily_facts import evaluate_shadow_rules_from_facts

    parent_facts = [
        # Promoted item: 10,000 clicks, 200 Ads conversions -> 2.0% Ads CVR (even though 1000 units sold total)
        {
            "source_product_id": "promo_1",
            "units_sold": 1000,
            "revenue_v2": 200000.0,
            "ads_cost": 1000.0,
            "ads_clicks": 10000,
            "ads_conversions": 200.0,
            "ads_impressions": 100000,
            "ga4_views": 0,
        },
        # Hidden item A: 10 units, R$ 2,000 rev (ticket R$ 200), R$ 10 cost, 5 clicks (CPC R$ 2.00)
        {
            "source_product_id": "hidden_1",
            "units_sold": 10,
            "revenue_v2": 2000.0,
            "ads_cost": 10.0,
            "ads_clicks": 5,
            "ads_conversions": 0.0,
            "ads_impressions": 100,
            "ga4_views": 0,
        },
        # Hidden item B: 30 units, R$ 6,000 rev, R$ 10 cost, 10 clicks (CPC R$ 1.00 -> more clicks than A!)
        {
            "source_product_id": "hidden_2",
            "units_sold": 30,
            "revenue_v2": 6000.0,
            "ads_cost": 10.0,
            "ads_clicks": 10,
            "ads_conversions": 0.0,
            "ads_impressions": 200,
            "ga4_views": 0,
        },
    ]
    findings = evaluate_shadow_rules_from_facts(
        client_uuid="c1",
        parent_facts_30d=parent_facts,
        variant_facts_30d=[],
        product_titles={"promo_1": "Promo", "hidden_1": "Fresubin 2 Kcal", "hidden_2": "Fresubin Energy"},
    )
    op05 = {f["subject_id"]: f for f in findings if f["rule_code"] == "OP-05"}
    assert len(op05) == 2
    ev1 = op05["hidden_1"]["evidence"]
    ev2 = op05["hidden_2"]["evidence"]
    # Ads CVR is ~2% (200 / 10015), never units_sold / clicks (>10%)
    assert ev1["ads_cvr_pct"] < 5.0
    assert ev1["cvr_source"] == "ads_categoria_conta"
    # Clicks are proportional to demand & CPC (not equal for all)
    assert ev2["capped_clicks"] > ev1["capped_clicks"]
    # Units capped at 1x monthly units sold
    assert op05["hidden_1"]["estimated_impact_brl"] <= 10 * 200.0

    # With stock_by_pid: < 5 units OR < 21d coverage -> restock_only (informative, not OP-05 budget increase)
    # hidden_1 (10 units/30d = 0.333/d): stock=5 -> 15.0d (<21d) -> restock_only; stock=7 -> 21.0d (>=5 and >=21d) -> OP-05
    # hidden_2 (30 units/30d = 1.0/d): stock=1 -> 1.0d -> restock_only
    findings_low_stock = evaluate_shadow_rules_from_facts(
        client_uuid="c1",
        parent_facts_30d=parent_facts,
        variant_facts_30d=[],
        stock_by_pid={"hidden_1": 5, "hidden_2": 1},
    )
    op05_low = {f["subject_id"]: f for f in findings_low_stock if f["rule_code"] == "OP-05"}
    assert op05_low["hidden_1"]["evidence"]["restock_only"] is True
    assert "vende bem e o estoque cobre só" in op05_low["hidden_1"]["evidence"]["recommendation"].lower()
    assert op05_low["hidden_1"]["estimated_impact_brl"] is None
    assert op05_low["hidden_2"]["evidence"]["restock_only"] is True

    findings_ok_stock = evaluate_shadow_rules_from_facts(
        client_uuid="c1",
        parent_facts_30d=parent_facts,
        variant_facts_30d=[],
        stock_by_pid={"hidden_1": 7, "hidden_2": 1},
    )
    op05_ok = {f["subject_id"]: f for f in findings_ok_stock if f["rule_code"] == "OP-05"}
    assert op05_ok["hidden_1"]["evidence"]["restock_only"] is False
    assert op05_ok["hidden_1"]["estimated_impact_brl"] is not None
    assert op05_ok["hidden_2"]["evidence"]["restock_only"] is True


def test_op08_nutrition_vs_apparel_attributes():
    from app.core.product_daily_facts import _missing_title_attributes

    # Nutrition product missing sabor and apresentação, has marca (Fresubin) and peso/volume (500ml)
    miss_nutri = _missing_title_attributes("Fresubin 2 Kcal 500ml", {"brand": "Fresubin"}, vertical="nutrition")
    assert miss_nutri == ["sabor", "apresentação"]

    # Complete nutrition product
    ok_nutri = _missing_title_attributes(
        "Fresubin 2 Kcal Baunilha 200ml Frasco",
        {"brand": "Fresubin"},
        vertical="nutrition",
    )
    assert ok_nutri == []

    # Footwear product uses calcados/roupas attributes
    miss_shoe = _missing_title_attributes("Salomon XT-6 Preto", {"brand": "Salomon"})
    assert "gênero" in miss_shoe
    assert "material" in miss_shoe
    assert "sabor" not in miss_shoe
