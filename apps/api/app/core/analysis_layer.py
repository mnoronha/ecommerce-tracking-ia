"""
Hermes Analysis Layer for canonical H7/H8 reports.

Architecture: ASYNC HERMES HANDOFF.
Core builds a context manifest (metrics, WoW, anomalies, change digest) and
writes it as an analysis-request contract in the CAS store.
Hermes reads the contract, calls its own LLM, and posts structured analysis
back via POST /agency/v1/canonical-reports/{report_id}/analysis.

Core does NOT call any LLM.
Core does NOT depend on ANTHROPIC_API_KEY or OPENAI_API_KEY.
Core does NOT know which model Hermes uses.

Design rules:
- Never makes media writes, platform API calls, or client sends.
- No LLM SDK dependency (no anthropic, no openai imports).
- build_analysis_layer() returns WAITING_FOR_HERMES_ANALYSIS placeholder.
- apply_hermes_analysis() merges Hermes response into the internal format.
- Quality gate is pure logic; no LLM dependency.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)

ANALYSIS_ENGINE_VERSION  = "2"          # bumped: handoff architecture
FLAG_CANONICAL_ANALYSIS  = "CANONICAL_ANALYSIS_ENABLED"

# Recommendations containing any of these phrases (case-insensitive) are blocked.
_GENERIC_PHRASES = frozenset({
    "otimizar campanhas", "melhorar criativos", "acompanhar resultados",
    "monitorar performance", "continuar acompanhando", "analisar dados",
    "melhorar o desempenho", "otimizar anúncios", "melhorar performance",
})


# ── Attribution Cross-Check (Platform Attributed vs. Real Revenue) ───────────

def compute_attribution_comparison(metrics_dict: dict) -> dict:
    """Compare sum of platform-attributed revenue against real business/GA4 revenue.

    Never fabricates zero when a source value is missing/None.
    Classification thresholds:
      - OVER_ATTRIBUTION:  ratio > 1.20  (platforms claim >20% above real revenue)
      - UNDER_ATTRIBUTION: ratio < 0.70  (platforms capture <70% of real revenue)
      - ALIGNED:           0.70 <= ratio <= 1.20
      - UNAVAILABLE:       either platform total or real revenue is absent / <= 0
    """
    def _val(key: str) -> Optional[float]:
        raw = (metrics_dict.get(key) or {}).get("value")
        if raw is None or isinstance(raw, bool):
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    meta_val = _val("meta_conversion_value")
    goog_val = _val("google_purchase_conversion_value")
    platform_parts = [v for v in (meta_val, goog_val) if v is not None]
    platform_total = round(sum(platform_parts), 2) if platform_parts else None

    rev_biz = _val("revenue_business")
    ga4_rev = _val("ga4_revenue")
    if rev_biz is not None and rev_biz > 0:
        real_rev = round(rev_biz, 2)
        real_source = "revenue_business"
    elif ga4_rev is not None and ga4_rev > 0:
        real_rev = round(ga4_rev, 2)
        real_source = "ga4_revenue"
    else:
        real_rev = None
        real_source = None

    if platform_total is None or real_rev is None or real_rev <= 0:
        return {
            "available": False,
            "meta_attributed_revenue": meta_val,
            "google_attributed_revenue": goog_val,
            "platform_attributed_total": platform_total,
            "real_revenue": real_rev,
            "real_revenue_source": real_source,
            "delta_brl": None,
            "delta_pct": None,
            "ratio": None,
            "classification": "UNAVAILABLE",
        }

    delta_brl = round(platform_total - real_rev, 2)
    ratio = round(platform_total / real_rev, 4)
    delta_pct = round((platform_total - real_rev) / real_rev * 100.0, 1)

    if ratio > 1.20:
        classification = "OVER_ATTRIBUTION"
    elif ratio < 0.70:
        classification = "UNDER_ATTRIBUTION"
    else:
        classification = "ALIGNED"

    return {
        "available": True,
        "meta_attributed_revenue": round(meta_val, 2) if meta_val is not None else None,
        "google_attributed_revenue": round(goog_val, 2) if goog_val is not None else None,
        "platform_attributed_total": platform_total,
        "real_revenue": real_rev,
        "real_revenue_source": real_source,
        "delta_brl": delta_brl,
        "delta_pct": delta_pct,
        "ratio": ratio,
        "classification": classification,
    }


# ── Anomaly Detection ─────────────────────────────────────────────────────────

def detect_anomalies(metrics_dict: dict, channels: dict) -> list[dict]:
    """Pure logic anomaly detection — no Claude, no network.

    Returns list of dicts with type / severity / description / implication.
    """
    anomalies: list[dict] = []

    def _val(key: str) -> Optional[float]:
        return (metrics_dict.get(key) or {}).get("value")

    ga4_sessions  = _val("ga4_sessions")
    ga4_purchases = _val("ga4_purchases")
    g_total       = _val("google_conversions")
    g_purchase    = _val("google_purchase_conversions")
    rev_biz       = _val("revenue_business")
    ga4_rev       = _val("ga4_revenue")
    cpa_blended   = _val("cpa_google")
    cpa_ecom      = _val("google_cpa_ecommerce")
    orders        = _val("orders_count")

    # GA4 conversion rate anomaly
    if ga4_sessions and ga4_purchases and ga4_sessions > 0:
        cvr = ga4_purchases / ga4_sessions
        if cvr < 0.0005:
            anomalies.append({
                "type": "GA4_LOW_CVR",
                "severity": "HIGH",
                "description": (
                    f"GA4 CVR {cvr * 100:.4f}% "
                    f"({ga4_sessions:,.0f} sessões / {ga4_purchases:,.0f} compras)"
                ),
                "implication": (
                    "CVR muito abaixo de 1–3% esperado para e-commerce. "
                    "Investigar bot traffic, sessões duplicadas ou misconfiguration GA4 "
                    "antes de usar sessões como denominador de qualquer taxa."
                ),
            })

    # Google purchase vs non-purchase gap
    if g_total is not None and g_purchase is not None and g_purchase >= 0:
        non_purchase = g_total - g_purchase
        ratio = non_purchase / g_purchase if g_purchase > 0 else float("inf")
        if ratio > 5:
            anomalies.append({
                "type": "GOOGLE_NON_PURCHASE_MAJORITY",
                "severity": "HIGH",
                "description": (
                    f"Google: {non_purchase:.1f} conversões não-compra vs "
                    f"{g_purchase:.1f} purchase (ratio {ratio:.1f}x)"
                ),
                "implication": (
                    "CPA blended (cpa_google) inflado por micro-conversões de baixo valor. "
                    "Usar CPA ecommerce e purchase conversions como KPIs primários."
                ),
            })
        elif ratio > 2:
            anomalies.append({
                "type": "GOOGLE_HIGH_NON_PURCHASE_RATIO",
                "severity": "MEDIUM",
                "description": (
                    f"Google: {non_purchase:.1f} non-purchase vs {g_purchase:.1f} purchase "
                    f"(ratio {ratio:.1f}x)"
                ),
                "implication": (
                    "CPA blended subestima custo por venda. "
                    "Diferenciar CPA blended de CPA ecommerce nos relatórios."
                ),
            })

    # Business truth vs GA4 revenue gap
    if rev_biz and ga4_rev and rev_biz > 0:
        gap_pct = abs(rev_biz - ga4_rev) / rev_biz * 100
        if gap_pct > 30:
            anomalies.append({
                "type": "GA4_BUSINESS_REVENUE_GAP",
                "severity": "HIGH",
                "description": (
                    f"GA4 R${ga4_rev:,.2f} vs business truth R${rev_biz:,.2f} "
                    f"(gap {gap_pct:.1f}%)"
                ),
                "implication": (
                    "GA4 underreports significativamente. Usar business truth como referência. "
                    "Causas prováveis: pedidos por canais alternativos (WhatsApp, offline), "
                    "janela de atribuição ou tracking gap."
                ),
            })
        elif gap_pct > 15:
            anomalies.append({
                "type": "GA4_BUSINESS_REVENUE_GAP_MEDIUM",
                "severity": "MEDIUM",
                "description": (
                    f"GA4 R${ga4_rev:,.2f} vs business truth R${rev_biz:,.2f} "
                    f"(gap {gap_pct:.1f}%)"
                ),
                "implication": "Divergência acima do típico. Monitorar tendência.",
            })

    # CPA blended vs ecommerce divergence
    if cpa_blended and cpa_ecom and cpa_blended > 0:
        ratio = cpa_ecom / cpa_blended
        if ratio > 4:
            anomalies.append({
                "type": "CPA_BLENDED_VS_ECOMMERCE_DIVERGENCE",
                "severity": "HIGH",
                "description": (
                    f"CPA blended R${cpa_blended:.2f} vs CPA ecommerce R${cpa_ecom:.2f} "
                    f"(ratio {ratio:.1f}x)"
                ),
                "implication": (
                    "CPA blended não representa custo por venda. "
                    "Usar exclusivamente CPA ecommerce para decisões de bid e budget."
                ),
            })

    # Orders vs GA4 purchases gap
    if orders and ga4_purchases and orders > 0:
        gap_pct = abs(orders - ga4_purchases) / orders * 100
        if gap_pct > 30:
            anomalies.append({
                "type": "ORDERS_GA4_PURCHASES_GAP",
                "severity": "MEDIUM",
                "description": (
                    f"Business orders {orders:,.0f} vs GA4 purchases {ga4_purchases:,.0f} "
                    f"(gap {gap_pct:.1f}%)"
                ),
                "implication": (
                    "GA4 não captura todos os pedidos. "
                    "Pedidos por WhatsApp, telefone ou canais offline provavelmente excluídos."
                ),
            })

    # Platform attributed revenue (Meta + Google) vs Real revenue (Business / GA4)
    attrib = compute_attribution_comparison(metrics_dict)
    if attrib.get("available"):
        cls = attrib["classification"]
        ratio = attrib["ratio"]
        delta_pct = attrib["delta_pct"]
        plat_total = attrib["platform_attributed_total"]
        real_rev = attrib["real_revenue"]
        src_label = "receita real da loja" if attrib["real_revenue_source"] == "revenue_business" else "receita GA4"
        parts_desc = []
        if attrib["meta_attributed_revenue"] is not None:
            parts_desc.append(f"Meta R${attrib['meta_attributed_revenue']:,.2f}")
        if attrib["google_attributed_revenue"] is not None:
            parts_desc.append(f"Google R${attrib['google_attributed_revenue']:,.2f}")
        breakdown = " + ".join(parts_desc)

        if cls == "OVER_ATTRIBUTION":
            anomalies.append({
                "type": "PLATFORM_OVER_ATTRIBUTION",
                "severity": "HIGH" if ratio > 1.50 else "MEDIUM",
                "description": (
                    f"Soma atribuída pelas plataformas ({breakdown} = R${plat_total:,.2f}) "
                    f"supera a {src_label} (R${real_rev:,.2f}) em +{delta_pct:.1f}% ({ratio:.2f}x)"
                ),
                "implication": (
                    "Cenário de over-attribution (sobreposição de janelas clique/visualização entre "
                    "Meta e Google). Não somar ROAS de plataforma como receita incremental; usar "
                    "receita real e MER como referência primária de alocação."
                ),
            })
        elif cls == "UNDER_ATTRIBUTION":
            anomalies.append({
                "type": "PLATFORM_UNDER_ATTRIBUTION",
                "severity": "HIGH" if ratio < 0.40 else "MEDIUM",
                "description": (
                    f"Soma atribuída pelas plataformas ({breakdown} = R${plat_total:,.2f}) "
                    f"captura apenas {ratio * 100:.1f}% da {src_label} (R${real_rev:,.2f}, {delta_pct:.1f}%)"
                ),
                "implication": (
                    "Cenário de under-attribution (perda de sinal de conversão, restrições de cookies/iOS "
                    "ou alta participação orgânica/direta/assistida). Auditar CAPI, Enhanced Conversions "
                    "e correspondência de pedidos para fortalecer o sinal dos algoritmos."
                ),
            })

    return anomalies


# ── WoW / MoM Comparison ──────────────────────────────────────────────────────

_WOW_KEYS = (
    "meta_spend", "meta_conversions", "meta_conversion_value", "roas_meta", "cpa_meta",
    "google_spend", "google_purchase_conversions", "google_purchase_conversion_value",
    "google_roas_ecommerce", "google_cpa_ecommerce",
    "total_spend", "revenue_business", "orders_count", "mer",
)

_DEGRADED_PREV_HEALTH = frozenset({
    "PARTIAL", "ERROR", "PERMISSION_DENIED", "MISSING", "ACCESS_MISSING", "STALE", "NO_DATA",
})

_METRIC_TO_HEALTH_DOMAIN = {
    "revenue_business": "business",
    "orders_count": "business",
    "meta_spend": "meta_ads",
    "meta_conversions": "meta_ads",
    "meta_conversion_value": "meta_ads",
    "roas_meta": "meta_ads",
    "cpa_meta": "meta_ads",
    "google_spend": "google_ads",
    "google_purchase_conversions": "google_ads",
    "google_purchase_conversion_value": "google_ads",
    "google_roas_ecommerce": "google_ads",
    "google_cpa_ecommerce": "google_ads",
    "total_spend": "total_spend",
    "mer": "business",
}


def _is_full_calendar_month_span(period_start_raw, period_end_raw) -> tuple[bool, Optional[str]]:
    """Verify [period_start, period_end] spans day 1 through last calendar day of the same month."""
    if not period_start_raw or not period_end_raw:
        return True, None
    try:
        from calendar import monthrange
        from datetime import date as _date
        ps = _date.fromisoformat(str(period_start_raw)[:10])
        pe = _date.fromisoformat(str(period_end_raw)[:10])
    except (TypeError, ValueError):
        return False, "INVALID_PREVIOUS_PERIOD_DATES"
    last_day = monthrange(ps.year, ps.month)[1]
    if ps.day != 1 or pe.year != ps.year or pe.month != ps.month or pe.day != last_day:
        return False, "PARTIAL_MONTH_SPAN"
    return True, None


def build_wow(
    current_metrics: dict,
    prev_snapshot: Optional[dict],
    *,
    period_type: str = "weekly",
) -> dict:
    """Build WoW/MoM comparison dict. Pure logic, no network.

    For monthly (H8) comparisons, blocks MoM deltas whenever the previous month's
    snapshot has incomplete day coverage (e.g. partial onboarding window) or does
    not span a full calendar month — preventing distorted percentage badges.
    """
    if not prev_snapshot:
        return {"available": False, "note": "Snapshot do período anterior não encontrado"}

    mom_cov = prev_snapshot.get("mom_coverage")
    if isinstance(mom_cov, dict) and mom_cov.get("complete") is False:
        return {
            "available": False,
            "mom_blocked_reason": mom_cov.get("reason") or "INCOMPLETE_PREVIOUS_PERIOD",
            "mom_coverage": mom_cov,
            "note": "Comparativo MoM omitido: mês anterior com cobertura parcial de dias.",
        }

    if period_type == "monthly":
        span_ok, span_reason = _is_full_calendar_month_span(
            prev_snapshot.get("period_start"),
            prev_snapshot.get("period_end"),
        )
        if not span_ok:
            return {
                "available": False,
                "mom_blocked_reason": span_reason or "PARTIAL_MONTH_SPAN",
                "note": "Comparativo MoM omitido: snapshot do mês anterior não cobre o mês completo.",
            }

    prev_raw = prev_snapshot.get("metrics") or []
    if isinstance(prev_raw, dict):
        prev_raw = list(prev_raw.values())
    prev_dict = {
        m["metric_key"]: m
        for m in prev_raw
        if isinstance(m, dict) and "metric_key" in m
    }
    prev_health = prev_snapshot.get("health") if isinstance(prev_snapshot.get("health"), dict) else {}

    deltas: dict = {}
    for k in _WOW_KEYS:
        domain = _METRIC_TO_HEALTH_DOMAIN.get(k)
        if domain and str(prev_health.get(domain) or "").upper() in _DEGRADED_PREV_HEALTH:
            continue
        curr_v = (current_metrics.get(k) or {}).get("value")
        prev_v = (prev_dict.get(k) or {}).get("value")
        if curr_v is not None and prev_v is not None and prev_v != 0:
            delta_pct = (curr_v - prev_v) / abs(prev_v) * 100
            deltas[k] = {
                "current":    curr_v,
                "previous":   prev_v,
                "delta_pct":  round(delta_pct, 1),
                "direction":  "up" if delta_pct > 0 else "down",
            }

    out: dict = {"available": True, "deltas": deltas}
    if isinstance(mom_cov, dict):
        out["mom_coverage"] = mom_cov
    return out


# ── Prompt Builder ────────────────────────────────────────────────────────────

def _build_prompt(
    client_id: str,
    period_start: str,
    period_end: str,
    metrics_dict: dict,
    channels: dict,
    business_truth: str,
    change_summary: dict,
    anomalies: list[dict],
    wow: dict,
    context: Optional[dict] = None,
    period_type: str = "weekly",
) -> str:
    """Build the Hermes analysis prompt (weekly or monthly)."""
    is_monthly   = period_type == "monthly"
    period_label = "mês"    if is_monthly else "semana"
    period_adj   = "mensal" if is_monthly else "semanal"
    comp_label   = "mês anterior"    if is_monthly else "semana anterior"
    comp_tag     = "MoM"             if is_monthly else "WoW"

    def _val(key: str) -> Optional[float]:
        return (metrics_dict.get(key) or {}).get("value")

    def _fmt(v: Optional[float], unit: str = "", precision: int = 2) -> str:
        if v is None:
            return "indisponível"
        if unit == "BRL":
            return f"R${v:,.{precision}f}"
        if unit == "x":
            return f"{v:.{precision}f}x"
        return f"{v:,.{precision}f}"

    def _wow_tag(key: str) -> str:
        if not wow.get("available"):
            return ""
        d = wow.get("deltas", {}).get(key)
        if not d:
            return ""
        arrow = "▲" if d["direction"] == "up" else "▼"
        return f" [{arrow}{abs(d['delta_pct']):.1f}% vs {comp_label}]"

    # Change digest section
    change_lines: list[str] = []
    for platform, cs in change_summary.items():
        if not isinstance(cs, dict):
            continue
        status = cs.get("change_context_status", "UNKNOWN")
        count = cs.get("total_changes_in_log") if status != "UNKNOWN" else None
        if status != "READY":
            change_lines.append(f"  [{platform.upper()}] Cobertura {status}. Eventos observados no Core: {count if count is not None else 'indisponível'}.")
        if cs.get("error"):
            continue
        for chg in (cs.get("main_changes") or [])[:5]:
            change_lines.append(f"  [{platform.upper()}] {chg}")
        for b in (cs.get("budget_changes") or []):
            entity = b.get("entity") or ""
            before = b.get("before_display") or "—"
            after  = b.get("after_display")  or "—"
            change_lines.append(f"  [{platform.upper()}] Budget '{entity}': {before} → {after}")
    change_text = (
        "\n".join(change_lines)
        if change_lines
        else "  Sem evidência de mudanças disponível no handoff."
    )

    # Anomaly section
    anomaly_lines = [
        f"  [{a['severity']}] {a['type']}: {a['description']} — {a['implication']}"
        for a in anomalies
    ]
    anomaly_text = "\n".join(anomaly_lines) if anomaly_lines else "  Nenhuma anomalia detectada."

    # Operational context section
    ctx_lines: list[str] = []
    if context:
        targets = context.get("targets") or {}
        key_tgts = [(k, v) for k, v in targets.items()
                    if k in ("revenue_business", "mer", "total_spend")]
        if key_tgts:
            ts = [f"{k}: {v.get('target')} {v.get('unit','')}" for k, v in key_tgts]
            ctx_lines.append(f"  Metas: {', '.join(ts)}")

        alerts = context.get("active_alerts") or []
        if alerts:
            high_c = sum(1 for a in alerts if (a.get("severity") or "").lower() == "high")
            ctx_lines.append(f"  Alertas ativos: {len(alerts)} ({high_c} HIGH)")
            for a in alerts[:3]:
                ctx_lines.append(f"  [{(a.get('severity') or '?').upper()}] {a.get('title','')}")

        executed = context.get("executed_actions") or []
        if executed:
            ctx_lines.append(f"  Acoes executadas no periodo: {len(executed)}")
            for ea in executed[:4]:
                ctx_lines.append(f"  - {ea.get('action_type','')}: {(ea.get('description') or '')[:120]}")

        open_recs = context.get("open_recommendations") or []
        if open_recs:
            ctx_lines.append(f"  Recomendacoes abertas nao executadas: {len(open_recs)}")

    context_text = "\n".join(ctx_lines) if ctx_lines else "  Sem contexto operacional adicional disponivel."

    # Manual media changes logged by Noro strategists (strategic agency actions)
    manual_changes = (context or {}).get("manual_changes") or []
    manual_lines: list[str] = []
    for mc in manual_changes[:12]:
        if not isinstance(mc, dict):
            continue
        dt_str = str(mc.get("occurred_at") or mc.get("changed_at") or mc.get("created_at") or "")[:10]
        ch_str = str(mc.get("channel") or "midia").upper()
        ctype = str(mc.get("change_type") or "ajuste_estrategico")
        entity = str(mc.get("entity_name_at_time") or mc.get("entity_name") or "").strip()
        reason = str(mc.get("reason") or mc.get("description") or "").strip()
        prefix = f"[{dt_str}] " if dt_str else ""
        entity_part = f" em '{entity}'" if entity else ""
        manual_lines.append(f"  - {prefix}[{ch_str}] {ctype}{entity_part}: {reason}")
    manual_changes_text = (
        "\n".join(manual_lines)
        if manual_lines
        else "  Nenhuma alteracao manual registrada pela equipe no periodo."
    )

    # Campaign performance summary for concrete, campaign-grounded recommendations
    camp_perf = (context or {}).get("campaign_performance") or {}
    camp_lines: list[str] = []
    for plat, plat_label in (("google", "Google Ads"), ("meta", "Meta Ads")):
        env = camp_perf.get(plat)
        if not isinstance(env, dict):
            continue
        rows = [r for r in (env.get("rows") or []) if isinstance(r, dict) and float(r.get("spend") or 0) > 0]
        if not rows:
            continue
        rows.sort(key=lambda r: float(r.get("spend") or 0), reverse=True)
        camp_lines.append(f"  {plat_label} (top campanhas por investimento):")
        for r in rows[:8]:
            cname = r.get("campaign_name") or r.get("name") or r.get("campaign_id")
            cid = r.get("campaign_id") or ""
            status = r.get("status") or ""
            sp = _fmt(r.get("spend"), "BRL")
            purch = r.get("purchases") if plat == "meta" else r.get("purchase_conversions")
            roas = r.get("roas") if plat == "meta" else r.get("ecommerce_roas")
            cpa = r.get("cpa") if plat == "meta" else r.get("ecommerce_cpa")
            vol_tag = " [volume suficiente para escala]" if r.get("volume_sufficient") else ""
            delivery_bits: list[str] = []
            if r.get("impressions") is not None:
                delivery_bits.append(f"impr={int(r['impressions']):,}")
            if r.get("clicks") is not None:
                delivery_bits.append(f"cliques={int(r['clicks']):,}")
            if r.get("ctr") is not None:
                delivery_bits.append(f"CTR={float(r['ctr']):.2f}%")
            if r.get("cpc") is not None:
                delivery_bits.append(f"CPC={_fmt(r['cpc'], 'BRL')}")
            if r.get("cpm") is not None:
                delivery_bits.append(f"CPM={_fmt(r['cpm'], 'BRL')}")
            if plat == "meta" and r.get("frequency") is not None:
                delivery_bits.append(f"freq={float(r['frequency']):.2f}")
            delivery_str = f", {', '.join(delivery_bits)}" if delivery_bits else ""
            camp_lines.append(
                f"    - {cname} (id={cid}, status={status}): spend={sp}, compras={_fmt(purch)}, "
                f"receita_atrib={_fmt(r.get('purchase_value'), 'BRL')}, "
                f"ROAS={_fmt(roas, 'x')}, CPA={_fmt(cpa, 'BRL')}{delivery_str}{vol_tag}"
            )
    campaign_text = (
        "\n".join(camp_lines)
        if camp_lines
        else "  Sem detalhamento de campanhas disponivel neste periodo."
    )

    attrib_cmp = compute_attribution_comparison(metrics_dict)
    if attrib_cmp.get("available"):
        attrib_text = (
            f"  Meta atribuido:    {_fmt(attrib_cmp['meta_attributed_revenue'], 'BRL')}\n"
            f"  Google atribuido:  {_fmt(attrib_cmp['google_attributed_revenue'], 'BRL')}\n"
            f"  Soma plataformas:  {_fmt(attrib_cmp['platform_attributed_total'], 'BRL')}\n"
            f"  Receita real ({attrib_cmp['real_revenue_source']}): {_fmt(attrib_cmp['real_revenue'], 'BRL')}\n"
            f"  Diferenca:         {_fmt(attrib_cmp['delta_brl'], 'BRL')} ({attrib_cmp['delta_pct']:+.1f}%, ratio {attrib_cmp['ratio']:.2f}x) -> {attrib_cmp['classification']}"
        )
    else:
        attrib_text = "  Indisponivel (receita real ou atribuicao de plataforma ausente)."

    has_google = "google" in channels
    has_meta   = "meta"   in channels

    # Monthly adds a business_result section to the output schema
    monthly_schema_extra = ""
    if is_monthly:
        monthly_schema_extra = """
  "business_result": {
    "vs_previous_period": "performance vs mes anterior com dados especificos",
    "target_achievement": "atingimento de metas mensais (receita, MER, etc.)",
    "key_drivers": ["principal driver de resultado com dado", "segundo driver"]
  },"""

    return f"""Voce e Hermes, estrategista senior de performance e growth da NoroLabs.
