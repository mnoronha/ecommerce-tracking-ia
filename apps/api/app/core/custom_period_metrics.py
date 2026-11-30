"""
Custom-period metric resolution for GET /agency/v1/clients/{client_id}/metrics.

When an explicit period [period_start, period_end] (e.g. Custom 2026-11-01..2026-11-29)
has no single pre-materialized row in core_metric_snapshots, this module resolves
the exact requested window without ever leaking another window (7d/30d):

  1. Fast DB path (aggregate_daily_snapshots):
     Look for closed 1d snapshots (period_start == period_end) inside [start, end].
     If 100% of dates in [start, end] are covered, sum additive metrics, recompute
     derived metrics (total_spend, mer, roas_*, cpa_*), merge worst-case domain
     health, and return immediately with zero external API calls.

  2. Read-only on-demand collector fallback (collect_custom_period_readonly):
     For view="live" and windows up to MAX_CUSTOM_PERIOD_DAYS (95 days), query the
     configured collectors directly in read-only mode (ZERO writes to
     core_data_sources, ad_campaigns, or core_metric_snapshots). Preserves explicit
     MISSING / NOT_CONTRACTED / NO_DATA / ACCESS_MISSING states — never fabricates 0.

  3. For view="certified" without full 1d certified coverage, or ranges > 95 days,
     returns None (never fabricates certified values on-demand).
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any, Optional

from ..services import crypto
from .collectors.business import collect_business
from .collectors.ga4 import collect_ga4
from .collectors.google_ads import collect_google_ads
from .collectors.meta_ads import collect_meta_ads
from .dqg import run_dqg
from .metric_registry import DERIVED_DEPS, METRIC_REGISTRY
from .pipeline import _dep_source, _source_state_to_value_status, _worst_state
from .snapshot_writer import build_metric_value

logger = logging.getLogger(__name__)

MAX_CUSTOM_PERIOD_DAYS = 95
_PLATFORMS_WITH_ADAPTER = frozenset({"shopify"})

_SYS_TO_DOMAIN = {
    "shopify":    "business",
    "meta_ads":   "meta_ads",
    "google_ads": "google_ads",
    "ga4":        "ga4",
}


def _compute_derived_aggregates(all_aggs: dict[str, Any]) -> None:
    """Populate derived metrics in-place using the exact same formulas as pipeline.py."""
    meta_spend = all_aggs.get("meta_spend")
    google_spend = all_aggs.get("google_spend")
    if meta_spend is not None or google_spend is not None:
        total_spend = round((meta_spend or 0.0) + (google_spend or 0.0), 2)
    else:
        total_spend = None
    if total_spend is not None:
        all_aggs["total_spend"] = total_spend

    rev = all_aggs.get("revenue_business")
    if rev is not None and total_spend and total_spend > 0:
        all_aggs["mer"] = round(rev / total_spend, 4)
    else:
        all_aggs["mer"] = None

    meta_cv = all_aggs.get("meta_conversion_value")
    google_cv = all_aggs.get("google_conversion_value")
    meta_convs = all_aggs.get("meta_conversions")
    google_convs = all_aggs.get("google_conversions")

    all_aggs["roas_meta"] = round((meta_cv or 0.0) / meta_spend, 4) if meta_spend and meta_spend > 0 else None
    all_aggs["roas_google"] = round((google_cv or 0.0) / google_spend, 4) if google_spend and google_spend > 0 else None
    all_aggs["cpa_meta"] = round(meta_spend / meta_convs, 2) if meta_spend is not None and meta_convs and meta_convs > 0 else None
    all_aggs["cpa_google"] = round(google_spend / google_convs, 2) if google_spend is not None and google_convs and google_convs > 0 else None

    gp_convs = all_aggs.get("google_purchase_conversions")
    gp_cv = all_aggs.get("google_purchase_conversion_value")
    if gp_convs is not None and gp_cv is not None:
        all_aggs["google_roas_ecommerce"] = round(gp_cv / google_spend, 4) if google_spend and google_spend > 0 else None
        all_aggs["google_cpa_ecommerce"] = round(google_spend / gp_convs, 2) if google_spend is not None and gp_convs > 0 else None


def _build_metric_values(
    all_aggs: dict[str, Any],
    health: dict[str, str],
    target_truth: dict[str, Any],
    *,
    certification_status: str = "PROVISIONAL",
    snapshot_ids: Optional[list[str]] = None,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Build canonical metric_values list and health dict matching pipeline.py semantics."""
    derived_health = dict(health)
    metric_values: list[dict[str, Any]] = []

    for m_def in METRIC_REGISTRY.values():
        domain_key = _SYS_TO_DOMAIN.get(m_def.source_system, m_def.source_system)
        src_state = derived_health.get(
            domain_key,
            "NOT_CONTRACTED" if m_def.aggregation != "derived" else "READY",
        )
        if m_def.aggregation == "derived":
            dep_states = [
                derived_health.get(_dep_source(k), "MISSING")
                for k in DERIVED_DEPS.get(m_def.key, [])
            ]
            src_state = _worst_state(dep_states) if dep_states else "READY"
            derived_health[m_def.key] = src_state

        raw_value = all_aggs.get(m_def.key)
        v_status = _source_state_to_value_status(src_state, raw_value)

        tt_entry = target_truth.get(m_def.key)
        tgt: float | None = None
        tgt_ratio: float | None = None
        if isinstance(tt_entry, dict) and "target" in tt_entry:
            try:
                tgt = float(tt_entry["target"])
                visible_value = raw_value if v_status in ("OK", "PARTIAL") else None
                if visible_value is not None and tgt and tgt > 0:
                    tgt_ratio = round(visible_value / tgt, 4)
            except (TypeError, ValueError):
                tgt = None

        mv = build_metric_value(
            metric_key=m_def.key,
            value=raw_value if v_status in ("OK", "PARTIAL") else None,
            unit=m_def.unit,
            value_status=v_status,
            currency=m_def.currency,
            domain=m_def.domain.value,
            certification_status=certification_status,
            target=tgt,
            target_ratio=tgt_ratio,
        )
        if snapshot_ids:
            mv["snapshot_ids"] = list(snapshot_ids)
        metric_values.append(mv)

    return metric_values, derived_health


