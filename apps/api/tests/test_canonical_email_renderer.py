"""
Isolated unit tests for canonical_email_renderer.py visual refinements:
  1. 'Dados provisórios' badge hidden for closed periods (period_end < today) or
     complete snapshots (data_quality == 100 / COMPLETE), and displayed ONLY when
     the period is still in progress and provisional.
  2. 'Meta Ads — Campanhas' and 'Google Ads — Campanhas' tables populated from
     content.campaign_performance.{meta,google} (canonical campaign-period.v1) or
     performance_drilldown fallback, sorted by spend descending; fallback notice
     kept only when no campaign rows exist.
  3. Zero mutation to artifact schema or stored artifact_hash.
"""
from __future__ import annotations

import copy
import datetime as dt

from app.core.canonical_email_renderer import (
    _actions_section,
    _clean,
    _should_show_provisional_badge,
    render_monthly_email,
    render_weekly_email,
)
from app.core.canonical_reports import compute_artifact_hash, verify_artifact_hash


def _monthly_artifact(
    *,
    period_start: str = "2026-10-01",
    period_end: str = "2026-10-31",
    quality_scores: dict | None = None,
    with_campaign_performance: bool = True,
    with_drilldown_channels: bool = False,
) -> dict:
    content: dict = {
        "client_id": "lk-sneakers",
        "analysis_period": {"start": period_start, "end": period_end},
        "facts": [
            {"metric_key": "revenue_business", "value": 625150.17, "value_status": "OK"},
            {"metric_key": "orders_count", "value": 215, "value_status": "OK"},
            {"metric_key": "total_spend", "value": 61655.82, "value_status": "OK"},
            {"metric_key": "mer", "value": 10.1394, "value_status": "OK"},
            {"metric_key": "meta_spend", "value": 36421.87, "value_status": "OK"},
            {"metric_key": "meta_conversions", "value": 131, "value_status": "OK"},
            {"metric_key": "meta_conversion_value", "value": 351571.81, "value_status": "OK"},
            {"metric_key": "roas_meta", "value": 9.6528, "value_status": "OK"},
            {"metric_key": "cpa_meta", "value": 278.03, "value_status": "OK"},
            {"metric_key": "google_spend", "value": 25233.95, "value_status": "OK"},
            {"metric_key": "google_purchase_conversions", "value": 112.1, "value_status": "OK"},
            {"metric_key": "google_purchase_conversion_value", "value": 266099.98, "value_status": "OK"},
            {"metric_key": "google_roas_ecommerce", "value": 10.5453, "value_status": "OK"},
            {"metric_key": "google_cpa_ecommerce", "value": 225.10, "value_status": "OK"},
            {"metric_key": "google_conversions", "value": 150, "value_status": "OK"},
        ],
        "channels": {
            "meta": {"source_state": "READY"},
            "google": {"source_state": "READY"},
        },
        "analysis_layer": {
            "status": "ANALYSIS_COMPLETE",
            "executive_summary": {
                "status": "PROVISIONAL",
                "certification_status": "PROVISIONAL",
                "bullets": [
                    "Receita digital líquida de R$ 625.150,17 em 215 pedidos.",
                    "MER consolidado de 10,14x com Meta e Google equilibrados.",
                ],
                "key_win": "Google PMax Marcas Top entregou ROAS de 20,80x.",
                "key_risk": "Volume concentrado em poucas campanhas de fundo.",
            },
            "analysis_notes": "Todos os KPIs mensais são PROVISIONAL.",
            "diagnosis": [],
            "recommendations": [],
            "next_month_priorities": [],
        },
    }

    if with_campaign_performance:
        content["campaign_performance"] = {
            "meta": {
                "platform": "meta",
                "source_state": "READY",
                "data_validation": "PASS",
                "selection": {
                    "top_spend_campaign_ids": ["m1", "m2"],
                    "top_efficiency_campaign_ids": [],
                },
                "rows": [
                    {
                        "campaign_id": "m2",
                        "campaign_name": "[LK] · FUNDO · Vendas · Masculino",
                        "status": "ACTIVE",
                        "spend": 7707.86,
                        "purchases": 33,
                        "purchase_value": 87018.52,
                        "roas": 11.29,
                        "cpa": 233.57,
                    },
                    {
                        "campaign_id": "m1",
                        "campaign_name": "[LK] · PROSP · ADV+ · Vendas",
                        "status": "ACTIVE",
                        "spend": 8404.77,
                        "purchases": 39,
                        "purchase_value": 103506.28,
                        "roas": 12.32,
                        "cpa": 215.51,
                    },
                ],
            },
            "google": {
                "platform": "google",
                "source_state": "READY",
                "data_validation": "PASS",
                "selection": {
                    "top_spend_campaign_ids": ["g1", "g2"],
                    "top_efficiency_campaign_ids": [],
                },
                "rows": [
                    {
                        "campaign_id": "g2",
                        "campaign_name": "NL [Pmax - Marcas Top]",
                        "status": "ENABLED",
                        "campaign_type": "PERFORMANCE_MAX",
                        "spend": 6044.36,
                        "purchase_conversions": 53.49,
                        "purchase_value": 125751.19,
                        "ecommerce_roas": 20.80,
                        "ecommerce_cpa": 113.01,
                    },
                    {
                        "campaign_id": "g1",
                        "campaign_name": "NL Shopping Sneakers",
                        "status": "ENABLED",
                        "campaign_type": "SHOPPING",
                        "spend": 7477.25,
                        "purchase_conversions": 29.73,
                        "purchase_value": 69859.23,
                        "ecommerce_roas": 9.34,
                        "ecommerce_cpa": 251.52,
                    },
                ],
            },
        }

    if with_drilldown_channels:
        content["analysis_layer"]["performance_drilldown"] = {
            "channels": {
                "meta": {
                    "campaign_ranking": [
                        {
                            "id": "dm1",
                            "name": "Meta Drilldown Top",
                            "current": {
                                "spend": 5200.0,
                                "purchases": 25,
                                "purchase_value": 52000.0,
                                "roas": 10.0,
                                "cpa": 208.0,
                            },
                        }
                    ]
                },
                "google": {
                    "purchase_diagnostic_ranking": [
                        {
                            "id": "dg1",
                            "name": "Google Drilldown Search",
                            "current": {
                                "spend": 4100.0,
                                "purchases": 18,
                                "purchase_value": 36900.0,
                                "roas_ecommerce": 9.0,
                                "cpa_ecommerce": 227.78,
                            },
                        }
                    ]
                },
            }
        }

    return {
        "report_id": "rep-h8-polish-test",
        "client_id": "lk-sneakers",
        "report_type": "monthly",
        "version": 7,
        "status": "READY_FOR_REVIEW",
        "period_start": period_start,
        "period_end": period_end,
        "quality_scores": quality_scores
        if quality_scores is not None
        else {"data_quality": 100, "data_label": "COMPLETE", "analysis_quality": 9.0},
        "content": content,
        "cta_authorized": False,
    }


