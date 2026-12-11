"""
Business Truth Collector — reads Shopify orders and refunds from the local DB (PRD §6 / R06).

Shopify is the Source of Record for e-commerce revenue. Reads `public.orders`
and `public.refunds` (synced by webhook adapters and Shopify Admin API sync).

Contract rules (PRD §6):
  1. Timezone-aware period boundaries in the store's local timezone (e.g. `America/Sao_Paulo`),
     NOT naive UTC midnight boundaries.
  2. Date anchor: `paid_at` when available, with safe historical fallback to `created_at`
     for pre-migration rows where `paid_at IS NULL`.
  3. Online digital scope: excludes offline/POS/manual sources (`order_source_name` or
     `platform_source` in `_OFFLINE_SOURCE_NAMES`).
  4. Excludes cancelled, voided, pending, and fully refunded orders (`cancelled_at IS NOT NULL`
     or `financial_status NOT IN ('paid', 'partially_refunded')`).
  5. Deducts valid refunds from `public.refunds` (clamped at >= 0 per order so revenue
     never goes negative from duplicate/over-refunded edge cases).

Zero orders in a period = 0 revenue (valid state, not absence).
"""

from __future__ import annotations

import logging
import os
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ...core.dqg import CollectionResult
from ...database import get_supabase, paginate_query

logger = logging.getLogger(__name__)

REVENUE_DEFINITION_NOTE_V2 = (
    "Receita líquida de mercadoria (v2): pedidos pagos e parcialmente reembolsados, "
    "sem cancelados, frete, impostos, descontos nem reembolsos. "
    "Pedidos partially_paid aparecem separados como 'pendente de pagamento'."
)

MER_ONLINE_INCLUDES_PHYSICAL_NOTE = (
    "MER online divide a receita líquida online pelo investimento total de mídia, "
    "inclusive campanhas que geram fluxo para a loja física."
)


def revenue_net_merch_v2_enabled() -> bool:
    raw = os.getenv("REVENUE_NET_MERCH_ENABLED", "true").strip().lower()
    return raw not in ("0", "false", "off", "no")


def compute_order_net_merchandise_v2(row: dict, refunded_amount: float = 0.0) -> float:
    """Canonical v2 net merchandise revenue per eligible order (`paid` / `partially_refunded`, not cancelled).

    Formula: `MAX(0, MIN(current_subtotal_price, subtotal_price - refunded_amount))`
    Excludes shipping, tax, discounts, edits/removals (`current_subtotal_price`) and refunds.
    Falls back cleanly to `MAX(0, total_price - refunded_amount)` on legacy pre-096 rows
    where both `subtotal_price` and `current_subtotal_price` are NULL.
    """
    ref = max(0.0, float(refunded_amount or 0.0))
    sub_raw = row.get("subtotal_price")
    curr_raw = row.get("current_subtotal_price")
    if sub_raw is not None or curr_raw is not None:
        sub = float(sub_raw if sub_raw is not None else curr_raw)
        curr = float(curr_raw if curr_raw is not None else sub)
        return round(max(0.0, min(curr, sub - ref)), 2)
    total = float(row.get("total_price") or 0.0)
    return round(max(0.0, total - min(ref, max(total, 0.0))), 2)

# Sources that are NOT online digital sales — excluded from digital business revenue.
# Checked against BOTH `order_source_name` (Shopify `source_name`, migration 089)
# and legacy `platform_source`.
OFFLINE_SOURCE_NAMES: frozenset[str] = frozenset({
    "pos",
    "shopify_draft_order",
    "draft_orders",
    "draft",
    "exchange",
    "subscription_contract",
    "iphone",
    "android",
})

# Keep legacy alias for backwards compatibility with any external imports/tests.
_OFFLINE_SOURCE_NAMES = OFFLINE_SOURCE_NAMES

ELIGIBLE_FINANCIAL_STATUSES: frozenset[str] = frozenset({
    "paid",
    "partially_refunded",
})


def _parse_ts_utc(value: Any) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp string or datetime into UTC-aware datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    s = str(value).strip()
    if not s:
        return None
    normalized = s.replace(" ", "T")
    if normalized.endswith("+00"):
        normalized += ":00"
    elif normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    elif "+" not in normalized[10:] and "-" not in normalized[10:]:
        normalized += "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def compute_local_period_utc_bounds(
    period_start: date,
    period_end: date,
    client_timezone: str = "America/Sao_Paulo",
) -> tuple[datetime, datetime, ZoneInfo]:
    """
    Convert local calendar dates `[period_start, period_end]` in `client_timezone`
    into exact UTC-aware `[start_utc, end_utc]` bounds.

    Example (America/Sao_Paulo, UTC-3):
      2026-10-01 .. 2026-10-31 ->
      2026-10-01T03:00:00+00:00 .. 2026-11-01T02:59:59.999999+00:00
    """
    try:
        tz = ZoneInfo(client_timezone or "America/Sao_Paulo")
    except Exception:
        tz = ZoneInfo("America/Sao_Paulo")

    local_start = datetime.combine(period_start, time.min, tzinfo=tz)
    local_end = datetime.combine(period_end, time.max, tzinfo=tz)
    return local_start.astimezone(timezone.utc), local_end.astimezone(timezone.utc), tz


