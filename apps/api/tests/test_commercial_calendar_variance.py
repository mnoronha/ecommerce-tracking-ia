"""Isolated unit tests for the configurable Commercial Calendar & Revenue Variance alternatives."""

from datetime import date
from unittest.mock import patch

from app.core.commercial_calendar import (
    build_commercial_calendar_warning,
    compute_pre_event_baseline,
    compute_yoy_baseline,
    detect_commercial_events,
)
from app.core.revenue_variance import diagnose_client_revenue_variance


def test_detect_black_friday_cyber_monday_and_build_warning():
    # Real scenario from 2026-12-11: current = Dec 4..10, baseline = Nov 27..Dec 3
    base_events = detect_commercial_events(date(2026, 11, 27), date(2026, 12, 3), include_env=False)
    curr_events = detect_commercial_events(date(2026, 12, 4), date(2026, 12, 10), include_env=False)

    assert [e["id"] for e in base_events] == ["black_friday", "cyber_monday"]
    assert curr_events == []

    warning = build_commercial_calendar_warning(base_events, curr_events)
    assert warning is not None
    assert "Período base inclui Black Friday e Cyber Monday" in warning
    assert "queda esperada" in warning

    # Pre-event baseline shifts cleanly to the 7 days immediately before Black Friday window (2026-11-26)
    pre_window = compute_pre_event_baseline(date(2026, 12, 4), date(2026, 12, 10), base_events)
    assert pre_window == (date(2026, 11, 19), date(2026, 11, 25))


def test_detect_natal_dia_das_maes_and_configurable_overrides():
    # Natal in current period
    natal_hits = detect_commercial_events(date(2026, 12, 20), date(2026, 12, 26), include_env=False)
    assert [e["id"] for e in natal_hits] == ["natal"]
    warn_curr = build_commercial_calendar_warning([], natal_hits)
    assert warn_curr is not None
    assert "Período atual inclui Natal" in warn_curr

    # Dia das Mães 2026: 2nd Sunday of May is 2026-05-10 (window 2026-05-08..2026-05-10)
    mothers_hits = detect_commercial_events(date(2026, 5, 4), date(2026, 5, 10), include_env=False)
    assert [e["id"] for e in mothers_hits] == ["dia_das_maes"]

    # Configurable custom client event + disabling a default event
    custom = [{"id": "aniversario_lk", "name": "Aniversário LK", "start": "2026-08-01", "end": "2026-08-03"}]
    custom_hits = detect_commercial_events(
        date(2026, 8, 1),
        date(2026, 8, 10),
        extra_events=custom,
        disabled_ids=["dia_dos_pais"],
        include_env=False,
    )
    assert [e["id"] for e in custom_hits] == ["aniversario_lk"]
    assert custom_hits[0]["source"] == "client_truth"


def test_yoy_baseline_is_leap_year_safe():
    assert compute_yoy_baseline(date(2026, 12, 4), date(2026, 12, 10)) == (
        date(2025, 12, 4),
        date(2025, 12, 10),
    )
    assert compute_yoy_baseline(date(2024, 2, 23), date(2024, 2, 29)) == (
        date(2023, 2, 23),
        date(2023, 2, 28),
    )


