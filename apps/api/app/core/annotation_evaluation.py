"""Annotation Evaluation Engine (D+7 and D+14 before x after vs control group).

Rules:
- Applies to change annotations: audience (públicos), budget (orçamento),
  creative (criativo), bid (lance), feed.
- NEVER sums consecutive daily rows of `ad_campaigns` (each `date` stores a 7d rolling snapshot):
  - D+7  compares the single 7d snapshot at `change_date - 1d` vs `change_date + 7d`.
  - D+14 compares two non-overlapping 7d snapshots:
    `[change_date - 8d, change_date - 1d]` vs `[change_date + 7d, change_date + 14d]`.
- Control group = active campaigns of the same client NOT in affected campaigns.
- Always labels results as "variação observada" (never asserts causality) or "inconclusivo"
  when sample size is too small (< 10 total conversions or < R$ 100 spend in either window).
- Flags commercial calendar overlap (e.g., Natal, Black Friday).
- Enqueues `annotation_review` in `analysis_requests` so Hermes comments and notifies on Telegram.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..database import get_supabase, paginate_query
from .analysis_requests import enqueue_analysis_request
from .commercial_calendar import detect_commercial_events

logger = logging.getLogger(__name__)
_BRT = ZoneInfo("America/Sao_Paulo")

CHANGE_ANNOTATION_TYPES = frozenset({
    "audience",
    "budget",
    "creative",
    "bid",
    "feed",
    "publicos",
    "orcamento",
    "criativo",
    "lance",
})

_MIN_CONVERSIONS_TOTAL = 10.0
_MIN_SPEND_PER_WINDOW = 100.0


def is_change_annotation(annotation_type: Optional[str], label: str = "") -> bool:
    t = (annotation_type or "").strip().lower()
    if t in CHANGE_ANNOTATION_TYPES:
        return True
    low = (label or "").lower()
    return any(
        kw in low
        for kw in ("público", "publico", "orçamento", "orcamento", "verba", "criativo", "lance", "troas", "feed", "gtin")
    )


def infer_affected_campaigns(label: str, active_campaigns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Infer affected campaigns from annotation text by matching significant tokens against campaign names."""
    low = (label or "").lower()
    if not low or not active_campaigns:
        return []
    tokens = {
        tok
        for tok in re.findall(r"[a-z0-9à-ú]{3,}", low)
        if tok not in {"com", "para", "por", "dos", "das", "nos", "nas", "uma", "uns", "que", "mudança", "mudanca", "alteração", "alteracao"}
    }
    if not tokens:
        return []
    matched: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for c in active_campaigns:
        cname = str(c.get("campaign_name") or "")
        cid = str(c.get("campaign_id") or cname)
        if not cname or cid in seen_ids:
            continue
        cn_low = cname.lower()
        if any(tok in cn_low for tok in tokens):
            seen_ids.add(cid)
            matched.append({"campaign_id": cid, "campaign_name": cname, "platform": c.get("platform")})
    return matched


def snapshot_dates_for_window(change_date: date, window_days: int) -> tuple[list[date], list[date]]:
    """Return non-overlapping 7d-snapshot dates for (before_dates, after_dates)."""
    if window_days == 7:
        return ([change_date - timedelta(days=1)], [change_date + timedelta(days=7)])
    if window_days == 14:
        return (
            [change_date - timedelta(days=8), change_date - timedelta(days=1)],
            [change_date + timedelta(days=7), change_date + timedelta(days=14)],
        )
    raise ValueError(f"Unsupported window_days: {window_days} (expected 7 or 14)")


