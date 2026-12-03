"""
Consolidated Daily Morning Briefing for Telegram — 08:00 BRT (11:00 UTC).

Sends a single idempotent daily summary (`dedupe_key = "morning_briefing:YYYY-MM-DD"`)
combining:
  1. D-1 (yesterday BRT) canonical performance across all active clients
     (reads `core_metric_snapshots` without duplicating business rules or
     fabricating metrics when values are null/missing).
  2. Canonical reports in `READY_FOR_REVIEW` (latest active version per report_id only)
     with direct link to the Noro Platform Action Center.
  3. Grouped summary of open MEDIUM/HIGH alerts (non-silenced) + pending Hermes
     recommendations (`PROPOSED`) and learning candidates (`PENDING`).
"""
from __future__ import annotations

import html
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Optional

from ..config import settings
from ..database import get_supabase
from .telegram_outbox import (
    CATEGORY_MORNING_BRIEFING,
    build_morning_briefing_dedupe_key,
    is_alert_silenced,
    now_brt,
    send_with_outbox,
)

logger = logging.getLogger(__name__)

_READY_REPORT_MAX_AGE_DAYS = 21


def _parse_iso_date(raw: Any) -> Optional[date]:
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw)[:10])
    except (TypeError, ValueError):
        return None


def _is_zero_activity(
    spend: Optional[float],
    rev_biz: Optional[float],
    orders_biz: Optional[float],
    ga4_rev: Optional[float],
    ga4_purch: Optional[float],
    conv_g: Optional[float],
    conv_m: Optional[float],
) -> bool:
    """Return True when a D-1 snapshot explicitly shows spend == 0 and zero conversions/revenue.

    Requires an explicit zero spend (`spend == 0.0`, not `None`/MISSING/ERROR) so
    missing/broken snapshots are never silently coerced to zero activity.
    """
    if spend is None or spend > 0.0:
        return False
    has_result = any(
        v is not None and v > 0.0
        for v in (rev_biz, orders_biz, ga4_rev, ga4_purch, conv_g, conv_m)
    )
    return not has_result


# ── Formatting helpers ────────────────────────────────────────────────────────

def _fmt_brl(v: Optional[float]) -> str:
    if v is None:
        return "—"
    try:
        s = f"{float(v):,.2f}"
        return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")
    except (TypeError, ValueError):
        return "—"


def _fmt_int(v: Optional[float]) -> str:
    if v is None:
        return "—"
    try:
        return f"{int(round(float(v))):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "—"


def _fmt_x(v: Optional[float]) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v):.2f}x".replace(".", ",")
    except (TypeError, ValueError):
        return "—"


def _metric_map(snapshot: Optional[dict]) -> dict[str, dict]:
    if not snapshot:
        return {}
    out: dict[str, dict] = {}
    for item in (snapshot.get("metrics") or []):
        if isinstance(item, dict) and item.get("metric_key"):
            out[str(item["metric_key"])] = item
    return out


def _ok_value(metrics: dict[str, dict], key: str) -> Optional[float]:
    m = metrics.get(key)
    if not m:
        return None
    if str(m.get("value_status") or "").upper() not in ("OK", "PARTIAL"):
        return None
    val = m.get("value")
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _contracted_spend(metrics: dict[str, dict]) -> Optional[float]:
    """Return total_spend if valid; otherwise sum only contracted/OK platform spends."""
    total = _ok_value(metrics, "total_spend")
    if total is not None:
        return total
    parts = [v for v in (_ok_value(metrics, "google_spend"), _ok_value(metrics, "meta_spend")) if v is not None]
    if not parts:
        return None
    return sum(parts)


# ── Data loaders (read-only) ──────────────────────────────────────────────────

def _load_active_clients(sb) -> list[dict]:
    try:
        res = (
            sb.table("clients")
            .select("id, client_id, name, is_active")
            .eq("is_active", True)
            .order("name")
            .execute()
        )
        return [c for c in (res.data or []) if c.get("client_id")]
    except Exception as exc:
        logger.error("morning_briefing: client load failed: %s", exc)
        return []


def _load_yesterday_snapshots(sb, yesterday_iso: str) -> dict[str, dict]:
    """Return latest 1-day snapshot per client_id for `yesterday_iso`."""
    try:
        res = (
            sb.table("core_metric_snapshots")
            .select("client_id, period_start, period_end, metrics, health, computed_at")
            .eq("period_start", yesterday_iso)
            .eq("period_end", yesterday_iso)
            .order("computed_at", desc=True)
            .execute()
        )
        by_client: dict[str, dict] = {}
        for row in (res.data or []):
            cid = row.get("client_id")
            if cid and cid not in by_client:
                by_client[cid] = row
        return by_client
    except Exception as exc:
        logger.error("morning_briefing: snapshot load failed: %s", exc)
        return {}