def aggregate_daily_snapshots(
    rows: list[dict[str, Any]],
    period_start: date,
    period_end: date,
    *,
    target_truth: Optional[dict[str, Any]] = None,
) -> Optional[dict[str, Any]]:
    """
    Aggregate closed 1d snapshots covering 100% of [period_start, period_end].
    Returns None if any day in the requested window is missing.
    """
    if period_end < period_start:
        return None
    expected_days = (period_end - period_start).days + 1
    if expected_days < 1 or expected_days > MAX_CUSTOM_PERIOD_DAYS:
        return None

    # Deduplicate to latest computed_at per exact closed day (period_start == period_end)
    by_day: dict[str, dict[str, Any]] = {}
    for row in rows:
        ps = str(row.get("period_start") or "")[:10]
        pe = str(row.get("period_end") or "")[:10]
        if not ps or ps != pe:
            continue
        try:
            d = date.fromisoformat(ps)
        except ValueError:
            continue
        if d < period_start or d > period_end:
            continue
        prev = by_day.get(ps)
        if prev is None or str(row.get("computed_at") or "") > str(prev.get("computed_at") or ""):
            by_day[ps] = row

    if len(by_day) != expected_days:
        return None

    ordered_days = [
        (period_start + timedelta(days=i)).isoformat()
        for i in range(expected_days)
    ]
    if any(day not in by_day for day in ordered_days):
        return None

    selected = [by_day[day] for day in ordered_days]
    snap_ids = [str(r["id"]) for r in selected if r.get("id")]

    # Merge domain health using worst-case state across all days
    domain_states: dict[str, list[str]] = {}
    for r in selected:
        raw_h = r.get("health") or {}
        for dom in ("business", "meta_ads", "google_ads", "ga4"):
            if raw_h.get(dom):
                domain_states.setdefault(dom, []).append(str(raw_h[dom]))
    health: dict[str, str] = {
        dom: _worst_state(states)
        for dom, states in domain_states.items()
    }

    # Index metrics per day
    day_metrics: list[dict[str, dict[str, Any]]] = []
    for r in selected:
        by_key = {
            m["metric_key"]: m
            for m in (r.get("metrics") or [])
            if isinstance(m, dict) and m.get("metric_key")
        }
        day_metrics.append(by_key)

    # Sum additive metrics strictly when daily entries have valid numeric values
    all_aggs: dict[str, Any] = {}
    for m_def in METRIC_REGISTRY.values():
        if m_def.aggregation == "derived":
            continue
        domain_key = _SYS_TO_DOMAIN.get(m_def.source_system, m_def.source_system)
        dom_state = health.get(domain_key, "MISSING")

        # Keep explicit non-data states without fabricating 0
        if dom_state in ("NOT_CONTRACTED", "ACCESS_MISSING", "PERMISSION_DENIED", "MISSING", "ERROR"):
            continue

        total = 0.0
        has_any_numeric = False
        all_valid_or_no_data = True
        for dm in day_metrics:
            entry = dm.get(m_def.key)
            if not entry:
                all_valid_or_no_data = False
                break
            vs = str(entry.get("value_status") or "UNKNOWN")
            val = entry.get("value")
            if vs in ("OK", "PARTIAL") and val is not None:
                total += float(val)
                has_any_numeric = True
            elif vs == "NO_DATA":
                # Zero orders/spend on a closed valid day contributes 0 when other days have data
                continue
            else:
                all_valid_or_no_data = False
                break

        if all_valid_or_no_data and has_any_numeric:
            if m_def.aggregation == "count" or m_def.unit in ("orders", "sessions", "purchases"):
                all_aggs[m_def.key] = int(round(total))
            else:
                all_aggs[m_def.key] = round(total, 2)

    _compute_derived_aggregates(all_aggs)

    latest = selected[-1]
    cert_status = "CERTIFIED" if str(latest.get("view") or "live") == "certified" else "PROVISIONAL"
    metric_values, merged_health = _build_metric_values(
        all_aggs,
        health,
        target_truth or {},
        certification_status=cert_status,
        snapshot_ids=snap_ids,
    )

    return {
        "metrics": metric_values,
        "health": merged_health,
        "client_truth_version": int(latest.get("client_truth_version") or 1),
        "target_truth_version": int(latest.get("target_truth_version") or 1),
        "conversion_map_version": int(latest.get("conversion_map_version") or 1),
        "resolution": "aggregated_1d",
    }