def test_provisional_badge_hidden_for_closed_monthly_period():
    artifact = _monthly_artifact(
        period_start="2026-10-01",
        period_end="2026-10-31",
        quality_scores={"data_quality": 80, "data_label": "GOOD"},
    )
    html, _ = render_monthly_email(artifact)
    assert "Dados provis&#243;rios" not in html
    assert "Dados provisórios" not in html


def test_provisional_badge_hidden_when_data_quality_complete_even_on_current_period():
    future_end = (dt.date.today() + dt.timedelta(days=5)).isoformat()
    artifact = _monthly_artifact(
        period_start=dt.date.today().isoformat(),
        period_end=future_end,
        quality_scores={"data_quality": 100, "data_label": "COMPLETE"},
    )
    html, _ = render_monthly_email(artifact)
    assert "Dados provis&#243;rios" not in html


def test_provisional_badge_shown_only_for_in_progress_incomplete_period():
    future_end = (dt.date.today() + dt.timedelta(days=5)).isoformat()
    artifact = _monthly_artifact(
        period_start=dt.date.today().isoformat(),
        period_end=future_end,
        quality_scores={"data_quality": 65, "data_label": "PARTIAL"},
    )
    html, _ = render_monthly_email(artifact)
    # Appears in both 'RECEITA DO MÊS' and 'RESUMO DO MÊS'
    assert html.count("Dados provis&#243;rios") == 2