def _load_ready_for_review_reports(
    sb,
    active_slugs: set[str],
    *,
    today_brt: Optional[date] = None,
    max_age_days: int = _READY_REPORT_MAX_AGE_DAYS,
) -> list[dict]:
    """Load canonical reports whose LATEST version is READY_FOR_REVIEW within `max_age_days`."""
    try:
        res = (
            sb.table("core_canonical_report_records")
            .select("entity_key, document")
            .like("entity_key", "report:%")
            .execute()
        )
        rows = res.data or []
    except Exception as exc:
        logger.error("morning_briefing: report load failed: %s", exc)
        return []

    latest_by_report_id: dict[str, dict] = {}
    for r in rows:
        if not str(r.get("entity_key") or "").startswith("report:"):
            continue
        doc = r.get("document") or {}
        rid = doc.get("report_id")
        if not rid:
            continue
        ver = int(doc.get("version") or 1)
        prev = latest_by_report_id.get(rid)
        if prev is None or ver > int(prev.get("version") or 0):
            latest_by_report_id[rid] = doc

    ref_date = today_brt or now_brt().date()
    min_period_end = ref_date - timedelta(days=max_age_days)

    ready = []
    for doc in latest_by_report_id.values():
        if doc.get("status") != "READY_FOR_REVIEW":
            continue
        if active_slugs and doc.get("client_id") not in active_slugs:
            continue
        pe = _parse_iso_date(doc.get("period_end"))
        if pe is None or pe < min_period_end:
            continue
        ready.append(doc)

    ready.sort(key=lambda d: (d.get("period_end") or "", d.get("client_id") or ""), reverse=True)
    return ready


def _load_open_alerts(sb, now_utc: datetime) -> list[dict]:
    try:
        res = (
            sb.table("alerts")
            .select("id, client_id, type, severity, status, title, occurrence_count, silenced_until, created_at")
            .eq("status", "OPEN")
            .is_("resolved_at", "null")
            .execute()
        )
        return [a for a in (res.data or []) if not is_alert_silenced(a, now_utc)]
    except Exception as exc:
        logger.error("morning_briefing: alerts load failed: %s", exc)
        return []


def _count_pending(sb, table_name: str, status_value: str) -> int:
    try:
        res = (
            sb.table(table_name)
            .select("id")
            .eq("status", status_value)
            .execute()
        )
        return len(res.data or [])
    except Exception as exc:
        logger.warning("morning_briefing: %s count failed: %s", table_name, exc)
        return 0


# ── Message builder ───────────────────────────────────────────────────────────