def _is_offline_order(row: dict) -> bool:
    """Return True if either `order_source_name` or `platform_source` indicates an offline/POS sale."""
    order_src = (row.get("order_source_name") or "").strip().lower()
    plat_src = (row.get("platform_source") or "").strip().lower()
    return (order_src in OFFLINE_SOURCE_NAMES) or (plat_src in OFFLINE_SOURCE_NAMES)


def _is_cancelled_order(row: dict) -> bool:
    """Return True if the order has `cancelled_at` populated or non-eligible financial_status."""
    if row.get("cancelled_at") is not None and str(row.get("cancelled_at")).strip() != "":
        return True
    status = (row.get("financial_status") or "").strip().lower()
    return status not in ELIGIBLE_FINANCIAL_STATUSES


def _effective_order_dt_utc(row: dict) -> tuple[Optional[datetime], bool]:
    """
    Return `(effective_utc_dt, used_paid_at)` using `paid_at` with safe fallback to `created_at`.
    """
    paid_dt = _parse_ts_utc(row.get("paid_at"))
    if paid_dt is not None:
        return paid_dt, True
    return _parse_ts_utc(row.get("created_at")), False


def _fetch_candidate_orders(
    sb,
    client_uuid: str,
    start_utc: datetime,
    end_utc: datetime,
) -> list[dict]:
    """
    Fetch candidate orders overlapping `[start_utc, end_utc]` on either `paid_at` or `created_at`.
    Falls back cleanly to legacy columns if migration 089 has not yet been applied.
    """
    start_iso = start_utc.isoformat()
    end_iso = end_utc.isoformat()
    # Small 1-day buffer on DB pre-filter when querying created_at fallback;
    # exact local-timezone boundary filtering is always enforced in Python.
    buf_start_iso = (start_utc - timedelta(days=1)).isoformat()
    buf_end_iso = (end_utc + timedelta(days=1)).isoformat()

    cols_v2 = (
        "id, total_price, subtotal_price, total_discounts, total_shipping, total_tax, "
        "current_subtotal_price, current_total_price, "
        "currency, platform_source, order_source_name, "
        "financial_status, paid_at, created_at, cancelled_at"
    )
    try:
        return paginate_query(
            lambda: (
                sb.table("orders")
                .select(cols_v2)
                .eq("client_id", client_uuid)
                .in_("financial_status", sorted(ELIGIBLE_FINANCIAL_STATUSES))
                .or_(
                    f"and(paid_at.gte.{start_iso},paid_at.lte.{end_iso}),"
                    f"and(paid_at.is.null,created_at.gte.{buf_start_iso},created_at.lte.{buf_end_iso})"
                )
            )
        )
    except Exception as exc:
        err = str(exc).lower()
        if not any(col in err for col in ("order_source_name", "paid_at", "cancelled_at", "subtotal_price", "42703", "or_")):
            if "attributeerror" not in type(exc).__name__.lower():
                logger.debug("core/business: v2 query fallback triggered: %s", exc)

    # Fallback path for pre-089 DB schemas or simplified mocks
    return paginate_query(
        lambda: (
            sb.table("orders")
            .select("id, total_price, currency, platform_source, financial_status, created_at")
            .eq("client_id", client_uuid)
            .eq("financial_status", "paid")
            .gte("created_at", buf_start_iso)
            .lte("created_at", buf_end_iso)
        )
    )


def _fetch_refunds_by_order(
    sb,
    client_uuid: str,
    order_ids: list[str],
) -> dict[str, float]:
    """Load total refunded amount per `order_id` from `public.refunds`."""
    if not order_ids:
        return {}
    totals: dict[str, float] = {}
    # Chunk to avoid oversized PostgREST IN clauses
    chunk_size = 200
    for idx in range(0, len(order_ids), chunk_size):
        chunk = order_ids[idx : idx + chunk_size]
        try:
            res = (
                sb.table("refunds")
                .select("order_id, amount")
                .eq("client_id", client_uuid)
                .in_("order_id", chunk)
                .execute()
            )
            for r in (res.data or []):
                oid = str(r.get("order_id") or "")
                if not oid:
                    continue
                try:
                    amt = float(r.get("amount") or 0)
                except (TypeError, ValueError):
                    amt = 0.0
                if amt > 0:
                    totals[oid] = totals.get(oid, 0.0) + amt
        except Exception as exc:
            logger.warning("core/business: refunds query failed for client %s: %s", client_uuid, exc)
    return totals


