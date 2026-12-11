"""Isolated unit tests for the pure Decimal goal simulator (PRD V3 §6.13.2).

Zero database, zero network, zero persistence — covers all spreadsheet fixtures
(`1. PROJEÇÃO RÁPIDA`, `3. PLANEJADOR 85%/97%`, inverse R$ 20k -> ~R$ 3.311,55),
both modes (`blended` & `media`), all 3 revenue bases (`captured`, `paid`, `net`),
and all zero/invalid/missing edge cases.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.goal_simulator import (
    CALCULATION_VERSION,
    RevenueBase,
    ScenarioPreset,
    ScopeMode,
    SimulationDirection,
    SimulationInput,
    SimulationStatus,
    compare_scenarios,
    simulate_goal_scenario,
)


# ── Spreadsheet Acceptance Fixtures (§6.13.2) ─────────────────────────────────


def test_fixture_1_projecao_rapida():
    """Aba `1. PROJEÇÃO RÁPIDA`: C13=6500, L13=0.43, C29=150, L29=0.018 (a=100%, r=0%)."""
    res = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.BLENDED,
            direction=SimulationDirection.DIRECT,
            revenue_base=RevenueBase.CAPTURED,
            investment=Decimal("6500"),
            cps=Decimal("0.43"),
            average_ticket=Decimal("150"),
            conversion_rate=Decimal("0.018"),
            approval_rate_value=Decimal("1"),
            reversal_rate=Decimal("0"),
            preset=ScenarioPreset.BASE,
            timezone="America/Sao_Paulo",
        )
    )

    assert res.status == SimulationStatus.OK
    assert res.calculation_version == CALCULATION_VERSION
    assert res.cps_interpretation == "efficiency_ratio_not_causal"
    assert res.efficiency_metric_label == "MER_PROJETADO"
    assert res.timezone == "America/Sao_Paulo"

    # Exact presentation outputs from §6.13.2
    assert res.display.sessions == Decimal("15116.279")
    assert res.display.orders_captured == Decimal("272.093")
    assert res.display.revenue_captured == Decimal("40813.95")
    assert res.display.revenue_paid == Decimal("40813.95")
    assert res.display.revenue_net == Decimal("40813.95")
    assert res.display.projected_mer == Decimal("6.2791")

    # Internal expected orders must remain fractional (NOT truncated to 272 before P * T)
    assert res.raw.orders_captured is not None
    assert res.raw.orders_captured != Decimal("272")
    assert res.raw.revenue_captured != Decimal("272") * Decimal("150")


def test_fixture_2_planejador_85_vs_97_and_delta():
    """Aba `3. PLANEJADOR`: I=68700, c=0.57, T=225, q=0.018, a=85% vs 97% -> delta R$ 58.575,79."""
    common = dict(
        scope_mode=ScopeMode.BLENDED,
        direction=SimulationDirection.DIRECT,
        revenue_base=RevenueBase.PAID,
        investment=Decimal("68700"),
        cps=Decimal("0.57"),
        average_ticket=Decimal("225"),
        conversion_rate=Decimal("0.018"),
        reversal_rate=Decimal("0"),
    )
    base_85 = simulate_goal_scenario(
        SimulationInput(**common, approval_rate_value=Decimal("0.85"), preset=ScenarioPreset.CURRENT)
    )
    ideal_97 = simulate_goal_scenario(
        SimulationInput(**common, approval_rate_value=Decimal("0.97"), preset=ScenarioPreset.IDEAL)
    )

    assert base_85.status == SimulationStatus.OK
    assert ideal_97.status == SimulationStatus.OK

    assert base_85.display.revenue_captured == Decimal("488131.58")
    assert ideal_97.display.revenue_captured == Decimal("488131.58")
    assert base_85.display.revenue_paid == Decimal("414911.84")
    assert ideal_97.display.revenue_paid == Decimal("473487.63")

    delta = compare_scenarios(base_85, ideal_97, hypothetical_approval_change=True)
    assert delta.status == SimulationStatus.OK
    assert delta.delta_revenue_captured == Decimal("0.00")
    assert delta.delta_revenue_paid == Decimal("58575.79")
    assert delta.is_hypothetical_approval_delta is True
    assert delta.note and "hipotética" in delta.note


def test_fixture_3_meta_inversa_20k_paid():
    """Meta inversa: R$ 20.000 pagos com premissas atuais da planilha (c=0.57, T=225, q=0.018, a=0.85) -> R$ 3.311,55."""
    res = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.BLENDED,
            direction=SimulationDirection.INVERSE,
            revenue_base=RevenueBase.PAID,
            target_revenue=Decimal("20000"),
            cps=Decimal("0.57"),
            average_ticket=Decimal("225"),
            conversion_rate=Decimal("0.018"),
            approval_rate_value=Decimal("0.85"),
            preset=ScenarioPreset.DESIRED,
        )
    )

    assert res.status == SimulationStatus.OK
    assert res.display.investment == Decimal("3311.55")
    assert res.display.revenue_paid == Decimal("20000.00")
    assert res.display.target_base_revenue == Decimal("20000.00")
    assert res.levers is not None
    assert res.levers.required_sessions is not None
    assert res.levers.required_sessions.feasible is True
    assert res.levers.required_sessions.display == res.display.sessions


# ── Revenue Bases, Reversals & Round-Trip Consistency ─────────────────────────


def test_net_revenue_inverse_and_direct_round_trip_with_reversals():
    """Inverse mode for NET base adds (1 - r) to denominator; never double-deducts reversals."""
    inv = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.BLENDED,
            direction=SimulationDirection.INVERSE,
            revenue_base=RevenueBase.NET,
            target_revenue=Decimal("50000"),
            cps=Decimal("0.60"),
            average_ticket=Decimal("250"),
            conversion_rate=Decimal("0.02"),
            approval_rate_value=Decimal("0.90"),
            reversal_rate=Decimal("0.05"),
        )
    )
    assert inv.status == SimulationStatus.OK
    assert inv.display.revenue_net == Decimal("50000.00")
    # R_paid = 50000 / 0.95 = 52631.5789... -> 52631.58
    assert inv.display.revenue_paid == Decimal("52631.58")
    # R_cap = R_paid / 0.90 = 58479.5321... -> 58479.53
    assert inv.display.revenue_captured == Decimal("58479.53")

    # Round-trip direct with exact internal investment reproduces target net revenue cleanly
    direct = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.BLENDED,
            direction=SimulationDirection.DIRECT,
            revenue_base=RevenueBase.NET,
            investment=inv.raw.investment,
            cps=Decimal("0.60"),
            average_ticket=Decimal("250"),
            conversion_rate=Decimal("0.02"),
            approval_rate_value=Decimal("0.90"),
            reversal_rate=Decimal("0.05"),
        )
    )
    assert direct.status == SimulationStatus.OK
    assert direct.display.revenue_net == Decimal("50000.00")


def test_cpa_paid_requires_order_approval_rate_not_value_approval():
    """§6.13.2: CPA pago exige taxa de aprovação por pedidos, não por valor."""
    without_orders_rate = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.MEDIA,
            direction=SimulationDirection.DIRECT,
            revenue_base=RevenueBase.PAID,
            investment=Decimal("10000"),
            cps=Decimal("0.50"),
            average_ticket=Decimal("200"),
            conversion_rate=Decimal("0.02"),
            approval_rate_value=Decimal("0.90"),
        )
    )
    assert without_orders_rate.status == SimulationStatus.OK
    assert without_orders_rate.raw.cpa_captured == Decimal("25")  # 10000 / (20000 * 0.02 = 400)
    assert without_orders_rate.raw.cpa_paid is None
    assert any(w.code == "CPA_PAID_REQUIRES_ORDER_APPROVAL_RATE" for w in without_orders_rate.warnings)

    with_orders_rate = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.MEDIA,
            direction=SimulationDirection.DIRECT,
            revenue_base=RevenueBase.PAID,
            investment=Decimal("10000"),
            cps=Decimal("0.50"),
            average_ticket=Decimal("200"),
            conversion_rate=Decimal("0.02"),
            approval_rate_value=Decimal("0.90"),
            approval_rate_orders=Decimal("0.80"),
        )
    )
    assert with_orders_rate.status == SimulationStatus.OK
    assert with_orders_rate.raw.orders_paid == Decimal("320")  # 400 * 0.80
    assert with_orders_rate.display.cpa_paid == Decimal("31.25")  # 10000 / 320


# ── Scope Modes, Direct Sessions & Separate Non-Paid Revenue Guard ────────────


def test_direct_mode_accepts_sessions_directly_without_assuming_budget_drives_traffic():
    res = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.BLENDED,
            direction=SimulationDirection.DIRECT,
            revenue_base=RevenueBase.CAPTURED,
            sessions=Decimal("10000"),
            conversion_rate=Decimal("0.015"),
            average_ticket=Decimal("200"),
        )
    )
    assert res.status == SimulationStatus.OK
    assert res.display.sessions == Decimal("10000.000")
    assert res.display.orders_captured == Decimal("150.000")
    assert res.display.revenue_captured == Decimal("30000.00")
    assert res.raw.investment is None
    assert res.raw.projected_mer is None
    assert res.raw.cpa_captured is None


def test_separate_non_paid_revenue_guard_enforces_exclusive_media_model():
    # Blocked in blended mode (would double-count organic/direct)
    bad_blended = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.BLENDED,
            direction=SimulationDirection.DIRECT,
            revenue_base=RevenueBase.CAPTURED,
            investment=Decimal("5000"),
            cps=Decimal("0.50"),
            conversion_rate=Decimal("0.02"),
            average_ticket=Decimal("150"),
            separate_non_paid_revenue=Decimal("10000"),
            channel_groups_exclusive=True,
            attribution_model="last_non_direct_click",
        )
    )
    assert bad_blended.status == SimulationStatus.INFEASIBLE
    assert any(i.code == "SEPARATE_NON_PAID_REVENUE_REQUIRES_EXCLUSIVE_MEDIA_MODEL" for i in bad_blended.issues)

    # Blocked in media mode if channel_groups_exclusive=False or attribution_model missing
    bad_media = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.MEDIA,
            direction=SimulationDirection.DIRECT,
            revenue_base=RevenueBase.CAPTURED,
            investment=Decimal("5000"),
            cps=Decimal("0.50"),
            conversion_rate=Decimal("0.02"),
            average_ticket=Decimal("150"),
            separate_non_paid_revenue=Decimal("10000"),
            channel_groups_exclusive=False,
            attribution_model=None,
        )
    )
    assert bad_media.status == SimulationStatus.INFEASIBLE

    # Allowed in media mode with exclusive groups + explicit attribution model
    ok_media = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.MEDIA,
            direction=SimulationDirection.INVERSE,
            revenue_base=RevenueBase.CAPTURED,
            target_revenue=Decimal("40000"),
            separate_non_paid_revenue=Decimal("10000"),
            channel_groups_exclusive=True,
            attribution_model="last_non_direct_click",
            cps=Decimal("0.50"),
            conversion_rate=Decimal("0.02"),
            average_ticket=Decimal("150"),
        )
    )
    assert ok_media.status == SimulationStatus.OK
    assert ok_media.cps_interpretation == "paid_media_session_cost"
    # Media only needs to generate 30,000 -> S_req = 30000 / (0.02 * 150) = 10000 -> I_req = 5000
    assert ok_media.display.target_base_revenue == Decimal("30000.00")
    assert ok_media.display.combined_revenue == Decimal("40000.00")
    assert ok_media.display.investment == Decimal("5000.00")


# ── MER Constraints & Isolated Levers ─────────────────────────────────────────


def test_mer_constraint_reports_infeasible_without_silently_mutating_inputs():
    """Inverse M=20k requires I_req=3311.55 (MER=6.0395x); requiring MER>=7.0 -> I_max=2857.14 -> INFEASIBLE."""
    res = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.BLENDED,
            direction=SimulationDirection.INVERSE,
            revenue_base=RevenueBase.PAID,
            target_revenue=Decimal("20000"),
            target_mer=Decimal("7.0"),
            cps=Decimal("0.57"),
            average_ticket=Decimal("225"),
            conversion_rate=Decimal("0.018"),
            approval_rate_value=Decimal("0.85"),
        )
    )
    assert res.status == SimulationStatus.INFEASIBLE
    assert any(i.code == "INVESTMENT_EXCEEDS_MER_LIMIT" for i in res.issues)
    assert res.display.investment == Decimal("3311.55")
    assert res.display.max_investment_by_mer == Decimal("2857.14")


def test_isolated_levers_compute_single_variable_requirements_and_infeasible_flags():
    """Hold all other variables fixed to solve required conversion, ticket, approval, or sessions."""
    res = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.BLENDED,
            direction=SimulationDirection.INVERSE,
            revenue_base=RevenueBase.PAID,
            target_revenue=Decimal("20000"),
            sessions=Decimal("4000"),  # baseline sessions for isolated levers
            cps=Decimal("0.57"),
            average_ticket=Decimal("225"),
            conversion_rate=Decimal("0.018"),
            approval_rate_value=Decimal("0.85"),
        )
    )
    assert res.status == SimulationStatus.OK
    assert res.levers is not None
    # q_req = 20000 / (4000 * 225 * 0.85) = 0.02614379...
    assert res.levers.required_conversion_rate is not None
    assert res.levers.required_conversion_rate.feasible is True
    assert res.levers.required_conversion_rate.display == Decimal("0.0261")
    # T_req = 20000 / (4000 * 0.018 * 0.85) = 326.7973...
    assert res.levers.required_average_ticket is not None
    assert res.levers.required_average_ticket.display == Decimal("326.80")
    # a_req = 20000 / (4000 * 0.018 * 225) = 1.2345... > 100% -> infeasible!
    assert res.levers.required_approval_rate_value is not None
    assert res.levers.required_approval_rate_value.feasible is False
    assert res.levers.required_approval_rate_value.reason == "APPROVAL_EXCEEDS_100_PCT"


# ── Edge Cases: Zero Budget, Incomplete Month, Missing Sources, TZ, Invalid ──


def test_zero_budget_produces_no_infinity_and_null_ratios():
    res = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.BLENDED,
            direction=SimulationDirection.DIRECT,
            revenue_base=RevenueBase.CAPTURED,
            investment=Decimal("0"),
            cps=Decimal("0.50"),
            conversion_rate=Decimal("0.02"),
            average_ticket=Decimal("150"),
        )
    )
    assert res.status == SimulationStatus.OK
    assert res.display.sessions == Decimal("0.000")
    assert res.display.revenue_captured == Decimal("0.00")
    assert res.raw.projected_mer is None
    assert res.raw.cpa_captured is None
    assert any(w.code == "ZERO_INVESTMENT_RATIOS_UNAVAILABLE" for w in res.warnings)


def test_incomplete_month_missing_sources_and_timezone_validation():
    res = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.BLENDED,
            direction=SimulationDirection.DIRECT,
            revenue_base=RevenueBase.CAPTURED,
            investment=Decimal("5000"),
            cps=Decimal("0.50"),
            conversion_rate=Decimal("0.02"),
            average_ticket=Decimal("150"),
            is_incomplete_month=True,
            missing_sources=("ga4", "shopify"),
            timezone="America/Sao_Paulo",
        )
    )
    assert res.status == SimulationStatus.OK
    assert any(w.code == "INCOMPLETE_MONTH_BASELINE" for w in res.warnings)
    assert any(w.code == "MISSING_CANONICAL_SOURCES" for w in res.warnings)

    bad_tz = simulate_goal_scenario(
        SimulationInput(
            scope_mode=ScopeMode.BLENDED,
            direction=SimulationDirection.DIRECT,
            revenue_base=RevenueBase.CAPTURED,
            investment=Decimal("5000"),
            cps=Decimal("0.50"),
            conversion_rate=Decimal("0.02"),
            average_ticket=Decimal("150"),
            timezone="Mars/Olympus",
        )
    )
    assert bad_tz.status == SimulationStatus.INFEASIBLE
    assert any(i.code == "INVALID_TIMEZONE" for i in bad_tz.issues)


@pytest.mark.parametrize(
    "kwargs,expected_status,expected_code",
    [
        # Missing required approval rate for PAID -> UNAVAILABLE (never fabricated)
        (
            dict(direction=SimulationDirection.DIRECT, revenue_base=RevenueBase.PAID, investment="5000", cps="0.5", conversion_rate="0.02", average_ticket="150"),
            SimulationStatus.UNAVAILABLE,
            "MISSING_APPROVAL_RATE_VALUE",
        ),
        # Missing required reversal rate for NET -> UNAVAILABLE (never fabricated as 0)
        (
            dict(direction=SimulationDirection.DIRECT, revenue_base=RevenueBase.NET, investment="5000", cps="0.5", conversion_rate="0.02", average_ticket="150", approval_rate_value="0.9"),
            SimulationStatus.UNAVAILABLE,
            "MISSING_REVERSAL_RATE",
        ),
        # Zero CPS denominator in direct mode -> INFEASIBLE
        (
            dict(direction=SimulationDirection.DIRECT, revenue_base=RevenueBase.CAPTURED, investment="5000", cps="0", conversion_rate="0.02", average_ticket="150"),
            SimulationStatus.INFEASIBLE,
            "NON_POSITIVE_CPS",
        ),
        # Invalid conversion (> 100%) -> INFEASIBLE
        (
            dict(direction=SimulationDirection.DIRECT, revenue_base=RevenueBase.CAPTURED, investment="5000", cps="0.5", conversion_rate="1.2", average_ticket="150"),
            SimulationStatus.INFEASIBLE,
            "INVALID_CONVERSION_RATE",
        ),
        # Zero conversion denominator in inverse mode -> INFEASIBLE
        (
            dict(direction=SimulationDirection.INVERSE, revenue_base=RevenueBase.CAPTURED, target_revenue="20000", cps="0.5", conversion_rate="0", average_ticket="150"),
            SimulationStatus.INFEASIBLE,
            "ZERO_CONVERSION_DENOMINATOR",
        ),
        # 100% reversal rate zeroes (1 - r) in NET inverse mode -> INFEASIBLE
        (
            dict(direction=SimulationDirection.INVERSE, revenue_base=RevenueBase.NET, target_revenue="20000", cps="0.5", conversion_rate="0.02", average_ticket="150", approval_rate_value="0.9", reversal_rate="1"),
            SimulationStatus.INFEASIBLE,
            "FULL_REVERSAL_DENOMINATOR",
        ),
        # Zero approval rate in PAID inverse mode -> INFEASIBLE
        (
            dict(direction=SimulationDirection.INVERSE, revenue_base=RevenueBase.PAID, target_revenue="20000", cps="0.5", conversion_rate="0.02", average_ticket="150", approval_rate_value="0"),
            SimulationStatus.INFEASIBLE,
            "ZERO_APPROVAL_DENOMINATOR",
        ),
        # Non-positive ticket -> INFEASIBLE
        (
            dict(direction=SimulationDirection.DIRECT, revenue_base=RevenueBase.CAPTURED, investment="5000", cps="0.5", conversion_rate="0.02", average_ticket="0"),
            SimulationStatus.INFEASIBLE,
            "NON_POSITIVE_TICKET",
        ),
        # Float rejected (strict Decimal contract)
        (
            dict(direction=SimulationDirection.DIRECT, revenue_base=RevenueBase.CAPTURED, investment=5000.0, cps="0.5", conversion_rate="0.02", average_ticket="150"),
            SimulationStatus.INFEASIBLE,
            "FLOAT_NOT_ALLOWED",
        ),
        # NaN / Infinity rejected
        (
            dict(direction=SimulationDirection.DIRECT, revenue_base=RevenueBase.CAPTURED, investment=Decimal("Infinity"), cps="0.5", conversion_rate="0.02", average_ticket="150"),
            SimulationStatus.INFEASIBLE,
            "NON_FINITE_DECIMAL",
        ),
    ],
)
def test_invalid_zero_and_missing_edge_cases(kwargs, expected_status, expected_code):
    res = simulate_goal_scenario(SimulationInput(scope_mode=ScopeMode.BLENDED, **kwargs))
    assert res.status == expected_status
    assert any(i.code == expected_code for i in res.issues)
