"""Isolated unit tests for the H8 MoM completeness guard (fix/h8-mom-completeness-guard).

Ensures MoM percentage badges are ONLY computed and displayed when the previous
calendar month snapshot spans the full month without a partial onboarding window.
Zero DB writes, zero network calls.
"""
from __future__ import annotations

from datetime import date

from app.core.analysis_layer import build_wow
from app.core.canonical_email_renderer import render_monthly_email
from app.core.canonical_monthly_scheduler import (
    _fetch_prev_month_snapshot,
    evaluate_prev_month_completeness,
)


def _sample_current_metrics() -> dict:
    return {
        "revenue_business": {"metric_key": "revenue_business", "value": 331356.52, "unit": "BRL"},
        "orders_count": {"metric_key": "orders_count", "value": 866, "unit": "orders"},
        "google_spend": {"metric_key": "google_spend", "value": 24536.89, "unit": "BRL"},
        "google_roas_ecommerce": {"metric_key": "google_roas_ecommerce", "value": 7.5378, "unit": "x"},
    }


def _sample_prev_metrics() -> list[dict]:
    return [
        {"metric_key": "revenue_business", "value": 223549.39, "unit": "BRL"},
        {"metric_key": "orders_count", "value": 579, "unit": "orders"},
        {"metric_key": "google_spend", "value": 23123.78, "unit": "BRL"},
        {"metric_key": "google_roas_ecommerce", "value": 6.80, "unit": "x"},
    ]


def test_evaluate_prev_month_completeness_blocks_partial_onboarding_window():
    snap = {"period_start": "2026-10-01", "period_end": "2026-10-31", "metrics": _sample_prev_metrics()}
    # Client onboarded on Oct 13 (missing Oct 1-12) -> must block MoM
    cov = evaluate_prev_month_completeness(
        snap,
        date(2026, 10, 1),
        date(2026, 10, 31),
        observed_days=19,
        first_observed_day=date(2026, 10, 13),
        last_observed_day=date(2026, 10, 31),
    )
    assert cov["complete"] is False
    assert cov["reason"] == "PARTIAL_ONBOARDING_WINDOW"


def test_evaluate_prev_month_completeness_blocks_partial_day_coverage():
    snap = {"period_start": "2026-10-01", "period_end": "2026-10-31", "metrics": _sample_prev_metrics()}
    cov = evaluate_prev_month_completeness(
        snap,
        date(2026, 10, 1),
        date(2026, 10, 31),
        observed_days=15,
        first_observed_day=date(2026, 10, 1),
        last_observed_day=date(2026, 10, 31),
    )
    assert cov["complete"] is False
    assert cov["reason"] == "PARTIAL_DAY_COVERAGE"


def test_evaluate_prev_month_completeness_blocks_partial_calendar_span():
    snap = {"period_start": "2026-10-15", "period_end": "2026-10-31", "metrics": _sample_prev_metrics()}
    cov = evaluate_prev_month_completeness(
        snap,
        date(2026, 10, 1),
        date(2026, 10, 31),
    )
    assert cov["complete"] is False
    assert cov["reason"] == "PARTIAL_MONTH_SPAN"


def test_evaluate_prev_month_completeness_passes_for_full_month():
    snap = {"period_start": "2026-10-01", "period_end": "2026-10-31", "metrics": _sample_prev_metrics()}
    cov = evaluate_prev_month_completeness(
        snap,
        date(2026, 10, 1),
        date(2026, 10, 31),
        observed_days=31,
        first_observed_day=date(2026, 10, 1),
        last_observed_day=date(2026, 10, 31),
    )
    assert cov["complete"] is True
    assert cov["reason"] is None


def test_build_wow_blocks_monthly_deltas_when_coverage_incomplete_or_partial_span():
    prev_partial_onboarding = {
        "period_start": "2026-10-01",
        "period_end": "2026-10-31",
        "metrics": _sample_prev_metrics(),
        "mom_coverage": {"complete": False, "reason": "PARTIAL_ONBOARDING_WINDOW"},
    }
    res = build_wow(_sample_current_metrics(), prev_partial_onboarding, period_type="monthly")
    assert res["available"] is False
    assert res["mom_blocked_reason"] == "PARTIAL_ONBOARDING_WINDOW"
    assert "deltas" not in res

    prev_partial_span = {
        "period_start": "2026-10-15",
        "period_end": "2026-10-31",
        "metrics": _sample_prev_metrics(),
    }
    res2 = build_wow(_sample_current_metrics(), prev_partial_span, period_type="monthly")
    assert res2["available"] is False
    assert res2["mom_blocked_reason"] == "PARTIAL_MONTH_SPAN"


