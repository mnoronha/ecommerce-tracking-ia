"""Isolated unit tests for internal Command Center (flag-gated, agency-only, impact sorting)."""

import importlib
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.core.command_center import (
    is_command_center_enabled,
    load_command_center_view,
    normalize_action_queue_item,
    sort_action_queue,
    update_action_queue_state,
)


def test_command_center_flag_defaults_off_and_blocks_portal():
    v1_router = importlib.import_module("app.agency_api.v1.router")
    assert is_command_center_enabled(None) is False
    assert is_command_center_enabled({}) is False
    assert is_command_center_enabled({"command_center_enabled": False}) is False
    assert is_command_center_enabled({"command_center_enabled": True}) is True

    portal_auth = SimpleNamespace(scope="client_viewer", client_ids=["lk-sneakers"])
    with pytest.raises(HTTPException) as exc_portal:
        v1_router.get_client_command_center("lk-sneakers", days=30, _auth=portal_auth)
    assert exc_portal.value.status_code == 403
    assert exc_portal.value.detail == "command_center_agency_only"

    agency_auth = SimpleNamespace(scope="platform_web", client_ids=None)
    with patch.object(v1_router, "_load_client_meta", return_value={"id": "uuid-lk", "client_id": "lk-sneakers"}), \
         patch.object(v1_router, "_load_latest_client_truth", return_value={"command_center_enabled": False}):
        with pytest.raises(HTTPException) as exc_off:
            v1_router.get_client_command_center("lk-sneakers", days=30, _auth=agency_auth)
        assert exc_off.value.status_code == 403
        assert exc_off.value.detail == "command_center_disabled"


def test_action_queue_normalization_and_impact_sorting():
    rows = [
        {
            "action_key": "presence_finding:1",
            "subject_type": "presence_finding",
            "subject_id": "1",
            "state": "PENDING_REVIEW",
            "evidence": {"severity": "CRITICAL", "summary": "Merchant feed errors", "regulatory_review": False},
        },
        {
            "action_key": "shopify_product:10",
            "subject_type": "shopify_product",
            "subject_id": "10",
            "state": "PENDING_REVIEW",
            "evidence": {"rules": {"OP-01": {"produto": "Tênis A", "estimativa_mensal": 95.0}}},
        },
        {
            "action_key": "shopify_product:20",
            "subject_type": "shopify_product",
            "subject_id": "20",
            "state": "PENDING_REVIEW",
            "evidence": {
                "rules": {
                    "OP-01": {"produto": "Tênis B", "estimativa_mensal": 91.7},
                    "OP-02": {"product_title": "Tênis B", "estimated_impact_brl": 174.18},
                }
            },
        },
        {
            "action_key": "shopify_product:30",
            "subject_type": "shopify_product",
            "subject_id": "30",
            "state": "DONE",
            "evidence": {"rules": {"OP-02": {"product_title": "Tênis Done", "estimated_impact_brl": 999.0}}},
        },
    ]

    ordered = sort_action_queue([normalize_action_queue_item(r) for r in rows])
    assert [it["action_key"] for it in ordered] == [
        "shopify_product:20",   # PENDING_REVIEW, R$ 265.88 (OP-01 + OP-02)
        "shopify_product:10",   # PENDING_REVIEW, R$ 95.00 (OP-01)
        "presence_finding:1",   # PENDING_REVIEW, qualitative CRITICAL
        "shopify_product:30",   # DONE goes after active items
    ]
    assert ordered[0]["rules"] == ["OP-01", "OP-02"]
    assert ordered[0]["impact_brl"] == 265.88


