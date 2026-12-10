"""Pure mathematical goal simulator — PRD V3 §6.13.2.

Zero database, zero HTTP, zero persistence, zero UI coupling.
All arithmetic runs in exact `Decimal` with fractional expected orders internally
and financial rounding (`ROUND_HALF_UP`) applied ONLY at presentation output.

Core invariants (§6.13.2):
  - Explicit `scope_mode`: `"blended"` (all online revenue & sessions; CPS is an
    efficiency ratio, NOT causal traffic generation) or `"media"` (paid sessions
    & orders/revenue under a compatible attribution model).
  - Explicit `revenue_base`: `"captured"` (`R_cap`), `"paid"` (`R_paid`), or
    `"net"` (`R_net = R_paid * (1 - r)` on consistent merchandise base, never
    deducting reversals twice).
  - `cpa_paid` strictly requires `approval_rate_orders` (order-count approval
    rate), NEVER approximated from `approval_rate_value`.
  - MER constraint (`target_mer`): `I_max = M / target_mer`; reports
    `INFEASIBLE` when required investment exceeds `I_max` (or `max_investment_limit`)
    without silently adjusting inputs.
  - Separate organic/direct revenue may be added ONLY in `"media"` mode with
    `channel_groups_exclusive=True` and a non-empty `attribution_model`.
  - Zero/missing inputs, zero denominators, and invalid rates return explicit
    `INFEASIBLE` or `UNAVAILABLE` states — NEVER `Infinity`, `NaN`, or a
    fictitious `0`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from typing import Optional, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

CALCULATION_VERSION = "goal_simulator_v1"

NumericInput = Optional[Union[Decimal, int, str]]

_ZERO = Decimal("0")
_ONE = Decimal("1")
_Q_MONEY = Decimal("0.01")
_Q_COUNT_3 = Decimal("0.001")
_Q_RATIO_4 = Decimal("0.0001")


class ScopeMode(str, Enum):
    BLENDED = "blended"
    MEDIA = "media"


class SimulationDirection(str, Enum):
    DIRECT = "direct"
    INVERSE = "inverse"


class RevenueBase(str, Enum):
    CAPTURED = "captured"
    PAID = "paid"
    NET = "net"


class SimulationStatus(str, Enum):
    OK = "OK"
    INFEASIBLE = "INFEASIBLE"
    UNAVAILABLE = "UNAVAILABLE"


class ScenarioPreset(str, Enum):
    CURRENT = "current"
    DESIRED = "desired"
    IDEAL = "ideal"
    CONSERVATIVE = "conservative"
    BASE = "base"
    AGGRESSIVE = "aggressive"
    CUSTOM = "custom"


@dataclass(frozen=True)
class SimulationInput:
    """Explicit input contract for a direct or inverse §6.13.2 scenario."""

    scope_mode: ScopeMode
    direction: SimulationDirection
    revenue_base: RevenueBase

    # Core variables (use Decimal, int, or numeric string — floats are rejected)
    investment: NumericInput = None                # I
    cps: NumericInput = None                       # c = I / S
    sessions: NumericInput = None                  # S (direct input or baseline for levers)
    conversion_rate: NumericInput = None           # q = pedidos captados / sessões elegíveis
    average_ticket: NumericInput = None            # T = receita captada / pedidos captados
    approval_rate_value: NumericInput = None       # a = receita paga / receita captada
    approval_rate_orders: NumericInput = None      # a_orders = pedidos pagos / pedidos captados (for CPA pago)
    reversal_rate: NumericInput = None             # r = reversões pós-pagamento / receita paga

    # Target & constraints
    target_revenue: NumericInput = None            # M (required in inverse mode; optional in direct for levers)
    target_mer: NumericInput = None                # MER_alvo -> I_max = M / MER_alvo
    max_investment_limit: NumericInput = None      # Hard media budget cap

    # Optional separate organic/direct revenue (strictly guarded)
    separate_non_paid_revenue: NumericInput = None
    channel_groups_exclusive: bool = False
    attribution_model: Optional[str] = None

    # Metadata / operational context (non-fabricating warnings)
    preset: ScenarioPreset = ScenarioPreset.CUSTOM
    timezone: Optional[str] = None
    is_incomplete_month: bool = False
    missing_sources: tuple[str, ...] = ()


@dataclass(frozen=True)
class SimulationIssue:
    code: str
    message: str
    field: Optional[str] = None


@dataclass(frozen=True)
class IsolatedLeverRequirement:
    """Single-variable change required to reach target M holding all other inputs fixed."""

    value: Optional[Decimal]
    display: Optional[Decimal]
    feasible: bool
    reason: Optional[str] = None


@dataclass(frozen=True)
class IsolatedLevers:
    required_sessions: Optional[IsolatedLeverRequirement] = None
    required_conversion_rate: Optional[IsolatedLeverRequirement] = None
    required_average_ticket: Optional[IsolatedLeverRequirement] = None
    required_approval_rate_value: Optional[IsolatedLeverRequirement] = None


@dataclass(frozen=True)
class SimulationMetrics:
    """Full-precision internal Decimal metrics (fractional orders preserved)."""

    investment: Optional[Decimal] = None
    cps: Optional[Decimal] = None
    sessions: Optional[Decimal] = None
    orders_captured: Optional[Decimal] = None
    orders_paid: Optional[Decimal] = None
    revenue_captured: Optional[Decimal] = None
    revenue_paid: Optional[Decimal] = None
    revenue_net: Optional[Decimal] = None
    target_base_revenue: Optional[Decimal] = None
    combined_revenue: Optional[Decimal] = None
    cpa_captured: Optional[Decimal] = None
    cpa_paid: Optional[Decimal] = None
    projected_mer: Optional[Decimal] = None
    max_investment_by_mer: Optional[Decimal] = None


@dataclass(frozen=True)
class DisplayMetrics:
    """Presentation-rounded Decimal values (financial ROUND_HALF_UP applied only at the end)."""

    investment: Optional[Decimal] = None
    cps: Optional[Decimal] = None
    sessions: Optional[Decimal] = None
    orders_captured: Optional[Decimal] = None
    orders_paid: Optional[Decimal] = None
    revenue_captured: Optional[Decimal] = None
    revenue_paid: Optional[Decimal] = None
    revenue_net: Optional[Decimal] = None
    target_base_revenue: Optional[Decimal] = None
    combined_revenue: Optional[Decimal] = None
    cpa_captured: Optional[Decimal] = None
    cpa_paid: Optional[Decimal] = None
    projected_mer: Optional[Decimal] = None
    max_investment_by_mer: Optional[Decimal] = None


@dataclass(frozen=True)
class SimulationResult:
    status: SimulationStatus
    calculation_version: str
    scope_mode: ScopeMode
    direction: SimulationDirection
    revenue_base: RevenueBase
    preset: ScenarioPreset
    cps_interpretation: str
    efficiency_metric_label: str
    timezone: Optional[str]
    raw: SimulationMetrics
    display: DisplayMetrics
    levers: Optional[IsolatedLevers] = None
    issues: tuple[SimulationIssue, ...] = field(default_factory=tuple)
    warnings: tuple[SimulationIssue, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class ScenarioDelta:
    """Exact and presentation-rounded delta between a scenario and a baseline."""

    status: SimulationStatus
    delta_investment: Optional[Decimal]
    delta_sessions: Optional[Decimal]
    delta_orders_captured: Optional[Decimal]
    delta_revenue_captured: Optional[Decimal]
    delta_revenue_paid: Optional[Decimal]
    delta_revenue_net: Optional[Decimal]
    delta_target_base_revenue: Optional[Decimal]
    delta_projected_mer: Optional[Decimal]
    is_hypothetical_approval_delta: bool
    note: Optional[str] = None


def _round_money(val: Optional[Decimal]) -> Optional[Decimal]:
    return val.quantize(_Q_MONEY, rounding=ROUND_HALF_UP) if val is not None else None


def _round_count3(val: Optional[Decimal]) -> Optional[Decimal]:
    return val.quantize(_Q_COUNT_3, rounding=ROUND_HALF_UP) if val is not None else None


def _round_ratio4(val: Optional[Decimal]) -> Optional[Decimal]:
    return val.quantize(_Q_RATIO_4, rounding=ROUND_HALF_UP) if val is not None else None


def _build_display(m: SimulationMetrics) -> DisplayMetrics:
    return DisplayMetrics(
        investment=_round_money(m.investment),
        cps=_round_ratio4(m.cps),
        sessions=_round_count3(m.sessions),
        orders_captured=_round_count3(m.orders_captured),
        orders_paid=_round_count3(m.orders_paid),
        revenue_captured=_round_money(m.revenue_captured),
        revenue_paid=_round_money(m.revenue_paid),
        revenue_net=_round_money(m.revenue_net),
        target_base_revenue=_round_money(m.target_base_revenue),
        combined_revenue=_round_money(m.combined_revenue),
        cpa_captured=_round_money(m.cpa_captured),
        cpa_paid=_round_money(m.cpa_paid),
        projected_mer=_round_ratio4(m.projected_mer),
        max_investment_by_mer=_round_money(m.max_investment_by_mer),
    )


def _parse_decimal(
    value: NumericInput,
    field_name: str,
    issues: list[SimulationIssue],
) -> Optional[Decimal]:
    if value is None:
        return None
    if isinstance(value, bool):
        issues.append(SimulationIssue("INVALID_TYPE", f"{field_name} não aceita booleano.", field_name))
        return None
    if isinstance(value, float):
        issues.append(
            SimulationIssue(
                "FLOAT_NOT_ALLOWED",
                f"{field_name} deve ser informado como Decimal, int ou string numérica (não float).",
                field_name,
            )
        )
        return None
    if isinstance(value, Decimal):
        d = value
    elif isinstance(value, int):
        d = Decimal(value)
    elif isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        try:
            d = Decimal(cleaned)
        except InvalidOperation:
            issues.append(SimulationIssue("INVALID_DECIMAL", f"{field_name} não é um decimal válido.", field_name))
            return None
    else:
        issues.append(SimulationIssue("INVALID_TYPE", f"{field_name} possui tipo não suportado.", field_name))
        return None

    if not d.is_finite():
        issues.append(SimulationIssue("NON_FINITE_DECIMAL", f"{field_name} deve ser finito (sem NaN/Infinity).", field_name))
        return None
    return d


def _validate_timezone(tz: Optional[str], issues: list[SimulationIssue]) -> Optional[str]:
    if tz is None or not str(tz).strip():
        return None
    tz_clean = str(tz).strip()
    try:
        ZoneInfo(tz_clean)
    except ZoneInfoNotFoundError:
        issues.append(SimulationIssue("INVALID_TIMEZONE", f"Fuso horário IANA inválido: {tz_clean}.", "timezone"))
        return None
    return tz_clean


def _compute_levers(
    *,
    media_target: Decimal,
    revenue_base: RevenueBase,
    sessions_base: Optional[Decimal],
    q: Optional[Decimal],
    T: Optional[Decimal],
    a: Optional[Decimal],
    r: Optional[Decimal],
) -> IsolatedLevers:
    """Calculate single-lever requirements holding all other inputs fixed."""
    factor: Optional[Decimal]
    if revenue_base == RevenueBase.CAPTURED:
        factor = _ONE
    elif revenue_base == RevenueBase.PAID:
        factor = a if (a is not None and a > _ZERO) else None
    else:
        if a is not None and a > _ZERO and r is not None and (_ONE - r) > _ZERO:
            factor = a * (_ONE - r)
        else:
            factor = None

    # 1. Required sessions (holding q, T, factor fixed)
    req_sessions: Optional[IsolatedLeverRequirement] = None
    if q is not None and q > _ZERO and T is not None and T > _ZERO and factor is not None:
        s_req = media_target / (q * T * factor)
        req_sessions = IsolatedLeverRequirement(
            value=s_req,
            display=_round_count3(s_req),
            feasible=True,
        )
    else:
        req_sessions = IsolatedLeverRequirement(
            value=None,
            display=None,
            feasible=False,
            reason="ZERO_OR_MISSING_DENOMINATOR",
        )

    # 2. Required conversion rate (holding sessions_base, T, factor fixed)
    req_conv: Optional[IsolatedLeverRequirement] = None
    if sessions_base is not None and sessions_base > _ZERO and T is not None and T > _ZERO and factor is not None:
        q_req = media_target / (sessions_base * T * factor)
        feasible = q_req <= _ONE
        req_conv = IsolatedLeverRequirement(
            value=q_req,
            display=_round_ratio4(q_req),
            feasible=feasible,
            reason=None if feasible else "CONVERSION_EXCEEDS_100_PCT",
        )
    elif sessions_base is not None:
        req_conv = IsolatedLeverRequirement(
            value=None,
            display=None,
            feasible=False,
            reason="ZERO_OR_MISSING_DENOMINATOR",
        )

    # 3. Required average ticket (holding sessions_base, q, factor fixed)
    req_ticket: Optional[IsolatedLeverRequirement] = None
    if sessions_base is not None and sessions_base > _ZERO and q is not None and q > _ZERO and factor is not None:
        t_req = media_target / (sessions_base * q * factor)
        req_ticket = IsolatedLeverRequirement(
            value=t_req,
            display=_round_money(t_req),
            feasible=True,
        )
    elif sessions_base is not None:
        req_ticket = IsolatedLeverRequirement(
            value=None,
            display=None,
            feasible=False,
            reason="ZERO_OR_MISSING_DENOMINATOR",
        )

    # 4. Required approval rate by value (holding sessions_base, q, T, r fixed; only for paid/net)
    req_appr: Optional[IsolatedLeverRequirement] = None
    if revenue_base in (RevenueBase.PAID, RevenueBase.NET) and sessions_base is not None:
        net_mult = _ONE if revenue_base == RevenueBase.PAID else ((_ONE - r) if r is not None else None)
        if (
            sessions_base > _ZERO
            and q is not None and q > _ZERO
            and T is not None and T > _ZERO
            and net_mult is not None and net_mult > _ZERO
        ):
            a_req = media_target / (sessions_base * q * T * net_mult)
            feasible = a_req <= _ONE
            req_appr = IsolatedLeverRequirement(
                value=a_req,
                display=_round_ratio4(a_req),
                feasible=feasible,
                reason=None if feasible else "APPROVAL_EXCEEDS_100_PCT",
            )
        else:
            req_appr = IsolatedLeverRequirement(
                value=None,
                display=None,
                feasible=False,
                reason="ZERO_OR_MISSING_DENOMINATOR",
            )

    return IsolatedLevers(
        required_sessions=req_sessions,
        required_conversion_rate=req_conv,
        required_average_ticket=req_ticket,
        required_approval_rate_value=req_appr,
    )


def simulate_goal_scenario(inp: SimulationInput) -> SimulationResult:
    """Execute a pure Decimal goal simulation in direct or inverse mode (§6.13.2).

    Never raises on mathematical edge cases (zero denominators, missing inputs,
    out-of-range percentages) — always returns a structured `SimulationResult`
    with explicit `status` (`OK`, `INFEASIBLE`, or `UNAVAILABLE`), `issues`,
    `warnings`, exact `raw` Decimals, and presentation-rounded `display` values.
    """
    issues: list[SimulationIssue] = []
    warnings: list[SimulationIssue] = []

    scope = inp.scope_mode
    direction = inp.direction
    base = inp.revenue_base

    cps_interp = (
        "efficiency_ratio_not_causal"
        if scope == ScopeMode.BLENDED
        else "paid_media_session_cost"
    )
    eff_label = (
        "MER_PROJETADO"
        if scope == ScopeMode.BLENDED
        else "RAZAO_RECEITA_MIDIA_COMPATIVEL"
    )

    if inp.is_incomplete_month:
        warnings.append(
            SimulationIssue(
                "INCOMPLETE_MONTH_BASELINE",
                "Premissas baseadas em mês incompleto: validar cobertura e maturidade antes de aprovar.",
                "is_incomplete_month",
            )
        )

    if inp.missing_sources:
        missing_str = ", ".join(sorted(set(s.strip() for s in inp.missing_sources if str(s).strip())))
        if missing_str:
            warnings.append(
                SimulationIssue(
                    "MISSING_CANONICAL_SOURCES",
                    f"Fontes ausentes declaradas no cenário: {missing_str}. Não fabricar histórico ausente.",
                    "missing_sources",
                )
            )

    tz_valid = _validate_timezone(inp.timezone, issues)

    # Parse all numeric fields strictly as Decimal
    I_in = _parse_decimal(inp.investment, "investment", issues)
    c_in = _parse_decimal(inp.cps, "cps", issues)
    S_in = _parse_decimal(inp.sessions, "sessions", issues)
    q = _parse_decimal(inp.conversion_rate, "conversion_rate", issues)
    T = _parse_decimal(inp.average_ticket, "average_ticket", issues)
    a = _parse_decimal(inp.approval_rate_value, "approval_rate_value", issues)
    a_orders = _parse_decimal(inp.approval_rate_orders, "approval_rate_orders", issues)
    r = _parse_decimal(inp.reversal_rate, "reversal_rate", issues)
    M = _parse_decimal(inp.target_revenue, "target_revenue", issues)
    target_mer = _parse_decimal(inp.target_mer, "target_mer", issues)
    max_budget = _parse_decimal(inp.max_investment_limit, "max_investment_limit", issues)
    sep_non_paid = _parse_decimal(inp.separate_non_paid_revenue, "separate_non_paid_revenue", issues)

    def _fail(status: SimulationStatus, raw: Optional[SimulationMetrics] = None, levers: Optional[IsolatedLevers] = None) -> SimulationResult:
        m = raw or SimulationMetrics()
        return SimulationResult(
            status=status,
            calculation_version=CALCULATION_VERSION,
            scope_mode=scope,
            direction=direction,
            revenue_base=base,
            preset=inp.preset,
            cps_interpretation=cps_interp,
            efficiency_metric_label=eff_label,
            timezone=tz_valid,
            raw=m,
            display=_build_display(m),
            levers=levers,
            issues=tuple(issues),
            warnings=tuple(warnings),
        )

    if issues:
        return _fail(SimulationStatus.INFEASIBLE)

    # Validate separate organic/direct revenue exclusivity guard (§6.13.2)
    if sep_non_paid is not None:
        if sep_non_paid < _ZERO:
            issues.append(
                SimulationIssue(
                    "NEGATIVE_SEPARATE_NON_PAID_REVENUE",
                    "Receita orgânica/direta separada não pode ser negativa.",
                    "separate_non_paid_revenue",
                )
            )
            return _fail(SimulationStatus.INFEASIBLE)
        if sep_non_paid > _ZERO:
            if (
                scope != ScopeMode.MEDIA
                or not inp.channel_groups_exclusive
                or not (inp.attribution_model and inp.attribution_model.strip())
            ):
                issues.append(
                    SimulationIssue(
                        "SEPARATE_NON_PAID_REVENUE_REQUIRES_EXCLUSIVE_MEDIA_MODEL",
                        "Só é permitido somar receita orgânica/direta separada no modo 'media' com "
                        "grupos de canais exclusivos e modelo de associação explícito.",
                        "separate_non_paid_revenue",
                    )
                )
                return _fail(SimulationStatus.INFEASIBLE)

    # Validate optional constraint bounds
    if target_mer is not None and target_mer <= _ZERO:
        issues.append(SimulationIssue("NON_POSITIVE_TARGET_MER", "target_mer deve ser maior que zero.", "target_mer"))
        return _fail(SimulationStatus.INFEASIBLE)
    if max_budget is not None and max_budget < _ZERO:
        issues.append(
            SimulationIssue(
                "NEGATIVE_MAX_INVESTMENT_LIMIT",
                "max_investment_limit não pode ser negativo.",
                "max_investment_limit",
            )
        )
        return _fail(SimulationStatus.INFEASIBLE)

    # Validate optional order-approval rate
    if a_orders is not None and (a_orders < _ZERO or a_orders > _ONE):
        issues.append(
            SimulationIssue(
                "INVALID_APPROVAL_RATE_ORDERS",
                "approval_rate_orders deve estar entre 0 e 1.",
                "approval_rate_orders",
            )
        )
        return _fail(SimulationStatus.INFEASIBLE)

    # Validate optional value-approval & reversal bounds
    if a is not None and (a < _ZERO or a > _ONE):
        issues.append(
            SimulationIssue(
                "INVALID_APPROVAL_RATE_VALUE",
                "approval_rate_value deve estar entre 0 e 1.",
                "approval_rate_value",
            )
        )
        return _fail(SimulationStatus.INFEASIBLE)
    if r is not None and (r < _ZERO or r > _ONE):
        issues.append(
            SimulationIssue(
                "INVALID_REVERSAL_RATE",
                "reversal_rate deve estar entre 0 e 1.",
                "reversal_rate",
            )
        )
        return _fail(SimulationStatus.INFEASIBLE)

    # Missing required rates for chosen revenue_base -> UNAVAILABLE (never fabricate!)
    if base in (RevenueBase.PAID, RevenueBase.NET) and a is None:
        issues.append(
            SimulationIssue(
                "MISSING_APPROVAL_RATE_VALUE",
                f"Base de receita '{base.value}' exige approval_rate_value explícito.",
                "approval_rate_value",
            )
        )
        return _fail(SimulationStatus.UNAVAILABLE)

    if base == RevenueBase.NET and r is None:
        issues.append(
            SimulationIssue(
                "MISSING_REVERSAL_RATE",
                "Base de receita 'net' exige reversal_rate explícito (não assumir 0 quando dado está ausente).",
                "reversal_rate",
            )
        )
        return _fail(SimulationStatus.UNAVAILABLE)

    # Validate conversion & ticket presence/bounds
    if q is None:
        issues.append(SimulationIssue("MISSING_CONVERSION_RATE", "conversion_rate é obrigatório.", "conversion_rate"))
        return _fail(SimulationStatus.UNAVAILABLE)
    if T is None:
        issues.append(SimulationIssue("MISSING_AVERAGE_TICKET", "average_ticket é obrigatório.", "average_ticket"))
        return _fail(SimulationStatus.UNAVAILABLE)

    if q < _ZERO or q > _ONE:
        issues.append(
            SimulationIssue(
                "INVALID_CONVERSION_RATE",
                "conversion_rate (pedidos captados / sessões) deve estar entre 0 e 1.",
                "conversion_rate",
            )
        )
        return _fail(SimulationStatus.INFEASIBLE)
    if T <= _ZERO:
        issues.append(SimulationIssue("NON_POSITIVE_TICKET", "average_ticket deve ser maior que zero.", "average_ticket"))
        return _fail(SimulationStatus.INFEASIBLE)

    # ── DIRECT MODE ──────────────────────────────────────────────────────────
    if direction == SimulationDirection.DIRECT:
        I_eff: Optional[Decimal]
        c_eff: Optional[Decimal]
        S_eff: Decimal

        if S_in is not None:
            if S_in < _ZERO:
                issues.append(SimulationIssue("NEGATIVE_SESSIONS", "sessions não pode ser negativo.", "sessions"))
                return _fail(SimulationStatus.INFEASIBLE)
            S_eff = S_in
            if I_in is not None:
                if I_in < _ZERO:
                    issues.append(SimulationIssue("NEGATIVE_INVESTMENT", "investment não pode ser negativo.", "investment"))
                    return _fail(SimulationStatus.INFEASIBLE)
                I_eff = I_in
                if S_eff > _ZERO:
                    implied_c = I_eff / S_eff
                    if c_in is not None:
                        if c_in < _ZERO:
                            issues.append(SimulationIssue("NEGATIVE_CPS", "cps não pode ser negativo.", "cps"))
                            return _fail(SimulationStatus.INFEASIBLE)
                        if abs(c_in - implied_c) > Decimal("0.0001"):
                            issues.append(
                                SimulationIssue(
                                    "CONFLICTING_INVESTMENT_SESSIONS_CPS",
                                    "investment, sessions e cps informados simultaneamente são inconsistentes (I / S != c).",
                                    "cps",
                                )
                            )
                            return _fail(SimulationStatus.INFEASIBLE)
                    c_eff = implied_c
                else:
                    c_eff = None
                    if I_eff > _ZERO:
                        warnings.append(
                            SimulationIssue(
                                "ZERO_SESSIONS_WITH_SPEND",
                                "Investimento > 0 com sessões = 0: CPS efetivo indisponível (denominador zero).",
                                "sessions",
                            )
                        )
            elif c_in is not None:
                if c_in < _ZERO:
                    issues.append(SimulationIssue("NEGATIVE_CPS", "cps não pode ser negativo.", "cps"))
                    return _fail(SimulationStatus.INFEASIBLE)
                c_eff = c_in
                I_eff = S_eff * c_eff
            else:
                I_eff = None
                c_eff = None
        else:
            if I_in is None or c_in is None:
                issues.append(
                    SimulationIssue(
                        "MISSING_TRAFFIC_OR_INVESTMENT_INPUTS",
                        "Modo direto exige (investment e cps) ou sessions diretamente.",
                        "investment",
                    )
                )
                return _fail(SimulationStatus.UNAVAILABLE)
            if I_in < _ZERO:
                issues.append(SimulationIssue("NEGATIVE_INVESTMENT", "investment não pode ser negativo.", "investment"))
                return _fail(SimulationStatus.INFEASIBLE)
            if c_in <= _ZERO:
                issues.append(
                    SimulationIssue(
                        "NON_POSITIVE_CPS",
                        "cps deve ser maior que zero para derivar S = I / c (evita divisão por zero).",
                        "cps",
                    )
                )
                return _fail(SimulationStatus.INFEASIBLE)
            I_eff = I_in
            c_eff = c_in
            S_eff = I_eff / c_eff

        P = S_eff * q
        R_cap = P * T
        R_paid = (R_cap * a) if a is not None else None
        R_net = (R_paid * (_ONE - r)) if (R_paid is not None and r is not None) else None
        P_paid = (P * a_orders) if a_orders is not None else None

        if base == RevenueBase.CAPTURED:
            R_target = R_cap
        elif base == RevenueBase.PAID:
            R_target = R_paid
        else:
            R_target = R_net

        combined_rev = (
            (R_target + sep_non_paid)
            if (R_target is not None and sep_non_paid is not None and sep_non_paid > _ZERO)
            else R_target
        )

        # Ratios — NEVER divide by zero!
        cpa_cap = (I_eff / P) if (I_eff is not None and P > _ZERO) else None
        cpa_paid = (I_eff / P_paid) if (I_eff is not None and P_paid is not None and P_paid > _ZERO) else None
        proj_mer = (R_target / I_eff) if (I_eff is not None and I_eff > _ZERO and R_target is not None) else None

        if I_eff == _ZERO:
            warnings.append(
                SimulationIssue(
                    "ZERO_INVESTMENT_RATIOS_UNAVAILABLE",
                    "Orçamento zero: MER projetado indisponível (denominador zero).",
                    "investment",
                )
            )
        if a is not None and a_orders is None and I_eff is not None and I_eff > _ZERO:
            warnings.append(
                SimulationIssue(
                    "CPA_PAID_REQUIRES_ORDER_APPROVAL_RATE",
                    "CPA pago mantido indisponível porque exige taxa de aprovação por pedidos (approval_rate_orders), não por valor.",
                    "approval_rate_orders",
                )
            )

        i_max_mer = (R_target / target_mer) if (target_mer is not None and R_target is not None) else None

        raw_metrics = SimulationMetrics(
            investment=I_eff,
            cps=c_eff,
            sessions=S_eff,
            orders_captured=P,
            orders_paid=P_paid,
            revenue_captured=R_cap,
            revenue_paid=R_paid,
            revenue_net=R_net,
            target_base_revenue=R_target,
            combined_revenue=combined_rev,
            cpa_captured=cpa_cap,
            cpa_paid=cpa_paid,
            projected_mer=proj_mer,
            max_investment_by_mer=i_max_mer,
        )

        levers = None
        if M is not None and M > _ZERO:
            media_target = M - (sep_non_paid or _ZERO)
            if media_target > _ZERO:
                levers = _compute_levers(
                    media_target=media_target,
                    revenue_base=base,
                    sessions_base=S_eff,
                    q=q,
                    T=T,
                    a=a,
                    r=r,
                )

        # Check constraints without silently mutating inputs
        if i_max_mer is not None and I_eff is not None and I_eff > i_max_mer:
            issues.append(
                SimulationIssue(
                    "INVESTMENT_EXCEEDS_MER_LIMIT",
                    f"Investimento ({_round_money(I_eff)}) excede o teto compatível com MER alvo ({_round_money(i_max_mer)}).",
                    "target_mer",
                )
            )
            return _fail(SimulationStatus.INFEASIBLE, raw=raw_metrics, levers=levers)

        if max_budget is not None and I_eff is not None and I_eff > max_budget:
            issues.append(
                SimulationIssue(
                    "INVESTMENT_EXCEEDS_BUDGET_LIMIT",
                    f"Investimento ({_round_money(I_eff)}) excede o limite de mídia ({_round_money(max_budget)}).",
                    "max_investment_limit",
                )
            )
            return _fail(SimulationStatus.INFEASIBLE, raw=raw_metrics, levers=levers)

        return SimulationResult(
            status=SimulationStatus.OK,
            calculation_version=CALCULATION_VERSION,
            scope_mode=scope,
            direction=direction,
            revenue_base=base,
            preset=inp.preset,
            cps_interpretation=cps_interp,
            efficiency_metric_label=eff_label,
            timezone=tz_valid,
            raw=raw_metrics,
            display=_build_display(raw_metrics),
            levers=levers,
            issues=(),
            warnings=tuple(warnings),
        )

    # ── INVERSE MODE ─────────────────────────────────────────────────────────
    if M is None:
        issues.append(
            SimulationIssue(
                "MISSING_TARGET_REVENUE",
                "Modo inverso exige target_revenue (meta M).",
                "target_revenue",
            )
        )
        return _fail(SimulationStatus.UNAVAILABLE)
    if M <= _ZERO:
        issues.append(
            SimulationIssue(
                "NON_POSITIVE_TARGET_REVENUE",
                "target_revenue (meta M) deve ser maior que zero no modo inverso.",
                "target_revenue",
            )
        )
        return _fail(SimulationStatus.INFEASIBLE)

    if c_in is None:
        issues.append(
            SimulationIssue(
                "MISSING_CPS",
                "Modo inverso exige cps para calcular o investimento requerido I_req = S_req * c.",
                "cps",
            )
        )
        return _fail(SimulationStatus.UNAVAILABLE)
    if c_in <= _ZERO:
        issues.append(
            SimulationIssue(
                "NON_POSITIVE_CPS",
                "cps deve ser maior que zero no modo inverso.",
                "cps",
            )
        )
        return _fail(SimulationStatus.INFEASIBLE)

    if q <= _ZERO:
        issues.append(
            SimulationIssue(
                "ZERO_CONVERSION_DENOMINATOR",
                "conversion_rate igual a zero torna o denominador nulo no modo inverso.",
                "conversion_rate",
            )
        )
        return _fail(SimulationStatus.INFEASIBLE)

    if base in (RevenueBase.PAID, RevenueBase.NET) and a <= _ZERO:
        issues.append(
            SimulationIssue(
                "ZERO_APPROVAL_DENOMINATOR",
                "approval_rate_value igual a zero torna impossível atingir meta paga/líquida.",
                "approval_rate_value",
            )
        )
        return _fail(SimulationStatus.INFEASIBLE)

    if base == RevenueBase.NET and r >= _ONE:
        issues.append(
            SimulationIssue(
                "FULL_REVERSAL_DENOMINATOR",
                "reversal_rate igual a 100% zera (1 - r) e torna impossível atingir meta líquida.",
                "reversal_rate",
            )
        )
        return _fail(SimulationStatus.INFEASIBLE)

    media_target = M - (sep_non_paid or _ZERO)
    if media_target <= _ZERO:
        issues.append(
            SimulationIssue(
                "SEPARATE_NON_PAID_REVENUE_EXCEEDS_TARGET",
                "Receita orgânica/direta separada já iguala ou supera a meta total M.",
                "separate_non_paid_revenue",
            )
        )
        return _fail(SimulationStatus.INFEASIBLE)

    if base == RevenueBase.CAPTURED:
        factor = _ONE
    elif base == RevenueBase.PAID:
        assert a is not None
        factor = a
    else:
        assert a is not None and r is not None
        factor = a * (_ONE - r)

    rev_per_session = q * T * factor
    S_req = media_target / rev_per_session
    I_req = S_req * c_in

    P = S_req * q
    R_cap = P * T
    R_paid = (R_cap * a) if a is not None else None
    R_net = (R_paid * (_ONE - r)) if (R_paid is not None and r is not None) else None
    P_paid = (P * a_orders) if a_orders is not None else None

    cpa_cap = I_req / P
    cpa_paid = (I_req / P_paid) if (P_paid is not None and P_paid > _ZERO) else None
    proj_mer = media_target / I_req
    i_max_mer = (media_target / target_mer) if target_mer is not None else None

    if a is not None and a_orders is None:
        warnings.append(
            SimulationIssue(
                "CPA_PAID_REQUIRES_ORDER_APPROVAL_RATE",
                "CPA pago mantido indisponível porque exige taxa de aprovação por pedidos (approval_rate_orders), não por valor.",
                "approval_rate_orders",
            )
        )

    raw_metrics = SimulationMetrics(
        investment=I_req,
        cps=c_in,
        sessions=S_req,
        orders_captured=P,
        orders_paid=P_paid,
        revenue_captured=R_cap,
        revenue_paid=R_paid,
        revenue_net=R_net,
        target_base_revenue=media_target,
        combined_revenue=M,
        cpa_captured=cpa_cap,
        cpa_paid=cpa_paid,
        projected_mer=proj_mer,
        max_investment_by_mer=i_max_mer,
    )

    levers = _compute_levers(
        media_target=media_target,
        revenue_base=base,
        sessions_base=S_in,
        q=q,
        T=T,
        a=a,
        r=r,
    )

    # Check MER & budget constraints without adjusting inputs silently
    if i_max_mer is not None and I_req > i_max_mer:
        issues.append(
            SimulationIssue(
                "INVESTMENT_EXCEEDS_MER_LIMIT",
                f"Investimento requerido ({_round_money(I_req)}) excede o limite de MER alvo ({_round_money(i_max_mer)}).",
                "target_mer",
            )
        )
        return _fail(SimulationStatus.INFEASIBLE, raw=raw_metrics, levers=levers)

    if max_budget is not None and I_req > max_budget:
        issues.append(
            SimulationIssue(
                "INVESTMENT_EXCEEDS_BUDGET_LIMIT",
                f"Investimento requerido ({_round_money(I_req)}) excede o limite de orçamento ({_round_money(max_budget)}).",
                "max_investment_limit",
            )
        )
        return _fail(SimulationStatus.INFEASIBLE, raw=raw_metrics, levers=levers)

    return SimulationResult(
        status=SimulationStatus.OK,
        calculation_version=CALCULATION_VERSION,
        scope_mode=scope,
        direction=direction,
        revenue_base=base,
        preset=inp.preset,
        cps_interpretation=cps_interp,
        efficiency_metric_label=eff_label,
        timezone=tz_valid,
        raw=raw_metrics,
        display=_build_display(raw_metrics),
        levers=levers,
        issues=(),
        warnings=tuple(warnings),
    )


def compare_scenarios(
    baseline: SimulationResult,
    scenario: SimulationResult,
    *,
    hypothetical_approval_change: bool = False,
) -> ScenarioDelta:
    """Compute exact financial deltas between a scenario and a baseline (rounded at presentation)."""
    if baseline.status != SimulationStatus.OK or scenario.status != SimulationStatus.OK:
        return ScenarioDelta(
            status=SimulationStatus.UNAVAILABLE,
            delta_investment=None,
            delta_sessions=None,
            delta_orders_captured=None,
            delta_revenue_captured=None,
            delta_revenue_paid=None,
            delta_revenue_net=None,
            delta_target_base_revenue=None,
            delta_projected_mer=None,
            is_hypothetical_approval_delta=hypothetical_approval_change,
            note="Comparação indisponível porque baseline ou cenário não está no estado OK.",
        )

    def _diff_money(a_val: Optional[Decimal], b_val: Optional[Decimal]) -> Optional[Decimal]:
        if a_val is None or b_val is None:
            return None
        return _round_money(b_val - a_val)

    def _diff_count(a_val: Optional[Decimal], b_val: Optional[Decimal]) -> Optional[Decimal]:
        if a_val is None or b_val is None:
            return None
        return _round_count3(b_val - a_val)

    def _diff_ratio(a_val: Optional[Decimal], b_val: Optional[Decimal]) -> Optional[Decimal]:
        if a_val is None or b_val is None:
            return None
        return _round_ratio4(b_val - a_val)

    note = (
        "Diferença baseada em taxa de aprovação hipotética — não representa lucro nem benefício observado."
        if hypothetical_approval_change
        else None
    )

    return ScenarioDelta(
        status=SimulationStatus.OK,
        delta_investment=_diff_money(baseline.raw.investment, scenario.raw.investment),
        delta_sessions=_diff_count(baseline.raw.sessions, scenario.raw.sessions),
        delta_orders_captured=_diff_count(baseline.raw.orders_captured, scenario.raw.orders_captured),
        delta_revenue_captured=_diff_money(baseline.raw.revenue_captured, scenario.raw.revenue_captured),
        delta_revenue_paid=_diff_money(baseline.raw.revenue_paid, scenario.raw.revenue_paid),
        delta_revenue_net=_diff_money(baseline.raw.revenue_net, scenario.raw.revenue_net),
        delta_target_base_revenue=_diff_money(
            baseline.raw.target_base_revenue, scenario.raw.target_base_revenue
        ),
        delta_projected_mer=_diff_ratio(baseline.raw.projected_mer, scenario.raw.projected_mer),
        is_hypothetical_approval_delta=hypothetical_approval_change,
        note=note,
    )