def test_build_wow_skips_degraded_domain_in_prev_snapshot_but_keeps_healthy_domains():
    prev_snap = {
        "period_start": "2026-10-01",
        "period_end": "2026-10-31",
        "metrics": _sample_prev_metrics(),
        "health": {"business": "READY", "google_ads": "PERMISSION_DENIED"},
        "mom_coverage": {"complete": True, "reason": None},
    }
    res = build_wow(_sample_current_metrics(), prev_snap, period_type="monthly")
    assert res["available"] is True
    assert "revenue_business" in res["deltas"]
    assert "google_spend" not in res["deltas"]
    assert "google_roas_ecommerce" not in res["deltas"]


def test_render_monthly_email_omits_mom_badges_when_mom_blocked():
    artifact = {
        "report_id": "rep-enutri-blocked-mom",
        "client_id": "enutri",
        "report_type": "monthly",
        "version": 3,
        "status": "READY_FOR_REVIEW",
        "period_start": "2026-11-01",
        "period_end": "2026-11-30",
        "quality_scores": {"data_quality": 80, "data_label": "GOOD"},
        "source_state": [
            {"source_system": "business", "source_state": "READY"},
            {"source_system": "meta_ads", "source_state": "NOT_CONTRACTED"},
            {"source_system": "google_ads", "source_state": "READY"},
        ],
        "content": {
            "client_id": "enutri",
            "analysis_period": {"start": "2026-11-01", "end": "2026-11-30"},
            "facts": [
                {"metric_key": "revenue_business", "value": 331356.52, "value_status": "OK"},
                {"metric_key": "orders_count", "value": 866, "value_status": "OK"},
                {"metric_key": "google_spend", "value": 24536.89, "value_status": "OK"},
                {"metric_key": "google_purchase_conversions", "value": 543.44, "value_status": "OK"},
                {"metric_key": "google_purchase_conversion_value", "value": 184953.05, "value_status": "OK"},
                {"metric_key": "google_roas_ecommerce", "value": 7.5378, "value_status": "OK"},
                {"metric_key": "google_cpa_ecommerce", "value": 45.15, "value_status": "OK"},
            ],
            "analysis_layer": {
                "status": "ANALYSIS_COMPLETE",
                "wow_comparison": {
                    "available": False,
                    "mom_blocked_reason": "PARTIAL_ONBOARDING_WINDOW",
                    "mom_coverage": {"complete": False, "reason": "PARTIAL_ONBOARDING_WINDOW"},
                },
                # Even if Hermes emitted stale monthly_comparison numbers, renderer must omit badges
                "monthly_comparison": {
                    "business": {
                        "revenue_business": {"current": 331356.52, "previous": 223549.39, "delta_pct": 48.2},
                        "orders_count": {"current": 866, "previous": 579, "delta_pct": 49.6},
                    }
                },
            },
        },
        "cta_authorized": False,
    }
    html, validation = render_monthly_email(artifact)
    assert "vs mês anterior" not in html
    assert "+48,2%" not in html
    assert "+49,6%" not in html
    assert validation["aov_delta_available"] is False


def test_fetch_prev_month_snapshot_prefers_healthy_snapshot_over_degraded_retry():
    class _FakeSB:
        def table(self, name: str):
            self._t = name
            return self

        def select(self, *_a, **_kw):
            return self

        def eq(self, *_a, **_kw):
            return self

        def gte(self, *_a, **_kw):
            return self

        def lte(self, *_a, **_kw):
            return self

        def order(self, *_a, **_kw):
            return self

        def limit(self, *_a, **_kw):
            return self

        def execute(self):
            if self._t == "core_metric_snapshots":
                return type("R", (), {"data": [
                    {
                        "metrics": [{"metric_key": "revenue_business", "value": 223549.39}],
                        "health": {"business": "READY", "google_ads": "PERMISSION_DENIED"},
                        "period_start": "2026-10-01",
                        "period_end": "2026-10-31",
                        "computed_at": "2026-11-27T15:06:00Z",
                    },
                    {
                        "metrics": _sample_prev_metrics(),
                        "health": {"business": "READY", "google_ads": "READY", "meta_ads": "NOT_CONTRACTED"},
                        "period_start": "2026-10-01",
                        "period_end": "2026-10-31",
                        "computed_at": "2026-11-04T14:26:00Z",
                    },
                ]})()
            return type("R", (), {"data": []})()

    snap = _fetch_prev_month_snapshot(_FakeSB(), "enutri", date(2026, 11, 1))
    assert snap is not None
    assert snap["health"]["google_ads"] == "READY"
    assert snap["mom_coverage"]["complete"] is True