Gere a analise executiva {period_adj} de performance de midia digital voltada ao CLIENTE FINAL (diretoria e decisores de negocio).
Adote tom executivo, consultivo, objetivo e orientado a oportunidades — como uma agencia parceira apresentando resultados reais, decisoes estrategicas executadas e o plano pratico do proximo ciclo.

DADOS DO PERIODO ({period_label}):
  Cliente: {client_id}
  Periodo: {period_start} a {period_end} ({period_label} fechado)
  Fonte de negocio: {business_truth}

METRICAS META ADS:{"" if has_meta else " [Meta nao contratado]"}
  Spend:             {_fmt(_val("meta_spend"), "BRL")}{_wow_tag("meta_spend")}
  Conversoes:        {_fmt(_val("meta_conversions"))}{_wow_tag("meta_conversions")}
  Valor convertido:  {_fmt(_val("meta_conversion_value"), "BRL")}{_wow_tag("meta_conversion_value")}
  ROAS:              {_fmt(_val("roas_meta"), "x")}{_wow_tag("roas_meta")}
  CPA:               {_fmt(_val("cpa_meta"), "BRL")}{_wow_tag("cpa_meta")}

METRICAS GOOGLE ADS:{"" if has_google else " [Google nao contratado]"}
  Spend:              {_fmt(_val("google_spend"), "BRL")}{_wow_tag("google_spend")}
  Conversoes totais:  {_fmt(_val("google_conversions"))}
  Purchase conv.:     {_fmt(_val("google_purchase_conversions"))}{_wow_tag("google_purchase_conversions")}
  Purchase value:     {_fmt(_val("google_purchase_conversion_value"), "BRL")}{_wow_tag("google_purchase_conversion_value")}
  ROAS ecommerce:     {_fmt(_val("google_roas_ecommerce"), "x")}{_wow_tag("google_roas_ecommerce")}
  CPA ecommerce:      {_fmt(_val("google_cpa_ecommerce"), "BRL")}{_wow_tag("google_cpa_ecommerce")}