def test_diagnose_variance_offers_pre_event_available_and_yoy_unavailable():
    """On 2026-12-11 (post Black Friday):
    - default mode warns about Black Friday + Cyber Monday;
    - pre_event (2026-11-19..2026-11-25) is available with real delta;
    - yoy (2025-12-04..2025-12-10) has no data -> strictly available=False (never fabricates zero).
    """
    window_biz = {
        # Current week: R$ 150k
        (date(2026, 12, 4), date(2026, 12, 10)): {
            "revenue": 150000.0, "orders": 200, "spend": 25000.0, "discounts": 5000.0,
            "tracking_capture_rate": 0.95, "webhooks_rejected_pct": 0.0,
            "ga4_no_consent_count": 0, "source": "core_daily_reconciliation",
        },
        # Black Friday baseline: R$ 200k (shows -25% drop)
        (date(2026, 11, 27), date(2026, 12, 3)): {
            "revenue": 200000.0, "orders": 260, "spend": 30000.0, "discounts": 18000.0,
            "tracking_capture_rate": 0.95, "webhooks_rejected_pct": 0.0,
            "ga4_no_consent_count": 0, "source": "core_daily_reconciliation",
        },
        # Pre-event clean baseline (Nov 19..25): R$ 120k (shows +25% real growth!)
        (date(2026, 11, 19), date(2026, 11, 25)): {
            "revenue": 120000.0, "orders": 160, "spend": 22000.0, "discounts": 4000.0,
            "tracking_capture_rate": 0.96, "webhooks_rejected_pct": 0.0,
            "ga4_no_consent_count": 0, "source": "core_daily_reconciliation",
        },
    }
    empty_biz = {
        "revenue": None, "orders": None, "spend": None, "discounts": None,
        "tracking_capture_rate": None, "webhooks_rejected_pct": None,
        "ga4_no_consent_count": 0, "source": "unavailable",
    }
    window_sess = {
        (date(2026, 12, 4), date(2026, 12, 10)): (25000.0, "ga4_exact_snapshot"),
        (date(2026, 11, 27), date(2026, 12, 3)): (35000.0, "ga4_exact_snapshot"),
        (date(2026, 11, 19), date(2026, 11, 25)): (20000.0, "ga4_exact_snapshot"),
    }

    def fake_biz(_db, _uuid, _slug, s, e):
        return window_biz.get((s, e), empty_biz)

    def fake_sess(_db, _slug, s, e):
        return window_sess.get((s, e), (None, "unavailable"))

    with patch("app.core.revenue_variance._load_window_recon_or_snapshot", side_effect=fake_biz), \
         patch("app.core.revenue_variance._load_window_sessions", side_effect=fake_sess), \
         patch("app.core.revenue_variance._load_client_calendar_config", return_value=([], [])):
        default_out = diagnose_client_revenue_variance(
            "lk-uuid",
            "lk-sneakers",
            days=7,
            compare_mode="previous_period",
            reference_date=date(2026, 12, 11),
            sb=object(),
        )
        pre_out = diagnose_client_revenue_variance(
            "lk-uuid",
            "lk-sneakers",
            days=7,
            compare_mode="pre_event",
            reference_date=date(2026, 12, 11),
            sb=object(),
        )

    # Default mode: Black Friday warning + alternatives (pre_event available, yoy unavailable)
    assert default_out["compare_mode"] == "previous_period"
    assert default_out["commercial_calendar_warning"] is not None
    assert "Black Friday" in default_out["commercial_calendar_warning"]
    assert default_out["decomposition"]["delta_pct"] == -25.0

    alts = {a["mode"]: a for a in default_out["alternative_comparisons"]}
    assert alts["pre_event"]["available"] is True
    assert alts["pre_event"]["baseline_period"] == {"start": "2026-11-19", "end": "2026-11-25"}
    assert alts["pre_event"]["delta_pct"] == 25.0
    assert alts["yoy"]["available"] is False
    assert alts["yoy"]["delta_total"] is None
    assert alts["yoy"]["delta_pct"] is None

    # Pre-event mode: clean comparison (+25%), warning cleared, context note explains active baseline
    assert pre_out["compare_mode"] == "pre_event"
    assert pre_out["periods"]["baseline"] == {"start": "2026-11-19", "end": "2026-11-25"}
    assert pre_out["decomposition"]["delta_pct"] == 25.0
    assert pre_out["commercial_calendar_warning"] is None
    assert pre_out["comparison_context_note"] is not None
    assert "2026-11-19..2026-11-25" in pre_out["comparison_context_note"]


def test_normal_week_without_commercial_events_has_no_warning_or_extra_queries():
    fake_biz = {
        "revenue": 50000.0, "orders": 100, "spend": 8000.0, "discounts": 1000.0,
        "tracking_capture_rate": 0.95, "webhooks_rejected_pct": 0.0,
        "ga4_no_consent_count": 0, "source": "core_daily_reconciliation",
    }
    with patch("app.core.revenue_variance._load_window_recon_or_snapshot", return_value=fake_biz) as m_biz, \
         patch("app.core.revenue_variance._load_window_sessions", return_value=(10000.0, "ga4_exact_snapshot")), \
         patch("app.core.revenue_variance._load_client_calendar_config", return_value=([], [])):
        # Feb 15, 2026 -> current Feb 8..14, baseline Feb 1..7 (no commercial events)
        out = diagnose_client_revenue_variance(
            "lk-uuid",
            "lk-sneakers",
            days=7,
            compare_mode="previous_period",
            reference_date=date(2026, 2, 15),
            sb=object(),
        )

    assert out["commercial_calendar_warning"] is None
    assert out["alternative_comparisons"] == []
    assert m_biz.call_count == 2  # only current + baseline; zero extra queries
