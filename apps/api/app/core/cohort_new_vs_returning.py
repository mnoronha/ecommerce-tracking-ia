"""New vs. Returning Customers Cohort Analysis (Receita v2, email_hash).

Classifies every eligible order (`financial_status IN ('paid', 'partially_refunded')`
and `cancelled_at IS NULL`) using `orders.email_hash` across full available history:
  - `new`: Customer's first-ever eligible order (chronologically by effective_dt_utc, id).
  - `returning`: Any subsequent eligible order from the same `email_hash`.
  - `unidentified`: Eligible orders where `email_hash` is null/empty (never guessed).

Revenue follows the canonical Receita v2 contract (`compute_order_net_merchandise_v2`)
computed across 30d, 60d, and 90d rolling windows (ending yesterday in client_timezone,
matching `core_daily_reconciliation` closed windows).
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..database import get_supabase, paginate_query
from .collectors.business import (
    ELIGIBLE_FINANCIAL_STATUSES,
    REVENUE_DEFINITION_NOTE_V2,
    _effective_order_dt_utc,
    _fetch_refunds_by_order,
    _is_offline_order,
    compute_local_period_utc_bounds,
    compute_order_net_merchandise_v2,
)

logger = logging.getLogger(__name__)

DEFAULT_WINDOWS = (30, 60, 90)


def _round2(val: Decimal) -> float:
    return float(val.quantize(Decimal("0.01")))


def _empty_bucket() -> dict[str, Any]:
    return {
        "orders_count": 0,
        "revenue_v2": Decimal("0.00"),
        "_emails": set(),
    }


def _finalize_bucket(bucket: dict[str, Any], total_rev: Decimal, *, is_unidentified: bool = False) -> dict[str, Any]:
    rev = bucket["revenue_v2"]
    orders_count = int(bucket["orders_count"])
    customers_count = None if is_unidentified else len(bucket["_emails"])
    aov = _round2(rev / Decimal(orders_count)) if orders_count > 0 else None
    share_pct = (
        float(((rev / total_rev) * Decimal("100")).quantize(Decimal("0.1")))
        if total_rev > Decimal("0")
        else None
    )
    return {
        "orders_count": orders_count,
        "customers_count": customers_count,
        "revenue_v2": _round2(rev),
        "aov": aov,
        "share_of_revenue_pct": share_pct,
    }


def compute_new_vs_returning_from_rows(
    orders_rows: list[dict[str, Any]],
    refunds_by_order: dict[str, float],
    *,
    windows: tuple[int, ...] = DEFAULT_WINDOWS,
    end_date: Optional[date] = None,
    client_timezone: str = "America/Sao_Paulo",
) -> dict[str, Any]:
    """Pure cohort computation from fetched `orders` and `refunds_by_order`."""
    tz = ZoneInfo(client_timezone or "America/Sao_Paulo")
    effective_end = end_date or (datetime.now(tz).date() - timedelta(days=1))

    # Filter eligible orders and resolve effective UTC timestamp & local date
    eligible: list[tuple[datetime, str, date, Optional[str], bool, dict[str, Any]]] = []
    earliest_date: Optional[date] = None
    has_pos_orders = False

    for row in orders_rows:
        status = str(row.get("financial_status") or "").strip().lower()
        cancelled = row.get("cancelled_at") is not None and str(row.get("cancelled_at")).strip() != ""
        if cancelled or status not in ELIGIBLE_FINANCIAL_STATUSES:
            continue

        dt_utc, _used_paid = _effective_order_dt_utc(row)
        if dt_utc is None:
            continue
        local_date = dt_utc.astimezone(tz).date()
        if local_date > effective_end:
            continue

        oid = str(row.get("id") or "")
        email_hash = str(row.get("email_hash") or "").strip() or None
        offline = _is_offline_order(row)
        if offline:
            has_pos_orders = True

        if earliest_date is None or local_date < earliest_date:
            earliest_date = local_date

        eligible.append((dt_utc, oid, local_date, email_hash, offline, row))

    # Chronological sort across all channels so customer first-purchase is exact
    eligible.sort(key=lambda item: (item[0], item[1]))

    seen_emails: set[str] = set()
    classified: list[tuple[date, Optional[str], bool, str, Decimal]] = []
    for _dt_utc, oid, local_date, email_hash, offline, row in eligible:
        if email_hash is None:
            segment = "unidentified"
        elif email_hash in seen_emails:
            segment = "returning"
        else:
            segment = "new"
            seen_emails.add(email_hash)

        net_v2 = Decimal(str(compute_order_net_merchandise_v2(row, float(refunds_by_order.get(oid, 0.0)))))
        classified.append((local_date, email_hash, offline, segment, net_v2))

    scopes_out: dict[str, dict[str, Any]] = {}
    scopes_to_build = ("online", "all") if has_pos_orders else ("online",)

    for scope in scopes_to_build:
        scope_windows: dict[str, Any] = {}
        for w in windows:
            w_start = effective_end - timedelta(days=w - 1)
            buckets = {
                "new": _empty_bucket(),
                "returning": _empty_bucket(),
                "unidentified": _empty_bucket(),
            }
            total_orders = 0
            total_rev = Decimal("0.00")
            identified_orders = 0

            for local_date, email_hash, offline, segment, net_v2 in classified:
                if local_date < w_start or local_date > effective_end:
                    continue
                if scope == "online" and offline:
                    continue

                b = buckets[segment]
                b["orders_count"] += 1
                b["revenue_v2"] += net_v2
                if email_hash is not None:
                    b["_emails"].add(email_hash)
                    identified_orders += 1

                total_orders += 1
                total_rev += net_v2

            coverage_pct = (
                round((identified_orders / total_orders) * 100.0, 1)
                if total_orders > 0
                else None
            )

            scope_windows[f"{w}d"] = {
                "window_days": w,
                "start_date": w_start.isoformat(),
                "end_date": effective_end.isoformat(),
                "total_orders": total_orders,
                "total_revenue_v2": _round2(total_rev),
                "email_hash_coverage_pct": coverage_pct,
                "new": _finalize_bucket(buckets["new"], total_rev),
                "returning": _finalize_bucket(buckets["returning"], total_rev),
                "unidentified": _finalize_bucket(buckets["unidentified"], total_rev, is_unidentified=True),
            }

        scopes_out[scope] = scope_windows

    if not has_pos_orders:
        scopes_out["all"] = scopes_out["online"]

    is_history_under_12m = bool(
        earliest_date is not None and earliest_date > (effective_end - timedelta(days=365))
    )

    return {
        "end_date": effective_end.isoformat(),
        "timezone": client_timezone,
        "history_earliest_date": earliest_date.isoformat() if earliest_date else None,
        "is_history_under_12m": is_history_under_12m,
        "has_pos_orders": has_pos_orders,
        "scopes": scopes_out,
        "notes": {
            "revenue_definition": REVENUE_DEFINITION_NOTE_V2,
            "cohort_definition": (
                "Novo = primeiro pedido pago/parcialmente reembolsado do email_hash na base histórica "
                "(todos os canais). Recorrente = pedidos seguintes do mesmo email_hash. "
                "Pedidos sem email_hash ficam em 'Não identificado'."
            ),
        },
    }


def load_client_new_vs_returning(
    client_uuid: str,
    client_id: str,
    *,
    windows: tuple[int, ...] = DEFAULT_WINDOWS,
    end_date: Optional[date] = None,
    client_timezone: str = "America/Sao_Paulo",
    sb=None,
) -> dict[str, Any]:
    """Load eligible orders + window refunds from Supabase and compute 30/60/90d cohorts."""
    db = sb or get_supabase()
    tz = ZoneInfo(client_timezone or "America/Sao_Paulo")
    effective_end = end_date or (datetime.now(tz).date() - timedelta(days=1))
    _, end_utc, _ = compute_local_period_utc_bounds(effective_end, effective_end, client_timezone)
    buf_end = (end_utc + timedelta(days=1)).isoformat()

    orders_rows = paginate_query(
        lambda: (
            db.table("orders")
            .select(
                "id, email_hash, total_price, subtotal_price, current_subtotal_price, "
                "order_source_name, platform_source, financial_status, paid_at, created_at, cancelled_at"
            )
            .eq("client_id", client_uuid)
            .in_("financial_status", list(ELIGIBLE_FINANCIAL_STATUSES))
            .is_("cancelled_at", "null")
            .lte("created_at", buf_end)
            .order("id")
        )
    )

    max_w = max(windows) if windows else 90
    window_start_buf = (
        datetime.combine(effective_end - timedelta(days=max_w + 2), datetime.min.time(), tzinfo=tz)
        .astimezone(timezone.utc)
        .isoformat()
    )
    refund_order_ids = [
        str(r["id"])
        for r in orders_rows
        if r.get("id") and str(r.get("created_at") or "") >= window_start_buf
    ]
    refunds_by_order = _fetch_refunds_by_order(db, client_uuid, refund_order_ids) if refund_order_ids else {}

    result = compute_new_vs_returning_from_rows(
        orders_rows,
        refunds_by_order,
        windows=windows,
        end_date=effective_end,
        client_timezone=client_timezone,
    )
    result["client_id"] = client_id
    return result