NEGOCIO:
  Receita business:  {_fmt(_val("revenue_business"), "BRL")}{_wow_tag("revenue_business")}
  Pedidos:           {_fmt(_val("orders_count"))}{_wow_tag("orders_count")}
  MER:               {_fmt(_val("mer"), "x")}{_wow_tag("mer")}
  Spend total:       {_fmt(_val("total_spend"), "BRL")}{_wow_tag("total_spend")}
  GA4 sessoes:       {_fmt(_val("ga4_sessions"))}{_wow_tag("ga4_sessions")}
  GA4 compras:       {_fmt(_val("ga4_purchases"))}{_wow_tag("ga4_purchases")}
  GA4 receita:       {_fmt(_val("ga4_revenue"), "BRL")}{_wow_tag("ga4_revenue")}

CRUZAMENTO DE ATRIBUICAO (MIDIA VS. RECEITA REAL):
{attrib_text}

DESEMPENHO DE CAMPANHAS NO PERIODO:
{campaign_text}

COMPARACAO {comp_tag} (vs {comp_label}):
  {"Disponivel — tags [A/V X%] indicadas nas metricas acima" if wow.get("available") else "Indisponivel — snapshot do periodo anterior nao encontrado"}

ALTERACOES MANUAIS DE MIDIA (DECISOES ESTRATEGICAS DA NORO):
{manual_changes_text}