def build_morning_briefing_payload(
    sb,
    *,
    now_utc: Optional[datetime] = None,
    platform_url: Optional[str] = None,
) -> dict[str, Any]:
    """Assemble structured data + Telegram HTML message for the 08:00 BRT briefing."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    brt_now = now_brt(now)
    today_brt: date = brt_now.date()
    yesterday_brt: date = today_brt - timedelta(days=1)
    yesterday_iso = yesterday_brt.isoformat()
    today_label = today_brt.strftime("%d/%m/%Y")
    yesterday_label = yesterday_brt.strftime("%d/%m")

    clients = _load_active_clients(sb)
    active_slugs = {str(c["client_id"]) for c in clients}
    slug_by_uuid = {str(c["id"]): str(c["client_id"]) for c in clients}
    name_by_slug = {str(c["client_id"]): str(c.get("name") or c["client_id"]) for c in clients}

    snapshots = _load_yesterday_snapshots(sb, yesterday_iso)
    ready_reports = _load_ready_for_review_reports(sb, active_slugs, today_brt=today_brt)
    open_alerts = _load_open_alerts(sb, now)
    pending_recs = _count_pending(sb, "core_recommendations", "PROPOSED")
    pending_learnings = _count_pending(sb, "core_learning_candidates", "PENDING")

    base_url = (platform_url or settings.PLATFORM_URL or "https://track.noroia.com.br").rstrip("/")
    action_center_url = f"{base_url}/action-center"

    lines: list[str] = [
        f"☀️ <b>Briefing Matinal Noro — {today_label} (08:00 BRT)</b>",
        "",
        f"📊 <b>Performance de Ontem ({yesterday_label})</b>",
    ]

    if not clients:
        lines.append("• Nenhum cliente ativo encontrado.")
    else:
        no_delivery_clients: list[str] = []
        for c in clients:
            slug = str(c["client_id"])
            cname = html.escape(name_by_slug.get(slug, slug))
            snap = snapshots.get(slug)
            if not snap:
                lines.append(f"• <b>{cname}</b>: sem snapshot D-1")
                continue

            m = _metric_map(snap)
            rev_biz = _ok_value(m, "revenue_business")
            orders_biz = _ok_value(m, "orders_count")
            ga4_rev = _ok_value(m, "ga4_revenue")
            ga4_purch = _ok_value(m, "ga4_purchases")
            spend = _contracted_spend(m)
            mer = _ok_value(m, "mer")
            roas_g = _ok_value(m, "roas_google")
            roas_m = _ok_value(m, "roas_meta")
            conv_g = _ok_value(m, "google_conversions")
            conv_m = _ok_value(m, "meta_conversions")

            if _is_zero_activity(spend, rev_biz, orders_biz, ga4_rev, ga4_purch, conv_g, conv_m):
                no_delivery_clients.append(cname)
                continue

            parts: list[str] = []
            if rev_biz is not None:
                parts.append(f"Rec <b>{_fmt_brl(rev_biz)}</b>")
                if orders_biz is not None:
                    parts.append(f"Ped {_fmt_int(orders_biz)}")
            elif ga4_rev is not None and ga4_rev > 0:
                parts.append(f"Rec (GA4) <b>{_fmt_brl(ga4_rev)}</b>")
                if ga4_purch is not None:
                    parts.append(f"Comp (GA4) {_fmt_int(ga4_purch)}")
            elif conv_g is not None or conv_m is not None:
                total_conv = (conv_g or 0.0) + (conv_m or 0.0)
                parts.append(f"Conv {_fmt_int(total_conv)}")

            if spend is not None:
                parts.append(f"Inv {_fmt_brl(spend)}")

            if mer is not None:
                parts.append(f"MER <b>{_fmt_x(mer)}</b>")
            else:
                roas_bits = []
                if roas_g is not None and roas_g > 0:
                    roas_bits.append(f"G {_fmt_x(roas_g)}")
                if roas_m is not None and roas_m > 0:
                    roas_bits.append(f"M {_fmt_x(roas_m)}")
                if roas_bits:
                    parts.append(f"ROAS {' / '.join(roas_bits)}")

            detail = " · ".join(parts) if parts else "sem dados de mídia/receita no período"
            lines.append(f"• <b>{cname}</b>: {detail}")

        if no_delivery_clients:
            lines.append(f"• <i>Sem veiculação ontem: {', '.join(no_delivery_clients)}</i>")

    # ── Section 2: Reports READY_FOR_REVIEW ───────────────────────────────────
    from .analysis_layer import extract_internal_agency_notes

    internal_notes_reports_count = 0
    internal_notes_total_count = 0
    lines.append("")
    lines.append(f"📄 <b>Relatórios para Revisão ({len(ready_reports)})</b>")
    if not ready_reports:
        lines.append("• Nenhum relatório aguardando revisão.")
    else:
        for r in ready_reports:
            notes = extract_internal_agency_notes(r)
            if notes:
                internal_notes_reports_count += 1
                internal_notes_total_count += len(notes)

        for r in ready_reports[:10]:
            slug = str(r.get("client_id") or "")
            cname = html.escape(name_by_slug.get(slug, slug))
            rtype = "Mensal" if r.get("report_type") == "monthly" else "Semanal"
            ver = r.get("version", 1)
            ps = str(r.get("period_start") or "")[:10]
            pe = str(r.get("period_end") or "")[:10]
            notes = extract_internal_agency_notes(r)
            if notes:
                critical_notes = [
                    n for n in notes
                    if str(n.get("severity") or "").upper() in ("CRITICAL", "HIGH")
                ]
                if critical_notes:
                    badge = (
                        f" · 🔒 <b>{len(notes)} nota{'s' if len(notes) != 1 else ''} "
                        f"interna{'s' if len(notes) != 1 else ''} crítica{'s' if len(notes) != 1 else ''}</b>"
                    )
                else:
                    badge = f" · 🔒 {len(notes)} nota{'s' if len(notes) != 1 else ''} interna{'s' if len(notes) != 1 else ''}"
                lines.append(f"• <b>{cname}</b> · {rtype} ({ps} → {pe}) · v{ver}{badge}")
                lead = critical_notes[0] if critical_notes else notes[0]
                lead_title = str(lead.get("title") or lead.get("detail") or "").strip()[:100]
                if lead_title:
                    lines.append(f"  ↳ <i>[INTERNO] {html.escape(lead_title)}</i>")
            else:
                lines.append(f"• <b>{cname}</b> · {rtype} ({ps} → {pe}) · v{ver}")
        if len(ready_reports) > 10:
            lines.append(f"• … e mais {len(ready_reports) - 10} relatório(s) no Action Center.")

    # ── Section 3: Grouped Alerts & Pending Queue ─────────────────────────────
    high_alerts = [a for a in open_alerts if str(a.get("severity") or "").upper() in ("HIGH", "CRITICAL")]
    med_alerts = [a for a in open_alerts if str(a.get("severity") or "").upper() not in ("HIGH", "CRITICAL")]

    lines.append("")
    lines.append(f"⚠️ <b>Alertas &amp; Pendências</b>")
    if not open_alerts:
        lines.append("• Alertas H6 abertos: 0")
    else:
        grouped: dict[tuple[str, str], set[str]] = defaultdict(set)
        for a in open_alerts:
            sev = str(a.get("severity") or "MEDIUM").upper()
            atype = str(a.get("type") or "UNKNOWN")
            cslug = slug_by_uuid.get(str(a.get("client_id") or ""), "sistema")
            grouped[(sev, atype)].add(cslug)

        lines.append(f"• Alertas H6 abertos: <b>{len(open_alerts)}</b> ({len(high_alerts)} HIGH · {len(med_alerts)} MEDIUM)")
        ordered_groups = sorted(
            grouped.items(),
            key=lambda kv: (0 if kv[0][0] in ("HIGH", "CRITICAL") else 1, -len(kv[1]), kv[0][1]),
        )
        for (sev, atype), cslugs in ordered_groups[:8]:
            icon = "🔴" if sev in ("HIGH", "CRITICAL") else "🟡"
            c_list = ", ".join(sorted(cslugs))
            lines.append(f"  {icon} <code>{html.escape(atype)}</code>: {html.escape(c_list)}")
        if len(ordered_groups) > 8:
            lines.append(f"  … e mais {len(ordered_groups) - 8} tipo(s) no Action Center.")

    lines.append(
        f"• Fila Hermes: <b>{pending_recs}</b> recomendaç{'ão' if pending_recs == 1 else 'ões'} "
        f"· <b>{pending_learnings}</b> aprendizado(s) pendente(s)"
    )
    lines.append("")
    lines.append(f'👉 <a href="{html.escape(action_center_url)}">Abrir Action Center</a>')

    text = "\n".join(lines)
    return {
        "dedupe_key":          build_morning_briefing_dedupe_key(now),
        "date_brt":            today_brt.isoformat(),
        "yesterday_brt":       yesterday_iso,
        "clients_count":                len(clients),
        "ready_reports_count":          len(ready_reports),
        "internal_notes_reports_count": internal_notes_reports_count,
        "internal_notes_total_count":   internal_notes_total_count,
        "open_alerts_count":            len(open_alerts),
        "high_alerts_count":   len(high_alerts),
        "medium_alerts_count": len(med_alerts),
        "pending_recs_count":  pending_recs,
        "pending_learnings":   pending_learnings,
        "text":                text,
    }


def run_morning_briefing(
    *,
    dry_run: bool = False,
    _db=None,
    now_utc: Optional[datetime] = None,
    send_fn: Optional[Callable[[str], tuple[bool, dict[str, Any]]]] = None,
) -> dict[str, Any]:
    """
    Main APScheduler entrypoint (daily 11:00 UTC = 08:00 BRT).
    Idempotent via `core_telegram_outbox` (`dedupe_key = "morning_briefing:YYYY-MM-DD"`).
    """
    sb = _db or get_supabase()
    now = now_utc or datetime.now(timezone.utc)
    payload = build_morning_briefing_payload(sb, now_utc=now)

    if dry_run:
        return {"outcome": "dry_run", **payload}

    dispatch = send_with_outbox(
        sb,
        dedupe_key=payload["dedupe_key"],
        category=CATEGORY_MORNING_BRIEFING,
        text=payload["text"],
        client_id=None,
        alert_id=None,
        alert_type="MORNING_BRIEFING",
        severity="INFO",
        now_utc=now,
        send_fn=send_fn,
    )
    logger.info(
        "morning_briefing: date=%s outcome=%s clients=%d ready_reports=%d alerts=%d",
        payload["date_brt"],
        dispatch.get("outcome"),
        payload["clients_count"],
        payload["ready_reports_count"],
        payload["open_alerts_count"],
    )
    return {**payload, **dispatch}
