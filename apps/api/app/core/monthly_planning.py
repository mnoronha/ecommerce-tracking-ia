"""Monthly Planning service (baseline, §6.13.2 Decimal simulator, daily tracking & fees)."""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..database import get_supabase, paginate_query
from ..services.goal_simulator import (
    RevenueBase,
    ScopeMode,
    SimulationDirection,
    SimulationInput,
    simulate_goal_scenario,
)
from .economics import compute_break_even_roas, get_client_economics

_BRT = ZoneInfo("America/Sao_Paulo")


def _dec(val: Any) -> Optional[Decimal]:
    if val is None or val == "":
        return None
    try:
        return Decimal(str(val))
    except Exception:
        return None


def _round2(val: Optional[Decimal]) -> Optional[float]:
    if val is None:
        return None
    return float(val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _month_bounds(month_ref: str) -> tuple[date, date, int]:
    year_s, mon_s = month_ref.split("-", 1)
    y, m = int(year_s), int(mon_s)
    days = calendar.monthrange(y, m)[1]
    return date(y, m, 1), date(y, m, days), days


def _fetch_ga4_sessions_30d(sb, client_id: str, start_iso: str, end_iso: str) -> Optional[int]:
    try:
        rows = (
            sb.table("core_metric_snapshots")
            .select("metrics")
            .eq("client_id", client_id)
            .gte("period_end", start_iso)
            .lte("period_end", end_iso)
            .order("period_end", desc=True)
            .limit(35)
            .execute()
        ).data or []
        total = 0
        found = False
        for r in rows:
            m = r.get("metrics") or {}
            if isinstance(m, dict) and m.get("ga4_sessions") is not None:
                total += int(float(m["ga4_sessions"]))
                found = True
        return total if found else None
    except Exception:
        return None


def compute_monthly_baseline(
    sb,
    client_uuid: str,
    client_id: str,
    *,
    lookback_days: int = 30,
    today_brt: Optional[date] = None,
) -> dict[str, Any]:
    """Compute 30d closed baseline from `core_daily_reconciliation` & `core_client_truth`."""
    ref_today = today_brt or datetime.now(_BRT).date()
    end_d = ref_today - timedelta(days=1)
    start_d = end_d - timedelta(days=lookback_days - 1)

    rows = paginate_query(
        lambda: (
            sb.table("core_daily_reconciliation")
            .select(
                "date, channel_scope, orders_count, cancelled_orders_count, "
                "net_merchandise_revenue_v2, shipping_total, ad_spend_total"
            )
            .eq("client_id", client_uuid)
            .gte("date", start_d.isoformat())
            .lte("date", end_d.isoformat())
            .order("date")
        ),
        order_by=None,
    )

    online_rows = [r for r in rows if r.get("channel_scope") == "online"]
    total_rows = [r for r in rows if r.get("channel_scope") == "total"]
    src_rows = online_rows or total_rows

    orders_paid = sum(int(r.get("orders_count") or 0) for r in src_rows)
    orders_cancelled = sum(int(r.get("cancelled_orders_count") or 0) for r in src_rows)
    rev_online = sum((Decimal(str(r.get("net_merchandise_revenue_v2") or 0)) for r in online_rows), Decimal("0"))
    rev_total = sum((Decimal(str(r.get("net_merchandise_revenue_v2") or 0)) for r in (total_rows or online_rows)), Decimal("0"))
    shipping_total = sum((Decimal(str(r.get("shipping_total") or 0)) for r in src_rows), Decimal("0"))
    spend_total = sum((Decimal(str(r.get("ad_spend_total") or 0)) for r in (total_rows or online_rows)), Decimal("0"))

    truth_rows = (
        sb.table("core_client_truth")
        .select("client_truth")
        .eq("client_id", client_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    ).data or []
    econ = get_client_economics(truth_rows[0].get("client_truth") if truth_rows else None)

    avg_ticket = (rev_online / Decimal(orders_paid)) if orders_paid > 0 else None
    avg_shipping = (shipping_total / Decimal(orders_paid)) if orders_paid > 0 else None
    total_created = orders_paid + orders_cancelled
    approval_orders = (Decimal(orders_paid) / Decimal(total_created)) if total_created > 0 else None
    mer_online = (rev_online / spend_total) if spend_total > 0 else None
    sessions = _fetch_ga4_sessions_30d(sb, client_id, start_d.isoformat(), end_d.isoformat())
    conv_rate = (Decimal(orders_paid) / Decimal(sessions)) if (sessions and sessions > 0) else None
    cps = (spend_total / Decimal(sessions)) if (sessions and sessions > 0) else None

    return {
        "period_start": start_d.isoformat(),
        "period_end": end_d.isoformat(),
        "days_with_data": len({r.get("date") for r in src_rows}),
        "orders_paid_30d": orders_paid,
        "orders_cancelled_30d": orders_cancelled,
        "approval_rate_orders": float(approval_orders.quantize(Decimal("0.0001"))) if approval_orders is not None else None,
        "revenue_v2_online_30d": _round2(rev_online),
        "revenue_v2_total_30d": _round2(rev_total),
        "ad_spend_total_30d": _round2(spend_total),
        "mer_online_30d": _round2(mer_online),
        "avg_ticket_brl": _round2(avg_ticket),
        "avg_shipping_brl": _round2(avg_shipping),
        "sessions_30d": sessions,
        "conversion_rate": float(conv_rate.quantize(Decimal("0.0001"))) if conv_rate is not None else None,
        "cps_brl": _round2(cps),
        "margin_pct": econ.get("avg_margin_pct"),
        "break_even_roas": econ.get("break_even_roas"),
    }


def simulate_monthly_plan(payload: dict[str, Any]) -> dict[str, Any]:
    """Run §6.13.2 pure Decimal simulator + payment fee & shipping net calculation."""
    scope = ScopeMode(str(payload.get("scope_mode") or "blended").lower())
    direction = SimulationDirection(str(payload.get("direction") or "inverse").lower())
    rev_base = RevenueBase(str(payload.get("revenue_base") or "paid").lower())

    inp = SimulationInput(
        scope_mode=scope,
        direction=direction,
        revenue_base=rev_base,
        investment=_dec(payload.get("investment")),
        cps=_dec(payload.get("cps")),
        sessions=_dec(payload.get("sessions")),
        conversion_rate=_dec(payload.get("conversion_rate")),
        average_ticket=_dec(payload.get("average_ticket")),
        approval_rate_value=_dec(payload.get("approval_rate_value") or "1"),
        approval_rate_orders=_dec(payload.get("approval_rate_orders") or "1"),
        reversal_rate=_dec(payload.get("reversal_rate") or "0"),
        target_revenue=_dec(payload.get("target_revenue")),
        target_mer=_dec(payload.get("target_mer")),
        max_investment_limit=_dec(payload.get("max_investment_limit")),
        timezone="America/Sao_Paulo",
    )
    res = simulate_goal_scenario(inp)
    disp = res.display
    m = res.raw

    fee_pct = _dec(payload.get("payment_fee_pct") or "0") or Decimal("0")
    ship_brl = _dec(payload.get("avg_shipping_brl") or "0") or Decimal("0")
    margin_pct = _dec(payload.get("margin_pct"))
    has_valid_margin = margin_pct is not None and Decimal("0") < margin_pct <= Decimal("100")

    sel_rev = m.target_base_revenue
    paid_orders = m.orders_paid or m.orders_captured or Decimal("0")
    fee_cost = (sel_rev * fee_pct / Decimal("100")) if sel_rev is not None else None
    ship_cost = (paid_orders * ship_brl) if sel_rev is not None else None
    net_after_fees = (
        (sel_rev - (fee_cost or Decimal("0")) - (ship_cost or Decimal("0")))
        if sel_rev is not None
        else None
    )
    est_gross_profit = (
        (net_after_fees * (margin_pct / Decimal("100")) - (m.investment or Decimal("0")))
        if (net_after_fees is not None and has_valid_margin)
        else None
    )
    break_even_roas = compute_break_even_roas(margin_pct) if has_valid_margin else None

    return {
        "status": res.status.value,
        "issues": [{"code": i.code, "message": i.message, "field": i.field} for i in res.issues],
        "investment": _round2(disp.investment if disp else None),
        "sessions": float(disp.sessions) if (disp and disp.sessions is not None) else None,
        "captured_orders": float(disp.orders_captured) if (disp and disp.orders_captured is not None) else None,
        "paid_orders": float(disp.orders_paid) if (disp and disp.orders_paid is not None) else None,
        "selected_revenue": _round2(disp.target_base_revenue if disp else None),
        "mer": _round2(disp.projected_mer if disp else None),
        "roas": _round2(disp.projected_mer if disp else None),
        "cpa_paid": _round2(disp.cpa_paid if disp else None),
        "payment_fee_cost_brl": _round2(fee_cost),
        "shipping_cost_brl": _round2(ship_cost),
        "net_revenue_after_fees_brl": _round2(net_after_fees),
        "margin_status": "OK" if has_valid_margin else "UNKNOWN",
        "margin_note": None if has_valid_margin else "Margem não informada",
        "break_even_roas": break_even_roas,
        "estimated_contribution_brl": _round2(est_gross_profit),
    }


def compute_daily_tracking(
    sb,
    client_uuid: str,
    month_ref: str,
    plan: Optional[dict[str, Any]],
    *,
    today_brt: Optional[date] = None,
) -> dict[str, Any]:
    """Compare daily planned vs realized revenue & ad spend within `month_ref`."""
    m_start, m_end, total_days = _month_bounds(month_ref)
    ref_today = today_brt or datetime.now(_BRT).date()
    closed_end = min(m_end, ref_today - timedelta(days=1))

    rows = paginate_query(
        lambda: (
            sb.table("core_daily_reconciliation")
            .select("date, channel_scope, orders_count, net_merchandise_revenue_v2, ad_spend_total")
            .eq("client_id", client_uuid)
            .gte("date", m_start.isoformat())
            .lte("date", m_end.isoformat())
            .order("date")
        ),
        order_by=None,
    )
    by_day_online = {str(r["date"]): r for r in rows if r.get("channel_scope") == "online"}
    by_day_total = {str(r["date"]): r for r in rows if r.get("channel_scope") == "total"}

    target_rev = float(plan["target_revenue_brl"]) if (plan and plan.get("target_revenue_brl") is not None) else None
    planned_spend = float(plan["planned_spend_brl"]) if (plan and plan.get("planned_spend_brl") is not None) else None
    daily_rev_target = round(target_rev / total_days, 2) if target_rev is not None else None
    daily_spend_target = round(planned_spend / total_days, 2) if planned_spend is not None else None

    days_list: list[dict[str, Any]] = []
    mtd_rev = 0.0
    mtd_spend = 0.0
    mtd_orders = 0
    closed_days = 0

    for idx in range(total_days):
        d = m_start + timedelta(days=idx)
        d_iso = d.isoformat()
        is_closed = d <= closed_end
        r_on = by_day_online.get(d_iso) or by_day_total.get(d_iso)
        r_tot = by_day_total.get(d_iso) or r_on
        rev_val = float(r_on["net_merchandise_revenue_v2"] or 0) if r_on else (0.0 if is_closed else None)
        sp_val = float(r_tot["ad_spend_total"] or 0) if r_tot else (0.0 if is_closed else None)
        ord_val = int(r_on["orders_count"] or 0) if r_on else (0 if is_closed else None)
        if is_closed:
            closed_days += 1
            mtd_rev += rev_val or 0.0
            mtd_spend += sp_val or 0.0
            mtd_orders += ord_val or 0
        days_list.append({
            "date": d_iso,
            "is_closed": is_closed,
            "planned_revenue_brl": daily_rev_target,
            "realized_revenue_brl": round(rev_val, 2) if rev_val is not None else None,
            "planned_spend_brl": daily_spend_target,
            "realized_spend_brl": round(sp_val, 2) if sp_val is not None else None,
            "orders_count": ord_val,
        })

    planned_mtd_rev = round(daily_rev_target * closed_days, 2) if daily_rev_target is not None else None
    planned_mtd_spend = round(daily_spend_target * closed_days, 2) if daily_spend_target is not None else None
    pacing_rev_pct = (
        round((mtd_rev / planned_mtd_rev) * 100.0, 2)
        if (planned_mtd_rev and planned_mtd_rev > 0)
        else None
    )
    projected_eom_rev = (
        round((mtd_rev / closed_days) * total_days, 2)
        if closed_days > 0
        else None
    )

    return {
        "month_ref": month_ref,
        "days_in_month": total_days,
        "closed_days": closed_days,
        "mtd_realized_revenue_brl": round(mtd_rev, 2),
        "mtd_planned_revenue_brl": planned_mtd_rev,
        "mtd_realized_spend_brl": round(mtd_spend, 2),
        "mtd_planned_spend_brl": planned_mtd_spend,
        "mtd_orders_count": mtd_orders,
        "revenue_pacing_pct": pacing_rev_pct,
        "projected_eom_revenue_brl": projected_eom_rev,
        "days": days_list,
    }


def get_monthly_planning_overview(
    client_uuid: str,
    client_id: str,
    month_ref: str,
    *,
    sb=None,
) -> dict[str, Any]:
    db = sb or get_supabase()
    plan_rows = (
        db.table("monthly_plans")
        .select("*")
        .eq("client_id", client_uuid)
        .eq("month_ref", month_ref)
        .limit(1)
        .execute()
    ).data or []
    plan = plan_rows[0] if plan_rows else None
    baseline = compute_monthly_baseline(db, client_uuid, client_id)
    daily = compute_daily_tracking(db, client_uuid, month_ref, plan)
    return {
        "client_id": client_id,
        "month_ref": month_ref,
        "plan": plan,
        "baseline": baseline,
        "daily_tracking": daily,
    }


def upsert_monthly_plan(
    client_uuid: str,
    client_id: str,
    month_ref: str,
    payload: dict[str, Any],
    *,
    updated_by: Optional[str] = None,
    sb=None,
) -> dict[str, Any]:
    db = sb or get_supabase()
    sim_inputs = dict(payload.get("simulator_inputs") or {})
    sim_inputs.setdefault("payment_fee_pct", payload.get("payment_fee_pct", 0))
    sim_inputs.setdefault("avg_shipping_brl", payload.get("avg_shipping_brl", 0))
    if payload.get("margin_pct") is not None:
        sim_inputs.setdefault("margin_pct", payload.get("margin_pct"))
    sim_out = simulate_monthly_plan(sim_inputs) if sim_inputs.get("average_ticket") else {}

    row = {
        "client_id": client_uuid,
        "month_ref": month_ref,
        "scope_mode": str(payload.get("scope_mode") or "blended"),
        "revenue_base": str(payload.get("revenue_base") or "paid"),
        "target_revenue_brl": payload.get("target_revenue_brl"),
        "planned_spend_brl": payload.get("planned_spend_brl"),
        "payment_fee_pct": float(payload.get("payment_fee_pct") or 0),
        "avg_shipping_brl": float(payload.get("avg_shipping_brl") or 0),
        "margin_pct": payload.get("margin_pct"),
        "simulator_inputs": sim_inputs,
        "simulator_output": sim_out,
        "updated_by": updated_by,
        "updated_at": datetime.now(_BRT).isoformat(),
    }
    res = db.table("monthly_plans").upsert([row], on_conflict="client_id,month_ref").execute()
    saved = (res.data or [row])[0]
    return {"client_id": client_id, "month_ref": month_ref, "plan": saved}