MUDANCAS DETECTADAS NA PLATAFORMA (Change Digest):
{change_text}

ANOMALIAS DETECTADAS AUTOMATICAMENTE:
{anomaly_text}

CONTEXTO OPERACIONAL:
{context_text}

REGRAS OBRIGATORIAS:
1. A receita real da loja/negocio e a referencia principal de resultado, acima da atribuicao isolada de plataforma.
2. Nunca use conversoes blended Google como KPI principal se purchase separado estiver disponivel.
3. Inclua comparacao {comp_tag} quando tags [A/V X%] estiverem presentes.
4. Nunca afirme causalidade direta de mudancas sem evidencia conclusiva; descreva como associacao temporal observada ou hipotese em validacao.
5. Recomendacoes PROIBIDAS (causam rejeicao): "otimizar campanhas", "melhorar criativos",
   "acompanhar resultados", "monitorar performance". Cada acao deve ser concreta, nomear campanhas/alavancas reais e ser executavel.
6. Diagnosis: MINIMO 3 sinais. Formato: OBSERVATION -> DIAGNOSIS -> RECOMMENDED ACTION.
7. Recommendations: MINIMO 2, MAXIMO 5. Cada uma com evidencia real + acao especifica e pratica.
8. Se campo for indisponivel, mencione com naturalidade. Nunca invente dados.
9. Se alertas ativos: enderece em diagnosis ou recommendations em linguagem executiva.
10. ALTERACOES MANUAIS DE MIDIA DA NORO: Sempre que houver registros em "ALTERACOES MANUAIS DE MIDIA", incorpore-os explicitamente em `change_digest_section` e em `actions.executed_actions` como decisoes estrategicas conduzidas pela Noro no periodo, explicando o racional e os proximos passos (use `context:manual_media_changes` em `evidence_refs` quando aplicavel).
11. SEPARACAO ESTRITA: COMUNICACAO EXTERNA (CLIENT_SAFE) vs. INTELIGENCIA INTERNA DA AGENCIA (INTERNAL_ONLY):
    - Todos os campos voltados ao cliente (`executive_summary`, `google_analysis`, `meta_analysis`, `diagnosis`, `recommendations`, `priorities_next_week` / `priorities`, `change_digest_section`) sao ESTRITAMENTE `CLIENT_SAFE` e devem seguir postura consultiva, construtiva e executiva:
      (a) NUNCA expor erros tecnicos internos, falhas de pipeline, expiracao de token, `PERMISSION_DENIED`, `token_refresh_failed`, `SOURCE_ERROR`, `snapshot`, `pipeline`, `NOT_CONTRACTED`, `adapter_missing`, `RENDER_ERROR` ou lacunas internas de coleta ao cliente;
      (b) NUNCA expor falhas criticas graves de conta, perda de acesso ou quebra de rastreamento/pixel de forma alarmista que comprometa o relacionamento com o cliente — registre TODOS esses achados criticos, riscos de relacionamento, falhas de integracao/token/pixel ou alertas internos EXCLUSIVAMENTE em `internal_agency_notes` (`INTERNAL_ONLY`, visivel apenas ao gestor da Noro IA) e, no texto do cliente, enquadre apenas acoes construtivas de otimizacao ou calibragem em curso quando aplicavel;
      (c) NUNCA use linguagem alarmista, defensiva ou de auditoria interna (ex.: "deterioracao de eficiencia", "maior investimento com menor receita atribuida", "volume_sufficient=false", "MISSING_DOCUMENTED_VOLUME_RULE", "ausente_DOCUMENTED_VOLUME_RULE", "PROVISIONAL", "OBSERVED_ONLY", "NOT_VERIFIED", "NOT_APPLICABLE", "SMALL_SAMPLE", "Business Truth", "canonico", "Core KPIs").
    - Quando a receita do negocio cresceu ou o MER geral estiver saudavel (ex.: receita positiva e MER forte), destaque a solidez do crescimento do negocio no resumo executivo e trate diferencas na atribuicao de plataforma como oportunidade construtiva de calibracao, nunca como crise.
    - Foque `key_risk` (Ponto de Atencao) e `recommendations` / `priorities` (Plano do Proximo Periodo) em oportunidades concretas e praticas sustentadas pelos dados das campanhas:
      * escalar verba nas campanhas de maior ROAS com volume suficiente (citando nome e ROAS reais);
      * realocar orcamento de campanhas pausadas ou de menor retorno para os principais vetores de receita;
      * refinar distribuicao de orcamento por dia da semana (dias uteis vs. fim de semana) quando relevante;
      * alinhar/unificar a mensuracao entre plataforma de midia, GA4 e e-commerce para ampliar o sinal de conversao.

