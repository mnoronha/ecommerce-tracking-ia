"""Internal Command Center (agency-only, flag-gated).

Aggregates per-client operational state from canonical Core tables:
  1. Action Queue (`internal_action_queue`: OP-01, OP-02, AI Presence findings)
     ordered deterministically by estimated BRL impact (descending), then severity.
  2. Data Health (`core_data_sources` summary + per-source state).
  3. Revenue v2 & MER online / total (`core_daily_reconciliation`).
  4. Tracking Status (7d GA4 capture rate, pixel events, GA4 server-side dispatch,
     webhooks rejected, and active TR-01 / RV-01 alerts).
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from ..database import get_supabase, paginate_query
from ..services.client_memory import check_text_against_blocked_claims, list_memory
from .collectors.business import MER_ONLINE_INCLUDES_PHYSICAL_NOTE, REVENUE_DEFINITION_NOTE_V2
from .economics import apply_margin_to_op02, get_client_economics

logger = logging.getLogger(__name__)

COMMAND_CENTER_FLAG = "command_center_enabled"
VALID_ACTION_STATES = frozenset({"PENDING_REVIEW", "APPROVED", "DISMISSED", "DONE"})

_SEVERITY_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
_STATE_RANK = {"PENDING_REVIEW": 0, "APPROVED": 1, "DONE": 2, "DISMISSED": 3}
_BAND_RANK = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
_BAND_LABEL = {"HIGH": "Alto", "MEDIUM": "Médio", "LOW": "Baixo"}
IMPACT_BAND_CRITERION = (
    "Alto: produto no top 20 de receita v2 30d da conta ou ação que afeta ≥ 5% da receita; "
    "Médio: top 21–100 ou 1–5% da receita; Baixo: demais."
)


def is_command_center_enabled(client_truth: Optional[dict]) -> bool:
    """Return True ONLY when `core_client_truth.client_truth.command_center_enabled` is True."""
    if not isinstance(client_truth, dict):
        return False
    return client_truth.get(COMMAND_CENTER_FLAG) is True


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def normalize_action_queue_item(
    row: dict[str, Any],
    *,
    avg_margin_pct: Optional[float] = None,
) -> dict[str, Any]:
    """Normalize an `internal_action_queue` row for impact-ordered Command Center display."""
    subject_type = str(row.get("subject_type") or "")
    subject_id = str(row.get("subject_id") or "")
    action_key = str(row.get("action_key") or "")
    state = str(row.get("state") or "PENDING_REVIEW").upper()
    evidence = dict(row.get("evidence")) if isinstance(row.get("evidence"), dict) else {}

    rules: list[str] = []
    title = subject_id
    recommendation: Optional[str] = None
    owner: Optional[str] = None
    severity = "MEDIUM"
    impact_brl: Optional[float] = None
    regulatory_review = bool(evidence.get("regulatory_review"))

    if subject_type == "presence_finding":
        if str(evidence.get("rule_code") or "") == "OP-07":
            rules = ["OP-07"]
            title = str(evidence.get("title") or subject_id)
            recommendation = str(
                evidence.get("recommendation")
                or "Conteúdo, SEO da página, feed ou presença off-site para responder à consulta sem marca."
            )
            owner = str(evidence.get("owner") or "NoroLabs")
        else:
            rules = ["AI_PRESENCE"]
            title = str(evidence.get("summary") or subject_id)
            recommendation = evidence.get("recommendation")
            owner = evidence.get("owner")
        sev_raw = str(evidence.get("severity") or "MEDIUM").upper()
        severity = sev_raw if sev_raw in _SEVERITY_RANK else "MEDIUM"
    elif subject_type == "google_ads_optimization":
        rc = str(evidence.get("rule_code") or "ADS_OPTIMIZATION")
        rules = [rc]
        title = str(evidence.get("title") or subject_id)
        recommendation = str(evidence.get("recommendation") or "")
        owner = str(evidence.get("owner") or "NoroLabs")
        sev_raw = str(evidence.get("severity") or "MEDIUM").upper()
        severity = sev_raw if sev_raw in _SEVERITY_RANK else "MEDIUM"
    else:
        rules_dict = dict(evidence.get("rules")) if isinstance(evidence.get("rules"), dict) else {}
        impact_sum = 0.0
        has_impact = False

        if "OP-01" in rules_dict and isinstance(rules_dict["OP-01"], dict):
            op1 = rules_dict["OP-01"]
            rules.append("OP-01")
            if op1.get("produto"):
                title = str(op1["produto"])
            imp1 = _safe_float(op1.get("estimativa_mensal"))
            if imp1 is None:
                wasted = _safe_float(op1.get("gasto_em_variante_esgotada"))
                if wasted is not None:
                    imp1 = round(wasted * 4.0, 2)
            if imp1 is not None and imp1 > 0:
                impact_sum += imp1
                has_impact = True

        if "OP-02" in rules_dict and isinstance(rules_dict["OP-02"], dict):
            op2 = apply_margin_to_op02(rules_dict["OP-02"], avg_margin_pct)
            rules_dict["OP-02"] = op2
            evidence["rules"] = rules_dict
            rules.append("OP-02")
            if op2.get("product_title") and title == subject_id:
                title = str(op2["product_title"])
            imp2 = _safe_float(op2.get("estimated_impact_brl"))
            if imp2 is None:
                imp2 = _safe_float(op2.get("spend_brl"))
            if imp2 is not None and imp2 > 0:
                impact_sum += imp2
                has_impact = True

        if "OP-05" in rules_dict and isinstance(rules_dict["OP-05"], dict):
            op5 = rules_dict["OP-05"]
            rules.append("OP-05")
            if op5.get("title") and title == subject_id:
                title = str(op5["title"])
            if not recommendation and op5.get("recommendation"):
                recommendation = str(op5["recommendation"])
            imp5 = _safe_float(op5.get("estimated_impact_brl"))
            if imp5 is not None and imp5 > 0:
                impact_sum += imp5
                has_impact = True

        if "FEED-GTIN" in rules_dict and isinstance(rules_dict["FEED-GTIN"], dict):
            fg = rules_dict["FEED-GTIN"]
            rules.append("FEED-GTIN")
            if fg.get("title") and title == subject_id:
                title = str(fg["title"])
            if not recommendation and fg.get("recommendation"):
                recommendation = str(fg["recommendation"])

        if "OP-06" in rules_dict and isinstance(rules_dict["OP-06"], dict):
            op6 = rules_dict["OP-06"]
            rules.append("OP-06")
            if op6.get("title") and title == subject_id:
                title = str(op6["title"])
            if not recommendation:
                recommendation = "avaliar preço ou destacar diferencial (frete, prazo, parcelamento)"
            imp6 = _safe_float(op6.get("estimated_impact_brl"))
            if imp6 is not None and imp6 > 0:
                impact_sum += imp6
                has_impact = True

        if "OP-05-RESTOCK" in rules_dict and isinstance(rules_dict["OP-05-RESTOCK"], dict):
            op5r = rules_dict["OP-05-RESTOCK"]
            rules.append("OP-05-RESTOCK")
            if op5r.get("title") and title == subject_id:
                title = str(op5r["title"])
            if not recommendation and op5r.get("recommendation"):
                recommendation = str(op5r["recommendation"])

        if not rules:
            rules = [subject_type.upper() or "OPPORTUNITY"]

        impact_brl = round(impact_sum, 2) if has_impact else None
        if impact_brl is not None and impact_brl >= 300.0:
            severity = "HIGH"
        elif impact_brl is not None and impact_brl >= 100.0:
            severity = "MEDIUM"
        else:
            severity = "LOW"
        owner = "CLIENT" if set(rules) in ({"OP-06"}, {"OP-05-RESTOCK"}) else "NOROLABS_MEDIA"

    return {
        "action_key": action_key,
        "subject_type": subject_type,
        "subject_id": subject_id,
        "state": state,
        "rules": rules,
        "title": title,
        "recommendation": recommendation,
        "owner": owner,
        "severity": severity,
        "impact_brl": impact_brl,
        "regulatory_review": regulatory_review,
        "created_at": row.get("created_at"),
        "evidence": evidence,
    }


def _memory_matches_item(mem: dict[str, Any], item: dict[str, Any], client_id: str) -> bool:
    scope = str(mem.get("scope") or "").strip().lower()
    key = str(mem.get("scope_key") or "").strip().lower()
    if scope == "account":
        return not key or key == client_id.lower()
    if not key:
        return False

    rules_lower = {str(r).strip().lower() for r in (item.get("rules") or [])}
    action_key_lower = str(item.get("action_key") or "").lower()
    subject_lower = str(item.get("subject_id") or "").lower()
    title_lower = str(item.get("title") or "").lower()
    rec_lower = str(item.get("recommendation") or "").lower()

    if scope == "rule":
        return key in rules_lower or key == action_key_lower
    if scope == "product":
        return key == subject_lower or key == action_key_lower or key in title_lower
    if scope in ("campaign", "category"):
        return key in subject_lower or key in title_lower or key in rec_lower
    return False


def apply_client_memory_to_queue(
    items: list[dict[str, Any]],
    memory_rows: list[dict[str, Any]],
    *,
    client_id: str = "",
) -> list[dict[str, Any]]:
    """Attach `client_memory` suppression and priority context to action queue items."""
    out: list[dict[str, Any]] = []
    for item in items:
        copy = dict(item)
        suppressed_by: list[dict[str, Any]] = []
        context_hits: list[dict[str, Any]] = []
        priority_boost = False

        for mem in memory_rows:
            if not _memory_matches_item(mem, copy, client_id):
                continue
            mtype = str(mem.get("type") or "").strip().lower()
            mscope = str(mem.get("scope") or "").strip().lower()
            summary = {
                "id": mem.get("id"),
                "type": mtype,
                "scope": mscope,
                "scope_key": mem.get("scope_key"),
                "text": mem.get("text"),
                "reason": mem.get("reason"),
                "valid_until": mem.get("valid_until"),
            }
            if mtype == "restriction" and mscope != "account":
                suppressed_by.append(summary)
            else:
                context_hits.append(summary)
                if mtype in ("decision", "seasonality") and mscope != "account":
                    priority_boost = True

        copy["memory_suppressed"] = bool(suppressed_by)
        copy["suppressed_by"] = suppressed_by
        copy["memory_prioritized"] = bool(priority_boost and not suppressed_by)
        copy["memory_context"] = context_hits
        blocked_hits = check_text_against_blocked_claims(
            f"{copy.get('title') or ''} {copy.get('recommendation') or ''}",
            memory_rows,
        )
        copy["claim_blocked"] = bool(blocked_hits)
        copy["blocked_claims_matched"] = blocked_hits
        out.append(copy)
    return out


def sort_action_queue(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort queue: unsuppressed first, active states, memory-prioritized, highest BRL impact, severity."""
    return sorted(
        items,
        key=lambda it: (
            1 if it.get("memory_suppressed") else 0,
            _STATE_RANK.get(str(it.get("state") or "PENDING_REVIEW"), 9),
            0 if it.get("memory_prioritized") else 1,
            0 if it.get("impact_brl") is not None else 1,
            -(float(it["impact_brl"]) if it.get("impact_brl") is not None else 0.0),
            _SEVERITY_RANK.get(str(it.get("severity") or "MEDIUM"), 9),
            str(it.get("action_key") or ""),
        ),
    )


