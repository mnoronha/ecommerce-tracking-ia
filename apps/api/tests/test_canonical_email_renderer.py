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