def _aggregate_campaign_rows(
    rows: list[dict[str, Any]],
    *,
    frequency_by_campaign: Optional[dict[str, float]] = None,
) -> dict[str, Optional[float]]:
    spend = sum(float(r.get("spend") or 0.0) for r in rows)
    impressions = sum(int(r.get("impressions") or 0) for r in rows)
    clicks = sum(int(r.get("clicks") or 0) for r in rows)
    conversions = sum(float(r.get("conversions") or 0.0) for r in rows)
    revenue = sum(float(r.get("revenue") or 0.0) for r in rows)

    ctr_pct = round((clicks / impressions) * 100.0, 2) if impressions > 0 else None
    cpa = round(spend / conversions, 2) if conversions > 0 else None
    roas = round(revenue / spend, 2) if spend > 0 else None

    freq_val: Optional[float] = None
    if frequency_by_campaign:
        matched_freqs = [
            frequency_by_campaign[str(r.get("campaign_name") or "")]
            for r in rows
            if str(r.get("campaign_name") or "") in frequency_by_campaign
        ]
        if matched_freqs:
            freq_val = round(sum(matched_freqs) / len(matched_freqs), 2)

    return {
        "spend": round(spend, 2),
        "impressions": impressions,
        "clicks": clicks,
        "ctr_pct": ctr_pct,
        "conversions": round(conversions, 2),
        "revenue": round(revenue, 2),
        "cpa": cpa,
        "roas_reported": roas,
        "frequency": freq_val,
    }


def _pct_delta(before: Optional[float], after: Optional[float]) -> Optional[float]:
    if before is None or after is None or before == 0:
        return None
    return round(((after - before) / abs(before)) * 100.0, 2)


def compute_annotation_evaluation(
    *,
    annotation: dict[str, Any],
    window_days: int,
    before_rows: list[dict[str, Any]],
    after_rows: list[dict[str, Any]],
    freq_before: Optional[dict[str, float]] = None,
    freq_after: Optional[dict[str, float]] = None,
) -> dict[str, Any]:
    """Pure computation of D+7 / D+14 annotation evaluation (affected vs control group)."""
    change_d = date.fromisoformat(str(annotation["date"])[:10])
    before_start = change_d - timedelta(days=window_days)
    before_end = change_d - timedelta(days=1)
    after_start = change_d + timedelta(days=1)
    after_end = change_d + timedelta(days=window_days)

    explicit_ids = {str(x) for x in (annotation.get("affected_campaign_ids") or []) if x}
    explicit_names = {str(x).strip().lower() for x in (annotation.get("affected_campaign_names") or []) if x}
    confirmed = bool(annotation.get("campaigns_confirmed"))

    all_rows = before_rows + after_rows
    inferred_flag = False
    if explicit_ids or explicit_names:
        def _is_affected(r: dict[str, Any]) -> bool:
            cid = str(r.get("campaign_id") or "")
            cn = str(r.get("campaign_name") or "").strip().lower()
            return (cid and cid in explicit_ids) or (cn and cn in explicit_names)
    else:
        inferred = infer_affected_campaigns(str(annotation.get("label") or ""), all_rows)
        inferred_names = {str(x["campaign_name"]).strip().lower() for x in inferred}
        inferred_flag = True
        def _is_affected(r: dict[str, Any]) -> bool:
            return str(r.get("campaign_name") or "").strip().lower() in inferred_names

    aff_before_rows = [r for r in before_rows if _is_affected(r)]
    aff_after_rows = [r for r in after_rows if _is_affected(r)]
    ctl_before_rows = [r for r in before_rows if not _is_affected(r)]
    ctl_after_rows = [r for r in after_rows if not _is_affected(r)]

    aff_before = _aggregate_campaign_rows(aff_before_rows, frequency_by_campaign=freq_before)
    aff_after = _aggregate_campaign_rows(aff_after_rows, frequency_by_campaign=freq_after)
    ctl_before = _aggregate_campaign_rows(ctl_before_rows, frequency_by_campaign=freq_before)
    ctl_after = _aggregate_campaign_rows(ctl_after_rows, frequency_by_campaign=freq_after)

    delta_vs_control: dict[str, Optional[float]] = {}
    for k in ("spend", "cpa", "roas_reported", "ctr_pct", "conversions", "frequency"):
        d_aff = _pct_delta(aff_before.get(k), aff_after.get(k))
        d_ctl = _pct_delta(ctl_before.get(k), ctl_after.get(k))
        delta_vs_control[f"affected_{k}_delta_pct"] = d_aff
        delta_vs_control[f"control_{k}_delta_pct"] = d_ctl
        delta_vs_control[f"{k}_delta_vs_control_pp"] = (
            round(d_aff - d_ctl, 2) if (d_aff is not None and d_ctl is not None) else None
        )

    affected_names = sorted({str(r.get("campaign_name") or "") for r in (aff_before_rows + aff_after_rows) if r.get("campaign_name")})
    control_names = sorted({str(r.get("campaign_name") or "") for r in (ctl_before_rows + ctl_after_rows) if r.get("campaign_name")})

    # Commercial calendar / seasonality overlap (e.g., Natal)
    ev_before = detect_commercial_events(before_start, before_end)
    ev_after = detect_commercial_events(after_start, after_end)
    events = sorted({
        str(e.get("name") or e.get("key") or "")
        for e in (ev_before + ev_after)
        if isinstance(e, dict) and (e.get("name") or e.get("key"))
    })
    seasonality_warning = (
        f"Janela sobrepõe data(s) comercial(is): {', '.join(events)} — interpretar variação observada com cautela sazonal."
        if events
        else None
    )

    total_conv = float(aff_before.get("conversions") or 0.0) + float(aff_after.get("conversions") or 0.0)
    if not affected_names:
        verdict = "inconclusivo"
        verdict_note = "Nenhuma campanha afetada identificada para a anotação (confirmar campanhas manualmente)."
    elif total_conv < _MIN_CONVERSIONS_TOTAL or float(aff_before.get("spend") or 0.0) < _MIN_SPEND_PER_WINDOW or float(aff_after.get("spend") or 0.0) < _MIN_SPEND_PER_WINDOW:
        verdict = "inconclusivo"
        verdict_note = (
            f"Amostra pequena (conversões totais={total_conv:.1f}, gasto antes=R$ {aff_before['spend']:.2f}, "
            f"depois=R$ {aff_after['spend']:.2f}) — variação observada insuficiente para leitura."
        )
    else:
        verdict = "variação observada"
        verdict_note = (
            "Variação observada (não implica causalidade"
            + ("; campanhas inferidas pelo texto — confirmar" if (inferred_flag and not confirmed) else "")
            + ")."
        )

    return {
        "annotation_id": annotation["id"],
        "client_id": annotation["client_id"],
        "window_days": window_days,
        "change_date": change_d.isoformat(),
        "before_start": before_start.isoformat(),
        "before_end": before_end.isoformat(),
        "after_start": after_start.isoformat(),
        "after_end": after_end.isoformat(),
        "affected_campaigns": affected_names,
        "control_campaigns": control_names,
        "affected_before": aff_before,
        "affected_after": aff_after,
        "control_before": ctl_before,
        "control_after": ctl_after,
        "delta_vs_control": delta_vs_control,
        "verdict": verdict,
        "verdict_note": verdict_note,
        "seasonality_warning": seasonality_warning,
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
    }