def test_provisional_badge_hidden_for_closed_weekly_period():
    artifact = _monthly_artifact(
        period_start="2026-11-16",
        period_end="2026-11-22",
        quality_scores={"data_quality": 96, "data_label": "COMPLETE"},
    )
    artifact["report_type"] = "weekly"
    html, _ = render_weekly_email(artifact)
    assert "Dados provis&#243;rios" not in html


def test_should_show_provisional_badge_helper_respects_reference_date():
    al = {"executive_summary": {"status": "PROVISIONAL"}}
    closed = {"period_end": "2026-10-31", "quality_scores": {"data_quality": 70, "data_label": "GOOD"}}
    ongoing = {"period_end": "2026-11-30", "quality_scores": {"data_quality": 70, "data_label": "GOOD"}}
    assert _should_show_provisional_badge(closed, al, today=dt.date(2026, 11, 30)) is False
    assert _should_show_provisional_badge(ongoing, al, today=dt.date(2026, 11, 30)) is True


def test_monthly_campaign_tables_populated_from_canonical_campaign_performance_sorted_by_spend():
    artifact = _monthly_artifact(with_campaign_performance=True)
    html, validation = render_monthly_email(artifact)

    assert validation["meta_campaigns_rendered"] is True
    assert validation["goog_campaigns_rendered"] is True
    assert "Granularidade de campanha n&#227;o dispon&#237;vel neste per&#237;odo." not in html

    # Meta campaigns present and ordered by spend descending (8404.77 before 7707.86)
    pos_m1 = html.index("[LK] · PROSP · ADV+ · Vendas")
    pos_m2 = html.index("[LK] · FUNDO · Vendas · Masculino")
    assert pos_m1 < pos_m2
    assert "R$&nbsp;8.404,77" in html
    assert "R$&nbsp;103.506,28" in html
    assert "12,32x" in html
    assert "R$&nbsp;215,51" in html

    # Google campaigns present and ordered by spend descending (7477.25 before 6044.36)
    pos_g1 = html.index("NL Shopping Sneakers")
    pos_g2 = html.index("NL [Pmax - Marcas Top]")
    assert pos_g1 < pos_g2
    assert "R$&nbsp;7.477,25" in html
    assert "20,80x" in html


def test_monthly_campaign_tables_fallback_to_performance_drilldown_channels():
    artifact = _monthly_artifact(
        with_campaign_performance=False,
        with_drilldown_channels=True,
    )
    html, validation = render_monthly_email(artifact)

    assert validation["meta_campaigns_rendered"] is True
    assert validation["goog_campaigns_rendered"] is True
    assert "Meta Drilldown Top" in html
    assert "Google Drilldown Search" in html
    assert "Granularidade de campanha n&#227;o dispon&#237;vel neste per&#237;odo." not in html


def test_monthly_campaign_limitation_card_kept_when_no_campaigns_available():
    artifact = _monthly_artifact(
        with_campaign_performance=False,
        with_drilldown_channels=False,
    )
    html, validation = render_monthly_email(artifact)

    assert validation["meta_campaigns_rendered"] is False
    assert validation["goog_campaigns_rendered"] is False
    assert html.count("Granularidade de campanha n&#227;o dispon&#237;vel neste per&#237;odo.") == 2


def test_renderer_never_mutates_artifact_or_invalidates_artifact_hash():
    doc = _monthly_artifact(with_campaign_performance=True)
    doc["artifact_hash"] = compute_artifact_hash(doc)
    snapshot_before = copy.deepcopy(doc)

    render_monthly_email(doc)

    assert doc == snapshot_before
    assert verify_artifact_hash(doc) is True