def collect_custom_period_readonly(
    sb: Any,
    client_slug: str,
    period_start: date,
    period_end: date,
) -> Optional[dict[str, Any]]:
    """
    Collect metrics for an arbitrary closed/live window on-demand in strict read-only mode.
    NEVER writes to core_data_sources, ad_campaigns, or core_metric_snapshots.
    """
    if period_end < period_start:
        return None
    days = (period_end - period_start).days + 1
    if days < 1 or days > MAX_CUSTOM_PERIOD_DAYS:
        return None

    try:
        res = (
            sb.table("clients")
            .select(
                "id, client_id, name, timezone, currency, country, business_model, "
                "ecommerce_platform, shopify_health, "
                "meta_ad_account_id, meta_access_token, "
                "google_ads_customer_id, google_ads_refresh_token, google_ads_login_customer_id, "
                "ga4_property_id"
            )
            .eq("client_id", client_slug)
            .limit(1)
            .execute()
        )
        rows = res.data or []
    except Exception as exc:
        logger.warning("custom_period: client load failed for %s: %s", client_slug, exc)
        return None

    if not rows:
        return None

    c = dict(rows[0])
    crypto.decrypt_client_secrets(c)
    client_uuid = c.get("id")
    if not client_uuid:
        return None

    currency = c.get("currency") or "BRL"
    tz = c.get("timezone") or "America/Sao_Paulo"

    # Load truth versions + target_truth (read-only)
    tv: dict[str, Any] = {}
    try:
        truth_res = (
            sb.table("core_client_truth")
            .select("client_version, target_version, conversion_map_version, target_truth")
            .eq("client_id", client_slug)
            .order("valid_from", desc=True)
            .limit(1)
            .execute()
        )
        if truth_res and truth_res.data:
            tv = truth_res.data[0]
    except Exception:
        tv = {}

    ctv = int(tv.get("client_version", 1))
    ttv = int(tv.get("target_version", 1))
    cmv = int(tv.get("conversion_map_version", 1))
    raw_tt = tv.get("target_truth") or {}
    target_truth: dict[str, Any] = raw_tt if isinstance(raw_tt, dict) else {}

    all_aggs: dict[str, Any] = {}
    health: dict[str, str] = {}

    # Meta Ads (read-only)
    if c.get("meta_ad_account_id") and c.get("meta_access_token"):
        try:
            coll = collect_meta_ads(
                account_id=c["meta_ad_account_id"],
                access_token=c["meta_access_token"],
                period_start=period_start,
                period_end=period_end,
                client_currency=currency,
                client_timezone=tz,
            )
            dqg = run_dqg(coll)
            health["meta_ads"] = dqg.source_state
            if dqg.source_state in ("READY", "PARTIAL"):
                all_aggs.update(coll.aggregates)
        except Exception as exc:
            logger.warning("custom_period: meta_ads failed for %s: %s", client_slug, exc)
            health["meta_ads"] = "ERROR"
    else:
        health["meta_ads"] = "NOT_CONTRACTED"

    # Google Ads (read-only)
    if c.get("google_ads_customer_id") and c.get("google_ads_refresh_token"):
        try:
            coll = collect_google_ads(
                customer_id=c["google_ads_customer_id"],
                refresh_token=c["google_ads_refresh_token"],
                period_start=period_start,
                period_end=period_end,
                manager_id=c.get("google_ads_login_customer_id") or None,
                client_currency=currency,
                client_timezone=tz,
            )
            dqg = run_dqg(coll)
            health["google_ads"] = dqg.source_state
            if dqg.source_state in ("READY", "PARTIAL"):
                all_aggs.update(coll.aggregates)
        except Exception as exc:
            logger.warning("custom_period: google_ads failed for %s: %s", client_slug, exc)
            health["google_ads"] = "ERROR"
    else:
        health["google_ads"] = "NOT_CONTRACTED"

    # GA4 (read-only)
    if c.get("ga4_property_id") and c.get("google_ads_refresh_token"):
        try:
            coll = collect_ga4(
                property_id=c["ga4_property_id"],
                refresh_token=c["google_ads_refresh_token"],
                period_start=period_start,
                period_end=period_end,
                client_currency=currency,
                client_timezone=tz,
            )
            dqg = run_dqg(coll)
            health["ga4"] = dqg.source_state
            if dqg.source_state in ("READY", "PARTIAL"):
                all_aggs.update(coll.aggregates)
        except Exception as exc:
            logger.warning("custom_period: ga4 failed for %s: %s", client_slug, exc)
            health["ga4"] = "ERROR"
    elif not c.get("ga4_property_id"):
        health["ga4"] = "MISSING"
    else:
        health["ga4"] = "NOT_CONTRACTED"

    # Business Truth (read-only)
    platform = (c.get("ecommerce_platform") or "").lower()
    shopify_health = (c.get("shopify_health") or "").lower()
    if platform not in _PLATFORMS_WITH_ADAPTER:
        health["business"] = "NOT_CONTRACTED"
    elif shopify_health == "invalid":
        health["business"] = "ACCESS_MISSING"
    else:
        try:
            coll = collect_business(
                client_uuid=client_uuid,
                client_id=client_slug,
                period_start=period_start,
                period_end=period_end,
                client_currency=currency,
                client_timezone=tz,
            )
            dqg = run_dqg(coll)
            health["business"] = dqg.source_state
            all_aggs.update(coll.aggregates)
        except Exception as exc:
            logger.warning("custom_period: business failed for %s: %s", client_slug, exc)
            health["business"] = "ERROR"

    _compute_derived_aggregates(all_aggs)
    metric_values, merged_health = _build_metric_values(
        all_aggs,
        health,
        target_truth,
        certification_status="PROVISIONAL",
    )

    return {
        "metrics": metric_values,
        "health": merged_health,
        "client_truth_version": ctv,
        "target_truth_version": ttv,
        "conversion_map_version": cmv,
        "resolution": "on_demand_readonly",
    }