def _load_meta_freq_by_campaign(sb, client_uuid: str, snap_dates: list[date]) -> dict[str, float]:
    out: dict[str, list[float]] = {}
    for d in snap_dates:
        try:
            rows = paginate_query(
                lambda d=d: (
                    sb.table("meta_ad_window_metrics")
                    .select("campaign_name, frequency")
                    .eq("client_id", client_uuid)
                    .eq("window_days", 7)
                    .eq("snapshot_date", d.isoformat())
                    .order("id")
                ),
                order_by=None,
            )
            for r in rows:
                cn = str(r.get("campaign_name") or "")
                if cn and r.get("frequency") is not None:
                    out.setdefault(cn, []).append(float(r["frequency"]))
        except Exception:
            continue
    return {k: round(sum(v) / len(v), 2) for k, v in out.items() if v}


def evaluate_annotation(
    annotation_id: str,
    window_days: int = 7,
    *,
    enqueue_hermes: bool = True,
    sb=None,
) -> dict[str, Any]:
    """Load annotation + non-overlapping 7d snapshots, compute & persist evaluation, and enqueue Hermes review."""
    db = sb or get_supabase()
    ann_rows = (
        db.table("timeline_annotations")
        .select("*")
        .eq("id", annotation_id)
        .limit(1)
        .execute()
    ).data or []
    if not ann_rows:
        raise LookupError(f"annotation not found: {annotation_id}")
    ann = ann_rows[0]
    client_uuid = str(ann["client_id"])
    change_d = date.fromisoformat(str(ann["date"])[:10])
    before_dates, after_dates = snapshot_dates_for_window(change_d, window_days)

    before_rows: list[dict[str, Any]] = []
    for d in before_dates:
        before_rows.extend(
            paginate_query(
                lambda d=d: (
                    db.table("ad_campaigns")
                    .select("platform, campaign_id, campaign_name, spend, impressions, clicks, conversions, revenue, date")
                    .eq("client_id", client_uuid)
                    .eq("date", d.isoformat())
                    .order("id")
                ),
                order_by=None,
            )
        )
    after_rows: list[dict[str, Any]] = []
    for d in after_dates:
        after_rows.extend(
            paginate_query(
                lambda d=d: (
                    db.table("ad_campaigns")
                    .select("platform, campaign_id, campaign_name, spend, impressions, clicks, conversions, revenue, date")
                    .eq("client_id", client_uuid)
                    .eq("date", d.isoformat())
                    .order("id")
                ),
                order_by=None,
            )
        )

    freq_before = _load_meta_freq_by_campaign(db, client_uuid, before_dates)
    freq_after = _load_meta_freq_by_campaign(db, client_uuid, after_dates)

    ev = compute_annotation_evaluation(
        annotation=ann,
        window_days=window_days,
        before_rows=before_rows,
        after_rows=after_rows,
        freq_before=freq_before,
        freq_after=freq_after,
    )

    # Enqueue Hermes analysis_request (`annotation_review`) for Telegram notification & commentary
    if enqueue_hermes:
        try:
            crow = db.table("clients").select("client_id").eq("id", client_uuid).limit(1).execute().data or []
            slug = str(crow[0].get("client_id") or client_uuid) if crow else client_uuid
            enq = enqueue_analysis_request(
                client_uuid,
                slug,
                "annotation_review",
                f"annotation:{annotation_id}:d{window_days}",
                priority=2,
                payload={
                    "annotation_id": annotation_id,
                    "label": ann.get("label"),
                    "window_days": window_days,
                    "verdict": ev["verdict"],
                    "seasonality_warning": ev["seasonality_warning"],
                    "delta_vs_control": ev["delta_vs_control"],
                    "notify_telegram": True,
                },
                sb=db,
            )
            if enq.get("enqueued") and enq.get("request"):
                ev["analysis_request_id"] = enq["request"].get("id")
        except Exception as exc:
            logger.warning("annotation_evaluation: enqueue analysis_request failed: %s", exc)

    res = (
        db.table("annotation_evaluations")
        .upsert(ev, on_conflict="annotation_id,window_days")
        .execute()
    )
    return (res.data or [ev])[0]