def test_enutri_monthly_meta_not_contracted_computes_spend_mer_and_hides_empty_meta_tables():
    artifact = {
        "report_id": "rep-enutri-m",
        "client_id": "enutri",
        "report_type": "monthly",
        "version": 2,
        "status": "READY_FOR_REVIEW",
        "period_start": "2026-11-01",
        "period_end": "2026-11-30",
        "quality_scores": {"data_quality": 80, "data_label": "GOOD"},
        "source_state": [
            {"source_system": "business", "source_state": "READY"},
            {"source_system": "meta_ads", "source_state": "NOT_CONTRACTED"},
            {"source_system": "google_ads", "source_state": "READY"},
            {"source_system": "total_spend", "source_state": "NOT_CONTRACTED"},
            {"source_system": "mer", "source_state": "NOT_CONTRACTED"},
            {"source_system": "ga4", "source_state": "READY"},
        ],
        "content": {
            "client_id": "enutri",
            "analysis_period": {"start": "2026-11-01", "end": "2026-11-30"},
            "facts": [
                {"metric_key": "revenue_business", "value": 331356.52, "target": 410000, "value_status": "OK"},
                {"metric_key": "orders_count", "value": 866, "value_status": "OK"},
                {"metric_key": "google_spend", "value": 24536.89, "value_status": "OK"},
                {"metric_key": "google_purchase_conversions", "value": 543.44, "value_status": "OK"},
                {"metric_key": "google_purchase_conversion_value", "value": 184953.05, "value_status": "OK"},
                {"metric_key": "google_roas_ecommerce", "value": 7.5378, "value_status": "OK"},
                {"metric_key": "google_cpa_ecommerce", "value": 45.15, "value_status": "OK"},
                {"metric_key": "google_conversions", "value": 650.44, "value_status": "OK"},
            ],
            "campaign_performance": {
                "google": {
                    "platform": "google",
                    "source_state": "READY",
                    "data_validation": "PASS",
                    "rows": [
                        {
                            "campaign_id": "g1",
                            "campaign_name": "Shopping TOP Produtos",
                            "status": "ENABLED",
                            "campaign_type": "SHOPPING",
                            "spend": 9200.0,
                            "purchase_conversions": 210.0,
                            "purchase_value": 75000.0,
                            "ecommerce_roas": 8.15,
                            "ecommerce_cpa": 43.81,
                        }
                    ],
                }
            },
            "analysis_layer": {"status": "ANALYSIS_COMPLETE"},
        },
        "cta_authorized": False,
    }
    html, _ = render_monthly_email(artifact)

    # Spend & MER computed from contracted Google Ads spend
    assert "R$&nbsp;24.536,89" in html
    assert "13,50x" in html  # 331356.52 / 24536.89 = 13.5044x
    # Meta section shows clean NOT_CONTRACTED card without empty table or campaign gap notice
    assert "N&#227;o contratado neste per&#237;odo." in html
    assert "META ADS &#8212; CAMPANHAS" not in html
    assert "Granularidade de campanha n&#227;o dispon&#237;vel neste per&#237;odo." not in html