def test_load_command_center_view_and_state_transition():
    sources = [
        {"source_system": "shopify", "health_state": "HEALTHY", "source_state": "READY"},
        {"source_system": "ga4", "health_state": "HEALTHY", "source_state": "READY"},
    ]
    recon = [
        {
            "date": "2026-12-14",
            "channel_scope": "online",
            "orders_count": 20,
            "net_merchandise_revenue_v2": 10000.0,
            "legacy_revenue_v1": 10500.0,
            "ad_spend_total": 1000.0,
            "ga4_purchases": 18,
            "pixel_purchase_events": 19,
            "ga4_dispatch_sent": 18,
            "ga4_dispatch_failed": 0,
            "webhooks_received": 40,
            "webhooks_rejected": 0,
            "notes": {"mer_scope_note": "pos"},
        },
        {
            "date": "2026-12-14",
            "channel_scope": "all",
            "orders_count": 30,
            "net_merchandise_revenue_v2": 18000.0,
            "legacy_revenue_v1": 18500.0,
            "ad_spend_total": 1000.0,
            "notes": {},
        },
    ]
    queue = [
        {
            "action_key": "shopify_product:1",
            "subject_type": "shopify_product",
            "subject_id": "1",
            "state": "PENDING_REVIEW",
            "evidence": {"rules": {"OP-02": {"product_title": "Sneaker X", "estimated_impact_brl": 400.0}}},
        }
    ]

    with patch(
        "app.core.command_center.paginate_query",
        side_effect=[sources, recon, [], [], queue],
    ):
        view = load_command_center_view("lk-uuid", "lk-sneakers", days=30, sb=object())

    assert view["revenue_and_mer"]["online"]["net_merchandise_revenue_v2"] == 10000.0
    assert view["revenue_and_mer"]["online"]["mer_v2"] == 10.0
    assert view["revenue_and_mer"]["total"]["net_merchandise_revenue_v2"] == 18000.0
    assert view["revenue_and_mer"]["total"]["mer_v2"] == 18.0
    assert view["data_health"]["overall_status"] == "HEALTHY"
    assert view["tracking_status"]["status"] == "HEALTHY"
    assert view["tracking_status"]["capture_rate_7d"] == 0.9
    assert view["action_queue_summary"]["total_pending_impact_brl"] == 400.0

    with pytest.raises(ValueError):
        update_action_queue_state("lk-uuid", "shopify_product:1", "INVALID", sb=object())


def test_impact_bands_and_grouped_tasks_exclude_op01_op02_from_pmax():
    from app.core.command_center import _assign_impact_band, build_grouped_tasks

    rev_rank = {"p-salomon": 1, "p-onitsuka": 5, "p-samba": 25, "p-low": 150}
    rev_share = {"p-salomon": 6.2, "p-onitsuka": 3.5, "p-samba": 1.4, "p-low": 0.2}

    q = [
        _assign_impact_band(
            {"action_key": "shopify_product:p-salomon", "subject_type": "shopify_product", "subject_id": "p-salomon", "state": "PENDING_REVIEW", "rules": ["OP-05"], "title": "Tênis Salomon XT-6 Gore-Tex"},
            rev_rank,
            rev_share,
        ),
        _assign_impact_band(
            {"action_key": "shopify_product:p-onitsuka", "subject_type": "shopify_product", "subject_id": "p-onitsuka", "state": "PENDING_REVIEW", "rules": ["OP-05", "FEED-GTIN"], "title": "Tênis Onitsuka Tiger Mexico 66"},
            rev_rank,
            rev_share,
        ),
        # Has OP-01 + OP-05 -> MUST be excluded from PMax Mais vendidos, routed to OP-01/OP-02 review
        _assign_impact_band(
            {"action_key": "shopify_product:p-samba", "subject_type": "shopify_product", "subject_id": "p-samba", "state": "PENDING_REVIEW", "rules": ["OP-01", "OP-05"], "title": "Tênis adidas Samba"},
            rev_rank,
            rev_share,
        ),
        _assign_impact_band(
            {"action_key": "shopify_product:p-low", "subject_type": "shopify_product", "subject_id": "p-low", "state": "PENDING_REVIEW", "rules": ["OP-02"], "title": "Boné Low"},
            rev_rank,
            rev_share,
        ),
    ]
    assert q[0]["impact_band_label"] == "Alto"
    assert q[2]["impact_band_label"] == "Médio"
    assert q[3]["impact_band_label"] == "Baixo"

    tasks = build_grouped_tasks(q, sellable_outside_feed=[
        {"action_key": "outside_feed:p-out", "subject_type": "shopify_product", "subject_id": "p-out", "title": "Fora do feed", "impact_band": "LOW", "impact_band_label": "Baixo"}
    ])
    by_key = {t["group_key"]: t for t in tasks}
    assert by_key["pmax_bestsellers"]["items_count"] == 2
    assert {ag["name"] for ag in by_key["pmax_bestsellers"]["asset_groups"]} == {"Salomon XT-6", "Onitsuka Tiger"}
    assert by_key["pmax_bestsellers"]["impact_band_label"] == "Alto"
    assert by_key["feed_gtin_fix"]["items_count"] == 1
    assert by_key["op01_op02_review"]["items_count"] == 2
    assert by_key["sellable_outside_feed"]["items_count"] == 1


