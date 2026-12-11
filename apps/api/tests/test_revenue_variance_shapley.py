"""Isolated unit tests for Shapley Revenue Variance Diagnosis (PR 2a)."""

import importlib
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.agency_api.v1.auth import AuthContext
from app.core.revenue_variance import (
    ENUTRI_GA4_CONSENT_NOTE,
    PeriodMetrics,
    build_variance_hypotheses,
    decompose_revenue_shapley,
    diagnose_client_revenue_variance,
)


def test_shapley_exact_additivity_positive_negative_and_mixed_cases():
    cases = [
        # (baseline, current, expected_dominant)
        (
            PeriodMetrics(Decimal("10000"), Decimal("200"), Decimal("60000")),
            PeriodMetrics(Decimal("15000"), Decimal("300"), Decimal("90000")),
            "sessions",
        ),
        (
            PeriodMetrics(Decimal("10000"), Decimal("200"), Decimal("60000")),
            PeriodMetrics(Decimal("10200"), Decimal("102"), Decimal("30600")),
            "conversion_rate",
        ),
        (
            PeriodMetrics(Decimal("10000"), Decimal("200"), Decimal("60000")),
            PeriodMetrics(Decimal("10000"), Decimal("200"), Decimal("84000")),
            "aov",
        ),
        # Mixed simultaneous changes with odd decimals
        (
            PeriodMetrics(Decimal("12345"), Decimal("217"), Decimal("91234.56")),
            PeriodMetrics(Decimal("9876"), Decimal("241"), Decimal("108765.43")),
            None,
        ),
    ]

    for base, curr, exp_dom in cases:
        res = decompose_revenue_shapley(base, curr)
        assert res["status"] == "OK"
        c = res["contributions"]
        total_from_parts = round(c["sessions"] + c["conversion_rate"] + c["aov"], 2)
        assert total_from_parts == res["delta_total"], f"Residual found: {total_from_parts} != {res['delta_total']}"
        if exp_dom:
            assert res["dominant_driver"] == exp_dom


def test_shapley_returns_insufficient_data_on_zero_or_missing_sessions():
    res_zero = decompose_revenue_shapley(
        PeriodMetrics(Decimal("0"), Decimal("0"), Decimal("0")),
        PeriodMetrics(Decimal("500"), Decimal("10"), Decimal("3000")),
    )
    assert res_zero["status"] == "INSUFFICIENT_DATA"
    assert res_zero["reason"] == "non_positive_sessions"
    assert res_zero["contributions"] is None

    res_none = decompose_revenue_shapley(
        PeriodMetrics(None, Decimal("10"), Decimal("3000")),
        PeriodMetrics(Decimal("500"), Decimal("10"), Decimal("3000")),
    )
    assert res_none["status"] == "INSUFFICIENT_DATA"
    assert res_none["reason"] == "missing_sessions_orders_or_revenue"


def test_deterministic_hypotheses_and_enutri_ga4_consent_note():
    decomp = decompose_revenue_shapley(
        PeriodMetrics(Decimal("10000"), Decimal("200"), Decimal("80000")),
        PeriodMetrics(Decimal("7000"), Decimal("120"), Decimal("48000")),
    )
    hyps = build_variance_hypotheses(
        decomp,
        spend_baseline=10000.0,
        spend_current=6500.0,
        google_changes_count=3,
        meta_changes_count=4,
        merchant_oos_baseline=100,
        merchant_oos_current=180,
        tracking_capture_rate=0.62,
        webhooks_rejected_pct=8.5,
        ga4_no_consent_count=45,
        discounts_baseline=2000.0,
        discounts_current=3500.0,
    )
    cats = {h["category"] for h in hyps}
    assert cats == {"media", "change_history", "stock", "tracking", "pricing"}

    # Enutri gets explicit GA4 consent note in diagnosis payload
    fake_biz = {
        "revenue": 50000.0,
        "orders": 120,
        "spend": 8000.0,
        "discounts": 1000.0,
        "tracking_capture_rate": 0.70,
        "webhooks_rejected_pct": 0.0,
        "ga4_no_consent_count": 30,
        "source": "core_daily_reconciliation",
    }
    with patch("app.core.revenue_variance._load_window_recon_or_snapshot", return_value=fake_biz), \
         patch("app.core.revenue_variance._load_window_sessions", return_value=(12000.0, "ga4_exact_snapshot")):
        out = diagnose_client_revenue_variance("enutri-uuid", "enutri", days=7, sb=object())
    assert out["ga4_consent_note"] == ENUTRI_GA4_CONSENT_NOTE


def test_revenue_variance_endpoint_blocks_portal_client_viewer():
    from types import SimpleNamespace
    v1_router = importlib.import_module("app.agency_api.v1.router")
    portal_auth = SimpleNamespace(scope="client_viewer", client_ids=["lk-sneakers"])
    with pytest.raises(HTTPException) as exc_info:
        v1_router.get_client_revenue_variance("lk-sneakers", days=7, _auth=portal_auth)
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "revenue_variance_agency_only"
