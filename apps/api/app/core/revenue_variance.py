"""
Revenue Variance Diagnosis — Exact 3-Factor Shapley Decomposition (PRD V3 §6.3).

Decomposes net merchandise revenue change between a baseline period (0) and a
current period (1) across three multiplicative drivers:

    R = S * CR * AOV
    where CR = Orders / S, AOV = R / Orders

Using exact Shapley attribution across all 3! = 6 factor entry permutations in
`Decimal` arithmetic so that:

    delta_sessions + delta_conversion_rate + delta_aov == R_1 - R_0

with zero unexplained residual. Paired with deterministic, evidence-backed
hypotheses sourced strictly from canonical Core tables:
  - Media spend (`ad_spend` / `core_daily_reconciliation`)
  - Platform Change History (`core_change_log` — Google Ads & Meta Ads)
  - Stock & Feed Health (`merchant_feed_health_snapshots` — where available)
  - Tracking Health (`core_daily_reconciliation` — capture rate, webhooks, LGPD consent)
"""

from __future__ import annotations

import itertools
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from ..database import get_supabase, paginate_query
from .commercial_calendar import (
    build_commercial_calendar_warning,
    compute_pre_event_baseline,
    compute_yoy_baseline,
    detect_commercial_events,
)

logger = logging.getLogger(__name__)

_Q2 = Decimal("0.01")
_Q4 = Decimal("0.0001")
_Q6 = Decimal("0.000001")

ENUTRI_GA4_CONSENT_NOTE = (
    "Na Enutri, sessões e compras medidas no GA4 refletem apenas usuários que aceitaram "
    "cookies (consentimento LGPD). Variações nas sessões GA4 sem queda proporcional nos "
    "pedidos Shopify podem indicar oscilação na taxa de consentimento, e não queda real de demanda."
)

GENERIC_GA4_CONSENT_NOTE = (
    "Sessões medidas via GA4 dependem de consentimento de cookies (LGPD). "
    "Foram detectados eventos sem consentimento no período; interprete variações de Sessões/CR com essa ressalva."
)


def _D(val: Any) -> Decimal:
    if val is None:
        return Decimal("0")
    return Decimal(str(val))