def resolve_custom_period_metrics(
    sb: Any,
    client_slug: str,
    period_start: date,
    period_end: date,
    view: str = "live",
) -> Optional[dict[str, Any]]:
    """
    Resolve an explicit custom period [period_start, period_end] when no single
    materialized snapshot row matches exactly.

    1. Aggregate 1d snapshots if 100% of dates are present in core_metric_snapshots.
    2. Otherwise, if view == "live" and span <= MAX_CUSTOM_PERIOD_DAYS, collect
       read-only on-demand from configured sources.
    """
    if period_end < period_start:
        return None
    days = (period_end - period_start).days + 1
    if days < 1 or days > MAX_CUSTOM_PERIOD_DAYS:
        return None

    # Step 1: Fast DB aggregation from closed 1d snapshots
    try:
        q = (
            sb.table("core_metric_snapshots")
            .select(
                "id, period_start, period_end, metrics, health, "
                "client_truth_version, target_truth_version, conversion_map_version, "
                "computed_at, view"
            )
            .eq("client_id", client_slug)
            .eq("view", view)
        )
        if hasattr(q, "gte") and hasattr(q, "lte"):
            q = q.gte("period_start", period_start.isoformat()).lte("period_end", period_end.isoformat())
        res = q.order("computed_at", desc=True).limit(days * 4).execute()
        daily_rows = res.data or []
    except Exception as exc:
        logger.warning("custom_period: daily snapshot query failed for %s: %s", client_slug, exc)
        daily_rows = []

    if daily_rows:
        aggregated = aggregate_daily_snapshots(daily_rows, period_start, period_end)
        if aggregated is not None:
            return aggregated

    # Step 2: Read-only on-demand collection (live view only — never fabricate certified)
    if view != "live":
        return None

    return collect_custom_period_readonly(sb, client_slug, period_start, period_end)