FORMATO DE SAIDA — JSON ESTRITO (sem texto antes ou depois do JSON):
{{{monthly_schema_extra}
  "executive_summary": {{
    "bullets": ["bullet1 com numero especifico (CLIENT_SAFE)", "bullet2", "bullet3", "bullet4"],
    "key_win": "principal resultado positivo com dado (CLIENT_SAFE)",
    "key_risk": "principal oportunidade ou ponto de atencao construtivo com dado (CLIENT_SAFE)"
  }},
  "google_analysis": {{
    "spend_context": "analise do spend com {comp_tag} quando disponivel (CLIENT_SAFE)",
    "efficiency_assessment": "avaliacao de ROAS ecommerce e CPA ecommerce com interpretacao (CLIENT_SAFE)",
    "conversion_structure": "breakdown purchase vs non-purchase com implicacao para decisao (CLIENT_SAFE)",
    "observations": ["obs especifica 1 com dado (CLIENT_SAFE)", "obs 2", "obs 3"]
  }},
  "meta_analysis": {{
    "spend_context": "analise do spend Meta com {comp_tag} (CLIENT_SAFE)",
    "efficiency_assessment": "avaliacao de ROAS e CPA com interpretacao (CLIENT_SAFE)",
    "audience_context": "prospeccao vs remarketing quando aplicavel a estrutura do cliente (CLIENT_SAFE)",
    "change_digest_integration": "mudancas relevantes do periodo e impacto potencial observado (CLIENT_SAFE)",
    "observations": ["obs especifica 1 com dado (CLIENT_SAFE)", "obs 2", "obs 3"]
  }},
  "diagnosis": [
    {{
      "observation": "dado especifico observado (CLIENT_SAFE)",
      "diagnosis": "interpretacao e causa provavel (CLIENT_SAFE)",
      "recommended_action": "acao concreta e executavel (CLIENT_SAFE)",
      "impact": "high|medium|low",
      "confidence": "HIGH|MEDIUM|LOW"
    }}
  ],
  "recommendations": [
    {{
      "problem_or_opportunity": "problema ou oportunidade com dado especifico (CLIENT_SAFE)",
      "evidence": "metrica ou evento que suporta (CLIENT_SAFE)",
      "action": "acao concreta com detalhe suficiente para execucao imediata (CLIENT_SAFE)",
      "priority": "P0|P1|P2",
      "expected_effect": "efeito esperado com estimativa quando possivel (CLIENT_SAFE)",
      "risk": "risco ou contra-indicacao (CLIENT_SAFE)",
      "confidence": "HIGH|MEDIUM|LOW"
    }}
  ],
  "change_digest_section": {{
    "main_changes_narrative": "narrativa PT-BR das principais mudancas com datas (CLIENT_SAFE)",
    "temporal_associations": ["mudanca X em DD/MM: metrica Y mudou Z (associacao temporal; causalidade nao comprovada)"],
    "pending_monitoring": ["o que observar nos proximos {period_label}s"]
  }},
  "priorities_next_week": [
    {{
      "action": "acao prioritaria especifica (CLIENT_SAFE)",
      "owner": "quem executa",
      "deadline_suggestion": "sugestao de prazo",
      "rationale": "por que este {period_label} (CLIENT_SAFE)"
    }}
  ],
  "analysis_notes": "limitacoes ou ressalvas metodologicas gerais (sem erros internos de infraestrutura)",
  "internal_agency_notes": [
    {{
      "severity": "CRITICAL|HIGH|MEDIUM",
      "category": "integration|tracking|account_risk|relationship|data_quality|other",
      "title": "titulo curto do achado interno (INTERNAL_ONLY — NUNCA enviado ao cliente)",
      "detail": "detalhamento tecnico/comercial para o gestor da Noro IA (ex.: erro de token, falha de pixel, risco de churn, anomalia grave)",
      "recommended_internal_action": "acao interna recomendada para a equipe Noro antes de aprovar/enviar o relatorio"
    }}
  ]
}}"""


# ── Handoff Helpers ───────────────────────────────────────────────────────────

def _facts_to_dict(facts: list) -> dict:
    """Convert facts list back to metrics_dict format."""
    return {
        f["metric_key"]: f
        for f in facts
        if isinstance(f, dict) and "metric_key" in f
    }


def _required_sections(period_type: str) -> list[str]:
    base = [
        "executive_summary",
        "channel_analysis",
        "diagnosis",
        "recommendations",
        "priorities",
        "limitations",
    ]
    if period_type == "monthly":
        base += ["monthly_comparison", "trends", "next_month_priorities"]
    return base


def build_hermes_handoff_from_artifact(
    analysis_request_id: str,
    report_id: str,
    report_version: int,
    artifact: dict,
    period_type: str = "weekly",
    context: Optional[dict] = None,
) -> dict:
    """
    Build the Hermes handoff contract from an already-built canonical artifact.

    Called after generate() so the artifact is already in the CAS.
    The handoff is stored separately — the artifact hash is stable and unchanged.
    """
    content        = artifact.get("content") or {}
    facts          = content.get("facts") or []
    metrics_dict   = _facts_to_dict(facts)
    channels       = content.get("channels") or {}
    business_truth = content.get("business_truth") or ""
    change_summary = content.get("change_summary") or {}
    limitations    = content.get("limitations") or []
    base_analysis  = content.get("analysis_layer") or {}
    anomalies      = base_analysis.get("anomalies_detected") or []
    wow            = base_analysis.get("wow_comparison") or {}
    manual_changes = (
        (context or {}).get("manual_changes")
        or content.get("manual_media_changes")
        or []
    )
    campaign_performance = content.get("campaign_performance") or {}
    prompt_context = {
        **(context or {}),
        "manual_changes": manual_changes,
        "campaign_performance": campaign_performance,
    }

    prompt = _build_prompt(
        client_id      = artifact.get("client_id", ""),
        period_start   = artifact.get("period_start", ""),
        period_end     = artifact.get("period_end", ""),
        metrics_dict   = metrics_dict,
        channels       = channels,
        business_truth = business_truth,
        change_summary = change_summary,
        anomalies      = anomalies,
        wow            = wow,
        context        = prompt_context,
        period_type    = period_type,
    )

    cid = artifact.get("client_id") or ""
    ps_val = artifact.get("period_start") or ""
    pe_val = artifact.get("period_end") or ""
    cb_qs = f"?period_start={ps_val}&period_end={pe_val}" if (ps_val and pe_val) else ""

    return {
        "schema_version":              "hermes-analysis-request-v1",
        "analysis_request_id":         analysis_request_id,
        "report_id":                   report_id,
        "report_version":              report_version,
        "artifact_hash":               artifact.get("artifact_hash"),
        "source_snapshot_id":          content.get("source_snapshot_id"),
        "recommended_model_tier":      "strategic",
        "client_id":                   artifact.get("client_id"),
        "report_type":                 artifact.get("report_type", period_type),
        "period_start":                artifact.get("period_start"),
        "period_end":                  artifact.get("period_end"),
        "context_bundle_endpoint":     f"/agency/v1/clients/{cid}/context-bundle{cb_qs}" if cid else None,
        "requested_at":                datetime.now(timezone.utc).isoformat(),
        "status":                      "PENDING",
        "context_manifest": {
            "metrics":        metrics_dict,
            "channels":       channels,
            "business_truth": business_truth,
            "change_summary": change_summary,
            "manual_media_changes": manual_changes,
            "change_context_status": (
                "COMPLETE" if change_summary and all(
                    item.get("change_context_status") == "COMPLETE" for item in change_summary.values()
                ) else "PARTIAL" if any(
                    item.get("change_context_status") in {"READY", "PARTIAL", "COMPLETE"} for item in change_summary.values()
                ) else "UNKNOWN"
            ),
            "change_window": next(
                (item["change_window"] for item in change_summary.values() if item.get("change_window")), None
            ),
            "platform_counts": {
                platform: {
                    "raw": item.get("total_changes_in_log") if item.get("change_context_status") else None,
                    "relevant": item.get("relevant_changes") if item.get("change_context_status") else None,
                    "status": item.get("change_context_status", "UNKNOWN"),
                }
                for platform, item in change_summary.items()
            },
            "limitations":    limitations,
            "anomalies":      anomalies,
            "attribution_comparison": compute_attribution_comparison(metrics_dict),
            "wow_comparison": wow,
            "facts":          facts,
            "observations":   content.get("observations") or [],
            "campaign_performance": content.get("campaign_performance") or {},
            "source_snapshot_id": content.get("source_snapshot_id"),
            "measurement_confidence": content.get("measurement_confidence") or {},
            "targets":              (context or {}).get("targets") or content.get("targets") or {},
            "active_alerts":        (context or {}).get("active_alerts") or [],
            "executed_actions":     (context or {}).get("executed_actions") or [],
            "open_recommendations": (context or {}).get("open_recommendations") or [],
        },
        "hermes_prompt":               prompt,
        "requested_analysis_sections": _required_sections(period_type),
        "audience_separation": {
            "client_safe_sections": [
                "executive_summary",
                "channel_analysis",
                "diagnosis",
                "recommendations",
                "priorities",
                "change_digest_section",
            ],
            "internal_only_sections": ["internal_agency_notes"],
        },
    }


def normalize_internal_agency_notes(raw: Any) -> list[dict]:
    """Normalize optional Hermes `internal_agency_notes` into a clean list[dict].

    Accepts structured dicts or plain strings so minor LLM shape variations
    never fail ingestion while preserving severity/category/detail metadata.
    """
    if not raw or not isinstance(raw, list):
        return []
    out: list[dict] = []
    valid_sev = {"CRITICAL", "HIGH", "MEDIUM", "LOW"}
    for item in raw:
        if isinstance(item, str):
            text = item.strip()
            if not text:
                continue
            out.append({
                "severity": "HIGH",
                "category": "other",
                "title": text[:120],
                "detail": text,
                "recommended_internal_action": None,
                "audience": "INTERNAL_ONLY",
            })
        elif isinstance(item, dict):
            title = str(item.get("title") or item.get("summary") or item.get("detail") or item.get("message") or "").strip()
            detail = str(item.get("detail") or item.get("message") or item.get("description") or title).strip()
            if not title and not detail:
                continue
            sev_raw = str(item.get("severity") or "HIGH").strip().upper()
            sev = sev_raw if sev_raw in valid_sev else "HIGH"
            cat = str(item.get("category") or item.get("type") or "other").strip().lower() or "other"
            rec_act = item.get("recommended_internal_action") or item.get("action")
            out.append({
                "severity": sev,
                "category": cat,
                "title": title[:160] if title else detail[:120],
                "detail": detail,
                "recommended_internal_action": str(rec_act).strip() if rec_act else None,
                "audience": "INTERNAL_ONLY",
            })
    return out


def extract_internal_agency_notes(doc_or_al: Any) -> list[dict]:
    """Extract normalized `internal_agency_notes` from a canonical report doc,
    content dict, or analysis_layer dict. Never raises."""
    if not isinstance(doc_or_al, dict):
        return []
    if "internal_agency_notes" in doc_or_al and isinstance(doc_or_al["internal_agency_notes"], list):
        direct = normalize_internal_agency_notes(doc_or_al["internal_agency_notes"])
        if direct:
            return direct
    content = doc_or_al.get("content") if isinstance(doc_or_al.get("content"), dict) else doc_or_al
    al = content.get("analysis_layer") if isinstance(content.get("analysis_layer"), dict) else content
    if isinstance(al, dict):
        return normalize_internal_agency_notes(al.get("internal_agency_notes"))
    return []


def apply_hermes_analysis(base_analysis_layer: dict, hermes_payload: dict) -> dict:
    """
    Merge Hermes analysis response into the internal analysis_layer format.

    Hermes uses: channel_analysis.{google,meta}, priorities
    Core uses:   google_analysis, meta_analysis, priorities_next_week

    Preserves pure-logic fields (anomalies, wow) from the base placeholder.
    `internal_agency_notes` is strictly INTERNAL_ONLY and never rendered in client emails.
    """
    ch       = hermes_payload.get("channel_analysis") or {}
    metadata = hermes_payload.get("analysis_engine_metadata") or {}
    internal_notes = normalize_internal_agency_notes(hermes_payload.get("internal_agency_notes"))

    return {
        "status":               "ANALYSIS_COMPLETE",
        "anomalies_detected":   base_analysis_layer.get("anomalies_detected", []),
        "wow_comparison":       base_analysis_layer.get("wow_comparison", {}),
        "executive_summary":    hermes_payload.get("executive_summary", {}),
        "google_analysis":      ch.get("google"),
        "meta_analysis":        ch.get("meta"),
        "performance_drilldown": hermes_payload.get("performance_drilldown"),
        "diagnosis":            hermes_payload.get("diagnosis", []),
        "recommendations":      hermes_payload.get("recommendations", []),
        "change_digest_section": hermes_payload.get("change_digest_section"),
        "priorities_next_week": hermes_payload.get("priorities", []),
        "analysis_notes":       hermes_payload.get("limitations") or "",
        "internal_agency_notes": internal_notes,
        "monthly_comparison":   hermes_payload.get("monthly_comparison"),
        "trends":               hermes_payload.get("trends"),
        "actions":              hermes_payload.get("actions"),
        "outcomes":             hermes_payload.get("outcomes"),
        "learnings":            hermes_payload.get("learnings"),
        "next_month_priorities": hermes_payload.get("next_month_priorities"),
        "analysis_engine":      metadata,
        "engine_version":       ANALYSIS_ENGINE_VERSION,
        "analysis_quality":     hermes_payload.get("analysis_quality"),
    }


def validate_hermes_response(payload: dict) -> None:
    """
    Validate raw Hermes callback payload before applying to artifact.
    Raises ValueError if structurally invalid.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload is not a dict")

    es      = payload.get("executive_summary") or {}
    bullets = es.get("bullets") or []
    if not isinstance(bullets, list) or len(bullets) < 2:
        raise ValueError(f"executive_summary.bullets has {len(bullets)} items (min 2)")

    diag = payload.get("diagnosis") or []
    if not isinstance(diag, list) or len(diag) < 1:
        raise ValueError("diagnosis list is empty")

    recs = payload.get("recommendations") or []
    if not isinstance(recs, list) or len(recs) < 1:
        raise ValueError("recommendations list is empty")

    for r in recs:
        action_text = (r.get("action") or "").lower()
        for phrase in _GENERIC_PHRASES:
            if phrase in action_text:
                raise ValueError(f"generic recommendation blocked: '{phrase}'")

    ch = payload.get("channel_analysis")
    if ch is not None and not isinstance(ch, dict):
        raise ValueError("channel_analysis must be a dict")

    ian = payload.get("internal_agency_notes")
    if ian is not None:
        if not isinstance(ian, list):
            raise ValueError("internal_agency_notes must be a list")
        for idx, item in enumerate(ian):
            if not isinstance(item, (dict, str)):
                raise ValueError(f"internal_agency_notes[{idx}] must be a dict or str")


