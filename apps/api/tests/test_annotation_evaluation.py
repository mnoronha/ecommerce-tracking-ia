from __future__ import annotations

from datetime import date

from app.core.annotation_evaluation import (
    compute_annotation_evaluation,
    infer_affected_campaigns,
    snapshot_dates_for_window,
)


def test_snapshot_dates_never_overlap_7d_windows():
    b7, a7 = snapshot_dates_for_window(date(2026, 12, 10), 7)
    assert b7 == [date(2026, 12, 9)]
    assert a7 == [date(2026, 12, 17)]

    b14, a14 = snapshot_dates_for_window(date(2026, 12, 10), 14)
    assert b14 == [date(2026, 12, 2), date(2026, 12, 9)]
    assert a14 == [date(2026, 12, 17), date(2026, 12, 24)]
    assert set(b14).isdisjoint(set(a14))


def test_compute_evaluation_observed_variation_vs_control_and_natal_warning():
    ann = {
        "id": "ann-1",
        "client_id": "uuid-dipua",
        "date": "2026-12-10",
        "label": "Mudança de públicos em Remarketing",
        "annotation_type": "audience",
        "affected_campaign_names": ["DP | VENDAS | REMARKETING"],
        "campaigns_confirmed": True,
    }
    before_rows = [
        {"campaign_id": "c1", "campaign_name": "DP | VENDAS | REMARKETING", "spend": 1000, "impressions": 50000, "clicks": 1000, "conversions": 20, "revenue": 6000},
        {"campaign_id": "c2", "campaign_name": "DP | VENDAS | CATEGORIAS", "spend": 2000, "impressions": 100000, "clicks": 2000, "conversions": 40, "revenue": 10000},
    ]
    after_rows = [
        {"campaign_id": "c1", "campaign_name": "DP | VENDAS | REMARKETING", "spend": 1000, "impressions": 50000, "clicks": 1200, "conversions": 26, "revenue": 8400},
        {"campaign_id": "c2", "campaign_name": "DP | VENDAS | CATEGORIAS", "spend": 2000, "impressions": 100000, "clicks": 2000, "conversions": 44, "revenue": 11000},
    ]
    ev = compute_annotation_evaluation(
        annotation=ann,
        window_days=7,
        before_rows=before_rows,
        after_rows=after_rows,
        freq_before={"DP | VENDAS | REMARKETING": 2.5},
        freq_after={"DP | VENDAS | REMARKETING": 2.0},
    )
    assert ev["verdict"] == "variação observada"
    assert "causalidade" in (ev["verdict_note"] or "").lower()
    assert ev["affected_before"]["roas_reported"] == 6.0
    assert ev["affected_after"]["roas_reported"] == 8.4
    # Affected ROAS +40%, Control ROAS +10% -> delta_vs_control = +30 pp
    assert ev["delta_vs_control"]["roas_reported_delta_vs_control_pp"] == 30.0
    assert ev["affected_after"]["frequency"] == 2.0


def test_compute_evaluation_inconclusive_on_small_sample():
    ann = {
        "id": "ann-2",
        "client_id": "uuid-dipua",
        "date": "2026-12-10",
        "label": "Ajuste de lance em Shopping",
        "annotation_type": "bid",
    }
    before_rows = [{"campaign_id": "c1", "campaign_name": "DP | BR | SHOPPING", "spend": 50, "impressions": 500, "clicks": 10, "conversions": 1, "revenue": 200}]
    after_rows = [{"campaign_id": "c1", "campaign_name": "DP | BR | SHOPPING", "spend": 60, "impressions": 600, "clicks": 12, "conversions": 2, "revenue": 400}]
    inferred = infer_affected_campaigns(ann["label"], before_rows)
    assert len(inferred) == 1
    ev = compute_annotation_evaluation(annotation=ann, window_days=7, before_rows=before_rows, after_rows=after_rows)
    assert ev["verdict"] == "inconclusivo"