def run_pending_annotation_evaluations(sb=None, *, today_brt: Optional[date] = None) -> dict[str, int]:
    """Daily job: evaluate change annotations that reached D+7 or D+14."""
    db = sb or get_supabase()
    ref_today = today_brt or datetime.now(_BRT).date()
    since_d = (ref_today - timedelta(days=45)).isoformat()
    anns = (
        db.table("timeline_annotations")
        .select("id, client_id, date, label, annotation_type")
        .gte("date", since_d)
        .execute()
    ).data or []

    evaluated = skipped = failed = 0
    for ann in anns:
        if not is_change_annotation(ann.get("annotation_type"), str(ann.get("label") or "")):
            skipped += 1
            continue
        try:
            change_d = date.fromisoformat(str(ann["date"])[:10])
        except ValueError:
            skipped += 1
            continue
        days_since = (ref_today - change_d).days
        for win in (7, 14):
            if days_since < win:
                continue
            existing = (
                db.table("annotation_evaluations")
                .select("id")
                .eq("annotation_id", ann["id"])
                .eq("window_days", win)
                .limit(1)
                .execute()
            ).data or []
            if existing:
                continue
            try:
                evaluate_annotation(str(ann["id"]), window_days=win, enqueue_hermes=True, sb=db)
                evaluated += 1
            except Exception as exc:
                logger.warning("run_pending_annotation_evaluations failed for %s D+%d: %s", ann["id"], win, exc)
                failed += 1
    return {"evaluated": evaluated, "skipped": skipped, "failed": failed}