def test_account_restriction_never_suppresses_queue_and_all_active_items_are_grouped():
    from app.core.command_center import apply_client_memory_to_queue, build_grouped_tasks

    queue = [
        {"action_key": "shopify_product:p1", "subject_type": "shopify_product", "subject_id": "p1", "state": "PENDING_REVIEW", "rules": ["OP-05"], "title": "Salomon XT-6", "impact_band": "HIGH", "impact_band_label": "Alto"},
        {"action_key": "shopify_product:p2", "subject_type": "shopify_product", "subject_id": "p2", "state": "PENDING_REVIEW", "rules": ["CUSTOM_RULE"], "title": "Item Sem Grupo Principal", "impact_band": "LOW", "impact_band_label": "Baixo"},
    ]
    # Account-level restriction (e.g. Simprosys/Anvisa guardrail) MUST NOT suppress queue items
    memories = [
        {"id": "m1", "type": "restriction", "scope": "account", "scope_key": None, "text": "Simprosys controla feed", "reason": "Regra da conta"}
    ]
    enriched = apply_client_memory_to_queue(queue, memories, client_id="lk-sneakers")
    assert all(not it["memory_suppressed"] for it in enriched)

    tasks = build_grouped_tasks(enriched)
    grouped_action_keys = {it["action_key"] for t in tasks for it in t["items"]}
    active_keys = {it["action_key"] for it in enriched if not it.get("memory_suppressed")}
    assert active_keys.issubset(grouped_action_keys), "Every active item must belong to a grouped task"
    assert any(t["group_key"] == "other_adjustments" for t in tasks)


def test_ga4_capture_alerts_pagbrasil_and_cancellations_tasks():
    from datetime import datetime, timezone
    from app.core.command_center import _build_tracking_status, build_grouped_tasks

    today_str = datetime.now(timezone.utc).date().isoformat()
    online_7d = [
        {
            "date": today_str,
            "orders_count": 76,
            "ga4_purchases": 87,
            "pixel_purchase_events": 0,
            "ga4_dispatch_sent": 0,
            "ga4_dispatch_failed": 0,
            "webhooks_received": 520,
            "webhooks_rejected": 0,
            "notes": {},
        }
    ]
    ts = _build_tracking_status(online_7d, [], 0)
    assert ts["status"] == "ATTENTION"
    assert ts["capture_alert"] is True

    # On total created orders base (87 created, 87 GA4 purchases -> 100%), no overcapture alert
    ts_created = dict(ts)
    ts_created.update({
        "orders_created_7d": 87,
        "cancelled_or_refunded_7d": 19,
        "cancellation_rate_7d": round(19 / 87, 4),
        "pagbrasil_purchases_7d": 13,
        "capture_rate_7d": 1.0,
    })

    tasks = build_grouped_tasks(
        [],
        tracking_status=ts_created,
        account_meta={"ga4_property_id": "348553567", "google_ads_customer_id": "162-897-1213"},
    )
    by_key = {t["group_key"]: t for t in tasks}
    assert "ga4_duplicate_purchase" not in by_key
    assert "ga4_exclude_pagbrasil" in by_key
    assert by_key["ga4_exclude_pagbrasil"]["title"] == "Excluir pagbrasil.com das referências no GA4"
    assert by_key["ga4_exclude_pagbrasil"]["owner"] == "NoroLabs"
    assert "pagbrasil" in by_key["ga4_exclude_pagbrasil"]["how_to_measure"].lower()

    assert "ads_cancellations_gsf" in by_key
    assert by_key["ads_cancellations_gsf"]["title"] == "Entender cancelamentos/reembolsos e ajustar conversões do Google Ads"
    assert by_key["ads_cancellations_gsf"]["channel"] == "Loja + Google Ads"


def test_pixel_paused_status_from_core_data_sources():
    from datetime import datetime, timezone
    from app.core.command_center import _build_tracking_status

    today_str = datetime.now(timezone.utc).date().isoformat()
    sources = [{"source_system": "pixel", "source_state": "PAUSED", "health_state": "PAUSED", "last_data_at": "2026-10-15T15:58:59+00:00"}]
    online_7d = [{"date": today_str, "orders_count": 20, "ga4_purchases": 19, "pixel_purchase_events": 0, "notes": {}}]
    ts = _build_tracking_status(online_7d, sources, 0)
    assert ts["pixel_status"] == "PAUSED"
    assert ts["pixel_paused_since"] == "2026-10-15"


def test_op08_merged_into_pmax_bestsellers_without_separate_task():
    from app.core.command_center import build_grouped_tasks

    q = [
        {"action_key": "shopify_product:p1", "subject_type": "shopify_product", "subject_id": "p1", "state": "PENDING_REVIEW", "rules": ["OP-05"], "title": "Salomon XT-6", "impact_band": "HIGH", "impact_band_label": "Alto"}
    ]
    tasks = build_grouped_tasks(
        q,
        tracking_status={"op08_by_pid": {"p1": {"evidence": {"missing_attributes": ["gênero", "material"]}}}},
    )
    assert len(tasks) == 1
    assert tasks[0]["group_key"] == "pmax_bestsellers"
    assert any("atributos ausentes" in st for st in tasks[0]["steps"])
    assert tasks[0]["items"][0]["has_op08"] is True


