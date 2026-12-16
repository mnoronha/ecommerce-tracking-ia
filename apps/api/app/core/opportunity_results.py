"""Opportunity Results (14d / 30d before x after measurement) and Opportunity Events.

Measures completed grouped tasks from `grouped_task_executions` over symmetric
14-day and 30-day windows (`[completed_date - W, completed_date - 1]` vs
`[completed_date, completed_date + W - 1]`), checks commercial calendar overlap,
records `opportunity_events` (`OPEN`, `APPROVED`, `DISMISSED`, `DONE`, `MEASURED`,
`RESOLVED`, `REGRESSED`), and feeds both the Command Center UI and the canonical
weekly value block.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from ..database import get_supabase, paginate_query
from .commercial_calendar import detect_commercial_events

logger = logging.getLogger(__name__)

_PRODUCT_GROUPS = {
    "pmax_bestsellers",
    "op01_op02_review",
    "feed_gtin_fix",
    "sellable_outside_feed",
    "other_adjustments",
}


def extract_product_ids(item_keys: list[str]) -> list[str]:
    """Extract unique `source_product_id`s from `shopify_product:<pid>` / `outside_feed:<pid>` keys."""
    pids: list[str] = []
    seen: set[str] = set()
    for raw in item_keys or []:
        s = str(raw or "").strip()
        if ":" in s:
            prefix, pid = s.split(":", 1)
            if prefix in ("shopify_product", "outside_feed") and pid and pid not in seen:
                seen.add(pid)
                pids.append(pid)
    return pids


def record_opportunity_event(
    db,
    client_uuid: str,
    action_key: str,
    to_state: str,
    *,
    from_state: Optional[str] = None,
    group_key: Optional[str] = None,
    actor: Optional[str] = None,
    reason: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> None:
    """Append an immutable lifecycle event to `opportunity_events` (best-effort, never raises)."""
    try:
        db.table("opportunity_events").insert({
            "client_id": client_uuid,
            "action_key": action_key,
            "group_key": group_key,
            "from_state": from_state,
            "to_state": to_state,
            "actor": actor,
            "reason": reason,
            "metadata": metadata or {},
        }).execute()
    except Exception as exc:
        logger.warning("opportunity_events insert failed (%s/%s): %s", client_uuid, action_key, exc)


def detect_window_commercial_overlap(
    before_start: date,
    before_end: date,
    after_start: date,
    after_end: date,
    *,
    extra_events: Optional[list[dict[str, Any]]] = None,
    disabled_ids: Optional[list[str]] = None,
) -> tuple[bool, list[dict[str, Any]]]:
    """Return `(has_overlap, events_list)` for both before and after measurement windows."""
    events_out: list[dict[str, Any]] = []
    for win_label, s, e in (("before", before_start, before_end), ("after", after_start, after_end)):
        hits = detect_commercial_events(s, e, extra_events=extra_events, disabled_ids=disabled_ids)
        for ev in hits:
            if isinstance(ev, dict):
                events_out.append({
                    "window": win_label,
                    "id": ev.get("id"),
                    "name": ev.get("name"),
                    "start": str(ev.get("start") or ""),
                    "end": str(ev.get("end") or ""),
                    "impact": ev.get("impact"),
                })
            else:
                events_out.append({
                    "window": win_label,
                    "id": ev.id,
                    "name": ev.name,
                    "start": ev.start.isoformat(),
                    "end": ev.end.isoformat(),
                    "impact": ev.impact,
                })
    return bool(events_out), events_out


def _measure_product_facts_window(
    db,
    client_uuid: str,
    pids: list[str],
    start_date: date,
    end_date: date,
) -> dict[str, Any]:
    """Aggregate `product_parent_daily_facts` over `[start_date, end_date]` for `pids`."""
    if not pids:
        return {"products_count": 0, "units": 0, "revenue_v2": 0.0, "spend": 0.0, "roas": None}

    rows = paginate_query(
        lambda: (
            db.table("product_parent_daily_facts")
            .select("source_product_id, units_sold, revenue_v2, ads_cost, ads_clicks, ads_impressions")
            .eq("client_id", client_uuid)
            .in_("source_product_id", pids)
            .gte("fact_date", start_date.isoformat())
            .lte("fact_date", end_date.isoformat())
            .order("fact_date")
        ),
        order_by=None,
    )
    units = sum(int(r.get("units_sold") or 0) for r in rows)
    rev = round(sum(float(r.get("revenue_v2") or 0.0) for r in rows), 2)
    spend = round(sum(float(r.get("ads_cost") or 0.0) for r in rows), 2)
    clicks = sum(int(r.get("ads_clicks") or 0) for r in rows)
    impr = sum(int(r.get("ads_impressions") or 0) for r in rows)
    roas = round(rev / spend, 2) if spend > 0 else None
    return {
        "products_count": len(pids),
        "units": units,
        "revenue_v2": rev,
        "spend": spend,
        "clicks": clicks,
        "impressions": impr,
        "roas": roas,
    }


def _measure_account_control_window(
    db,
    client_uuid: str,
    exclude_pids: list[str],
    start_date: date,
    end_date: date,
) -> dict[str, Any]:
    """Aggregate `product_parent_daily_facts` for the rest of the account (excluding `exclude_pids`)."""
    try:
        rows = paginate_query(
            lambda: (
                db.table("product_parent_daily_facts")
                .select("source_product_id, units_sold, revenue_v2, ads_cost")
                .eq("client_id", client_uuid)
                .gte("fact_date", start_date.isoformat())
                .lte("fact_date", end_date.isoformat())
                .order("fact_date")
            ),
            order_by=None,
        )
    except Exception:
        rows = []
    ex_set = set(exclude_pids or [])
    ctrl_rows = [r for r in rows if str(r.get("source_product_id") or "") not in ex_set]
    units = sum(int(r.get("units_sold") or 0) for r in ctrl_rows)
    rev = round(sum(float(r.get("revenue_v2") or 0.0) for r in ctrl_rows), 2)
    spend = round(sum(float(r.get("ads_cost") or 0.0) for r in ctrl_rows), 2)
    roas = round(rev / spend, 2) if spend > 0 else None
    return {
        "scope": "rest_of_account",
        "units": units,
        "revenue_v2": rev,
        "spend": spend,
        "roas": roas,
    }


def compute_control_comparison(
    before_metrics: dict[str, Any],
    after_metrics: dict[str, Any],
    control_before: dict[str, Any],
    control_after: dict[str, Any],
) -> dict[str, Any]:
    """Compute observed task variation, rest-of-account control variation, and `delta_vs_control`."""
    b_rev = float(before_metrics.get("revenue_v2") or 0.0)
    a_rev = float(after_metrics.get("revenue_v2") or 0.0)
    cb_rev = float(control_before.get("revenue_v2") or 0.0)
    ca_rev = float(control_after.get("revenue_v2") or 0.0)

    task_var_pct = round((a_rev - b_rev) / b_rev * 100.0, 2) if b_rev > 0 else None
    ctrl_var_pct = round((ca_rev - cb_rev) / cb_rev * 100.0, 2) if cb_rev > 0 else None
    delta_pct = (
        round(task_var_pct - ctrl_var_pct, 2)
        if (task_var_pct is not None and ctrl_var_pct is not None)
        else None
    )
    delta_brl = (
        round(a_rev - (b_rev * (1.0 + ctrl_var_pct / 100.0)), 2)
        if ctrl_var_pct is not None
        else None
    )
    return {
        "task_variation_pct": task_var_pct,
        "control_variation_pct": ctrl_var_pct,
        "delta_vs_control_pct": delta_pct,
        "delta_vs_control_brl": delta_brl,
        "control_before": control_before,
        "control_after": control_after,
    }


def _count_approved_offers_for_products(
    db,
    client_uuid: str,
    pids: list[str],
    as_of_date: date,
) -> Optional[int]:
    """Count approved shopping offers in `merchant_product_statuses` for `pids` up to `as_of_date`."""
    if not pids:
        return None
    try:
        variants = paginate_query(
            lambda: (
                db.table("catalog_variants")
                .select("source_variant_id")
                .eq("client_id", client_uuid)
                .in_("source_product_id", pids)
                .order("source_variant_id")
            ),
            order_by=None,
        )
        vids = [str(v["source_variant_id"]) for v in variants if v.get("source_variant_id")]
        if not vids:
            return 0
        offers = paginate_query(
            lambda: (
                db.table("catalog_variant_offers")
                .select("merchant_offer_id")
                .eq("client_id", client_uuid)
                .in_("source_variant_id", vids)
                .order("merchant_offer_id")
            ),
            order_by=None,
        )
        offer_ids = [str(o["merchant_offer_id"]) for o in offers if o.get("merchant_offer_id")]
        if not offer_ids:
            return 0
        snap = (
            db.table("merchant_product_statuses")
            .select("snapshot_date")
            .eq("client_id", client_uuid)
            .lte("snapshot_date", as_of_date.isoformat())
            .order("snapshot_date", desc=True)
            .limit(1)
            .execute()
        ).data or []
        if not snap:
            return None
        sdate = snap[0]["snapshot_date"]
        statuses = paginate_query(
            lambda: (
                db.table("merchant_product_statuses")
                .select("product_id, destination, approval_status")
                .eq("client_id", client_uuid)
                .eq("snapshot_date", sdate)
                .in_("product_id", offer_ids)
                .order("product_id")
            ),
            order_by=None,
        )
        approved = {
            s["product_id"]
            for s in statuses
            if str(s.get("destination") or "").lower() == "shopping"
            and str(s.get("approval_status") or "").lower() == "approved"
        }
        return len(approved)
    except Exception:
        return None


def measure_window_metrics(
    db,
    client_uuid: str,
    group_key: str,
    item_keys: list[str],
    start_date: date,
    end_date: date,
    *,
    account_meta: Optional[dict[str, Any]] = None,
) -> tuple[str, dict[str, Any], str]:
    """Measure window metrics tailored to `group_key`.

    Returns `(metric_type, metrics_dict, method_description)`.
    """
    if group_key in _PRODUCT_GROUPS:
        pids = extract_product_ids(item_keys)
        metrics = _measure_product_facts_window(db, client_uuid, pids, start_date, end_date)
        if group_key in ("sellable_outside_feed", "feed_gtin_fix"):
            approved = _count_approved_offers_for_products(db, client_uuid, pids, end_date)
            if approved is not None:
                metrics["approved_offers"] = approved
            return (
                "feed_coverage",
                metrics,
                "product_parent_daily_facts + merchant_product_statuses (shopping approved)",
            )
        return (
            "product_performance",
            metrics,
            "product_parent_daily_facts (vendas, receita v2, gasto Ads e ROAS)",
        )

    if group_key == "ga4_exclude_pagbrasil":
        meta = account_meta or {}
        pb = None
        if meta.get("ga4_property_id") and meta.get("google_ads_refresh_token"):
            try:
                from ..services.crypto import decrypt_secret
                from ..services.ga4_reporting import fetch_referral_purchases

                tok = decrypt_secret(str(meta["google_ads_refresh_token"]))
                if tok:
                    pb = fetch_referral_purchases(
                        str(meta["ga4_property_id"]), tok, start_date, end_date, "pagbrasil"
                    )
            except Exception:
                pb = None
        return (
            "ga4_attribution",
            {"pagbrasil_purchases": pb},
            "GA4 ecommercePurchases com pageReferrer contendo pagbrasil",
        )

    if group_key == "ads_cancellations_gsf":
        rows = paginate_query(
            lambda: (
                db.table("orders")
                .select("id, financial_status, cancelled_at, order_source_name")
                .eq("client_id", client_uuid)
                .gte("created_at", f"{start_date.isoformat()}T00:00:00+00:00")
                .lte("created_at", f"{end_date.isoformat()}T23:59:59+00:00")
                .order("id")
            ),
            order_by=None,
        )
        online = [r for r in rows if str(r.get("order_source_name") or "").lower() != "pos"]
        total = len(online)
        canc = sum(
            1
            for r in online
            if r.get("cancelled_at")
            or r.get("financial_status") in ("refunded", "voided", "partially_refunded")
        )
        rate = round(canc / total * 100.0, 2) if total > 0 else None
        return (
            "account_tracking",
            {"orders_created": total, "cancelled_or_refunded": canc, "cancellation_rate_pct": rate},
            "orders online criados vs cancelados/reembolsados",
        )

    if group_key == "ai_presence_findings":
        try:
            audits = (
                db.table("presence_audits")
                .select("score, coverage_pct, created_at")
                .eq("client_id", client_uuid)
                .lte("created_at", f"{end_date.isoformat()}T23:59:59+00:00")
                .order("created_at", desc=True)
                .limit(1)
                .execute()
            ).data or []
            if audits:
                return (
                    "ai_presence",
                    {"score": audits[0].get("score"), "coverage_pct": audits[0].get("coverage_pct")},
                    "presence_audits (score e cobertura)",
                )
        except Exception:
            pass
        return ("ai_presence", {}, "presence_audits")

    return ("generic", {}, "medição padrão")


def compute_delta_value_brl(
    group_key: str,
    before_metrics: dict[str, Any],
    after_metrics: dict[str, Any],
) -> Optional[float]:
    """Compute conservative estimated BRL delta between before and after windows."""
    if group_key == "op01_op02_review":
        b_net = float(before_metrics.get("revenue_v2") or 0.0) - float(before_metrics.get("spend") or 0.0)
        a_net = float(after_metrics.get("revenue_v2") or 0.0) - float(after_metrics.get("spend") or 0.0)
        return round(a_net - b_net, 2)
    if group_key in _PRODUCT_GROUPS:
        b_rev = float(before_metrics.get("revenue_v2") or 0.0)
        a_rev = float(after_metrics.get("revenue_v2") or 0.0)
        return round(a_rev - b_rev, 2)
    return None


def register_task_execution_results(
    db,
    client_uuid: str,
    client_slug: str,
    execution_row: dict[str, Any],
    item_keys: list[str],
    *,
    account_meta: Optional[dict[str, Any]] = None,
    today: Optional[date] = None,
    actor: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Create 14d and 30d `opportunity_results` rows (and `opportunity_events`) on task DONE."""
    ref_today = today or datetime.now(timezone.utc).date()
    group_key = str(execution_row["group_key"])
    cdate = date.fromisoformat(str(execution_row["completed_date"])[:10])
    exec_id = execution_row.get("id")

    record_opportunity_event(
        db,
        client_uuid,
        f"group:{group_key}",
        "DONE",
        group_key=group_key,
        actor=actor or execution_row.get("completed_by"),
        metadata={"completed_date": cdate.isoformat(), "items_count": len(item_keys)},
    )

    created_rows: list[dict[str, Any]] = []
    for window_days in (14, 30):
        before_start = cdate - timedelta(days=window_days)
        before_end = cdate - timedelta(days=1)
        after_start = cdate
        after_end = cdate + timedelta(days=window_days - 1)

        metric_type, before_metrics, method = measure_window_metrics(
            db, client_uuid, group_key, item_keys, before_start, before_end, account_meta=account_meta
        )
        pids = extract_product_ids(item_keys)
        if group_key in _PRODUCT_GROUPS:
            before_metrics["control"] = _measure_account_control_window(
                db, client_uuid, pids, before_start, before_end
            )
        overlap, events_list = detect_window_commercial_overlap(
            before_start, before_end, after_start, after_end
        )

        status = "PENDING"
        after_metrics: dict[str, Any] = {}
        delta_brl: Optional[float] = None
        measured_at: Optional[str] = None

        if ref_today > after_end:
            _, after_metrics, _ = measure_window_metrics(
                db, client_uuid, group_key, item_keys, after_start, after_end, account_meta=account_meta
            )
            delta_brl = compute_delta_value_brl(group_key, before_metrics, after_metrics)
            if group_key in _PRODUCT_GROUPS:
                ctrl_after = _measure_account_control_window(
                    db, client_uuid, pids, after_start, after_end
                )
                ctrl_before = before_metrics.get("control") or {}
                after_metrics["control"] = compute_control_comparison(
                    before_metrics, after_metrics, ctrl_before, ctrl_after
                )
            status = "MEASURED"
            measured_at = datetime.now(timezone.utc).isoformat()

        payload = {
            "client_id": client_uuid,
            "execution_id": exec_id,
            "group_key": group_key,
            "action_key": f"group:{group_key}",
            "window_days": window_days,
            "baseline_start": before_start.isoformat(),
            "baseline_end": before_end.isoformat(),
            "after_start": after_start.isoformat(),
            "after_end": after_end.isoformat(),
            "status": status,
            "metric_type": metric_type,
            "before_metrics": before_metrics,
            "after_metrics": after_metrics,
            "delta_value_brl": delta_brl,
            "method": method,
            "commercial_calendar_overlap": overlap,
            "commercial_events": events_list,
            "measured_at": measured_at,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        res = (
            db.table("opportunity_results")
            .upsert(payload, on_conflict="client_id,group_key,after_start,window_days")
            .execute()
        )
        row = (res.data or [payload])[0]
        created_rows.append(row)
        if status == "MEASURED":
            record_opportunity_event(
                db,
                client_uuid,
                f"group:{group_key}",
                "MEASURED",
                from_state="DONE",
                group_key=group_key,
                actor="system",
                metadata={"window_days": window_days, "delta_value_brl": delta_brl},
            )
    return created_rows


def run_pending_opportunity_measurements(sb=None, *, today: Optional[date] = None) -> dict[str, Any]:
    """Nightly job: evaluate all `PENDING` `opportunity_results` whose `after_end < today`."""
    db = sb or get_supabase()
    ref_today = today or datetime.now(timezone.utc).date()

    pending = paginate_query(
        lambda: (
            db.table("opportunity_results")
            .select("*")
            .eq("status", "PENDING")
            .lt("after_end", ref_today.isoformat())
            .order("after_end")
        ),
        order_by=None,
    )
    if not pending:
        return {"checked": 0, "measured": 0, "errors": 0}

    exec_ids = list({r["execution_id"] for r in pending if r.get("execution_id")})
    exec_map: dict[str, dict[str, Any]] = {}
    if exec_ids:
        ex_rows = (
            db.table("grouped_task_executions")
            .select("id, item_keys")
            .in_("id", exec_ids)
            .execute()
        ).data or []
        exec_map = {e["id"]: e for e in ex_rows}

    client_uuids = list({r["client_id"] for r in pending if r.get("client_id")})
    meta_map: dict[str, dict[str, Any]] = {}
    if client_uuids:
        c_rows = (
            db.table("clients")
            .select("id, ga4_property_id, google_ads_refresh_token")
            .in_("id", client_uuids)
            .execute()
        ).data or []
        meta_map = {c["id"]: c for c in c_rows}

    measured = 0
    errors = 0
    for row in pending:
        try:
            ex = exec_map.get(row.get("execution_id") or "")
            item_keys = list((ex or {}).get("item_keys") or [])
            after_start = date.fromisoformat(str(row["after_start"])[:10])
            after_end = date.fromisoformat(str(row["after_end"])[:10])
            _, after_metrics, _ = measure_window_metrics(
                db,
                row["client_id"],
                row["group_key"],
                item_keys,
                after_start,
                after_end,
                account_meta=meta_map.get(row["client_id"]),
            )
            before_metrics = row.get("before_metrics") or {}
            if row["group_key"] in _PRODUCT_GROUPS:
                pids = extract_product_ids(item_keys)
                ctrl_after = _measure_account_control_window(
                    db, row["client_id"], pids, after_start, after_end
                )
                ctrl_before = before_metrics.get("control") or {}
                after_metrics["control"] = compute_control_comparison(
                    before_metrics, after_metrics, ctrl_before, ctrl_after
                )
            delta_brl = compute_delta_value_brl(row["group_key"], before_metrics, after_metrics)
            now_iso = datetime.now(timezone.utc).isoformat()
            db.table("opportunity_results").update({
                "status": "MEASURED",
                "after_metrics": after_metrics,
                "delta_value_brl": delta_brl,
                "measured_at": now_iso,
                "updated_at": now_iso,
            }).eq("id", row["id"]).execute()
            record_opportunity_event(
                db,
                row["client_id"],
                row.get("action_key") or f"group:{row['group_key']}",
                "MEASURED",
                from_state="DONE",
                group_key=row["group_key"],
                actor="noro_scheduler",
                metadata={"window_days": row["window_days"], "delta_value_brl": delta_brl},
            )
            measured += 1
        except Exception as exc:
            logger.warning("opportunity_results measure failed (%s): %s", row.get("id"), exc)
            errors += 1

    return {"checked": len(pending), "measured": measured, "errors": errors}


def load_client_opportunity_results(db, client_uuid: str, limit: int = 30) -> list[dict[str, Any]]:
    """Return latest `opportunity_results` rows for a client (both MEASURED and PENDING)."""
    try:
        return (
            db.table("opportunity_results")
            .select("*")
            .eq("client_id", client_uuid)
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        ).data or []
    except Exception:
        return []


def build_weekly_value_from_results(
    db,
    client_uuid: str,
    period_start: date,
    period_end: date,
) -> Optional[dict[str, Any]]:
    """Build canonical weekly value block directly from `opportunity_results` + `grouped_task_executions`."""
    try:
        measured_rows = (
            db.table("opportunity_results")
            .select("group_key, window_days, after_start, after_end, before_metrics, after_metrics, delta_value_brl, method, commercial_calendar_overlap, commercial_events, measured_at")
            .eq("client_id", client_uuid)
            .eq("status", "MEASURED")
            .order("measured_at", desc=True)
            .limit(20)
            .execute()
        ).data or []
        exec_rows = (
            db.table("grouped_task_executions")
            .select("group_key, completed_date, items_count, completed_by")
            .eq("client_id", client_uuid)
            .gte("completed_date", period_start.isoformat())
            .lte("completed_date", period_end.isoformat())
            .order("completed_date", desc=True)
            .execute()
        ).data or []
        if not measured_rows and not exec_rows:
            return None

        acc_brl = round(
            sum(float(r["delta_value_brl"]) for r in measured_rows if r.get("delta_value_brl") is not None),
            2,
        )
        ctrl_brl = round(
            sum(
                float((r.get("after_metrics") or {}).get("control", {}).get("delta_vs_control_brl"))
                for r in measured_rows
                if isinstance((r.get("after_metrics") or {}).get("control"), dict)
                and (r.get("after_metrics") or {})["control"].get("delta_vs_control_brl") is not None
            ),
            2,
        )
        return {
            "source": "opportunity_results",
            "observed_variation_brl": acc_brl,
            "delta_vs_control_brl": ctrl_brl,
            "measured_results": measured_rows,
            "executed_in_week": exec_rows,
            "summary": (
                f"Variação observada: R$ {acc_brl:,.2f} em {len(measured_rows)} medição(ões) "
                f"(variação acima do restante da conta: R$ {ctrl_brl:,.2f}); "
                f"{len(exec_rows)} tarefa(s) executada(s) na semana."
            ),
        }
    except Exception as exc:
        logger.warning("build_weekly_value_from_results failed (%s): %s", client_uuid, exc)
        return None
