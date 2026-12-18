"""Phase 4 unit tests for N-02 (GA4 unwanted referrals) and N-03 (cancellations exchange vs real loss)."""
from __future__ import annotations

from app.core.command_center import (
    build_grouped_tasks,
    analyze_cancellations_exchange_vs_loss,
    detect_unwanted_ga4_referrals,
)


def test_n02_detects_pagbrasil_and_other_payment_gateways_from_ga4_sources():
    rows = [
        {"source": "service.pagbrasil.com", "medium": "referral", "sessions": 40, "purchases": 13, "revenue": 19500.0},
        {"source": "mercadopago.com.br", "medium": "referral", "sessions": 12, "purchases": 3, "revenue": 4200.0},
        {"source": "google", "medium": "cpc", "sessions": 2000, "purchases": 60, "revenue": 90000.0},
        {"source": "pagseguro.uol.com.br", "medium": "referral", "sessions": 5, "purchases": 0, "revenue": 0.0},
    ]
    found = detect_unwanted_ga4_referrals(rows)
    assert [f["domain"] for f in found] == ["pagbrasil.com", "mercadopago.com.br"]
    assert found[0]["purchases"] == 13
    assert found[1]["purchases"] == 3

    tasks = build_grouped_tasks(
        [],
        account_meta={"ga4_property_id": "414000000"},
        tracking_status={"unwanted_referrals_7d": found, "pagbrasil_purchases_7d": 13},
    )
    keys = {t["group_key"] for t in tasks}
    assert "ga4_exclude_pagbrasil" in keys
    assert "ga4_exclude_mercadopago_com_br" in keys


def test_n03_separates_exchanges_from_real_losses_and_gates_task_by_real_loss():
    # 20 orders in 7d: 4 cancelled, of which 3 are exchanges (same email_hash paid within 15d) -> 1 real loss (5% < 10%)
    orders_7d = []
    for i in range(16):
        orders_7d.append({
            "id": f"paid-{i}",
            "financial_status": "paid",
            "cancelled_at": None,
            "customer_email_hash": f"hash-{i}",
            "created_at": "2026-12-14T12:00:00+00:00",
        })
    # 3 exchanges (same hashes as paid-0, paid-1, paid-2 within 2 days)
    for i in range(3):
        orders_7d.append({
            "id": f"exch-{i}",
            "financial_status": "refunded",
            "cancelled_at": "2026-12-13T10:00:00+00:00",
            "customer_email_hash": f"hash-{i}",
            "created_at": "2026-12-12T10:00:00+00:00",
            "cancel_reason": "customer",
        })
    # 1 real loss (no matching paid order)
    orders_7d.append({
        "id": "loss-1",
        "financial_status": "voided",
        "cancelled_at": "2026-12-15T10:00:00+00:00",
        "customer_email_hash": "hash-lost",
        "created_at": "2026-12-15T09:00:00+00:00",
        "cancel_reason": "declined",
    })

    res = analyze_cancellations_exchange_vs_loss(orders_7d)
    assert res["orders_created"] == 20
    assert res["cancelled_or_refunded"] == 4
    assert res["exchange_count"] == 3
    assert res["real_loss_count"] == 1
    assert res["cancellation_rate"] == 0.2
    assert res["real_loss_rate"] == 0.05

    # Gross cancellation rate is 20%, but real loss is only 5% -> task must NOT fire
    tasks_low = build_grouped_tasks(
        [],
        tracking_status={
            "orders_created_7d": 20,
            "cancelled_or_refunded_7d": 4,
            "exchange_count_7d": 3,
            "real_loss_count_7d": 1,
        },
    )
    assert all(t["group_key"] != "ads_cancellations_gsf" for t in tasks_low)

    # When real_loss_count >= 5 and real_loss_rate >= 10% -> task fires and never suggests Option B
    tasks_high = build_grouped_tasks(
        [],
        tracking_status={
            "orders_created_7d": 30,
            "cancelled_or_refunded_7d": 8,
            "exchange_count_7d": 2,
            "real_loss_count_7d": 6,
        },
    )
    canc_task = next(t for t in tasks_high if t["group_key"] == "ads_cancellations_gsf")
    assert "6 de 30" in canc_task["why"]
    assert "2 trocas" in canc_task["why"]
    assert "server-side" not in " ".join(canc_task["steps"]).lower()
