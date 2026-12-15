"""Minimum Client Economics (editable average margin & break-even ROAS = 1 / margin).

Used by Command Center and OP-02 ("produto ralo") whenever a client has an
average gross margin configured in `core_client_truth.client_truth.economics_avg_margin_pct`.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from ..database import get_supabase

ECONOMICS_MARGIN_KEY = "economics_avg_margin_pct"
_Q2 = Decimal("0.01")


def compute_break_even_roas(avg_margin_pct: Optional[float | Decimal]) -> Optional[float]:
    """Return break-even ROAS = 1 / (avg_margin_pct / 100), or None when unset/invalid."""
    if avg_margin_pct is None:
        return None
    try:
        m = Decimal(str(avg_margin_pct))
    except Exception:
        return None
    if m <= 0 or m > 100:
        return None
    roas = (Decimal("100") / m).quantize(_Q2, rounding=ROUND_HALF_UP)
    return float(roas)


def get_client_economics(client_truth: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Extract client economics summary from `core_client_truth.client_truth`."""
    raw = client_truth.get(ECONOMICS_MARGIN_KEY) if isinstance(client_truth, dict) else None
    margin: Optional[float] = None
    if raw is not None:
        try:
            val = float(raw)
            if 0 < val <= 100:
                margin = round(val, 2)
        except (TypeError, ValueError):
            margin = None
    break_even = compute_break_even_roas(margin)
    return {
        "avg_margin_pct": margin,
        "break_even_roas": break_even,
        "configured": margin is not None and break_even is not None,
    }


def save_client_economics(
    client_slug: str,
    avg_margin_pct: Optional[float],
    *,
    actor: Optional[str] = None,
    sb=None,
) -> dict[str, Any]:
    """Persist editable average margin (%) in `core_client_truth` (append-only versioned)."""
    norm_margin: Optional[float] = None
    if avg_margin_pct is not None:
        try:
            val = float(avg_margin_pct)
        except (TypeError, ValueError) as exc:
            raise ValueError("avg_margin_pct must be numeric") from exc
        if val <= 0 or val > 100:
            raise ValueError("avg_margin_pct must be > 0 and <= 100")
        norm_margin = round(val, 2)

    db = sb or get_supabase()
    latest_res = (
        db.table("core_client_truth")
        .select("client_version, client_truth, target_version, target_truth, conversion_map_version")
        .eq("client_id", client_slug)
        .order("valid_from", desc=True)
        .limit(1)
        .execute()
    )
    latest = latest_res.data[0] if latest_res.data else {}
    updated_truth = dict(latest.get("client_truth") or {})
    if norm_margin is None:
        updated_truth.pop(ECONOMICS_MARGIN_KEY, None)
    else:
        updated_truth[ECONOMICS_MARGIN_KEY] = norm_margin

    next_version = int(latest.get("client_version") or 0) + 1
    db.table("core_client_truth").insert({
        "client_id": client_slug,
        "client_version": next_version,
        "client_truth": updated_truth,
        "target_version": int(latest.get("target_version") or 1),
        "target_truth": latest.get("target_truth") or {},
        "conversion_map_version": int(latest.get("conversion_map_version") or 1),
        "write_meta": {
            "source": "economics_put",
            "field": ECONOMICS_MARGIN_KEY,
            "value": norm_margin,
            "actor": actor,
        },
    }).execute()

    return {
        "client_id": client_slug,
        "client_version": next_version,
        **get_client_economics(updated_truth),
    }


def apply_margin_to_op02(
    op02: dict[str, Any],
    avg_margin_pct: Optional[float],
) -> dict[str, Any]:
    """Re-evaluate an OP-02 evidence payload using break-even ROAS = 1/margin when configured."""
    out = dict(op02)
    break_even = compute_break_even_roas(avg_margin_pct)
    if break_even is None:
        out["target_roas_source"] = "account_roas_40pct"
        return out

    try:
        spend = float(out.get("spend_brl") or 0.0)
        roas = float(out.get("roas") or 0.0)
    except (TypeError, ValueError):
        spend, roas = 0.0, 0.0

    revenue = spend * roas
    # Wasted spend relative to break-even ROAS: spend - (revenue / break_even_roas)
    impact = round(max(0.0, spend - (revenue / break_even)), 2) if spend > 0 else 0.0
    out["avg_margin_pct"] = round(float(avg_margin_pct), 2)
    out["break_even_roas"] = break_even
    out["trigger_roas"] = break_even
    out["target_roas_source"] = "client_margin"
    out["below_break_even"] = roas < break_even
    out["estimated_impact_brl"] = impact
    return out