def collect_business(
    client_uuid: str,    # UUID primary key of clients table
    client_id: str,      # canonical slug (e.g. "lk-sneakers")
    period_start: date,
    period_end: date,
    client_currency: str = "BRL",
    client_timezone: str = "America/Sao_Paulo",
    db=None,
) -> CollectionResult:
    """
    Aggregate net paid digital orders for `[period_start, period_end]` in `client_timezone`.

    Rules enforced:
      - Period boundaries evaluated in `client_timezone` (e.g. `America/Sao_Paulo`).
      - Uses `paid_at` when present, falling back safely to `created_at` for legacy rows.
      - Excludes offline/POS/draft orders (`order_source_name` / `platform_source`).
      - Excludes cancelled orders (`cancelled_at IS NOT NULL`) and non-paid statuses.
      - Subtracts valid refunds from `public.refunds` per order (`max(0, total - refunds)`).
    """
    collected_at = datetime.now(timezone.utc)
    sb = db or get_supabase()
    start_utc, end_utc, tz = compute_local_period_utc_bounds(
        period_start, period_end, client_timezone
    )

    try:
        candidate_rows = _fetch_candidate_orders(sb, client_uuid, start_utc, end_utc)
    except Exception as exc:
        logger.warning("core/business: orders query failed for %s: %s", client_id, exc)
        return CollectionResult(
            source_system="shopify",
            semantic_domain="BUSINESS",
            account_id=client_id,
            client_currency=client_currency,
            client_timezone=client_timezone,
            period_start=period_start,
            period_end=period_end,
            rows=[],
            aggregates={},
            collected_at=collected_at,
            error=str(exc),
        )

    in_window_online: list[dict] = []
    excluded_pos = 0
    excluded_cancelled = 0
    excluded_outside_tz = 0
    paid_at_used = 0

    for row in candidate_rows:
        # 1. Local timezone boundary check on effective date (paid_at -> created_at fallback)
        eff_dt, used_paid_at = _effective_order_dt_utc(row)
        if eff_dt is not None:
            local_date = eff_dt.astimezone(tz).date()
            if local_date < period_start or local_date > period_end:
                excluded_outside_tz += 1
                continue

        # 2. Exclude cancelled / voided / refunded / non-paid orders
        if _is_cancelled_order(row):
            excluded_cancelled += 1
            continue

        # 3. Exclude offline / POS / draft orders
        if _is_offline_order(row):
            excluded_pos += 1
            continue

        if used_paid_at:
            paid_at_used += 1
        in_window_online.append(row)

    order_ids = [str(r["id"]) for r in in_window_online if r.get("id")]
    refunds_by_order = _fetch_refunds_by_order(sb, client_uuid, order_ids)

    gross_revenue = 0.0
    net_revenue_v2 = 0.0
    legacy_revenue_v1 = 0.0
    total_refunds_deducted = 0.0
    shipping_total = 0.0
    discounts_total = 0.0

    for row in in_window_online:
        oid = str(row.get("id") or "")
        total = float(row.get("total_price") or 0.0)
        refunded = refunds_by_order.get(oid, 0.0)
        deducted = min(max(refunded, 0.0), max(total, 0.0))
        gross_revenue += total
        total_refunds_deducted += deducted
        shipping_total += float(row.get("total_shipping") or 0.0)
        discounts_total += float(row.get("total_discounts") or 0.0)
        net_revenue_v2 += compute_order_net_merchandise_v2(row, refunded)
        if (row.get("financial_status") or "").strip().lower() == "paid" and total > 0:
            legacy_revenue_v1 += total

    count = len(in_window_online)
    use_v2 = revenue_net_merch_v2_enabled()
    canonical_revenue = net_revenue_v2 if use_v2 else max(0.0, gross_revenue - total_refunds_deducted)

    logger.info(
        "core/business: client=%s period=%s..%s tz=%s orders=%d gross=%.2f refunds=%.2f "
        "net_v2=%.2f legacy_v1=%.2f shipping=%.2f metric_version=%s "
        "(excl_pos=%d excl_cancelled=%d excl_tz=%d paid_at_rows=%d)",
        client_id,
        period_start.isoformat(),
        period_end.isoformat(),
        str(tz),
        count,
        gross_revenue,
        total_refunds_deducted,
        net_revenue_v2,
        legacy_revenue_v1,
        shipping_total,
        "v2" if use_v2 else "v1",
        excluded_pos,
        excluded_cancelled,
        excluded_outside_tz,
        paid_at_used,
    )

    return CollectionResult(
        source_system="shopify",
        semantic_domain="BUSINESS",
        account_id=client_id,
        client_currency=client_currency,
        client_timezone=client_timezone,
        period_start=period_start,
        period_end=period_end,
        rows=in_window_online,
        aggregates={
            "revenue_business":    round(canonical_revenue, 2),
            "revenue_business_v2": round(net_revenue_v2, 2),
            "revenue_business_v1": round(legacy_revenue_v1, 2),
            "shipping_total":      round(shipping_total, 2),
            "discounts_total":     round(discounts_total, 2),
            "refunds_total":       round(total_refunds_deducted, 2),
            "orders_count":        float(count),
        },
        collected_at=collected_at,
    )