def test_enutri_weekly_meta_not_contracted_computes_spend_and_mer():
    artifact = {
        "report_id": "rep-enutri-w",
        "client_id": "enutri",
        "report_type": "weekly",
        "version": 2,
        "status": "READY_FOR_REVIEW",
        "period_start": "2026-11-23",
        "period_end": "2026-11-29",
        "quality_scores": {"data_quality": 80, "data_label": "GOOD"},
        "source_state": [
            {"source_system": "business", "source_state": "READY"},
            {"source_system": "meta_ads", "source_state": "NOT_CONTRACTED"},
            {"source_system": "google_ads", "source_state": "READY"},
        ],
        "content": {
            "client_id": "enutri",
            "analysis_period": {"start": "2026-11-23", "end": "2026-11-29"},
            "facts": [
                {"metric_key": "revenue_business", "value": 4337.30, "value_status": "OK"},
                {"metric_key": "orders_count", "value": 12, "value_status": "OK"},
                {"metric_key": "google_spend", "value": 779.38, "value_status": "OK"},
                {"metric_key": "google_purchase_conversions", "value": 8.0, "value_status": "OK"},
                {"metric_key": "google_purchase_conversion_value", "value": 2551.65, "value_status": "OK"},
                {"metric_key": "google_roas_ecommerce", "value": 3.2739, "value_status": "OK"},
                {"metric_key": "google_cpa_ecommerce", "value": 97.42, "value_status": "OK"},
            ],
            "analysis_layer": {"status": "ANALYSIS_COMPLETE"},
        },
        "cta_authorized": False,
    }
    html, _ = render_weekly_email(artifact)

    assert "R$&nbsp;779,38" in html
    assert "5,57x" in html  # 4337.30 / 779.38 = 5.565x


def test_dipua_monthly_ga4_fallback_populates_hero_kpis_and_target_block():
    artifact = {
        "report_id": "rep-dipua-m",
        "client_id": "dipua",
        "report_type": "monthly",
        "version": 2,
        "status": "READY_FOR_REVIEW",
        "period_start": "2026-11-01",
        "period_end": "2026-11-30",
        "quality_scores": {"data_quality": 96, "data_label": "COMPLETE"},
        "source_state": [
            {"source_system": "business", "source_state": "NOT_CONTRACTED"},
            {"source_system": "mer", "source_state": "NOT_CONTRACTED"},
            {"source_system": "ga4", "source_state": "READY"},
            {"source_system": "meta_ads", "source_state": "READY"},
            {"source_system": "google_ads", "source_state": "READY"},
            {"source_system": "total_spend", "source_state": "READY"},
        ],
        "client_targets": {"revenue_business": {"period": "monthly", "target": 550000, "currency": "BRL"}},
        "content": {
            "client_id": "dipua",
            "analysis_period": {"start": "2026-11-01", "end": "2026-11-30"},
            "facts": [
                {"metric_key": "meta_spend", "value": 50153.29, "value_status": "OK"},
                {"metric_key": "meta_conversions", "value": 1367, "value_status": "OK"},
                {"metric_key": "meta_conversion_value", "value": 464855.09, "value_status": "OK"},
                {"metric_key": "roas_meta", "value": 9.2687, "value_status": "OK"},
                {"metric_key": "cpa_meta", "value": 36.69, "value_status": "OK"},
                {"metric_key": "google_spend", "value": 27557.58, "value_status": "OK"},
                {"metric_key": "google_purchase_conversions", "value": 983.59, "value_status": "OK"},
                {"metric_key": "google_purchase_conversion_value", "value": 372072.54, "value_status": "OK"},
                {"metric_key": "google_roas_ecommerce", "value": 13.5016, "value_status": "OK"},
                {"metric_key": "google_cpa_ecommerce", "value": 28.02, "value_status": "OK"},
                {"metric_key": "google_conversions", "value": 983.59, "value_status": "OK"},
                {"metric_key": "total_spend", "value": 77710.87, "value_status": "OK"},
                {"metric_key": "ga4_sessions", "value": 119812, "value_status": "OK"},
                {"metric_key": "ga4_purchases", "value": 2189, "value_status": "OK"},
                {"metric_key": "ga4_revenue", "value": 745469.50, "value_status": "OK"},
            ],
            "analysis_layer": {"status": "ANALYSIS_COMPLETE"},
        },
        "cta_authorized": False,
    }
    html, _ = render_monthly_email(artifact)

    # Hero populated from GA4
    assert "R$&nbsp;745.469,50" in html
    assert "2.189 compras (GA4)" in html
    # KPIs populated: PEDIDOS=2.189, MER=9,59x, TICKET MEDIO=R$ 340,55
    assert "2.189" in html
    assert "9,59x" in html
    assert "R$&nbsp;340,55" in html
    # Target block populated: R$ 550.000,00 -> 136% da meta
    assert "META DO M&#202;S" in html
    assert "136% da meta" in html
    assert "R$&nbsp;550.000,00" in html