def _fallback(reason: str, limitations: list[str]) -> dict:
    return {
        "status":    "ANALYSIS_UNAVAILABLE",
        "reason":    reason,
        "limitations": limitations,
        "executive_summary": {"bullets": [], "key_win": None, "key_risk": None},
        "google_analysis":   None,
        "meta_analysis":     None,
        "diagnosis":         [],
        "recommendations":   [],
        "change_digest_section": None,
        "priorities_next_week":  [],
        "analysis_notes":    reason,
        "internal_agency_notes": [],
    }


def build_analysis_layer(
    client_id: str,
    period_start: str,
    period_end: str,
    metrics_dict: dict,
    channels: dict,
    business_truth: str,
    change_summary: dict,
    limitations: list[str],
    prev_snapshot: Optional[dict],
    context: Optional[dict] = None,
    period_type: str = "weekly",
) -> dict:
    """
    Build analysis layer placeholder. Returns WAITING_FOR_HERMES_ANALYSIS.

    No LLM call. No SDK dependency.
    Core pre-computes anomalies and WoW for the handoff context;
    Hermes completes the analysis and posts it back via the callback endpoint.

    When CANONICAL_ANALYSIS_ENABLED=false: returns ANALYSIS_DISABLED.
    """
    enabled = os.getenv(FLAG_CANONICAL_ANALYSIS, "true").strip().lower() == "true"
    if not enabled:
        return _fallback("ANALYSIS_DISABLED", ["CANONICAL_ANALYSIS_ENABLED=false"])

    anomalies = detect_anomalies(metrics_dict, channels)
    wow       = build_wow(metrics_dict, prev_snapshot, period_type=period_type)

    return {
        "status":               "WAITING_FOR_HERMES_ANALYSIS",
        "anomalies_detected":   anomalies,
        "wow_comparison":       wow,
        "executive_summary":    {"bullets": [], "key_win": None, "key_risk": None},
        "google_analysis":      None,
        "meta_analysis":        None,
        "diagnosis":            [],
        "recommendations":      [],
        "change_digest_section": None,
        "priorities_next_week": [],
        "analysis_notes":       "Awaiting Hermes analysis",
        "internal_agency_notes": [],
        "engine_version":       ANALYSIS_ENGINE_VERSION,
    }