def _summarize_reconciliation_scope(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {
            "available": False,
            "days": 0,
            "orders_count": None,
            "net_merchandise_revenue_v2": None,
            "legacy_revenue_v1": None,
            "ad_spend_total": None,
            "mer_v2": None,
            "mer_v1": None,
            "partially_paid_orders_count": 0,
            "partially_paid_amount": 0.0,
        }
    rev_v2 = round(sum(float(r.get("net_merchandise_revenue_v2") or 0.0) for r in rows), 2)
    rev_v1 = round(sum(float(r.get("legacy_revenue_v1") or 0.0) for r in rows), 2)
    spend = round(sum(float(r.get("ad_spend_total") or 0.0) for r in rows), 2)
    orders = sum(int(r.get("orders_count") or 0) for r in rows)
    partial_cnt = sum(
        int((r.get("notes") or {}).get("partially_paid_orders_count") or 0)
        for r in rows
        if isinstance(r.get("notes"), dict)
    )
    partial_amt = round(
        sum(
            float((r.get("notes") or {}).get("partially_paid_amount") or 0.0)
            for r in rows
            if isinstance(r.get("notes"), dict)
        ),
        2,
    )
    return {
        "available": True,
        "days": len(rows),
        "orders_count": orders,
        "net_merchandise_revenue_v2": rev_v2,
        "legacy_revenue_v1": rev_v1,
        "ad_spend_total": spend,
        "mer_v2": round(rev_v2 / spend, 4) if spend > 0 else None,
        "mer_v1": round(rev_v1 / spend, 4) if spend > 0 else None,
        "partially_paid_orders_count": partial_cnt,
        "partially_paid_amount": partial_amt,
    }


def _compute_tracking_health_status(
    *,
    has_online_rows: bool,
    orders_7d: int,
    cap_rate: Optional[float],
    wh_rej_pct: Optional[float],
    wh_recv: int,
    ss_failed: int,
    pix_health: Optional[str],
    ga4_health: Optional[str],
    open_tracking_alerts: int,
) -> tuple[str, bool, Optional[str]]:
    """Compute tracking card health status and out-of-range (<70% or >110%) capture alert."""
    capture_alert = bool(cap_rate is not None and (cap_rate > 1.10 or cap_rate < 0.70) and orders_7d >= 10)
    if capture_alert and cap_rate is not None and cap_rate > 1.10:
        capture_alert_reason = (
            "Captura GA4 acima de 110% dos pedidos criados (possível duplicidade de disparo)."
        )
    elif capture_alert:
        capture_alert_reason = (
            "Captura GA4 abaixo de 70% dos pedidos criados (possível perda de rastreamento ou consentimento)."
        )
    else:
        capture_alert_reason = None
    status = "HEALTHY"
    if not has_online_rows:
        status = "NO_DATA"
    elif (
        open_tracking_alerts > 0
        or (wh_rej_pct is not None and wh_rej_pct > 5.0 and wh_recv >= 20)
        or (cap_rate is not None and cap_rate < 0.50 and orders_7d >= 10)
        or ga4_health == "FAILED"
    ):
        status = "DEGRADED"
    elif (
        (cap_rate is not None and (cap_rate < 0.70 or cap_rate > 1.10) and orders_7d >= 10)
        or ss_failed > 0
        or pix_health in ("FAILED", "DELAYED")
    ):
        status = "ATTENTION"
    return status, capture_alert, capture_alert_reason


_UNWANTED_PAYMENT_REFERRAL_PATTERNS = (
    ("pagbrasil.com", ("pagbrasil",)),
    ("mercadopago.com.br", ("mercadopago", "mercadolivre")),
    ("pagseguro.uol.com.br", ("pagseguro",)),
    ("pagar.me", ("pagar.me", "pagarme")),
    ("appmax.com.br", ("appmax",)),
    ("yapay.com.br", ("yapay",)),
    ("paypal.com", ("paypal",)),
    ("stripe.com", ("stripe",)),
    ("picpay.com", ("picpay",)),
    ("getnet.com.br", ("getnet",)),
    ("cielo.com.br", ("cielo",)),
    ("asaas.com", ("asaas",)),
    ("vindi.com.br", ("vindi",)),
    ("ebanx.com", ("ebanx",)),
    ("checkout.shopify.com", ("checkout.shopify",)),
)


def detect_unwanted_ga4_referrals(ga4_source_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """N-02: Detect payment gateway domains erroneously capturing purchase attribution in GA4."""
    by_domain: dict[str, dict[str, Any]] = {}
    for r in ga4_source_rows or []:
        purchases = int(r.get("purchases") or 0)
        if purchases <= 0:
            continue
        src = str(r.get("source") or r.get("session_source") or "").lower().strip()
        if not src:
            continue
        matched_domain: Optional[str] = None
        for canonical_domain, tokens in _UNWANTED_PAYMENT_REFERRAL_PATTERNS:
            if any(tok in src for tok in tokens):
                matched_domain = canonical_domain
                break
        if not matched_domain:
            continue
        entry = by_domain.setdefault(
            matched_domain,
            {"domain": matched_domain, "raw_sources": set(), "purchases": 0, "revenue": 0.0, "sessions": 0},
        )
        entry["raw_sources"].add(src)
        entry["purchases"] += purchases
        entry["revenue"] = round(entry["revenue"] + float(r.get("revenue") or 0.0), 2)
        entry["sessions"] += int(r.get("sessions") or 0)

    out = [
        {
            "domain": v["domain"],
            "raw_sources": sorted(v["raw_sources"]),
            "purchases": v["purchases"],
            "revenue": v["revenue"],
            "sessions": v["sessions"],
        }
        for v in by_domain.values()
    ]
    out.sort(key=lambda x: (-x["purchases"], -x["revenue"], x["domain"]))
    return out


def analyze_cancellations_exchange_vs_loss(
    orders_in_window: list[dict[str, Any]],
    paid_orders_context: Optional[list[dict[str, Any]]] = None,
    *,
    exchange_window_days: int = 15,
) -> dict[str, Any]:
    """N-03: Separate cancellations that are exchanges (same customer_email_hash with a paid
    non-cancelled order within +/- 15 days) from real revenue losses.
    """
    def _parse_dt(val: Any) -> Optional[datetime]:
        if not val:
            return None
        try:
            return datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        except ValueError:
            return None

    context_pool = paid_orders_context if paid_orders_context is not None else orders_in_window
    paid_by_hash: dict[str, list[tuple[str, Optional[datetime]]]] = {}
    for o in context_pool or []:
        eh = o.get("customer_email_hash")
        if not eh:
            continue
        is_cancelled = bool(o.get("cancelled_at")) or str(o.get("financial_status") or "") in ("refunded", "voided")
        if not is_cancelled and str(o.get("financial_status") or "") in ("paid", "partially_refunded"):
            paid_by_hash.setdefault(str(eh), []).append((str(o.get("id") or ""), _parse_dt(o.get("created_at"))))

    total_orders = len(orders_in_window or [])
    cancelled_total = 0
    exchange_count = 0
    real_loss_count = 0
    reason_counts: dict[str, int] = {}

    for o in orders_in_window or []:
        is_canc = bool(o.get("cancelled_at")) or str(o.get("financial_status") or "") in (
            "refunded",
            "voided",
            "partially_refunded",
        )
        if not is_canc:
            continue
        cancelled_total += 1
        reason = str(o.get("cancel_reason") or "nao_informado").strip().lower() or "nao_informado"
        reason_counts[reason] = reason_counts.get(reason, 0) + 1

        eh = o.get("customer_email_hash")
        oid = str(o.get("id") or "")
        odt = _parse_dt(o.get("created_at"))
        is_exchange = False
        if eh and str(eh) in paid_by_hash:
            for paid_id, paid_dt in paid_by_hash[str(eh)]:
                if paid_id and paid_id == oid:
                    continue
                if odt is None or paid_dt is None:
                    is_exchange = True
                    break
                if abs((paid_dt - odt).total_seconds()) <= exchange_window_days * 86400:
                    is_exchange = True
                    break
        if is_exchange:
            exchange_count += 1
        else:
            real_loss_count += 1

    top_reasons = [
        {"reason": k, "count": v}
        for k, v in sorted(reason_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    ]
    return {
        "orders_created": total_orders,
        "cancelled_or_refunded": cancelled_total,
        "exchange_count": exchange_count,
        "real_loss_count": real_loss_count,
        "cancellation_rate": round(cancelled_total / total_orders, 4) if total_orders > 0 else None,
        "real_loss_rate": round(real_loss_count / total_orders, 4) if total_orders > 0 else None,
        "top_cancel_reasons": top_reasons,
    }


def _build_tracking_status(
    online_rows_7d: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    open_tracking_alerts: int,
) -> dict[str, Any]:
    if not online_rows_7d and not sources:
        return {
            "status": "NO_DATA",
            "orders_7d": None,
            "orders_created_7d": None,
            "cancelled_or_refunded_7d": 0,
            "cancellation_rate_7d": None,
            "ga4_purchases_7d": None,
            "pagbrasil_purchases_7d": 0,
            "pixel_purchases_7d": None,
            "pixel_status": None,
            "pixel_paused_since": None,
            "capture_rate_7d": None,
            "capture_alert": False,
            "capture_alert_reason": None,
            "ga4_dispatch_sent_7d": 0,
            "ga4_dispatch_failed_7d": 0,
            "lgpd_no_consent_7d": 0,
            "webhooks_received_7d": 0,
            "webhooks_rejected_7d": 0,
            "webhooks_rejected_pct": None,
            "open_tracking_alerts": open_tracking_alerts,
            "reason": "sem_dados_reconciliacao_7d",
        }

    orders_7d = sum(int(r.get("orders_count") or 0) for r in online_rows_7d)
    ga4_rows = [r for r in online_rows_7d if r.get("ga4_purchases") is not None]
    ga4_purch_7d = sum(int(r.get("ga4_purchases") or 0) for r in ga4_rows) if ga4_rows else None
    pix_rows = [r for r in online_rows_7d if r.get("pixel_purchase_events") is not None]
    pix_purch_7d = sum(int(r.get("pixel_purchase_events") or 0) for r in pix_rows) if pix_rows else None

    ss_sent = sum(int(r.get("ga4_dispatch_sent") or 0) for r in online_rows_7d)
    ss_failed = sum(int(r.get("ga4_dispatch_failed") or 0) for r in online_rows_7d)
    wh_recv = sum(int(r.get("webhooks_received") or 0) for r in online_rows_7d)
    wh_rej = sum(int(r.get("webhooks_rejected") or 0) for r in online_rows_7d)
    no_consent = sum(
        int((r.get("notes") or {}).get("ga4_dispatch_no_consent") or 0)
        for r in online_rows_7d
        if isinstance(r.get("notes"), dict)
    )

    cap_rate: Optional[float] = None
    if ga4_purch_7d is not None and orders_7d > 0:
        eligible = max(1, orders_7d - no_consent)
        cap_rate = round(ga4_purch_7d / eligible, 4)

    wh_rej_pct = round(wh_rej / wh_recv * 100.0, 2) if wh_recv > 0 else None

    pix_source = next((s for s in sources if s.get("source_system") == "pixel"), None)
    pix_health = str(pix_source.get("health_state") or "").upper() if pix_source else None
    ga4_health = next(
        (str(s.get("health_state") or "").upper() for s in sources if s.get("source_system") == "ga4"),
        None,
    )

    status, capture_alert, capture_alert_reason = _compute_tracking_health_status(
        has_online_rows=bool(online_rows_7d),
        orders_7d=orders_7d,
        cap_rate=cap_rate,
        wh_rej_pct=wh_rej_pct,
        wh_recv=wh_recv,
        ss_failed=ss_failed,
        pix_health=pix_health,
        ga4_health=ga4_health,
        open_tracking_alerts=open_tracking_alerts,
    )

    pix_status: Optional[str] = None
    pix_paused_since: Optional[str] = None
    if pix_source and (
        str(pix_source.get("source_state") or "").upper() == "PAUSED"
        or pix_health == "PAUSED"
    ):
        pix_status = "PAUSED"
        if pix_source.get("last_data_at"):
            pix_paused_since = str(pix_source["last_data_at"])[:10]

    return {
        "status": status,
        "orders_7d": orders_7d if online_rows_7d else None,
        "orders_created_7d": None,
        "cancelled_or_refunded_7d": 0,
        "cancellation_rate_7d": None,
        "ga4_purchases_7d": ga4_purch_7d,
        "pagbrasil_purchases_7d": 0,
        "pixel_purchases_7d": pix_purch_7d,
        "pixel_status": pix_status,
        "pixel_paused_since": pix_paused_since,
        "capture_rate_7d": cap_rate,
        "capture_alert": capture_alert,
        "capture_alert_reason": capture_alert_reason,
        "ga4_dispatch_sent_7d": ss_sent,
        "ga4_dispatch_failed_7d": ss_failed,
        "lgpd_no_consent_7d": no_consent,
        "webhooks_received_7d": wh_recv,
        "webhooks_rejected_7d": wh_rej,
        "webhooks_rejected_pct": wh_rej_pct,
        "open_tracking_alerts": open_tracking_alerts,
        "pixel_health_state": pix_health,
        "ga4_health_state": ga4_health,
    }


def _compute_product_revenue_ranking(
    db,
    client_uuid: str,
    start_date_iso: str,
) -> tuple[dict[str, int], dict[str, float]]:
    """Return `(rank_by_pid, share_pct_by_pid)` over 30d `product_parent_daily_facts`."""
    try:
        rows = paginate_query(
            lambda: (
                db.table("product_parent_daily_facts")
                .select("source_product_id, revenue_v2")
                .eq("client_id", client_uuid)
                .gte("fact_date", start_date_iso)
                .order("fact_date")
            ),
            order_by=None,
        )
    except Exception:
        return {}, {}

    rev_by_pid: dict[str, float] = {}
    for r in rows:
        pid = str(r.get("source_product_id") or "").strip()
        if pid:
            rev_by_pid[pid] = rev_by_pid.get(pid, 0.0) + float(r.get("revenue_v2") or 0.0)

    total_rev = sum(rev_by_pid.values())
    ordered = sorted(rev_by_pid.items(), key=lambda kv: (-kv[1], kv[0]))
    rank_by_pid = {pid: idx + 1 for idx, (pid, _rev) in enumerate(ordered)}
    share_by_pid = (
        {pid: round((rev / total_rev) * 100.0, 2) for pid, rev in ordered}
        if total_rev > 0
        else {}
    )
    return rank_by_pid, share_by_pid


def _assign_impact_band(
    item: dict[str, Any],
    rev_rank_by_pid: dict[str, int],
    rev_share_pct_by_pid: dict[str, float],
) -> dict[str, Any]:
    """Assign `impact_band` (`HIGH`/`MEDIUM`/`LOW` -> `Alto`/`Médio`/`Baixo`) deterministically."""
    copy = dict(item)
    sid = str(copy.get("subject_id") or "")
    if copy.get("subject_type") == "shopify_product":
        rank = rev_rank_by_pid.get(sid)
        share = rev_share_pct_by_pid.get(sid, 0.0)
        if (rank is not None and rank <= 20) or share >= 5.0:
            band = "HIGH"
        elif (rank is not None and 21 <= rank <= 100) or (1.0 <= share < 5.0):
            band = "MEDIUM"
        else:
            band = "LOW"
        copy["revenue_rank_30d"] = rank
        copy["revenue_share_pct_30d"] = share if sid in rev_share_pct_by_pid else None
    else:
        sev = str(copy.get("severity") or "MEDIUM").upper()
        if sev == "CRITICAL":
            band = "HIGH"
        elif sev in ("HIGH", "MEDIUM"):
            band = "MEDIUM"
        else:
            band = "LOW"
        copy["revenue_rank_30d"] = None
        copy["revenue_share_pct_30d"] = None

    copy["impact_band"] = band
    copy["impact_band_label"] = _BAND_LABEL[band]
    return copy


def _load_sellable_outside_feed(
    db,
    client_uuid: str,
    rev_rank_by_pid: dict[str, int],
    rev_share_pct_by_pid: dict[str, float],
) -> list[dict[str, Any]]:
    """Return active parent products in `catalog_variants` with zero offers in `catalog_variant_offers`."""
    try:
        variants = paginate_query(
            lambda: (
                db.table("catalog_variants")
                .select("source_variant_id, source_product_id, title, is_active")
                .eq("client_id", client_uuid)
                .order("source_variant_id")
            ),
            order_by=None,
        )
        offers = paginate_query(
            lambda: (
                db.table("catalog_variant_offers")
                .select("source_variant_id")
                .eq("client_id", client_uuid)
                .order("source_variant_id")
            ),
            order_by=None,
        )
    except Exception:
        return []

    linked_vids = {str(o["source_variant_id"]) for o in offers if o.get("source_variant_id")}
    active_by_prod: dict[str, str] = {}
    linked_prods: set[str] = set()
    for v in variants:
        pid = str(v.get("source_product_id") or "").strip()
        vid = str(v.get("source_variant_id") or "").strip()
        if not pid:
            continue
        if v.get("is_active"):
            active_by_prod.setdefault(pid, str(v.get("title") or pid).split(" - ")[0])
        if vid in linked_vids:
            linked_prods.add(pid)

    out: list[dict[str, Any]] = []
    for pid, title in sorted(active_by_prod.items()):
        if pid in linked_prods:
            continue
        base_item = _assign_impact_band(
            {
                "action_key": f"outside_feed:{pid}",
                "subject_type": "shopify_product",
                "subject_id": pid,
                "state": "PENDING_REVIEW",
                "rules": ["OUTSIDE_FEED"],
                "title": title,
                "recommendation": "Incluir no feed do Google Merchant Center.",
                "owner": "NOROLABS_MEDIA",
                "severity": "MEDIUM",
                "impact_brl": None,
                "regulatory_review": False,
            },
            rev_rank_by_pid,
            rev_share_pct_by_pid,
        )
        out.append(base_item)
    out.sort(key=lambda it: (_BAND_RANK.get(it["impact_band"], 9), it.get("revenue_rank_30d") or 999999, it["title"]))
    return out


_GENERIC_TITLE_PREFIXES = {"tênis", "tenis", "camiseta", "camisa", "jaqueta", "calça", "calca", "boné", "bone", "meia", "suplemento", "dieta"}


def _brand_asset_group(title: str) -> str:
    """Derive asset group label dynamically from the client's own product title (never hardcoded client brands)."""
    tokens = [t.strip(",.-|/()[]") for t in (title or "").split() if t.strip(",.-|/()[]")]
    cleaned = [t for t in tokens if t.lower() not in _GENERIC_TITLE_PREFIXES]
    if not cleaned:
        return "Principais produtos"
    if len(cleaned) >= 2:
        return f"{cleaned[0]} {cleaned[1]}"
    return cleaned[0]


def build_grouped_tasks(
    normalized_queue: list[dict[str, Any]],
    *,
    sellable_outside_feed: Optional[list[dict[str, Any]]] = None,
    account_meta: Optional[dict[str, Any]] = None,
    executions_by_key: Optional[dict[str, dict[str, Any]]] = None,
    tracking_status: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """Group homogeneous action queue items into detailed, traceable task cards (zero Ads writes)."""
    meta = account_meta or {}
    execs = executions_by_key or {}
    g_cid = meta.get("google_ads_customer_id") or "não vinculado"
    m_act = meta.get("meta_ad_account_id") or "não vinculado"
    mc_id = meta.get("merchant_center_id") or "não vinculado"
    ga4_id = meta.get("ga4_property_id") or "não vinculado"

    pmax_items: list[dict[str, Any]] = []
    op05_restock_items: list[dict[str, Any]] = []
    gtin_items: list[dict[str, Any]] = []
    op06_items: list[dict[str, Any]] = []
    op01_02_items: list[dict[str, Any]] = []
    ai_presence_items: list[dict[str, Any]] = []
    ads_opt_items: list[dict[str, Any]] = []
    other_items: list[dict[str, Any]] = []
    grouped_keys: set[str] = set()

    for it in normalized_queue:
        if it.get("memory_suppressed"):
            continue
        akey = str(it.get("action_key") or "")
        rules = set(it.get("rules") or [])
        if rules & {"AI_PRESENCE", "OP-07"}:
            ai_presence_items.append(it)
            grouped_keys.add(akey)
            continue
        if rules & {"ADS_BUDGET_LOST", "ADS_BROKEN_SITELINK", "ADS_MISSING_EXTENSION", "ADS_JANUARY_PROMO", "ADS_GOOGLE_RECOMMENDATION"}:
            ads_opt_items.append(it)
            grouped_keys.add(akey)
            continue

        # OP-05 goes to PMax 'Mais vendidos' ONLY if NOT blocked by OP-02 or OP-01 (missing main sizes)
        has_op02 = "OP-02" in rules
        has_op01 = "OP-01" in rules
        if "OP-05" in rules and not has_op02 and not has_op01:
            pmax_item = dict(it)
            pmax_item["asset_group"] = _brand_asset_group(str(it.get("title") or ""))
            pmax_items.append(pmax_item)
            grouped_keys.add(akey)

        if "OP-05-RESTOCK" in rules and not has_op02 and not has_op01:
            op05_restock_items.append(it)
            grouped_keys.add(akey)

        if "FEED-GTIN" in rules:
            gtin_items.append(it)
            grouped_keys.add(akey)

        if "OP-06" in rules:
            op06_items.append(it)
            grouped_keys.add(akey)

        if has_op01 or has_op02:
            op01_02_items.append(it)
            grouped_keys.add(akey)

        if akey not in grouped_keys:
            other_items.append(it)
            grouped_keys.add(akey)

    def _max_band(items: list[dict[str, Any]]) -> str:
        if not items:
            return "LOW"
        return min(
            (str(i.get("impact_band") or "LOW") for i in items),
            key=lambda b: _BAND_RANK.get(b, 9),
        )

    def _agg_weight(items: list[dict[str, Any]]) -> float:
        high_bonus = sum(100000.0 for i in items if i.get("impact_band") == "HIGH")
        med_bonus = sum(10000.0 for i in items if i.get("impact_band") == "MEDIUM")
        rev_sum = sum(float(i.get("impact_brl") or 0.0) for i in items)
        return round(high_bonus + med_bonus + rev_sum, 2)

    def _with_exec(task: dict[str, Any]) -> dict[str, Any]:
        ex = execs.get(task["group_key"])
        if ex and ex.get("completed_date"):
            cdate = date.fromisoformat(str(ex["completed_date"])[:10])
            task["execution"] = {
                "completed_date": cdate.isoformat(),
                "measure_14d_date": (cdate + timedelta(days=14)).isoformat(),
                "measure_30d_date": (cdate + timedelta(days=30)).isoformat(),
                "completed_by": ex.get("completed_by"),
            }
        else:
            task["execution"] = None
        return task

    tasks: list[dict[str, Any]] = []

    op08_map = (tracking_status or {}).get("op08_by_pid") or {}
    if pmax_items:
        groups: dict[str, list[dict[str, Any]]] = {}
        has_op08_in_pmax = False
        for pit in pmax_items:
            pid = str(pit.get("subject_id") or "")
            if pid in op08_map or "OP-08" in (pit.get("rules") or []):
                has_op08_in_pmax = True
                pit["has_op08"] = True
                if pid in op08_map:
                    pit["op08_missing_attributes"] = (op08_map[pid].get("evidence") or {}).get("missing_attributes") or []
            groups.setdefault(pit["asset_group"], []).append(pit)
        band = _max_band(pmax_items)
        steps = [
            "Google Ads: criar campanha PMax 'Mais vendidos' com orçamento próprio e grupos por produto/linha (Item ID / custom_label).",
            "Excluir da listagem produtos com OP-02 ativo ou OP-01 por falta de estoque/grade principal.",
            "Merchant Center: aplicar custom_label via feed suplementar (não sobrescrever regra do feed principal).",
            "Meta Ads: criar/separar conjunto 'Mais vendidos' dentro de campanha de Catálogo Advantage+.",
        ]
        if has_op08_in_pmax:
            steps.append(
                "Para os produtos com título fraco (OP-08) nesta lista, ajustar o título no feed incluindo os atributos ausentes (sem criar tarefa separada)."
            )
        group_names_preview = "; ".join(list(groups.keys())[:4]) or "grupos por produto"
        tasks.append(_with_exec({
            "group_key": "pmax_bestsellers",
            "title": "Criar campanha PMax 'Mais vendidos' + Catálogo Meta Advantage+",
            "description": (
                "Escalar produtos campeões de venda sem mídia dedicada, excluindo itens com OP-02 ativo "
                "ou OP-01 por falta de estoque/grade principal."
            ),
            "channel": "Google Ads + Meta Ads",
            "account_label": f"Google {g_cid} · Meta {m_act}",
            "campaign_type": (
                f"Google: PMax própria com grupos de recursos ({group_names_preview}) "
                "via filtro de Item ID ou custom_label | Meta: Catálogo Advantage+ com conjunto 'Mais vendidos'"
            ),
            "steps": steps,
            "why": f"{len(pmax_items)} produtos com alta venda orgânica em 30d e menos de 2% do gasto atual em Ads.",
            "how_to_measure": "ROAS incremental, cliques e vendas dos SKUs selecionados em 14 e 30 dias (antes × depois).",
            "owner": "NoroLabs",
            "impact_band": band,
            "impact_band_label": _BAND_LABEL[band],
            "_agg_weight": _agg_weight(pmax_items),
            "items_count": len(pmax_items),
            "asset_groups": [
                {"name": name, "count": len(members), "items": members}
                for name, members in groups.items()
            ],
            "items": pmax_items,
            "ads_write": False,
        }))

    if op05_restock_items:
        tasks.append(_with_exec({
            "group_key": "op05_restock_info",
            "title": "Produtos que vendem bem com estoque para menos de 21 dias",
            "description": "Produtos com boa venda orgânica, mas abaixo do estoque mínimo (≥ 5 unid. e ≥ 21 dias de cobertura). Informativo para reposição antes de escalar mídia.",
            "channel": "Loja / Estoque",
            "account_label": "Catálogo Shopify",
            "campaign_type": "Informativo de estoque (sem aumento de verba)",
            "steps": [
                "Avaliar reposição dos produtos listados antes de criar ou ampliar campanhas para eles.",
                "Não aumentar verba de mídia enquanto o estoque estiver abaixo de 5 unidades ou de 21 dias de cobertura.",
            ],
            "why": f"{len(op05_restock_items)} produtos com alta venda têm menos de 5 unidades ou menos de 21 dias de cobertura.",
            "how_to_measure": "Normalização do estoque para ≥ 5 unidades ou ≥ 14 dias de cobertura.",
            "owner": "Cliente",
            "impact_band": "LOW",
            "impact_band_label": _BAND_LABEL["LOW"],
            "_agg_weight": 0.0,
            "items_count": len(op05_restock_items),
            "asset_groups": [],
            "items": op05_restock_items,
            "ads_write": False,
        }))

    if gtin_items:
        band = _max_band(gtin_items)
        tasks.append(_with_exec({
            "group_key": "feed_gtin_fix",
            "title": "Corrigir GTIN trocado entre tamanhos",
            "description": "Variantes com venda ativa e conflito de GTIN no catálogo Shopify ↔ Merchant.",
            "channel": "Google Merchant Center + Shopify",
            "account_label": f"Merchant {mc_id}",
            "campaign_type": "Qualidade de feed (Shopping / PMax)",
            "steps": [
                "Exportar a lista de variantes com conflito de GTIN nesta tarefa.",
                "Conferir na Shopify se duas numerações do mesmo modelo compartilham o mesmo código de barras.",
                "Corrigir o GTIN único por variante na Shopify e aguardar reprocessamento do feed.",
            ],
            "why": f"{len(gtin_items)} produtos com vendas nos últimos 30d apresentam GTIN duplicado entre variantes.",
            "how_to_measure": "Zeragem de flags gtin_conflict e aumento de impressões elegíveis em 14 e 30 dias.",
            "owner": "Cliente",
            "impact_band": band,
            "impact_band_label": _BAND_LABEL[band],
            "_agg_weight": _agg_weight(gtin_items),
            "items_count": len(gtin_items),
            "asset_groups": [],
            "items": gtin_items,
            "ads_write": False,
        }))

    if op06_items:
        band = _max_band(op06_items)
        client_slug = str(meta.get("client_id") or "").strip().lower()
        owner_label = "Equipe Enutri" if client_slug == "enutri" else "Equipe do cliente"
        tasks.append(_with_exec({
            "group_key": "op06_price_competitiveness",
            "title": "Preço acima da média do Google Shopping",
            "description": "Produtos com preço >= 10% acima da média de mercado (Price Competitiveness do Merchant Center).",
            "channel": "Google Merchant Center + Loja",
            "account_label": f"Merchant {mc_id}",
            "campaign_type": "Competitividade de preço e proposta de valor (Shopping / PMax)",
            "steps": [
                "Comparar o preço atual com a média do Google Shopping listada em cada produto desta tarefa.",
                "Avaliar preço ou destacar diferencial (frete, prazo, parcelamento) nos anúncios e na página do produto.",
                "Acompanhar CTR e conversão dos itens ajustados nas próximas 2 a 4 semanas.",
            ],
            "why": f"{len(op06_items)} produtos estão >= 10% acima da média do Google Shopping segundo o relatório de competitividade do Merchant.",
            "how_to_measure": "CTR, taxa de conversão e receita v2 dos SKUs avaliados em 14 e 30 dias (antes × depois).",
            "owner": owner_label,
            "impact_band": band,
            "impact_band_label": _BAND_LABEL[band],
            "_agg_weight": _agg_weight(op06_items),
            "items_count": len(op06_items),
            "asset_groups": [],
            "items": op06_items,
            "ads_write": False,
        }))

    if op01_02_items:
        band = _max_band(op01_02_items)
        tasks.append(_with_exec({
            "group_key": "op01_op02_review",
            "title": "Rever verba de produtos com ROAS baixo/grade quebrada",
            "description": "Produtos com OP-01 (grade quebrada/sem estoque) ou OP-02 (ROAS abaixo da meta).",
            "channel": "Google Ads",
            "account_label": f"Google {g_cid}",
            "campaign_type": "Shopping / PMax (exclusão ou grupo de lance reduzido)",
            "steps": [
                "Separar produtos com OP-01 (tamanhos principais esgotados) e verificar reposição com o cliente.",
                "Para itens sem reposição prevista ou com OP-02 recorrente, excluir do grupo principal ou mover para grupo de lance baixo.",
                "Registrar a alteração para comparar o desperdício evitado nas próximas janelas.",
            ],
            "why": f"{len(op01_02_items)} produtos concentram gasto em grade quebrada ou retorno abaixo da meta nos últimos 30d.",
            "how_to_measure": "Redução de custo desperdiçado e melhora do ROAS do Shopping/PMax em 14 e 30 dias.",
            "owner": "NoroLabs",
            "impact_band": band,
            "impact_band_label": _BAND_LABEL[band],
            "_agg_weight": _agg_weight(op01_02_items),
            "items_count": len(op01_02_items),
            "asset_groups": [],
            "items": op01_02_items,
            "ads_write": False,
        }))

    outside_items = sellable_outside_feed or []
    if outside_items:
        band = _max_band(outside_items)
        tasks.append(_with_exec({
            "group_key": "sellable_outside_feed",
            "title": "Incluir no Google os produtos vendáveis fora do feed",
            "description": "Produtos ativos na Shopify sem oferta vinculada no Google Merchant Center.",
            "channel": "Google Merchant Center + Feed da Loja",
            "account_label": f"Merchant {mc_id}",
            "campaign_type": "Feed principal / Shopping / PMax",
            "steps": [
                "Validar se os produtos ativos fora do feed têm estoque e preço corretos na loja.",
                "Verificar na integração de feed da loja se há filtro ou regra excluindo esses produtos do envio ao Merchant.",
                "Liberar a sincronização no feed e confirmar aprovação em Produtos no Merchant Center.",
            ],
            "why": f"{len(outside_items)} produtos ativos na loja estão sem oferta publicada no Google Merchant Center.",
            "how_to_measure": "Aumento de ofertas ativas aprovadas e primeiras impressões/cliques em 14 e 30 dias.",
            "owner": "NoroLabs",
            "impact_band": band,
            "impact_band_label": _BAND_LABEL[band],
            "_agg_weight": _agg_weight(outside_items),
            "items_count": len(outside_items),
            "asset_groups": [],
            "items": outside_items,
            "ads_write": False,
        }))

    for aitem in ads_opt_items:
        arules = set(aitem.get("rules") or [])
        aev = aitem.get("evidence") or {}
        if "ADS_BUDGET_LOST" in arules:
            camps = aev.get("campaigns") or []
            desc_parts = []
            for c in camps:
                tag = "[Loja física] " if c.get("campaign_scope") == "Loja física" else ""
                if c.get("campaign_scope") == "Loja física":
                    desc_parts.append(
                        f"{tag}{c.get('campaign_name')} ({c.get('budget_lost_is_pct')}% perdido, {c.get('local_actions_30d')} ações locais)"
                    )
                else:
                    desc_parts.append(
                        f"{c.get('campaign_name')} ({c.get('budget_lost_is_pct')}% perdido, ROAS {c.get('roas_30d')}×)"
                    )
            desc_camps = "; ".join(desc_parts)
            tasks.append(_with_exec({
                "group_key": "ads_opt_budget_lost",
                "title": aitem.get("title") or "Aumentar orçamento das campanhas limitadas com ROAS alto",
                "description": desc_camps or "Campanhas com parcela de impressões perdida por orçamento e ROAS acima do equilíbrio.",
                "channel": "Google Ads",
                "account_label": f"Google {g_cid}",
                "campaign_type": "Orçamento diário (Shopping / PMax)",
                "steps": [
                    "Alinhar disponibilidade de verba com o cliente antes de alterar orçamentos.",
                    "Aumentar o orçamento diário em ~20% por semana nas campanhas listadas.",
                    "Acompanhar ROAS e parcela de impressões perdida por orçamento semanalmente.",
                ],
                "why": desc_camps or "Campanhas limitadas por orçamento com retorno alto.",
                "how_to_measure": "Parcela de impressões perdida por orçamento, cliques, receita e ROAS em 14 e 30 dias.",
                "owner": aitem.get("owner") or "NoroLabs",
                "impact_band": "HIGH",
                "impact_band_label": _BAND_LABEL["HIGH"],
                "_agg_weight": 75000.0,
                "items_count": len(camps) or 1,
                "asset_groups": [],
                "items": [aitem],
                "ads_write": False,
            }))
        elif "ADS_BROKEN_SITELINK" in arules:
            slinks = aev.get("sitelinks") or []
            sl_desc = "; ".join(
                f"'{s.get('link_text')}' → {s.get('broken_url')} ({s.get('campaign_name')})"
                for s in slinks[:3]
            ) or "Sitelink ativo retornando erro HTTP ≥ 400."
            tasks.append(_with_exec({
                "group_key": "ads_opt_broken_sitelink",
                "title": aitem.get("title") or "Corrigir sitelink quebrado imediatamente",
                "description": sl_desc,
                "channel": "Google Ads",
                "account_label": f"Google {g_cid}",
                "campaign_type": "Extensões de Search (Sitelink)",
                "steps": [
                    f"Abrir os sitelinks com erro nas campanhas afetadas: {sl_desc}.",
                    "Corrigir a URL de destino para uma página ativa da loja e revisar o texto do sitelink.",
                    "Confirmar status aprovado e HTTP 200 na URL final.",
                ],
                "why": f"{len(slinks)} sitelink(s) ativo(s) retornando erro ao clicar.",
                "how_to_measure": "Sitelink com URL válida (HTTP 200) e sem erros na próxima verificação.",
                "owner": aitem.get("owner") or "NoroLabs",
                "impact_band": "HIGH",
                "impact_band_label": _BAND_LABEL["HIGH"],
                "_agg_weight": 65000.0,
                "items_count": len(slinks) or 1,
                "asset_groups": [],
                "items": [aitem],
                "ads_write": False,
            }))
        elif "ADS_MISSING_EXTENSION" in arules:
            mcamps = aev.get("campaigns") or []
            tasks.append(_with_exec({
                "group_key": "ads_opt_missing_extensions",
                "title": aitem.get("title") or "Adicionar extensões ausentes nas campanhas",
                "description": "Campanhas Search/PMax sem sitelinks, frases de destaque (callout) ou snippets estruturados.",
                "channel": "Google Ads",
                "account_label": f"Google {g_cid}",
                "campaign_type": "Recursos / Extensões (Search / PMax)",
                "steps": [
                    "Revisar as campanhas elegíveis listadas (Shopping e Demand Gen já filtrados).",
                    "Adicionar sitelinks, callouts e snippets estruturados respeitando políticas e travas do cliente.",
                ],
                "why": f"{len(mcamps)} campanhas Search/PMax ativas estão sem todas as extensões recomendadas.",
                "how_to_measure": "CTR e taxa de cliques das campanhas em 14 e 30 dias.",
                "owner": aitem.get("owner") or "NoroLabs",
                "impact_band": "MEDIUM",
                "impact_band_label": _BAND_LABEL["MEDIUM"],
                "_agg_weight": 20000.0,
                "items_count": len(mcamps) or 1,
                "asset_groups": [],
                "items": [aitem],
                "ads_write": False,
            }))
        elif "ADS_JANUARY_PROMO" in arules:
            tasks.append(_with_exec({
                "group_key": "ads_opt_january_promo",
                "title": aitem.get("title") or "Promoção na liquidação de janeiro",
                "description": "Confirmar se haverá promoção de liquidação de janeiro (05/01–20/01) para ativar no Merchant e Google Ads.",
                "channel": "Google Merchant Center + Google Ads",
                "account_label": f"Merchant {mc_id} · Google {g_cid}",
                "campaign_type": "Calendário comercial (Liquidação de Janeiro)",
                "steps": [
                    "Confirmar com o cliente se haverá campanha/cupom de liquidação de janeiro.",
                    "Se sim, cadastrar a promoção no Merchant Center e o recurso de promoção no Google Ads até 05/01.",
                ],
                "why": "Nenhuma promoção ativa encontrada no Google Ads/Merchant para a janela de 05/01 a 20/01.",
                "how_to_measure": "Promoção aprovada e ativa antes de 05/01.",
                "owner": aitem.get("owner") or "Cliente",
                "impact_band": "MEDIUM",
                "impact_band_label": _BAND_LABEL["MEDIUM"],
                "_agg_weight": 25000.0,
                "items_count": 1,
                "asset_groups": [],
                "items": [aitem],
                "ads_write": False,
            }))
        elif "ADS_GOOGLE_RECOMMENDATION" in arules:
            recs = aev.get("recommendations") or []
            tasks.append(_with_exec({
                "group_key": "ads_opt_google_recommendations",
                "title": aitem.get("title") or "Revisar recomendações filtradas do Google Ads",
                "description": aitem.get("recommendation") or "Recomendações estruturais filtradas do Google Ads (sem sugestões de aumento automático de verba).",
                "channel": "Google Ads",
                "account_label": f"Google {g_cid}",
                "campaign_type": "Qualidade / Recursos / Feed (filtradas)",
                "steps": [
                    "Revisar cada recomendação filtrada abaixo (sugestões de orçamento e lances automáticos já foram descartadas).",
                    "Aplicar manualmente no Google Ads apenas as que fizerem sentido para a conta.",
                ],
                "why": f"{len(recs)} recomendações estruturais válidas ({aev.get('discarded_count', 0)} descartadas por falta de evidência).",
                "how_to_measure": "Força do anúncio, aprovações no Merchant e CTR/ROAS em 14 e 30 dias.",
                "owner": aitem.get("owner") or "NoroLabs",
                "impact_band": "MEDIUM",
                "impact_band_label": _BAND_LABEL["MEDIUM"],
                "_agg_weight": 45000.0,
                "items_count": len(recs) or 1,
                "asset_groups": [],
                "items": [aitem],
                "ads_write": False,
            }))

    if ai_presence_items:
        band = _max_band(ai_presence_items)
        tasks.append(_with_exec({
            "group_key": "ai_presence_findings",
            "title": "Executar melhorias de AI Presence",
            "description": "Achados técnicos e de conteúdo do diagnóstico de presença em IAs.",
            "channel": "Site / Conteúdo + Merchant",
            "account_label": f"Merchant {mc_id}",
            "campaign_type": "SEO / Schema / Feed para buscas em IA",
            "steps": [
                "Priorizar os achados técnicos críticos (schema Product/Offer, LCP mobile, feed online).",
                "Aplicar correções estruturais no tema Shopify ou no feed conforme o responsável.",
                "Reexecutar o diagnóstico de AI Presence após a publicação.",
            ],
            "why": f"{len(ai_presence_items)} achados abertos limitam visibilidade em buscas não-marca nas IAs.",
            "how_to_measure": "Evolução do score de AI Presence e menções sem marca em 14 e 30 dias.",
            "owner": "Cliente",
            "impact_band": band,
            "impact_band_label": _BAND_LABEL[band],
            "_agg_weight": _agg_weight(ai_presence_items),
            "items_count": len(ai_presence_items),
            "asset_groups": [],
            "items": ai_presence_items,
            "ads_write": False,
        }))

    if other_items:
        band = _max_band(other_items)
        tasks.append(_with_exec({
            "group_key": "other_adjustments",
            "title": "Outros ajustes",
            "description": "Itens ativos da fila sem regra específica nos grupos principais.",
            "channel": "Plataforma / Catálogo",
            "account_label": f"Merchant {mc_id}",
            "campaign_type": "Revisão operacional",
            "steps": [
                "Revisar os itens listados nesta tarefa.",
                "Aplicar o ajuste recomendado ou registrar exceção na memória do cliente.",
            ],
            "why": f"{len(other_items)} itens ativos aguardando triagem.",
            "how_to_measure": "Resolução dos itens em 14 e 30 dias.",
            "owner": "NoroLabs",
            "impact_band": band,
            "impact_band_label": _BAND_LABEL[band],
            "_agg_weight": _agg_weight(other_items),
            "items_count": len(other_items),
            "asset_groups": [],
            "items": other_items,
            "ads_write": False,
        }))

    ts = tracking_status or {}
    unwanted_refs: list[dict[str, Any]] = list(ts.get("unwanted_referrals_7d") or [])
    pb_count = int(ts.get("pagbrasil_purchases_7d") or 0)
    if pb_count > 0 and not any(u.get("domain") == "pagbrasil.com" for u in unwanted_refs):
        unwanted_refs.insert(0, {"domain": "pagbrasil.com", "purchases": pb_count, "revenue": 0.0})

    for uref in unwanted_refs:
        dom = str(uref.get("domain") or "").strip()
        ucount = int(uref.get("purchases") or 0)
        if not dom or ucount <= 0:
            continue
        is_pb = dom == "pagbrasil.com"
        import re as _re
        gkey = "ga4_exclude_pagbrasil" if is_pb else f"ga4_exclude_{_re.sub(r'[^a-z0-9]+', '_', dom).strip('_')}"
        tasks.append(_with_exec({
            "group_key": gkey,
            "title": f"Excluir {dom} das referências no GA4",
            "description": (
                f"Remover o gateway de pagamento ({dom}) da atribuição de origem de compras no GA4."
            ),
            "channel": "GA4",
            "account_label": f"GA4 {ga4_id}",
            "campaign_type": "Atribuição / Lista de referências indesejadas",
            "steps": [
                "No GA4, acessar Administrador → Fluxos de dados → fluxo Web → Configurar configurações da tag → Mostrar mais → Listar referências indesejadas.",
                f"Adicionar a condição 'O domínio de referência contém': {dom}.",
                "Salvar e confirmar no DebugView / Relatório de Aquisição que as compras mantêm a origem original (Google, Meta ou Orgânico).",
            ],
            "why": (
                f"{ucount} compras em 7 dias foram atribuídas ao gateway {dom} em vez da origem real da venda."
            ),
            "how_to_measure": f"Compras com origem/referência {dom} → 0 em 7 dias.",
            "owner": "NoroLabs",
            "impact_band": "HIGH",
            "impact_band_label": _BAND_LABEL["HIGH"],
            "_agg_weight": 55000.0,
            "items_count": 0,
            "asset_groups": [],
            "items": [],
            "ads_write": False,
        }))

    canc_7d = int(ts.get("cancelled_or_refunded_7d") or 0)
    ord_created_7d = int(ts.get("orders_created_7d") or 0)
    exch_7d = int(ts.get("exchange_count_7d") or 0)
    has_loss_split = ts.get("real_loss_count_7d") is not None
    loss_7d = int(ts["real_loss_count_7d"]) if has_loss_split else canc_7d
    if ord_created_7d >= 20 and loss_7d >= 5 and (loss_7d / ord_created_7d) >= 0.10:
        loss_pct = round(loss_7d / ord_created_7d * 100.0, 1)
        canc_pct = round(canc_7d / ord_created_7d * 100.0, 1)
        why_detail = (
            f"{loss_7d} de {ord_created_7d} pedidos ({loss_pct}%) em 7 dias foram perdas reais "
            f"(excluindo {exch_7d} trocas; taxa bruta {canc_pct}%)."
            if has_loss_split
            else f"{canc_7d} de {ord_created_7d} pedidos ({canc_pct}%) em 7 dias foram reembolsados/cancelados."
        )
        tasks.append(_with_exec({
            "group_key": "ads_cancellations_gsf",
            "title": "Entender cancelamentos/reembolsos e ajustar conversões do Google Ads",
            "description": (
                "Investigar motivos de cancelamento/reembolso real com o cliente (separando trocas de perdas) "
                "e validar o impacto sobre a conversão primária do Google Ads."
            ),
            "channel": "Loja + Google Ads",
            "account_label": f"Google {g_cid}",
            "campaign_type": "Conversão primária de compra / Qualidade de pedidos",
            "steps": [
                "Revisar com o cliente os principais motivos de cancelamento real (cartão recusado, desistência, falta de estoque), descontando trocas.",
                "Validar se a conversão primária de compra dispara na página de obrigado e contabiliza pedidos cancelados posteriormente.",
                "Acompanhar a taxa de perda real semanalmente e avaliar ajustes de checkout/estoque junto à loja.",
            ],
            "why": f"{why_detail} A meta primária de compra pode estar contabilizando pedidos perdidos na otimização.",
            "how_to_measure": (
                "Redução da taxa de perda real e da diferença entre conversões no Google Ads e pedidos pagos líquidos em 14 e 30 dias."
            ),
            "owner": "NoroLabs + Cliente",
            "impact_band": "HIGH",
            "impact_band_label": _BAND_LABEL["HIGH"],
            "_agg_weight": 50000.0,
            "items_count": 0,
            "asset_groups": [],
            "items": [],
            "ads_write": False,
        }))

    if ts.get("ga4_atc_item_missing"):
        med_pct = ts.get("ga4_atc_median_pct")
        med_str = f"{med_pct}%" if med_pct is not None else "< 0,5%"
        tasks.append(_with_exec({
            "group_key": "ga4_atc_missing_items",
            "title": "add_to_cart do GA4 sem dados de produto",
            "description": (
                "A maioria dos itens visualizados no GA4 registra add_to_cart = 0, impedindo a ativação do OP-03."
            ),
            "channel": "GA4",
            "account_label": f"GA4 {ga4_id}",
            "campaign_type": "Mensuração / Eventos de e-commerce (items[])",
            "steps": [
                "No GA4 (DebugView / Relatório de E-commerce), verificar se o evento add_to_cart envia o array items[] com item_id.",
                "Conferir se o item_id enviado no add_to_cart é idêntico ao de view_item e purchase (app Google & YouTube, tema Shopify ou GTM).",
                "Corrigir o payload do evento e aguardar 7 dias para validar o preenchimento por item (OP-03 permanece suspenso até a correção).",
            ],
            "why": (
                f"Mediana de adição ao carrinho por item em {med_str} (maioria dos produtos com 0 no GA4), "
                "indicando evento add_to_cart sem items[] ou com item_id divergente."
            ),
            "how_to_measure": "% de itens visualizados com add_to_cart > 0 em 7 dias (mediana ≥ 1%).",
            "owner": "NoroLabs + Cliente",
            "impact_band": "MEDIUM",
            "impact_band_label": _BAND_LABEL["MEDIUM"],
            "_agg_weight": 25000.0,
            "items_count": 0,
            "asset_groups": [],
            "items": [],
            "ads_write": False,
        }))

    for op4 in ts.get("op04_alerts") or []:
        ev4 = op4.get("evidence") or {}
        tasks.append(_with_exec({
            "group_key": f"op04_checkout_drop_{op4.get('subject_id') or 'all'}",
            "title": str(op4.get("title") or "Investigar queda no checkout (OP-04)"),
            "description": "Queda estatisticamente relevante na conversão checkout → compra (> 2 desvios abaixo da média de 4 semanas).",
            "channel": "Checkout / Pagamento / Frete",
            "account_label": f"GA4 {ga4_id}",
            "campaign_type": "Funil de checkout (OP-04 ativo)",
            "steps": [
                "Testar o fluxo completo de checkout (mobile e desktop), simulando PIX, cartão e cálculo de frete.",
                "Conferir erros recentes de gateway, webhooks rejeitados ou alterações no tema/checkout na Shopify.",
                "Acompanhar a taxa checkout → compra nos próximos 7 dias.",
            ],
            "why": (
                f"Taxa checkout → compra em {ev4.get('current_rate_pct')}% vs média de {ev4.get('baseline_mean_pct')}% "
                f"({ev4.get('current_checkouts_7d')} checkouts e {ev4.get('current_purchases_7d')} compras em 7d)."
            ),
            "how_to_measure": "Retorno da taxa checkout → compra para a faixa média de 4 semanas em 7 dias.",
            "owner": "NoroLabs + Cliente",
            "impact_band": "HIGH",
            "impact_band_label": _BAND_LABEL["HIGH"],
            "_agg_weight": 60000.0,
            "items_count": 0,
            "asset_groups": [],
            "items": [],
            "ads_write": False,
        }))

    tasks.sort(key=lambda t: (_BAND_RANK.get(t["impact_band"], 9), -float(t.get("_agg_weight") or 0.0), -t["items_count"], t["group_key"]))
    for idx, t in enumerate(tasks):
        t.pop("_agg_weight", None)
        t["priority_tier"] = "WEEK" if idx < 3 else "NEXT"
    return tasks


def mark_grouped_task_completed(
    client_uuid: str,
    group_key: str,
    completed_date_iso: str,
    *,
    completed_by: Optional[str] = None,
    item_keys: Optional[list[str]] = None,
    notes: Optional[str] = None,
    sb=None,
) -> dict[str, Any]:
    """Record completion date of a grouped task for 14d/30d before × after measurement."""
    cdate = date.fromisoformat(completed_date_iso[:10])
    db = sb or get_supabase()
    keys = list(item_keys or [])
    payload = {
        "client_id": client_uuid,
        "group_key": group_key,
        "completed_date": cdate.isoformat(),
        "completed_by": completed_by,
        "items_count": len(keys),
        "item_keys": keys,
        "notes": notes,
    }
    res = (
        db.table("grouped_task_executions")
        .upsert(payload, on_conflict="client_id,group_key,completed_date")
        .execute()
    )
    row = (res.data or [payload])[0]
    results: list[dict[str, Any]] = []
    try:
        from .opportunity_results import register_task_execution_results

        results = register_task_execution_results(
            db, client_uuid, "", row, keys, actor=completed_by
        )
    except Exception as exc:
        logger.debug("register_task_execution_results skipped: %s", exc)
    return {
        "group_key": group_key,
        "completed_date": cdate.isoformat(),
        "measure_14d_date": (cdate + timedelta(days=14)).isoformat(),
        "measure_30d_date": (cdate + timedelta(days=30)).isoformat(),
        "completed_by": row.get("completed_by"),
        "items_count": row.get("items_count", len(keys)),
        "opportunity_results": results,
    }


def load_command_center_view(
    client_uuid: str,
    client_id: str,
    *,
    days: int = 30,
    client_truth: Optional[dict[str, Any]] = None,
    sb=None,
) -> dict[str, Any]:
    """Assemble internal Command Center payload for one client."""
    db = sb or get_supabase()
    economics = get_client_economics(client_truth)
    avg_margin_pct = economics["avg_margin_pct"]
    n = max(1, min(int(days), 90))
    today = datetime.now(timezone.utc).date()
    start_date = (today - timedelta(days=n)).isoformat()
    start_7d = (today - timedelta(days=7)).isoformat()

    # 1. Data Health (`core_data_sources`)
    sources = paginate_query(
        lambda: (
            db.table("core_data_sources")
            .select(
                "source_system, source_key, source_state, health_state, sla_hours, "
                "completeness_30d, missing_days_30d, last_data_at, last_attempt_at, last_error"
            )
            .eq("client_id", client_id)
            .order("source_system")
        ),
        order_by=None,
    )
    health_counts: dict[str, int] = {
        "HEALTHY": 0,
        "DELAYED": 0,
        "PARTIAL": 0,
        "FAILED": 0,
        "UNCONFIGURED": 0,
        "NOT_APPLICABLE": 0,
    }
    for s in sources:
        hs = str(s.get("health_state") or "UNCONFIGURED").upper()
        health_counts[hs] = health_counts.get(hs, 0) + 1

    overall_data_health = "NO_DATA"
    if sources:
        if health_counts["FAILED"] > 0:
            overall_data_health = "DEGRADED"
        elif health_counts["DELAYED"] > 0 or health_counts["PARTIAL"] > 0:
            overall_data_health = "ATTENTION"
        elif health_counts["HEALTHY"] > 0:
            overall_data_health = "HEALTHY"
        else:
            overall_data_health = "UNCONFIGURED"

    # 2. Revenue v2 + MER online & total (`core_daily_reconciliation`)
    recon_rows = paginate_query(
        lambda: (
            db.table("core_daily_reconciliation")
            .select(
                "date, channel_scope, orders_count, net_merchandise_revenue_v2, legacy_revenue_v1, "
                "ad_spend_total, mer_v2, mer_v1, ga4_purchases, pixel_purchase_events, "
                "ga4_dispatch_sent, ga4_dispatch_failed, webhooks_received, webhooks_rejected, notes"
            )
            .eq("client_id", client_uuid)
            .in_("channel_scope", ["online", "all"])
            .gte("date", start_date)
            .order("date", desc=True)
        ),
        order_by=None,
    )
    online_rows = [r for r in recon_rows if r.get("channel_scope") == "online"]
    all_rows = [r for r in recon_rows if r.get("channel_scope") == "all"]

    has_pos = bool(all_rows) or any(
        isinstance(r.get("notes"), dict) and r["notes"].get("mer_scope_note")
        for r in online_rows
    )

    # 3. Tracking status (trailing 7d online + open TR_01/RV_01 alerts)
    online_7d = [r for r in online_rows if str(r.get("date") or "") >= start_7d]
    open_tracking_alerts = 0
    try:
        alert_rows = paginate_query(
            lambda: (
                db.table("alerts")
                .select("id, type")
                .eq("client_id", client_uuid)
                .in_("type", ["TR_01", "RV_01"])
                .eq("status", "OPEN")
                .is_("resolved_at", "null")
            )
        )
        open_tracking_alerts = len(alert_rows)
    except Exception:
        open_tracking_alerts = 0

    account_meta: dict[str, Any] = {}
    executions_by_key: dict[str, dict[str, Any]] = {}
    try:
        crow = (
            db.table("clients")
            .select("google_ads_customer_id, meta_ad_account_id, merchant_center_id, ga4_property_id, google_ads_refresh_token")
            .eq("id", client_uuid)
            .limit(1)
            .execute()
        ).data or []
        if crow:
            account_meta = crow[0]
            account_meta["client_id"] = client_id
        ex_rows = (
            db.table("grouped_task_executions")
            .select("group_key, completed_date, completed_by")
            .eq("client_id", client_uuid)
            .order("completed_date", desc=True)
            .execute()
        ).data or []
        for ex in ex_rows:
            gk = str(ex.get("group_key") or "")
            if gk and gk not in executions_by_key:
                executions_by_key[gk] = ex
    except Exception:
        pass

    tracking_status = _build_tracking_status(online_7d, sources, open_tracking_alerts)
    # N-03: Count ALL online orders created in trailing 7d & separate exchanges (same email_hash paid within 15d) from real losses
    try:
        ctx_start = (today - timedelta(days=22)).isoformat()
        created_rows = paginate_query(
            lambda: (
                db.table("orders")
                .select("id, financial_status, cancelled_at, order_source_name, customer_email_hash, created_at, cancel_reason")
                .eq("client_id", client_uuid)
                .gte("created_at", f"{ctx_start}T00:00:00+00:00")
                .lt("created_at", f"{today.isoformat()}T00:00:00+00:00")
                .order("id")
            ),
            order_by=None,
        )
        online_ctx = [o for o in created_rows if str(o.get("order_source_name") or "").lower() != "pos"]
        online_7d_orders = [o for o in online_ctx if str(o.get("created_at") or "") >= f"{start_7d}T00:00:00"]
        if online_7d_orders:
            canc_analysis = analyze_cancellations_exchange_vs_loss(online_7d_orders, paid_orders_context=online_ctx)
            tracking_status["orders_created_7d"] = canc_analysis["orders_created"]
            tracking_status["cancelled_or_refunded_7d"] = canc_analysis["cancelled_or_refunded"]
            tracking_status["cancellation_rate_7d"] = canc_analysis["cancellation_rate"]
            tracking_status["exchange_count_7d"] = canc_analysis["exchange_count"]
            tracking_status["real_loss_count_7d"] = canc_analysis["real_loss_count"]
            tracking_status["real_loss_rate_7d"] = canc_analysis["real_loss_rate"]
            tracking_status["top_cancel_reasons_7d"] = canc_analysis["top_cancel_reasons"]
    except Exception:
        pass

    # N-02: Detect unwanted payment gateway referrals from synced `ga4_daily_sources` (7d)
    try:
        ga4_src_rows = (
            db.table("ga4_daily_sources")
            .select("source, medium, sessions, purchases, revenue")
            .eq("client_id", client_uuid)
            .gte("date", start_7d)
            .lt("date", today.isoformat())
            .order("date", desc=True)
            .limit(500)
            .execute()
        ).data or []
        unwanted_7d = detect_unwanted_ga4_referrals(ga4_src_rows)
        if unwanted_7d:
            tracking_status["unwanted_referrals_7d"] = unwanted_7d
            pb_match = next((u for u in unwanted_7d if u["domain"] == "pagbrasil.com"), None)
            if pb_match:
                tracking_status["pagbrasil_purchases_7d"] = int(pb_match["purchases"])
    except Exception:
        pass

    # Enrich 7d GA4 purchases & PagBrasil referrals when core_daily_reconciliation has nulls
    if account_meta.get("ga4_property_id") and account_meta.get("google_ads_refresh_token"):
        try:
            from ..services.crypto import decrypt_secret
            from ..services.ga4_reporting import fetch_overview, fetch_referral_purchases
            ga4_tok = decrypt_secret(str(account_meta["google_ads_refresh_token"]))
            if ga4_tok:
                if tracking_status.get("ga4_purchases_7d") is None:
                    ov = fetch_overview(str(account_meta["ga4_property_id"]), ga4_tok, today - timedelta(days=7), today - timedelta(days=1))
                    ov_summary = (ov.get("summary") or ov) if isinstance(ov, dict) else {}
                    if ov_summary.get("purchases") is not None:
                        tracking_status["ga4_purchases_7d"] = int(ov_summary["purchases"])
                tracking_status["pagbrasil_purchases_7d"] = fetch_referral_purchases(
                    str(account_meta["ga4_property_id"]),
                    ga4_tok,
                    today - timedelta(days=7),
                    today - timedelta(days=1),
                    "pagbrasil",
                )
                # Check if GA4 add_to_cart item signal is missing/subnotified (median < 0.5%)
                try:
                    import httpx as _httpx
                    import statistics as _stats
                    from ..services.ga4_reporting import _GA4_API_URL, _get_token
                    _tok = _get_token(ga4_tok)
                    if _tok:
                        _r_atc = _httpx.post(
                            _GA4_API_URL.format(property_id=str(account_meta["ga4_property_id"])),
                            json={
                                "dateRanges": [{"startDate": (today - timedelta(days=30)).isoformat(), "endDate": (today - timedelta(days=1)).isoformat()}],
                                "dimensions": [{"name": "itemName"}],
                                "metrics": [{"name": "itemsViewed"}, {"name": "itemsAddedToCart"}],
                                "orderBys": [{"metric": {"metricName": "itemsViewed"}, "desc": True}],
                                "limit": 100,
                            },
                            headers={"Authorization": f"Bearer {_tok}", "Content-Type": "application/json"},
                            timeout=12.0,
                        )
                        if _r_atc.status_code == 200:
                            _rates = [
                                int(rw["metricValues"][1]["value"]) / int(rw["metricValues"][0]["value"])
                                for rw in _r_atc.json().get("rows", [])
                                if int(rw["metricValues"][0]["value"]) >= 100
                            ]
                            if _rates:
                                _med = _stats.median(_rates)
                                tracking_status["ga4_atc_median_pct"] = round(_med * 100.0, 2)
                                if _med < 0.005:
                                    tracking_status["ga4_atc_item_missing"] = True
                except Exception:
                    pass
        except Exception:
            pass

    # D-02: Populate ga4_dispatch_sent_7d & lgpd_no_consent_7d from canonical /consent/summary metric
    try:
        from .historical_series import build_consent_summary

        csum = build_consent_summary(db, client_uuid, client_id, days=7)
        oc = csum.get("orders_consent") or {}
        if int(oc.get("total_matched_orders") or 0) > 0:
            tracking_status["ga4_dispatch_sent_7d"] = int(oc.get("ga4_dispatch_sent") or 0)
            tracking_status["lgpd_no_consent_7d"] = int(oc.get("ga4_dispatch_blocked_no_consent") or 0)
    except Exception:
        pass
    # Auto-promote active OP-04 triggers and attach OP-08 parent matches from shadow_opportunities
    try:
        sh_rows = (
            db.table("shadow_opportunities")
            .select("rule_code, subject_id, title, evidence")
            .eq("client_id", client_uuid)
            .in_("rule_code", ["OP-04", "OP-08"])
            .execute()
        ).data or []
        op4_rows = [r for r in sh_rows if r.get("rule_code") == "OP-04"]
        if op4_rows:
            tracking_status["op04_alerts"] = op4_rows
        op8_rows = {str(r["subject_id"]): r for r in sh_rows if r.get("rule_code") == "OP-08" and r.get("subject_id")}
        if op8_rows:
            tracking_status["op08_by_pid"] = op8_rows
    except Exception:
        pass

    orders_base_7d = tracking_status.get("orders_created_7d") or tracking_status.get("orders_7d") or 0
    if tracking_status.get("ga4_purchases_7d") is not None and orders_base_7d > 0:
        elig = max(1, orders_base_7d - int(tracking_status.get("lgpd_no_consent_7d") or 0))
        cap_rate_val = round(int(tracking_status["ga4_purchases_7d"]) / elig, 4)
        tracking_status["capture_rate_7d"] = cap_rate_val
        new_status, cap_alert, cap_reason = _compute_tracking_health_status(
            has_online_rows=bool(online_7d),
            orders_7d=orders_base_7d,
            cap_rate=cap_rate_val,
            wh_rej_pct=tracking_status.get("webhooks_rejected_pct"),
            wh_recv=int(tracking_status.get("webhooks_received_7d") or 0),
            ss_failed=int(tracking_status.get("ga4_dispatch_failed_7d") or 0),
            pix_health=tracking_status.get("pixel_health_state"),
            ga4_health=tracking_status.get("ga4_health_state"),
            open_tracking_alerts=open_tracking_alerts,
        )
        tracking_status["status"] = new_status
        tracking_status["capture_alert"] = cap_alert
        tracking_status["capture_alert_reason"] = cap_reason
    if tracking_status.get("pixel_purchases_7d") is None:
        try:
            px_res = (
                db.table("tracking_events")
                .select("id", count="exact", head=True)
                .eq("client_id", client_uuid)
                .eq("event_type", "purchase")
                .gte("created_at", f"{start_7d}T00:00:00+00:00")
                .execute()
            )
            if getattr(px_res, "count", None) is not None:
                tracking_status["pixel_purchases_7d"] = int(px_res.count)
        except Exception:
            pass
    if not tracking_status.get("pixel_status") and (tracking_status.get("pixel_purchases_7d") or 0) == 0:
        try:
            last_px = (
                db.table("tracking_events")
                .select("created_at")
                .eq("client_id", client_uuid)
                .order("created_at", desc=True)
                .limit(1)
                .execute()
            ).data or []
            if last_px and last_px[0].get("created_at"):
                last_date = str(last_px[0]["created_at"])[:10]
                if last_date < start_7d:
                    tracking_status["pixel_status"] = "PAUSED"
                    tracking_status["pixel_paused_since"] = last_date
        except Exception:
            pass

    # 4. Internal Action Queue (`internal_action_queue`) ordered by impact
    queue_rows = paginate_query(
        lambda: (
            db.table("internal_action_queue")
            .select("action_key, subject_type, subject_id, state, evidence, created_at")
            .eq("client_id", client_uuid)
            .order("created_at", desc=True)
        ),
        order_by=None,
    )
    memory_rows: list[dict[str, Any]] = []
    try:
        memory_rows = list_memory(db, client_uuid, include_expired=False)
    except Exception:
        memory_rows = []

    rev_rank_by_pid, rev_share_pct_by_pid = _compute_product_revenue_ranking(db, client_uuid, start_date)
    sellable_outside_feed = _load_sellable_outside_feed(db, client_uuid, rev_rank_by_pid, rev_share_pct_by_pid)

    normalized_queue = sort_action_queue(
        apply_client_memory_to_queue(
            [
                _assign_impact_band(
                    normalize_action_queue_item(r, avg_margin_pct=avg_margin_pct),
                    rev_rank_by_pid,
                    rev_share_pct_by_pid,
                )
                for r in queue_rows
            ],
            memory_rows,
            client_id=client_id,
        )
    )
    rank = 0
    for item in normalized_queue:
        if not item.get("memory_suppressed") and item.get("state") in ("PENDING_REVIEW", "APPROVED") and rank < 10:
            rank += 1
            item["priority_of_week"] = True
            item["priority_rank"] = rank
        else:
            item["priority_of_week"] = False
            item["priority_rank"] = None

    grouped_tasks = build_grouped_tasks(
        normalized_queue,
        sellable_outside_feed=sellable_outside_feed,
        account_meta=account_meta,
        executions_by_key=executions_by_key,
        tracking_status=tracking_status,
    )
    band_counts = {
        "HIGH": sum(1 for it in normalized_queue if it.get("impact_band") == "HIGH"),
        "MEDIUM": sum(1 for it in normalized_queue if it.get("impact_band") == "MEDIUM"),
        "LOW": sum(1 for it in normalized_queue if it.get("impact_band") == "LOW"),
    }
    queue_summary = {
        "total": len(normalized_queue),
        "grouped_tasks_count": len(grouped_tasks),
        "pending_review": sum(
            1 for it in normalized_queue if it["state"] == "PENDING_REVIEW" and not it.get("memory_suppressed")
        ),
        "approved": sum(1 for it in normalized_queue if it["state"] == "APPROVED"),
        "done": sum(1 for it in normalized_queue if it["state"] == "DONE"),
        "dismissed": sum(1 for it in normalized_queue if it["state"] == "DISMISSED"),
        "suppressed_count": sum(1 for it in normalized_queue if it.get("memory_suppressed")),
        "client_memory_active_count": len(memory_rows),
        "impact_band_criterion": IMPACT_BAND_CRITERION,
        "impact_band_counts": band_counts,
        "total_pending_impact_brl": round(
            sum(
                float(it["impact_brl"])
                for it in normalized_queue
                if it["state"] in ("PENDING_REVIEW", "APPROVED")
                and not it.get("memory_suppressed")
                and it.get("impact_brl") is not None
            ),
            2,
        ),
    }

    opp_results: list[dict[str, Any]] = []
    try:
        from .opportunity_results import load_client_opportunity_results

        opp_results = load_client_opportunity_results(db, client_uuid)
    except Exception:
        opp_results = []

    return {
        "client_id": client_id,
        "days": n,
        "command_center_enabled": True,
        "economics": economics,
        "revenue_definition_note": REVENUE_DEFINITION_NOTE_V2,
        "mer_scope_note": MER_ONLINE_INCLUDES_PHYSICAL_NOTE if has_pos else None,
        "revenue_and_mer": {
            "online": _summarize_reconciliation_scope(online_rows),
            "total": _summarize_reconciliation_scope(all_rows),
            "has_pos": has_pos,
        },
        "data_health": {
            "overall_status": overall_data_health,
            "counts": health_counts,
            "sources": sources,
        },
        "tracking_status": tracking_status,
        "grouped_tasks": grouped_tasks,
        "opportunity_results": opp_results,
        "action_queue": normalized_queue,
        "action_queue_summary": queue_summary,
    }


def update_action_queue_state(
    client_uuid: str,
    action_key: str,
    state: str,
    *,
    sb=None,
) -> dict[str, Any]:
    """Transition an `internal_action_queue` item's state."""
    norm_state = (state or "").strip().upper()
    if norm_state not in VALID_ACTION_STATES:
        raise ValueError(f"Invalid action queue state: {state!r}")

    db = sb or get_supabase()
    res = (
        db.table("internal_action_queue")
        .update({"state": norm_state})
        .eq("client_id", client_uuid)
        .eq("action_key", action_key)
        .execute()
    )
    if not res.data:
        raise LookupError(f"Action queue item not found: {action_key!r}")
    try:
        from .opportunity_results import record_opportunity_event

        record_opportunity_event(db, client_uuid, action_key, norm_state)
    except Exception:
        pass
    return normalize_action_queue_item(res.data[0])