def test_actions_section_wraps_string_observed_changes_without_char_iteration():
    html = _actions_section({
        "status": "PARTIAL",
        "agency_actions": "UNKNOWN",
        "observed_platform_changes": "O Core registrou mudanças de orçamento, status e entrega durante novembro.",
    })
    assert "&#183; O Core registrou mudanças de orçamento, status e entrega durante novembro." in html
    assert "&#183; O</div>" not in html
    assert "&#183; C</div>" not in html


def test_clean_removes_internal_tokens_and_fixes_orphan_connectors():
    assert _clean("A receita foi R$ 599.768,42 frente à meta; ambos PROVISIONAL.") == (
        "A receita foi R$ 599.768,42 frente à meta; ambos observados."
    )
    assert _clean("Meta e Google ficaram ambos OBSERVED_ONLY.") == (
        "Meta e Google ficaram ambos observados."
    )
    assert _clean("Sessões, compras e receita, todos PROVISIONAL, com status NOT_VERIFIED.") == (
        "Sessões, compras e receita, todos observados, com status não verificado."
    )
    assert _clean("A leitura permanece PROVISIONAL e sem resultado de negócio canônico.") == (
        "A leitura permanece sem resultado de negócio."
    )
    assert " ." not in _clean("Resultado de negócio canônico .")


def test_weekly_scheduler_queries_exact_period_start_and_period_end():
    from app.core.canonical_weekly_scheduler import _build_artifact, _fetch_prev_week_snapshot

    class _QueryCapture:
        def __init__(self):
            self.calls: list[dict] = []
            self._cur: dict = {}

        def table(self, name: str):
            self._cur = {"table": name, "eq": {}}
            return self

        def select(self, *_a, **_kw):
            return self

        def eq(self, col: str, val: str):
            self._cur["eq"][col] = val
            return self

        def order(self, *_a, **_kw):
            return self

        def limit(self, *_a, **_kw):
            return self

        def execute(self):
            self.calls.append(dict(self._cur))
            if self._cur["table"] == "core_metric_snapshots":
                # Only return a snapshot when BOTH period_start and period_end match the 7d window
                eq = self._cur["eq"]
                if eq.get("period_start") == "2026-11-23" and eq.get("period_end") == "2026-11-29":
                    return type("R", (), {"data": [{
                        "id": "snap-7d",
                        "metrics": [{"metric_key": "google_spend", "value": 6401.29, "value_status": "OK", "unit": "BRL"}],
                        "health": {"google_ads": "READY", "meta_ads": "NOT_CONTRACTED"},
                    }]})()
                if eq.get("period_start") == "2026-11-16" and eq.get("period_end") == "2026-11-22":
                    return type("R", (), {"data": [{
                        "metrics": [{"metric_key": "google_spend", "value": 6259.93, "value_status": "OK", "unit": "BRL"}],
                        "health": {"google_ads": "READY"},
                    }]})()
            return type("R", (), {"data": []})()

    sb = _QueryCapture()
    art = _build_artifact("enutri", dt.date(2026, 11, 23), dt.date(2026, 11, 29), sb)
    snap_calls = [c for c in sb.calls if c["table"] == "core_metric_snapshots"]
    assert any(
        c["eq"].get("period_start") == "2026-11-23" and c["eq"].get("period_end") == "2026-11-29"
        for c in snap_calls
    )
    facts_by_key = {f["metric_key"]: f["value"] for f in art["content"]["facts"]}
    assert facts_by_key["google_spend"] == 6401.29

    sb2 = _QueryCapture()
    prev = _fetch_prev_week_snapshot(sb2, "enutri", dt.date(2026, 11, 23))
    assert prev is not None
    assert sb2.calls[0]["eq"]["period_start"] == "2026-11-16"
    assert sb2.calls[0]["eq"]["period_end"] == "2026-11-22"