def _q2(val: Decimal) -> Decimal:
    return val.quantize(_Q2, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class PeriodMetrics:
    sessions: Optional[Decimal]
    orders: Optional[Decimal]
    revenue: Optional[Decimal]


def decompose_revenue_shapley(
    baseline: PeriodMetrics,
    current: PeriodMetrics,
) -> dict[str, Any]:
    """Exact 3-factor Shapley decomposition of R = S * CR * AOV in Decimal.

    Returns `status = 'INSUFFICIENT_DATA'` whenever sessions or revenue are
    missing or sessions <= 0 in either period (never fabricates zero).
    """
    if (
        baseline.sessions is None
        or current.sessions is None
        or baseline.revenue is None
        or current.revenue is None
        or baseline.orders is None
        or current.orders is None
    ):
        return {
            "status": "INSUFFICIENT_DATA",
            "reason": "missing_sessions_orders_or_revenue",
            "delta_total": None,
            "contributions": None,
            "dominant_driver": None,
        }

    s0, o0, r0 = _D(baseline.sessions), _D(baseline.orders), _D(baseline.revenue)
    s1, o1, r1 = _D(current.sessions), _D(current.orders), _D(current.revenue)

    if s0 <= 0 or s1 <= 0:
        return {
            "status": "INSUFFICIENT_DATA",
            "reason": "non_positive_sessions",
            "delta_total": float(_q2(r1 - r0)),
            "contributions": None,
            "dominant_driver": None,
        }

    if o0 < 0 or o1 < 0 or r0 < 0 or r1 < 0:
        return {
            "status": "INSUFFICIENT_DATA",
            "reason": "negative_input_metrics",
            "delta_total": None,
            "contributions": None,
            "dominant_driver": None,
        }

    cr0 = o0 / s0
    cr1 = o1 / s1
    aov0 = (r0 / o0) if o0 > 0 else Decimal("0")
    aov1 = (r1 / o1) if o1 > 0 else Decimal("0")

    base_vec = {"sessions": s0, "conversion_rate": cr0, "aov": aov0}
    curr_vec = {"sessions": s1, "conversion_rate": cr1, "aov": aov1}
    factors = ("sessions", "conversion_rate", "aov")

    def _eval(vec: dict[str, Decimal]) -> Decimal:
        return vec["sessions"] * vec["conversion_rate"] * vec["aov"]

    totals: dict[str, Decimal] = {f: Decimal("0") for f in factors}
    perms = list(itertools.permutations(factors))
    n_perms = Decimal(len(perms))

    for perm in perms:
        state = dict(base_vec)
        prev_val = _eval(state)
        for factor in perm:
            state[factor] = curr_vec[factor]
            next_val = _eval(state)
            totals[factor] += next_val - prev_val
            prev_val = next_val

    exact_delta = r1 - r0
    exact_contribs = {f: totals[f] / n_perms for f in factors}

    # Quantize to 2 decimal places while preserving exact additivity (residual <= 0.02 absorbed by dominant factor)
    q_delta = _q2(exact_delta)
    q_contribs = {f: _q2(exact_contribs[f]) for f in factors}
    dominant = max(factors, key=lambda f: abs(exact_contribs[f]))
    rounding_diff = q_delta - sum(q_contribs.values(), Decimal("0"))
    if rounding_diff != 0:
        q_contribs[dominant] = _q2(q_contribs[dominant] + rounding_diff)

    if q_delta == 0 and all(v == 0 for v in q_contribs.values()):
        dominant_out = "flat"
    else:
        dominant_out = dominant

    def _pct_change(v0: Decimal, v1: Decimal) -> Optional[float]:
        if v0 == 0:
            return None
        return float(((v1 - v0) / v0 * Decimal("100")).quantize(_Q2, rounding=ROUND_HALF_UP))

    return {
        "status": "OK",
        "reason": None,
        "baseline": {
            "sessions": int(s0),
            "orders": int(o0),
            "revenue": float(_q2(r0)),
            "conversion_rate": float(cr0.quantize(_Q6, rounding=ROUND_HALF_UP)),
            "aov": float(_q2(aov0)),
        },
        "current": {
            "sessions": int(s1),
            "orders": int(o1),
            "revenue": float(_q2(r1)),
            "conversion_rate": float(cr1.quantize(_Q6, rounding=ROUND_HALF_UP)),
            "aov": float(_q2(aov1)),
        },
        "delta_total": float(q_delta),
        "delta_pct": _pct_change(r0, r1),
        "factor_changes_pct": {
            "sessions": _pct_change(s0, s1),
            "conversion_rate": _pct_change(cr0, cr1),
            "aov": _pct_change(aov0, aov1),
        },
        "contributions": {
            "sessions": float(q_contribs["sessions"]),
            "conversion_rate": float(q_contribs["conversion_rate"]),
            "aov": float(q_contribs["aov"]),
        },
        "dominant_driver": dominant_out,
    }


def build_variance_hypotheses(
    decomposition: dict[str, Any],
    *,
    spend_baseline: Optional[float] = None,
    spend_current: Optional[float] = None,
    google_changes_count: int = 0,
    meta_changes_count: int = 0,
    merchant_oos_baseline: Optional[int] = None,
    merchant_oos_current: Optional[int] = None,
    merchant_disapproved_current: Optional[int] = None,
    tracking_capture_rate: Optional[float] = None,
    webhooks_rejected_pct: Optional[float] = None,
    ga4_no_consent_count: int = 0,
    discounts_baseline: Optional[float] = None,
    discounts_current: Optional[float] = None,
) -> list[dict[str, Any]]:
    """Generate deterministic, evidence-backed hypotheses explaining the Shapley drivers."""
    if decomposition.get("status") != "OK":
        return []

    contribs = decomposition.get("contributions") or {}
    hypotheses: list[dict[str, Any]] = []

    # 1. Media investment shift (explains Sessions)
    if spend_baseline is not None and spend_current is not None and spend_baseline > 0:
        spend_delta_pct = round(((spend_current - spend_baseline) / spend_baseline) * 100.0, 1)
        if abs(spend_delta_pct) >= 10.0:
            direction = "redução" if spend_delta_pct < 0 else "aumento"
            hypotheses.append({
                "driver": "sessions",
                "category": "media",
                "confidence": "HIGH" if abs(spend_delta_pct) >= 20.0 else "MEDIUM",
                "summary": f"{direction.capitalize()} de {abs(spend_delta_pct):.1f}% no investimento total de mídia (R$ {spend_baseline:,.2f} → R$ {spend_current:,.2f}).",
                "evidence": {
                    "spend_baseline": round(spend_baseline, 2),
                    "spend_current": round(spend_current, 2),
                    "spend_delta_pct": spend_delta_pct,
                    "shapley_sessions": contribs.get("sessions"),
                },
            })

    # 2. Platform Change History (Google Ads + Meta Ads)
    total_changes = int(google_changes_count or 0) + int(meta_changes_count or 0)
    if total_changes > 0:
        parts = []
        if google_changes_count > 0:
            parts.append(f"{google_changes_count} no Google Ads")
        if meta_changes_count > 0:
            parts.append(f"{meta_changes_count} na Meta Ads")
        hypotheses.append({
            "driver": decomposition.get("dominant_driver") or "sessions",
            "category": "change_history",
            "confidence": "MEDIUM" if total_changes >= 5 else "LOW",
            "summary": f"Mudanças detectadas nas contas de mídia no período: {' e '.join(parts)}.",
            "evidence": {
                "google_changes": google_changes_count,
                "meta_changes": meta_changes_count,
            },
        })

    # 3. Stock / Merchant Feed Health (explains Conversion Rate & Sessions)
    if merchant_oos_baseline is not None and merchant_oos_current is not None:
        oos_delta = merchant_oos_current - merchant_oos_baseline
        if oos_delta >= 10 or (merchant_oos_baseline > 0 and oos_delta / merchant_oos_baseline >= 0.15):
            hypotheses.append({
                "driver": "conversion_rate",
                "category": "stock",
                "confidence": "HIGH" if oos_delta >= 50 else "MEDIUM",
                "summary": f"Aumento de itens fora de estoque no Google Merchant (+{oos_delta} itens: {merchant_oos_baseline} → {merchant_oos_current}).",
                "evidence": {
                    "out_of_stock_baseline": merchant_oos_baseline,
                    "out_of_stock_current": merchant_oos_current,
                    "disapproved_current": merchant_disapproved_current,
                },
            })
    elif merchant_disapproved_current and merchant_disapproved_current > 0:
        hypotheses.append({
            "driver": "sessions",
            "category": "stock",
            "confidence": "LOW",
            "summary": f"{merchant_disapproved_current} itens reprovados no Merchant Center podem limitar alcance de Shopping/PMax.",
            "evidence": {"disapproved_current": merchant_disapproved_current},
        })

    # 4. Tracking / Consent (explains observed GA4 Sessions / CR mismatch)
    if tracking_capture_rate is not None and tracking_capture_rate < 0.75:
        hypotheses.append({
            "driver": "conversion_rate",
            "category": "tracking",
            "confidence": "HIGH",
            "summary": f"Taxa de captura GA4 vs Shopify em {tracking_capture_rate * 100:.1f}% (< 75%): variação de CR/sessões pode conter ruído de mensuração.",
            "evidence": {
                "tracking_capture_rate": round(tracking_capture_rate, 4),
                "ga4_no_consent_count": ga4_no_consent_count,
            },
        })
    if webhooks_rejected_pct is not None and webhooks_rejected_pct >= 5.0:
        hypotheses.append({
            "driver": "conversion_rate",
            "category": "tracking",
            "confidence": "HIGH",
            "summary": f"{webhooks_rejected_pct:.1f}% dos webhooks Shopify foram rejeitados no período, podendo subestimar pedidos capturados.",
            "evidence": {"webhooks_rejected_pct": round(webhooks_rejected_pct, 2)},
        })

    # 5. Discounts / Pricing (explains AOV)
    if discounts_baseline is not None and discounts_current is not None and discounts_baseline > 0:
        disc_delta_pct = round(((discounts_current - discounts_baseline) / discounts_baseline) * 100.0, 1)
        if abs(disc_delta_pct) >= 20.0:
            direction = "aumento" if disc_delta_pct > 0 else "redução"
            hypotheses.append({
                "driver": "aov",
                "category": "pricing",
                "confidence": "MEDIUM",
                "summary": f"{direction.capitalize()} de {abs(disc_delta_pct):.1f}% em descontos aplicados nos pedidos (R$ {discounts_baseline:,.2f} → R$ {discounts_current:,.2f}).",
                "evidence": {
                    "discounts_baseline": round(discounts_baseline, 2),
                    "discounts_current": round(discounts_current, 2),
                    "shapley_aov": contribs.get("aov"),
                },
            })

    # Sort hypotheses: dominant driver first, then confidence HIGH -> MEDIUM -> LOW
    dom = decomposition.get("dominant_driver")
    conf_rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    hypotheses.sort(key=lambda h: (0 if h["driver"] == dom else 1, conf_rank.get(h["confidence"], 9)))
    return hypotheses


def _extract_snapshot_metric(metrics: Any, key: str) -> Optional[float]:
    if not isinstance(metrics, list):
        return None
    for m in metrics:
        if isinstance(m, dict) and m.get("metric_key") == key and m.get("value") is not None:
            try:
                return float(m["value"])
            except (TypeError, ValueError):
                return None
    return None


def _load_window_sessions(db, client_slug: str, start: date, end: date) -> tuple[Optional[float], str]:
    """Load GA4 sessions for `[start, end]` from exact or 1-day snapshots."""
    exact = (
        db.table("core_metric_snapshots")
        .select("metrics")
        .eq("client_id", client_slug)
        .eq("view", "live")
        .eq("period_start", start.isoformat())
        .eq("period_end", end.isoformat())
        .order("computed_at", desc=True)
        .limit(1)
        .execute()
    ).data or []
    if exact:
        val = _extract_snapshot_metric(exact[0].get("metrics"), "ga4_sessions")
        if val is not None:
            return val, "ga4_exact_snapshot"

    # Fallback: sum latest 1-day snapshots inside [start, end]
    daily = (
        db.table("core_metric_snapshots")
        .select("period_start, period_end, metrics, computed_at")
        .eq("client_id", client_slug)
        .eq("view", "live")
        .gte("period_start", start.isoformat())
        .lte("period_end", end.isoformat())
        .order("computed_at", desc=True)
        .execute()
    ).data or []

    by_day: dict[str, float] = {}
    for row in daily:
        ps = str(row.get("period_start") or "")[:10]
        pe = str(row.get("period_end") or "")[:10]
        if ps and ps == pe and ps not in by_day:
            val = _extract_snapshot_metric(row.get("metrics"), "ga4_sessions")
            if val is not None:
                by_day[ps] = val

    expected_days = (end - start).days + 1
    if len(by_day) >= max(1, expected_days - 1):
        return round(sum(by_day.values()), 2), "ga4_daily_snapshots"
    return None, "unavailable"


def _load_window_recon_or_snapshot(
    db, client_uuid: str, client_slug: str, start: date, end: date
) -> dict[str, Any]:
    """Load revenue v2, orders, spend, discounts, and tracking signals for `[start, end]`."""
    recon = (
        db.table("core_daily_reconciliation")
        .select(
            "date, orders_count, net_merchandise_revenue_v2, ad_spend_total, "
            "discounts_total, tracking_capture_rate, webhooks_received, webhooks_rejected, notes"
        )
        .eq("client_id", client_uuid)
        .eq("channel_scope", "online")
        .gte("date", start.isoformat())
        .lte("date", end.isoformat())
        .execute()
    ).data or []

    expected_days = (end - start).days + 1
    if len(recon) >= max(1, expected_days - 1):
        rev = sum(float(r.get("net_merchandise_revenue_v2") or 0.0) for r in recon)
        orders = sum(int(r.get("orders_count") or 0) for r in recon)
        spend = sum(float(r.get("ad_spend_total") or 0.0) for r in recon)
        discounts = sum(float(r.get("discounts_total") or 0.0) for r in recon)
        cap_vals = [float(r["tracking_capture_rate"]) for r in recon if r.get("tracking_capture_rate") is not None]
        wh_recv = sum(int(r.get("webhooks_received") or 0) for r in recon)
        wh_rej = sum(int(r.get("webhooks_rejected") or 0) for r in recon)
        no_consent = sum(
            int((r.get("notes") or {}).get("ga4_dispatch_no_consent") or 0)
            for r in recon
            if isinstance(r.get("notes"), dict)
        )
        return {
            "revenue": round(rev, 2),
            "orders": orders,
            "spend": round(spend, 2),
            "discounts": round(discounts, 2),
            "tracking_capture_rate": (sum(cap_vals) / len(cap_vals)) if cap_vals else None,
            "webhooks_rejected_pct": (wh_rej / wh_recv * 100.0) if wh_recv > 0 else 0.0,
            "ga4_no_consent_count": no_consent,
            "source": "core_daily_reconciliation",
        }

    # Fallback: exact or daily `core_metric_snapshots`
    exact = (
        db.table("core_metric_snapshots")
        .select("metrics")
        .eq("client_id", client_slug)
        .eq("view", "live")
        .eq("period_start", start.isoformat())
        .eq("period_end", end.isoformat())
        .order("computed_at", desc=True)
        .limit(1)
        .execute()
    ).data or []
    if exact:
        m = exact[0].get("metrics")
        rev = _extract_snapshot_metric(m, "revenue_business")
        orders = _extract_snapshot_metric(m, "orders_count")
        spend = _extract_snapshot_metric(m, "total_spend")
        if rev is None:
            rev = _extract_snapshot_metric(m, "ga4_revenue")
        if orders is None:
            orders = _extract_snapshot_metric(m, "ga4_purchases")
        return {
            "revenue": rev,
            "orders": int(orders) if orders is not None else None,
            "spend": spend,
            "discounts": None,
            "tracking_capture_rate": None,
            "webhooks_rejected_pct": None,
            "ga4_no_consent_count": 0,
            "source": "core_metric_snapshots",
        }

    return {
        "revenue": None,
        "orders": None,
        "spend": None,
        "discounts": None,
        "tracking_capture_rate": None,
        "webhooks_rejected_pct": None,
        "ga4_no_consent_count": 0,
        "source": "unavailable",
    }


def _load_client_calendar_config(db, client_slug: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Load optional per-client commercial calendar overrides from `core_client_truth`."""
    try:
        res = (
            db.table("core_client_truth")
            .select("client_truth")
            .eq("client_id", client_slug)
            .order("valid_from", desc=True)
            .limit(1)
            .execute()
        )
        rows = res.data or []
        if not rows or not isinstance(rows[0].get("client_truth"), dict):
            return [], []
        truth = rows[0]["client_truth"]
        extra = truth.get("commercial_calendar_events")
        disabled = truth.get("commercial_calendar_disabled_ids")
        return (
            extra if isinstance(extra, list) else [],
            [str(x) for x in disabled] if isinstance(disabled, list) else [],
        )
    except Exception:
        return [], []


def _summarize_alternative_option(
    *,
    mode: str,
    label: str,
    start: date,
    end: date,
    decomp: dict[str, Any],
    is_active: bool,
) -> dict[str, Any]:
    ok = decomp.get("status") == "OK"
    return {
        "mode": mode,
        "label": label,
        "baseline_period": {"start": start.isoformat(), "end": end.isoformat()},
        "available": ok,
        "unavailable_reason": None if ok else (decomp.get("reason") or "no_data"),
        "active": is_active,
        "delta_total": decomp.get("delta_total") if ok else None,
        "delta_pct": decomp.get("delta_pct") if ok else None,
        "dominant_driver": decomp.get("dominant_driver") if ok else None,
    }


def diagnose_client_revenue_variance(
    client_uuid: str,
    client_id: str,
    *,
    days: int = 7,
    compare_mode: str = "previous_period",
    reference_date: Optional[date] = None,
    sb=None,
) -> dict[str, Any]:
    """Assemble full agency-only Shapley revenue variance diagnosis + deterministic hypotheses.

    Supports `compare_mode`:
      - `previous_period` (default): trailing `days` vs immediately preceding `days`.
      - `pre_event`: trailing `days` vs `days` immediately before the commercial event.
      - `yoy`: trailing `days` vs same calendar dates in the previous year.
    """
    db = sb or get_supabase()
    n = max(1, min(int(days), 60))
    mode = compare_mode if compare_mode in ("previous_period", "pre_event", "yoy") else "previous_period"

    today = reference_date or datetime.now(timezone.utc).date()
    curr_end = today - timedelta(days=1)
    curr_start = curr_end - timedelta(days=n - 1)
    nat_base_end = curr_start - timedelta(days=1)
    nat_base_start = nat_base_end - timedelta(days=n - 1)

    extra_events, disabled_ids = _load_client_calendar_config(db, client_id)
    curr_events = detect_commercial_events(
        curr_start, curr_end, extra_events=extra_events, disabled_ids=disabled_ids
    )
    nat_base_events = detect_commercial_events(
        nat_base_start, nat_base_end, extra_events=extra_events, disabled_ids=disabled_ids
    )

    pre_event_source = nat_base_events or curr_events
    raw_pre_window = compute_pre_event_baseline(curr_start, curr_end, pre_event_source)
    pre_window = (
        raw_pre_window
        if raw_pre_window and raw_pre_window != (nat_base_start, nat_base_end)
        else None
    )
    yoy_window = compute_yoy_baseline(curr_start, curr_end)

    effective_mode = mode
    if mode == "pre_event":
        if pre_window is not None:
            base_start, base_end = pre_window
        else:
            effective_mode = "previous_period"
            base_start, base_end = nat_base_start, nat_base_end
    elif mode == "yoy":
        base_start, base_end = yoy_window
    else:
        base_start, base_end = nat_base_start, nat_base_end

    active_base_events = (
        nat_base_events
        if effective_mode == "previous_period"
        else detect_commercial_events(
            base_start, base_end, extra_events=extra_events, disabled_ids=disabled_ids
        )
    )

    curr_biz = _load_window_recon_or_snapshot(db, client_uuid, client_id, curr_start, curr_end)
    base_biz = _load_window_recon_or_snapshot(db, client_uuid, client_id, base_start, base_end)
    curr_sess, curr_sess_src = _load_window_sessions(db, client_id, curr_start, curr_end)
    base_sess, base_sess_src = _load_window_sessions(db, client_id, base_start, base_end)

    curr_metrics = PeriodMetrics(
        sessions=_D(curr_sess) if curr_sess is not None else None,
        orders=_D(curr_biz["orders"]) if curr_biz["orders"] is not None else None,
        revenue=_D(curr_biz["revenue"]) if curr_biz["revenue"] is not None else None,
    )

    decomp = decompose_revenue_shapley(
        baseline=PeriodMetrics(
            sessions=_D(base_sess) if base_sess is not None else None,
            orders=_D(base_biz["orders"]) if base_biz["orders"] is not None else None,
            revenue=_D(base_biz["revenue"]) if base_biz["revenue"] is not None else None,
        ),
        current=curr_metrics,
    )

    # Evaluate alternative comparisons only when commercial events are present or user switched modes
    alternative_comparisons: list[dict[str, Any]] = []
    has_commercial_context = bool(nat_base_events or curr_events)
    if has_commercial_context or effective_mode != "previous_period":
        def _eval_candidate(cand_mode: str, c_start: date, c_end: date) -> dict[str, Any]:
            if cand_mode == effective_mode:
                return decomp
            c_biz = _load_window_recon_or_snapshot(db, client_uuid, client_id, c_start, c_end)
            c_sess, _ = _load_window_sessions(db, client_id, c_start, c_end)
            return decompose_revenue_shapley(
                baseline=PeriodMetrics(
                    sessions=_D(c_sess) if c_sess is not None else None,
                    orders=_D(c_biz["orders"]) if c_biz["orders"] is not None else None,
                    revenue=_D(c_biz["revenue"]) if c_biz["revenue"] is not None else None,
                ),
                current=curr_metrics,
            )

        if effective_mode != "previous_period":
            alternative_comparisons.append(
                _summarize_alternative_option(
                    mode="previous_period",
                    label=f"{n}d anteriores (padrão)",
                    start=nat_base_start,
                    end=nat_base_end,
                    decomp=_eval_candidate("previous_period", nat_base_start, nat_base_end),
                    is_active=False,
                )
            )
        if pre_window is not None:
            first_ev_name = str(pre_event_source[0].get("name") or "o evento")
            alternative_comparisons.append(
                _summarize_alternative_option(
                    mode="pre_event",
                    label=f"{n}d antes de {first_ev_name}",
                    start=pre_window[0],
                    end=pre_window[1],
                    decomp=_eval_candidate("pre_event", pre_window[0], pre_window[1]),
                    is_active=(effective_mode == "pre_event"),
                )
            )
        alternative_comparisons.append(
            _summarize_alternative_option(
                mode="yoy",
                label="Mesmo período do ano anterior (YoY)",
                start=yoy_window[0],
                end=yoy_window[1],
                decomp=_eval_candidate("yoy", yoy_window[0], yoy_window[1]),
                is_active=(effective_mode == "yoy"),
            )
        )

    commercial_calendar_warning = build_commercial_calendar_warning(active_base_events, curr_events)
    comparison_context_note: Optional[str] = None
    if effective_mode == "pre_event" and pre_event_source:
        ev_name = str(pre_event_source[0].get("name") or "o evento comercial")
        comparison_context_note = (
            f"Comparação alternativa ativa: {n}d antes de {ev_name} "
            f"({base_start.isoformat()}..{base_end.isoformat()}) em vez do período imediatamente anterior."
        )
    elif effective_mode == "yoy":
        comparison_context_note = (
            f"Comparação alternativa ativa: mesmo período do ano anterior "
            f"({base_start.isoformat()}..{base_end.isoformat()})."
        )

    # Change History (Google Ads + Meta Ads in current period)
    google_changes = 0
    meta_changes = 0
    try:
        chg_rows = paginate_query(
            lambda: (
                db.table("core_change_log")
                .select("channel")
                .eq("client_id", client_id)
                .gte("detected_at", f"{curr_start.isoformat()}T00:00:00Z")
                .lte("detected_at", f"{curr_end.isoformat()}T23:59:59Z")
                .order("id")
            )
        )
        for r in chg_rows:
            ch = str(r.get("channel") or "").lower()
            if "google" in ch:
                google_changes += 1
            elif "meta" in ch:
                meta_changes += 1
    except Exception:
        pass

    # Merchant feed health (stock out_of_stock & disapproved)
    oos_base = None
    oos_curr = None
    disapproved_curr = None
    try:
        mfh = (
            db.table("merchant_feed_health_snapshots")
            .select("snapshot_date, out_of_stock_products, disapproved_products")
            .eq("client_id", client_uuid)
            .gte("snapshot_date", base_start.isoformat())
            .lte("snapshot_date", curr_end.isoformat())
            .order("snapshot_date", desc=True)
            .execute()
        ).data or []
        if mfh:
            curr_snap = next((r for r in mfh if str(r.get("snapshot_date", "")) >= curr_start.isoformat()), None)
            base_snap = next((r for r in mfh if str(r.get("snapshot_date", "")) <= base_end.isoformat()), None)
            if curr_snap:
                oos_curr = curr_snap.get("out_of_stock_products")
                disapproved_curr = curr_snap.get("disapproved_products")
            if base_snap:
                oos_base = base_snap.get("out_of_stock_products")
    except Exception:
        pass

    no_consent_cnt = int(curr_biz.get("ga4_no_consent_count") or 0)
    hypotheses = build_variance_hypotheses(
        decomp,
        spend_baseline=base_biz.get("spend"),
        spend_current=curr_biz.get("spend"),
        google_changes_count=google_changes,
        meta_changes_count=meta_changes,
        merchant_oos_baseline=oos_base,
        merchant_oos_current=oos_curr,
        merchant_disapproved_current=disapproved_curr,
        tracking_capture_rate=curr_biz.get("tracking_capture_rate"),
        webhooks_rejected_pct=curr_biz.get("webhooks_rejected_pct"),
        ga4_no_consent_count=no_consent_cnt,
        discounts_baseline=base_biz.get("discounts"),
        discounts_current=curr_biz.get("discounts"),
    )

    ga4_consent_note: Optional[str] = None
    if client_id == "enutri":
        ga4_consent_note = ENUTRI_GA4_CONSENT_NOTE
    elif no_consent_cnt > 0:
        ga4_consent_note = GENERIC_GA4_CONSENT_NOTE

    return {
        "client_id": client_id,
        "days": n,
        "compare_mode": effective_mode,
        "periods": {
            "baseline": {"start": base_start.isoformat(), "end": base_end.isoformat()},
            "current": {"start": curr_start.isoformat(), "end": curr_end.isoformat()},
        },
        "sources": {
            "revenue_current": curr_biz["source"],
            "revenue_baseline": base_biz["source"],
            "sessions_current": curr_sess_src,
            "sessions_baseline": base_sess_src,
            "stock_available": oos_curr is not None,
        },
        "commercial_events": {
            "baseline": active_base_events,
            "current": curr_events,
            "natural_baseline": nat_base_events,
        },
        "commercial_calendar_warning": commercial_calendar_warning,
        "comparison_context_note": comparison_context_note,
        "alternative_comparisons": alternative_comparisons,
        "decomposition": decomp,
        "hypotheses": hypotheses,
        "ga4_consent_note": ga4_consent_note,
    }