def test_op06_price_competitiveness_normalized_and_grouped_for_enutri():
    from app.core.command_center import build_grouped_tasks, normalize_action_queue_item

    item = normalize_action_queue_item({
        "action_key": "shopify_product:9001",
        "subject_type": "shopify_product",
        "subject_id": "9001",
        "state": "PENDING_REVIEW",
        "evidence": {
            "rules": {
                "OP-06": {
                    "title": "Fresubin 2 Kcal",
                    "price": 150.0,
                    "benchmark_price": 120.0,
                    "price_diff_pct": 25.0,
                    "estimated_impact_brl": 450.0,
                    "recommendation": "avaliar preço ou destacar diferencial (frete, prazo, parcelamento)",
                }
            }
        },
    })
    assert item["rules"] == ["OP-06"]
    assert item["owner"] == "CLIENT"
    assert "baixar preço" not in item["recommendation"].lower()
    assert item["recommendation"] == "avaliar preço ou destacar diferencial (frete, prazo, parcelamento)"

    item["impact_band"] = "HIGH"
    item["impact_band_label"] = "Alto"
    tasks = build_grouped_tasks([item], account_meta={"client_id": "enutri", "merchant_center_id": "113495131"})
    by_key = {t["group_key"]: t for t in tasks}
    assert "op06_price_competitiveness" in by_key
    task = by_key["op06_price_competitiveness"]
    assert task["title"] == "Preço acima da média do Google Shopping"
    assert task["owner"] == "Equipe Enutri"
    assert "baixar preço" not in " ".join(task["steps"]).lower()
    assert task["items"][0]["evidence"]["rules"]["OP-06"]["price"] == 150.0
    assert task["items"][0]["evidence"]["rules"]["OP-06"]["benchmark_price"] == 120.0
    assert task["items"][0]["evidence"]["rules"]["OP-06"]["price_diff_pct"] == 25.0


def test_command_center_zero_cross_client_leakage():
    """Garante que o Command Center de um cliente nunca contenha marcas/produtos/termos de outro."""
    import json
    from app.core.command_center import build_grouped_tasks, normalize_action_queue_item

    enutri_item = normalize_action_queue_item({
        "action_key": "shopify_product:7678123147456",
        "subject_type": "shopify_product",
        "subject_id": "7678123147456",
        "state": "PENDING_REVIEW",
        "evidence": {"rules": {"OP-05": {"title": "Novasource Senior 1L", "estimated_impact_brl": 285.94}}},
    })
    enutri_item["impact_band"] = "HIGH"
    enutri_item["impact_band_label"] = "Alto"
    outside_enutri = [{"action_key": "outside:1", "subject_type": "shopify_product", "subject_id": "1", "title": "Fresubin 2 Kcal", "impact_band": "MEDIUM", "impact_band_label": "Médio"}]
    enutri_tasks = build_grouped_tasks(
        [enutri_item],
        sellable_outside_feed=outside_enutri,
        account_meta={"client_id": "enutri", "google_ads_customer_id": "999", "meta_ad_account_id": "act_999", "merchant_center_id": "113495131"},
        tracking_status={"orders_created_7d": 50, "cancelled_or_refunded_7d": 6},
    )
    enutri_blob = json.dumps(enutri_tasks, ensure_ascii=False).lower()
    for forbidden in ("salomon", "onitsuka", "mexico 66", "yeezy", "yezzy", "simprosys", "lk-sneakers"):
        assert forbidden not in enutri_blob, f"Vazamento de '{forbidden}' no Command Center da Enutri!"

    lk_item = normalize_action_queue_item({
        "action_key": "shopify_product:8924520415454",
        "subject_type": "shopify_product",
        "subject_id": "8924520415454",
        "state": "PENDING_REVIEW",
        "evidence": {"rules": {"OP-05": {"title": "Tênis Onitsuka Tiger Mexico 66", "estimated_impact_brl": 2495.99}}},
    })
    lk_item["impact_band"] = "HIGH"
    lk_item["impact_band_label"] = "Alto"
    lk_tasks = build_grouped_tasks(
        [lk_item],
        account_meta={"client_id": "lk-sneakers", "google_ads_customer_id": "162-897-1213", "meta_ad_account_id": "act_124", "merchant_center_id": "612630830"},
    )
    lk_blob = json.dumps(lk_tasks, ensure_ascii=False).lower()
    for forbidden in ("fresubin", "novasource", "nutren", "enutri"):
        assert forbidden not in lk_blob, f"Vazamento de '{forbidden}' no Command Center da LK!"