# ── Validation ────────────────────────────────────────────────────────────────

def _validate_analysis(raw: dict) -> None:
    """Internal alias — delegates to validate_hermes_response for backward compat."""
    validate_hermes_response(raw)


# ── Quality Scores ────────────────────────────────────────────────────────────

def compute_quality_scores(content: dict) -> dict:
    """
    Compute DATA_QUALITY (0-100) and ANALYSIS_QUALITY (0-10) as independent scores.

    DATA_QUALITY: presence and health of factual metrics data.
    ANALYSIS_QUALITY: depth, structure, and specificity of the analytical layer.
    A report with 100% data but no analysis = data_quality=95, analysis_quality=0.
    """
    # DATA QUALITY
    facts       = content.get("facts") or []
    source_obs  = content.get("observations") or []
    ready_count = sum(1 for s in source_obs if s.get("source_state") == "READY")
    total_src   = len(source_obs)

    dq = 0
    if facts:
        dq += 50
        if len(facts) >= 15:
            dq += 10
    if total_src > 0:
        dq += round(ready_count / total_src * 25)
    bt = (content.get("business_truth") or "").lower()
    if bt and "no snapshot" not in bt and "sem snapshot" not in bt:
        dq += 10
    if content.get("change_summary"):
        dq += 3
    if content.get("context_manifest"):
        dq += 2
    dq = min(dq, 100)
    dq_label = (
        "COMPLETE" if dq >= 85
        else "GOOD"    if dq >= 70
        else "PARTIAL" if dq >= 50
        else "BLOCKED"
    )

    # ANALYSIS QUALITY
    analysis = content.get("analysis_layer") or {}
    status   = analysis.get("status", "")
    if status != "ANALYSIS_COMPLETE":
        return {
            "data_quality":     dq,
            "data_label":       dq_label,
            "analysis_quality": 0.0,
            "analysis_label":   "NO_ANALYSIS",
            "analysis_status":  status or "ABSENT",
        }

    aq = 0.0
    es      = analysis.get("executive_summary") or {}
    bullets = es.get("bullets") or []
    aq += min(len(bullets), 4) * 0.4
    if es.get("key_win"):  aq += 0.2
    if es.get("key_risk"): aq += 0.2

    if analysis.get("google_analysis"): aq += 1.5
    if analysis.get("meta_analysis"):   aq += 1.5
    if analysis.get("business_result"): aq += 1.0  # monthly only

    diag = analysis.get("diagnosis") or []
    aq += min(len(diag), 3) * 0.5

    recs = analysis.get("recommendations") or []
    aq += min(len(recs), 3) * 0.5

    if analysis.get("change_digest_section"): aq += 0.5

    prios = analysis.get("priorities_next_week") or []
    aq += min(len(prios), 2) * 0.25

    aq = min(round(aq, 1), 10.0)
    aq_label = (
        "EXCELLENT" if aq >= 9.0
        else "GOOD"    if aq >= 7.0
        else "PARTIAL" if aq >= 4.0
        else "MINIMAL"
    )
    return {
        "data_quality":     dq,
        "data_label":       dq_label,
        "analysis_quality": aq,
        "analysis_label":   aq_label,
        "analysis_status":  status,
    }


def build_monthly_analysis_layer(
    client_id: str,
    period_start: str,
    period_end: str,
    metrics_dict: dict,
    channels: dict,
    business_truth: str,
    change_summary: dict,
    limitations: list[str],
    prev_month_snapshot: Optional[dict],
    context: Optional[dict] = None,
) -> dict:
    """H8 monthly analysis — same engine as H7, monthly period type with MoM comparison."""
    return build_analysis_layer(
        client_id      = client_id,
        period_start   = period_start,
        period_end     = period_end,
        metrics_dict   = metrics_dict,
        channels       = channels,
        business_truth = business_truth,
        change_summary = change_summary,
        limitations    = limitations,
        prev_snapshot  = prev_month_snapshot,
        context        = context,
        period_type    = "monthly",
    )


# ── Quality Gate ──────────────────────────────────────────────────────────────

def check_quality_gate(content: dict, analysis_enabled: bool = True) -> tuple[bool, list[str]]:
    """
    Pure logic quality gate. Returns (passes, violations).

    Always checks data layer (facts must be present).
    When analysis_enabled=False: passes after data check — no analysis required.
    When analysis_enabled=True: full gate including analysis completeness.
    """
    violations: list[str] = []

    # DATA LAYER — always checked
    facts = content.get("facts") or []
    if not facts:
        violations.append("facts is empty — no metrics data to report")
        return False, violations  # Short-circuit: can't gate-pass without data

    if not analysis_enabled:
        return True, []

    analysis = content.get("analysis_layer") or {}
    channels = content.get("channels") or {}

    # Executive summary
    es      = analysis.get("executive_summary") or {}
    bullets = es.get("bullets") or []
    if len(bullets) < 2:
        violations.append(
            f"executive_summary.bullets has {len(bullets)} items (min 2)"
        )

    # Recommendations
    recs = analysis.get("recommendations") or []
    if len(recs) < 1:
        violations.append("recommendations is empty")
    else:
        for r in recs:
            action_text = (r.get("action") or "").lower()
            for phrase in _GENERIC_PHRASES:
                if phrase in action_text:
                    violations.append(f"generic recommendation: '{phrase}'")
                    break

    # Diagnosis
    diag = analysis.get("diagnosis") or []
    if len(diag) < 1:
        violations.append("diagnosis is empty")

    # Channel coverage
    if channels.get("google") and not analysis.get("google_analysis"):
        violations.append("google channel active but google_analysis absent")
    if channels.get("meta") and not analysis.get("meta_analysis"):
        violations.append("meta channel active but meta_analysis absent")

    # Change digest consumed
    change_summary = content.get("change_summary") or {}
    has_relevant_changes = any(
        isinstance(cs, dict) and (cs.get("relevant_changes") or 0) > 0
        for cs in change_summary.values()
    )
    if has_relevant_changes and not analysis.get("change_digest_section"):
        violations.append("change_digest applicable but change_digest_section absent")

    # Analysis must be fully complete — WAITING_FOR_HERMES_ANALYSIS keeps report DRAFT
    status = analysis.get("status", "")
    if status != "ANALYSIS_COMPLETE":
        violations.append(f"analysis_layer.status={status!r} — analysis not complete")

    if content.get('origin')=='CANONICAL_MONTHLY_SCHEDULER' or content.get('review_model')=='ECOMMERCE_MONTHLY':
        from .h8_evidence_guard import bound_context,evaluate
        context=bound_context(content.get('client_id'),content.get('analysis_period'),content)
        claims={**analysis,'priorities':analysis.get('priorities_next_week') or []}
        gate=evaluate(claims,context)
        if gate['H8_CLIENT_READY']!='YES':
            violations.append('H8_EVIDENCE_OR_CAMPAIGN_DEPTH_BLOCKED')
    return len(violations) == 0, violations
