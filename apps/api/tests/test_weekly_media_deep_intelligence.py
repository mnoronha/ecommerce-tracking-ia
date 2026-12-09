"""Isolated unit tests for Etapa 3 — Weekly Media Deep Intelligence (Google Ads & Meta Ads).

Covers:
  1. Campaign-period collectors & builder: delivery metrics (impressions, clicks, CTR, CPC, CPM, Meta frequency)
     while preserving strict spend/purchase/value reconciliation and backwards compatibility.
  2. spend_sync._fetch_meta_spend & fetch_meta_spend_monthly: extracting real `conversion_value` from `action_values`.
  3. analysis_layer.compute_attribution_comparison & detect_anomalies: over-attribution, under-attribution,
     aligned, GA4 fallback, and honest null/UNAVAILABLE handling.
  4. canonical_weekly_scheduler: populating `campaign_performance` in weekly H7 artifacts and passing full
     operational `context=` (targets, active OPEN alerts, executed actions, open recs, manual changes) into
     `build_hermes_handoff_from_artifact`, plus Monday closed-week capture in `core_scheduler`.
  5. canonical_email_renderer.render_weekly_email: rendering `google_analysis` / `meta_analysis` narrative
     cards, weekly campaign tables with delivery metrics, `_change_digest_weekly` (Hermes flat schema +
     platform fallback), and `_month_pacing_row` target/MTD resolution.
"""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from app.core import campaign_period, canonical_weekly_scheduler as weekly_sched
from app.core.analysis_layer import (
    build_hermes_handoff_from_artifact,
    compute_attribution_comparison,
    detect_anomalies,
)
from app.core.canonical_email_renderer import (
    _change_digest_weekly,
    _month_pacing_row,
    render_weekly_email,
)
from app.core.collectors import campaign_period as cp_collector
from app.services import spend_sync


# ── 1. Campaign-Period Collectors & Delivery Metrics ───────────────────────────

class TestCampaignPeriodDeliveryMetrics:
    def test_build_includes_delivery_metrics_for_meta_and_google(self):
        metrics = {
            "meta_spend": {"value": 1500.0},
            "meta_conversions": {"value": 25.0},
            "meta_conversion_value": {"value": 9000.0},
            "google_spend": {"value": 2000.0},
            "google_purchase_conversions": {"value": 20.0},
            "google_purchase_conversion_value": {"value": 12000.0},
        }
        meta_doc = campaign_period.build(
            "dipua", "meta", "2026-11-23", "2026-11-29", "snap-1",
            [{
                "campaign_id": "m-1",
                "campaign_name": "DP | PROSPECCAO | CBO",
                "status": "ACTIVE",
                "spend": 1500.0,
                "purchases": 25.0,
                "purchase_value": 9000.0,
                "impressions": 50000,
                "clicks": 1250,
                "ctr": 2.5,
                "cpc": 1.2,
                "cpm": 30.0,
                "frequency": 2.35,
            }],
            metrics,
            collected_at="2026-11-30T07:16:00+00:00",
            complete=True,
        )
        assert meta_doc["data_validation"] == "PASS"
        mrow = meta_doc["rows"][0]
        assert mrow["impressions"] == 50000
        assert mrow["clicks"] == 1250
        assert mrow["ctr"] == pytest.approx(2.5)
        assert mrow["cpc"] == pytest.approx(1.2)
        assert mrow["cpm"] == pytest.approx(30.0)
        assert mrow["frequency"] == pytest.approx(2.35)
        assert mrow["roas"] == pytest.approx(6.0)
        assert mrow["cpa"] == pytest.approx(60.0)

        # Google: derive ctr, cpc, cpm deterministically from spend/impressions/clicks
        goog_doc = campaign_period.build(
            "dipua", "google", "2026-11-23", "2026-11-29", "snap-1",
            [{
                "campaign_id": "g-1",
                "campaign_name": "DP | BR | SEARCH | MARCA",
                "status": "ENABLED",
                "campaign_type": "SEARCH",
                "spend": 2000.0,
                "purchase_conversions": 20.0,
                "purchase_value": 12000.0,
                "impressions": 20000,
                "clicks": 800,
            }],
            metrics,
            collected_at="2026-11-30T07:16:00+00:00",
            complete=True,
        )
        assert goog_doc["data_validation"] == "PASS"
        grow = goog_doc["rows"][0]
        assert grow["impressions"] == 20000
        assert grow["clicks"] == 800
        assert grow["ctr"] == pytest.approx(4.0)
        assert grow["cpc"] == pytest.approx(2.5)
        assert grow["cpm"] == pytest.approx(100.0)
        assert "frequency" not in grow

    def test_fetch_meta_and_google_collect_delivery_fields(self, monkeypatch):
        # Meta collector
        meta_calls = []

        def fake_meta_pages(url, headers, params):
            meta_calls.append((url, params))
            if url.endswith("/insights"):
                return [{
                    "campaign_id": "101",
                    "campaign_name": "Meta Winner",
                    "spend": "400.00",
                    "impressions": "10000",
                    "clicks": "250",
                    "ctr": "2.5",
                    "cpc": "1.6",
                    "cpm": "40.0",
                    "frequency": "1.85",
                    "actions": [{"action_type": "purchase", "value": "10"}],
                    "action_values": [{"action_type": "purchase", "value": "2400.00"}],
                }]
            return [{"id": "101", "effective_status": "ACTIVE"}]

        monkeypatch.setattr(cp_collector, "_meta_pages", fake_meta_pages)
        m_rows, m_ok = cp_collector.fetch_meta(
            {"meta_ad_account_id": "act_123", "meta_access_token": "tok"},
            "2026-11-23", "2026-11-29",
        )
        assert m_ok is True
        assert "frequency" in meta_calls[0][1]["fields"]
        assert "impressions" in meta_calls[0][1]["fields"]
        assert m_rows[0]["impressions"] == 10000
        assert m_rows[0]["clicks"] == 250
        assert m_rows[0]["frequency"] == pytest.approx(1.85)
        assert m_rows[0]["purchase_value"] == pytest.approx(2400.0)

        # Google collector
        google_queries = []

        def fake_google_pages(url, headers, query):
            google_queries.append(query)
            if "cost_micros" in query:
                return [{
                    "campaign": {
                        "id": "202",
                        "name": "Google Shopping",
                        "status": "ENABLED",
                        "advertisingChannelType": "SHOPPING",
                    },
                    "metrics": {
                        "costMicros": "500000000",
                        "impressions": "25000",
                        "clicks": "500",
                    },
                }]
            return [{
                "campaign": {"id": "202", "status": "ENABLED"},
                "segments": {"conversionActionCategory": "PURCHASE"},
                "metrics": {"conversions": "12", "conversionsValue": "3600.0"},
            }]

        monkeypatch.setattr(cp_collector, "_get_google_token", lambda _r: "gtok")
        monkeypatch.setattr(cp_collector, "_google_pages", fake_google_pages)
        g_rows, g_ok = cp_collector.fetch_google(
            {"google_ads_customer_id": "123-456-7890", "google_ads_refresh_token": "rtok"},
            "2026-11-23", "2026-11-29",
        )
        assert g_ok is True
        assert "metrics.impressions" in google_queries[0]
        assert "metrics.clicks" in google_queries[0]
        assert g_rows[0]["impressions"] == 25000
        assert g_rows[0]["clicks"] == 500
        assert g_rows[0]["ctr"] == pytest.approx(2.0)
        assert g_rows[0]["cpc"] == pytest.approx(1.0)
        assert g_rows[0]["cpm"] == pytest.approx(20.0)


# ── 2. spend_sync Meta conversion_value Fix ──────────────────────────────────

class TestSpendSyncMetaConversionValue:
    def test_fetch_meta_spend_extracts_real_conversion_value(self, monkeypatch):
        captured = {}

        def fake_get(url, params=None, headers=None, timeout=None):
            captured["params"] = params
            captured["headers"] = headers
            return httpx.Response(200, json={
                "data": [{
                    "spend": "1518.06",
                    "impressions": "77337",
                    "clicks": "2204",
                    "actions": [
                        {"action_type": "link_click", "value": "1900"},
                        {"action_type": "purchase", "value": "23"},
                        {"action_type": "omni_purchase", "value": "23"},
                    ],
                    "action_values": [
                        {"action_type": "purchase", "value": "5851.56"},
                        {"action_type": "omni_purchase", "value": "5851.56"},
                    ],
                }]
            })

        monkeypatch.setattr(spend_sync.httpx, "get", fake_get)
        out = spend_sync._fetch_meta_spend("act_246734409255695", "tok", date(2026, 12, 1))
        assert "action_values" in captured["params"]["fields"]
        assert "access_token" not in captured["params"]
        assert captured["headers"] == {"Authorization": "Bearer tok"}
        assert out == {
            "spend": 1518.06,
            "impressions": 77337,
            "clicks": 2204,
            "conversions": 23.0,
            "conversion_value": 5851.56,
        }

    def test_fetch_meta_spend_empty_data_returns_zero_conversion_value(self, monkeypatch):
        monkeypatch.setattr(
            spend_sync.httpx, "get",
            lambda *a, **kw: httpx.Response(200, json={"data": []}),
        )
        out = spend_sync._fetch_meta_spend("act_123", "tok", date(2026, 12, 1))
        assert out == {
            "spend": 0.0,
            "impressions": 0,
            "clicks": 0,
            "conversions": 0.0,
            "conversion_value": 0.0,
        }


# ── 3. Attribution Cross-Check & Anomalies ───────────────────────────────────

class TestAttributionCrossCheck:
    def test_over_attribution_detected(self):
        metrics = {
            "meta_conversion_value": {"value": 18000.0},
            "google_purchase_conversion_value": {"value": 14000.0},
            "revenue_business": {"value": 20000.0},
        }
        cmp = compute_attribution_comparison(metrics)
        assert cmp["available"] is True
        assert cmp["platform_attributed_total"] == pytest.approx(32000.0)
        assert cmp["real_revenue"] == pytest.approx(20000.0)
        assert cmp["real_revenue_source"] == "revenue_business"
        assert cmp["delta_brl"] == pytest.approx(12000.0)
        assert cmp["delta_pct"] == pytest.approx(60.0)
        assert cmp["ratio"] == pytest.approx(1.6)
        assert cmp["classification"] == "OVER_ATTRIBUTION"

        anomalies = detect_anomalies(metrics, {})
        over = [a for a in anomalies if a["type"] == "PLATFORM_OVER_ATTRIBUTION"]
        assert len(over) == 1
        assert over[0]["severity"] == "HIGH"
        assert "over-attribution" in over[0]["implication"].lower()

    def test_under_attribution_with_ga4_fallback(self):
        metrics = {
            "meta_conversion_value": {"value": 4000.0},
            "google_purchase_conversion_value": {"value": 2000.0},
            "ga4_revenue": {"value": 12000.0},
        }
        cmp = compute_attribution_comparison(metrics)
        assert cmp["available"] is True
        assert cmp["real_revenue_source"] == "ga4_revenue"
        assert cmp["ratio"] == pytest.approx(0.5)
        assert cmp["classification"] == "UNDER_ATTRIBUTION"

        anomalies = detect_anomalies(metrics, {})
        under = [a for a in anomalies if a["type"] == "PLATFORM_UNDER_ATTRIBUTION"]
        assert len(under) == 1
        assert under[0]["severity"] == "MEDIUM"

    def test_aligned_attribution_produces_no_attribution_anomaly(self):
        metrics = {
            "meta_conversion_value": {"value": 11000.0},
            "google_purchase_conversion_value": {"value": 9000.0},
            "revenue_business": {"value": 20500.0},
        }
        cmp = compute_attribution_comparison(metrics)
        assert cmp["classification"] == "ALIGNED"
        anomalies = detect_anomalies(metrics, {})
        assert not any("ATTRIBUTION" in a["type"] for a in anomalies)

    def test_missing_revenue_returns_unavailable_without_fabricating_zero(self):
        metrics = {"meta_conversion_value": {"value": 5000.0}}
        cmp = compute_attribution_comparison(metrics)
        assert cmp["available"] is False
        assert cmp["classification"] == "UNAVAILABLE"
        assert cmp["real_revenue"] is None


# ── 4. Weekly Handoff Context & Campaign Performance ─────────────────────────

class _MemoryStore:
    def __init__(self):
        self.rows: dict[str, dict] = {}

    def get(self, key: str):
        return self.rows.get(key)

    def cas(self, key: str, expected_rev, doc: dict) -> bool:
        old = self.rows.get(key)
        if expected_rev is None and old is not None:
            return False
        if expected_rev is not None and (old is None or old["revision"] != expected_rev):
            return False
        rev = 1 if old is None else old["revision"] + 1
        self.rows[key] = {"entity_key": key, "revision": rev, "document": doc}
        return True


class _Chain:
    def __init__(self, data):
        self._data = data

    def select(self, *_a, **_kw): return self
    def eq(self, *_a, **_kw): return self
    def is_(self, *_a, **_kw): return self
    def gte(self, *_a, **_kw): return self
    def lte(self, *_a, **_kw): return self
    def order(self, *_a, **_kw): return self
    def limit(self, *_a, **_kw): return self
    def insert(self, *_a, **_kw): return self
    def update(self, *_a, **_kw): return self
    def execute(self): return SimpleNamespace(data=self._data)


class _RichWeeklyDB:
    def __init__(self, snapshot_id: str):
        self.snapshot_id = snapshot_id
        self.metrics = [
            {"metric_key": "revenue_business", "value": 50000.0, "value_status": "OK", "unit": "BRL"},
            {"metric_key": "orders_count", "value": 100.0, "value_status": "OK", "unit": "count"},
            {"metric_key": "total_spend", "value": 8000.0, "value_status": "OK", "unit": "BRL"},
            {"metric_key": "mer", "value": 6.25, "value_status": "OK", "unit": "ratio"},
            {"metric_key": "meta_spend", "value": 5000.0, "value_status": "OK", "unit": "BRL"},
            {"metric_key": "meta_conversions", "value": 70.0, "value_status": "OK", "unit": "count"},
            {"metric_key": "meta_conversion_value", "value": 42000.0, "value_status": "OK", "unit": "BRL"},
            {"metric_key": "roas_meta", "value": 8.4, "value_status": "OK", "unit": "ratio"},
            {"metric_key": "cpa_meta", "value": 71.43, "value_status": "OK", "unit": "BRL"},
            {"metric_key": "google_spend", "value": 3000.0, "value_status": "OK", "unit": "BRL"},
            {"metric_key": "google_purchase_conversions", "value": 45.0, "value_status": "OK", "unit": "count"},
            {"metric_key": "google_purchase_conversion_value", "value": 27000.0, "value_status": "OK", "unit": "BRL"},
            {"metric_key": "google_roas_ecommerce", "value": 9.0, "value_status": "OK", "unit": "ratio"},
            {"metric_key": "google_cpa_ecommerce", "value": 66.67, "value_status": "OK", "unit": "BRL"},
        ]
        self.health = {
            "business": "READY",
            "meta_ads": "READY",
            "google_ads": "READY",
            "ga4": "READY",
        }

    def table(self, name: str):
        if name == "core_metric_snapshots":
            return _Chain([{"id": self.snapshot_id, "metrics": self.metrics, "health": self.health}])
        if name == "core_client_truth":
            return _Chain([{"target_truth": {"revenue_business": {"target": 200000.0, "unit": "BRL"}}}])
        if name == "clients":
            return _Chain([{"id": "uuid-lk-1", "client_id": "lk-sneakers", "name": "LK Sneakers"}])
        if name == "alerts":
            return _Chain([
                {"severity": "HIGH", "title": "Queda de conversoes Meta", "message": "Queda 28%", "status": "OPEN", "resolved_at": None},
                {"severity": "HIGH", "title": "Alerta antigo resolvido", "message": "Ja resolvido", "status": "RESOLVED", "resolved_at": "2026-11-20T00:00:00+00:00"},
            ])
        return _Chain([])


def test_weekly_scheduler_populates_campaign_performance_and_passes_full_context_to_hermes(monkeypatch):
    monkeypatch.setenv("CANONICAL_WEEKLY_REVIEW_ENABLED", "true")
    monkeypatch.setenv("CANONICAL_ANALYSIS_ENABLED", "true")
    monkeypatch.setattr(weekly_sched, "materialize_closed_week", lambda *a, **kw: None)
    monkeypatch.setattr(
        weekly_sched, "_build_change_summary",
        lambda *a, **kw: {"meta": {"main_changes": ["Budget +20% em CBO"]}, "google": {"main_changes": []}},
    )

    import app.core.actions_loader as al_mod
    monkeypatch.setattr(
        al_mod, "load_executed_actions",
        lambda *a, **kw: [{"action_type": "BUDGET_INCREASE", "description": "Escala +20% CBO Vencedora"}],
    )
    monkeypatch.setattr(
        al_mod, "load_open_recommendations",
        lambda *a, **kw: [{"title": "Realocar verba de PMax fria"}],
    )
    monkeypatch.setattr(
        al_mod, "load_manual_changes",
        lambda *a, **kw: [{"channel": "meta", "change_type": "budget_increase", "entity_name": "CBO Vencedora", "reason": "ROAS > 8x"}],
    )

    ps, pe = date(2026, 11, 23), date(2026, 11, 29)
    snap_id = "snap-w48-lk"
    db = _RichWeeklyDB(snap_id)
    store = _MemoryStore()

    # Pre-seed canonical exact-period campaign evidence with delivery metrics
    metrics_map = {m["metric_key"]: m for m in db.metrics}
    meta_cp = campaign_period.build(
        "lk-sneakers", "meta", ps, pe, snap_id,
        [{
            "campaign_id": "m-cbo", "campaign_name": "CBO Vencedora", "status": "ACTIVE",
            "spend": 5000.0, "purchases": 70.0, "purchase_value": 42000.0,
            "impressions": 120000, "clicks": 3000, "ctr": 2.5, "cpc": 1.67, "cpm": 41.67, "frequency": 2.4,
        }],
        metrics_map, collected_at="2026-11-30T07:16:00+00:00", complete=True,
    )
    goog_cp = campaign_period.build(
        "lk-sneakers", "google", ps, pe, snap_id,
        [{
            "campaign_id": "g-search", "campaign_name": "Search Marca", "status": "ENABLED",
            "campaign_type": "SEARCH", "spend": 3000.0, "purchase_conversions": 45.0,
            "purchase_value": 27000.0, "impressions": 40000, "clicks": 2000,
        }],
        metrics_map, collected_at="2026-11-30T07:16:00+00:00", complete=True,
    )
    campaign_period.persist(store, meta_cp)
    campaign_period.persist(store, goog_cp)
    monkeypatch.setattr(weekly_sched, "CoreStore", lambda _db: store)

    res = weekly_sched.run_canonical_weekly_for_client("lk-sneakers", ps, pe, sb=db, _store_override=store)
    assert res["status"] == "WAITING_FOR_HERMES_ANALYSIS"

    report_doc = next(v["document"] for k, v in store.rows.items() if k.startswith("report:"))
    content = report_doc["content"]
    assert content["source_snapshot_id"] == snap_id
    assert content["campaign_performance"]["meta"]["rows"][0]["campaign_name"] == "CBO Vencedora"
    assert content["campaign_performance"]["meta"]["rows"][0]["frequency"] == pytest.approx(2.4)
    assert content["campaign_performance"]["google"]["rows"][0]["campaign_name"] == "Search Marca"
    assert content["campaign_performance"]["google"]["rows"][0]["ctr"] == pytest.approx(5.0)
    assert content["attribution_comparison"]["classification"] == "OVER_ATTRIBUTION"

    handoff = next(v["document"] for k, v in store.rows.items() if k.startswith("analysis-request:"))
    cm = handoff["context_manifest"]
    assert cm["campaign_performance"]["meta"]["rows"][0]["campaign_id"] == "m-cbo"
    assert cm["campaign_performance"]["google"]["rows"][0]["campaign_id"] == "g-search"
    assert cm["attribution_comparison"]["classification"] == "OVER_ATTRIBUTION"
    assert cm["targets"]["revenue_business"]["target"] == 200000.0
    assert len(cm["active_alerts"]) == 1
    assert cm["active_alerts"][0]["title"] == "Queda de conversoes Meta"
    assert len(cm["executed_actions"]) == 1
    assert len(cm["open_recommendations"]) == 1

    prompt = handoff["hermes_prompt"]
    assert "CRUZAMENTO DE ATRIBUICAO (MIDIA VS. RECEITA REAL):" in prompt
    assert "OVER_ATTRIBUTION" in prompt
    assert "CBO Vencedora" in prompt and "freq=2.40" in prompt
    assert "Search Marca" in prompt and "CTR=5.00%" in prompt
    assert "Metas: revenue_business: 200000.0 BRL" in prompt
    assert "Alertas ativos: 1 (1 HIGH)" in prompt
    assert "Acoes executadas no periodo: 1" in prompt
    assert "Recomendacoes abertas nao executadas: 1" in prompt


def test_core_scheduler_enables_campaign_period_capture_only_on_monday_closed_week(monkeypatch):
    from app.core import core_scheduler

    calls = []
    monkeypatch.setattr(
        core_scheduler, "_run_one",
        lambda cid, ps, pe, persist_campaign_rows=True, capture_campaign_period=False: (
            calls.append((cid, ps, pe, persist_campaign_rows, capture_campaign_period)) or ("SUCCEEDED", None)
        ),
    )
    monkeypatch.setattr(core_scheduler, "_insert_running_job", lambda *a, **kw: None)
    monkeypatch.setattr(core_scheduler, "_finish_job", lambda *a, **kw: None)

    fake_db = MagicMock()
    fake_db.table.return_value.select.return_value.eq.return_value.execute.return_value = SimpleNamespace(
        data=[{"client_id": "dipua"}]
    )
    import app.database as db_mod
    monkeypatch.setattr(db_mod, "get_supabase", lambda: fake_db)

    # Monday 2026-11-30 -> period_end = Sunday 2026-11-29 (Mon-Sun closed week!) -> True on 7d, False on 1d
    class _MondayDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 11, 30)

    monkeypatch.setattr(core_scheduler, "date", _MondayDate)
    core_scheduler.run_core_pipeline_all_clients()
    assert calls[0] == ("dipua", date(2026, 11, 23), date(2026, 11, 29), True, True)
    assert calls[1] == ("dipua", date(2026, 11, 29), date(2026, 11, 29), False, False)

    # Wednesday 2026-12-02 -> period_end = Tuesday 2026-12-01 -> False on both
    calls.clear()

    class _WednesdayDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 2)

    monkeypatch.setattr(core_scheduler, "date", _WednesdayDate)
    core_scheduler.run_core_pipeline_all_clients()
    assert calls[0][4] is False
    assert calls[1][4] is False


# ── 5. Weekly Email HTML Renderer ────────────────────────────────────────────

class TestWeeklyEmailRendererDeepIntelligence:
    def test_renders_google_and_meta_narrative_blocks_campaigns_changes_and_pacing(self):
        artifact = {
            "client_id": "lk-sneakers",
            "period_start": "2026-11-01",
            "period_end": "2026-11-07",
            "source_state": [
                {"source_system": "business", "source_state": "READY"},
                {"source_system": "meta_ads", "source_state": "READY"},
                {"source_system": "google_ads", "source_state": "READY"},
            ],
            "content": {
                "targets": {"revenue_business": {"target": 200000.0, "unit": "BRL"}},
                "facts": [
                    {"metric_key": "revenue_business", "value": 52000.0},
                    {"metric_key": "orders_count", "value": 80},
                    {"metric_key": "total_spend", "value": 8000.0},
                    {"metric_key": "mer", "value": 6.5},
                    {"metric_key": "meta_spend", "value": 5000.0},
                    {"metric_key": "meta_conversions", "value": 60},
                    {"metric_key": "meta_conversion_value", "value": 36000.0},
                    {"metric_key": "roas_meta", "value": 7.2},
                    {"metric_key": "cpa_meta", "value": 83.33},
                    {"metric_key": "google_spend", "value": 3000.0},
                    {"metric_key": "google_purchase_conversions", "value": 30},
                    {"metric_key": "google_purchase_conversion_value", "value": 24000.0},
                    {"metric_key": "google_roas_ecommerce", "value": 8.0},
                    {"metric_key": "google_cpa_ecommerce", "value": 100.0},
                ],
                "campaign_performance": {
                    "meta": {
                        "rows": [{
                            "campaign_id": "m1", "campaign_name": "LK | CBO Escala", "status": "ACTIVE",
                            "spend": 5000.0, "purchases": 60, "purchase_value": 36000.0,
                            "roas": 7.2, "cpa": 83.33, "ctr": 2.45, "cpc": 1.8, "cpm": 44.1, "frequency": 2.15,
                        }],
                        "selection": {"top_spend_campaign_ids": ["m1"], "top_efficiency_campaign_ids": ["m1"]},
                    },
                    "google": {
                        "rows": [{
                            "campaign_id": "g1", "campaign_name": "LK | Search Marca", "status": "ENABLED",
                            "campaign_type": "SEARCH", "spend": 3000.0, "purchase_conversions": 30,
                            "purchase_value": 24000.0, "ecommerce_roas": 8.0, "ecommerce_cpa": 100.0,
                            "ctr": 5.2, "cpc": 2.1, "cpm": 109.2,
                        }],
                        "selection": {"top_spend_campaign_ids": ["g1"], "top_efficiency_campaign_ids": ["g1"]},
                    },
                },
                "change_summary": {
                    "google": {"main_changes": ["Ajuste de tROAS em Search Marca para 750%"]},
                },
                "analysis_layer": {
                    "status": "ANALYSIS_COMPLETE",
                    "executive_summary": {
                        "bullets": ["Receita fechou em R$ 52.000,00 com MER de 6,50x."],
                        "key_win": "Escala de Meta e Google manteve eficiência elevada.",
                    },
                    "google_analysis": {
                        "spend_context": "Google Ads investiu R$ 3.000,00 concentrado em Search Marca.",
                        "efficiency_assessment": "ROAS ecommerce de 8,00x com CPA de R$ 100,00.",
                        "conversion_structure": "30 compras reais confirmadas no funil de e-commerce.",
                        "observations": ["CTR de 5,20% indica forte aderência de termos de marca."],
                    },
                    "meta_analysis": {
                        "spend_context": "Meta Ads investiu R$ 5.000,00 com frequência saudável de 2,15.",
                        "efficiency_assessment": "ROAS de 7,20x e CPA de R$ 83,33 sustentam escala.",
                        "audience_context": "CBO Escala liderou aquisição com baixa saturação.",
                        "change_digest_integration": "Aumento de verba manteve estabilidade de CPM.",
                        "observations": ["CTR de 2,45% acima do benchmark da conta."],
                    },
                    "change_digest_section": {
                        "main_changes_narrative": "Foram executados ajustes de verba em CBO Escala e calibragem de tROAS no Google.",
                        "temporal_associations": ["03/11: aumento de verba em CBO Escala seguido de alta de 18% em compras."],
                        "pending_monitoring": ["Acompanhar frequência de CBO Escala nos próximos 7 dias."],
                    },
                    "diagnosis": [],
                    "recommendations": [],
                    "priorities_next_week": [],
                },
            },
        }

        html, validation = render_weekly_email(artifact)

        # Narrative blocks rendered for both Google Ads & Meta Ads
        assert "AN&#193;LISE POR CANAL" in html
        assert "Google Ads &#8212; Leitura da Semana" in html
        assert "Meta Ads &#8212; Leitura da Semana" in html
        assert "Google Ads investiu R$ 3.000,00 concentrado em Search Marca." in html
        assert "Meta Ads investiu R$ 5.000,00 com frequ" in html
        assert "CTR de 5,20% indica forte ader" in html
        assert "CTR de 2,45% acima do benchmark da conta." in html

        # Campaign tables with delivery metrics rendered
        assert "LK | CBO Escala" in html
        assert "Freq 2,15" in html
        assert "LK | Search Marca" in html
        assert "CTR 5,20%" in html

        # Change digest weekly renders Hermes flat narrative + Google fallback changes
        assert "MUDAN&#199;AS DA SEMANA" in html
        assert "calibragem de tROAS no Google" in html
        assert "aumento de verba em CBO Escala" in html
        assert "Ajuste de tROAS em Search Marca para 750%" in html

        # Month pacing rendered cleanly for first week using content.targets
        assert "RITMO DO M&#202;S" in html
        assert validation["month_pacing_available"] is True

    def test_change_digest_weekly_and_month_pacing_edge_cases(self):
        # Hermes flat schema alone renders non-empty HTML
        cd_html = _change_digest_weekly({
            "main_changes_narrative": "Pausa de conjuntos sem conversao.",
            "pending_monitoring": ["Validar CPA em 72h."],
        })
        assert "Pausa de conjuntos sem conversao." in cd_html
        assert "Validar CPA em 72h." in cd_html

        # Month pacing resolves target_override when fact has no embedded target
        pacing_html = _month_pacing_row(
            [{"metric_key": "month_to_date_revenue", "value": 90000.0}],
            "2026-11-09",
            "2026-11-15",
            target_override=180000.0,
        )
        assert "RITMO DO M&#202;S" in pacing_html
        assert "50% da meta" in pacing_html


def test_pilot_run_weekly_materializes_campaigns_and_passes_context_to_hermes(monkeypatch):
    from app.agency_api.v1 import canonical_reports as cr_router
    from app.agency_api.v1.auth import AuthContext
    import app.core.actions_loader as al_mod
    import app.core.canonical_reports as cr_core
    import app.database as db_mod

    monkeypatch.setenv("CANONICAL_ANALYSIS_ENABLED", "true")
    ps, pe = date(2026, 11, 23), date(2026, 11, 29)
    snap_id = "snap-w48-pilot"
    db = _RichWeeklyDB(snap_id)
    store = _MemoryStore()

    metrics_map = {m["metric_key"]: m for m in db.metrics}
    meta_cp = campaign_period.build(
        "lk-sneakers", "meta", ps, pe, snap_id,
        [{
            "campaign_id": "m-pilot", "campaign_name": "Pilot Meta", "status": "ACTIVE",
            "spend": 5000.0, "purchases": 70.0, "purchase_value": 42000.0,
            "impressions": 100000, "clicks": 2500, "ctr": 2.5, "cpc": 2.0, "cpm": 50.0, "frequency": 2.1,
        }],
        metrics_map, collected_at="2026-11-30T07:16:00+00:00", complete=True,
    )
    goog_cp = campaign_period.build(
        "lk-sneakers", "google", ps, pe, snap_id,
        [{
            "campaign_id": "g-pilot", "campaign_name": "Pilot Google", "status": "ENABLED",
            "campaign_type": "SEARCH", "spend": 3000.0, "purchase_conversions": 45.0,
            "purchase_value": 27000.0, "impressions": 30000, "clicks": 1500,
        }],
        metrics_map, collected_at="2026-11-30T07:16:00+00:00", complete=True,
    )

    mat_calls = []

    def fake_materialize_week(client_id, start, end, *, include_campaigns=True, sb=None):
        mat_calls.append((client_id, start, end, include_campaigns))
        campaign_period.persist(store, meta_cp)
        campaign_period.persist(store, goog_cp)
        return snap_id

    monkeypatch.setattr(weekly_sched, "materialize_closed_week", fake_materialize_week)
    monkeypatch.setattr(weekly_sched, "CoreStore", lambda _db: store)
    monkeypatch.setattr(weekly_sched, "_build_change_summary", lambda *a, **kw: {"meta": {}, "google": {}})
    monkeypatch.setattr(cr_core, "CoreStore", lambda _db: store)
    monkeypatch.setattr(db_mod, "get_supabase", lambda: db)
    monkeypatch.setattr(al_mod, "load_executed_actions", lambda *a, **kw: [{"action_type": "SCALE", "description": "Escala Pilot"}])
    monkeypatch.setattr(al_mod, "load_open_recommendations", lambda *a, **kw: [{"title": "Rec Aberta"}])
    monkeypatch.setattr(al_mod, "load_manual_changes", lambda *a, **kw: [])

    out = cr_router.pilot_run(
        client_id="lk-sneakers",
        report_type="weekly",
        period_start="2026-11-23",
        period_end="2026-11-29",
        version=None,
        auth=AuthContext(scope="agency_admin"),
    )
    assert out["status"] == "WAITING_FOR_HERMES_ANALYSIS"
    assert mat_calls == [("lk-sneakers", ps, pe, True)]

    handoff = next(v["document"] for k, v in store.rows.items() if k.startswith("analysis-request:"))
    cm = handoff["context_manifest"]
    assert cm["campaign_performance"]["meta"]["rows"][0]["campaign_id"] == "m-pilot"
    assert cm["campaign_performance"]["google"]["rows"][0]["campaign_id"] == "g-pilot"
    assert cm["attribution_comparison"]["classification"] == "OVER_ATTRIBUTION"
    assert cm["targets"]["revenue_business"]["target"] == 200000.0
    assert len(cm["active_alerts"]) == 1
    assert len(cm["executed_actions"]) == 1
    assert len(cm["open_recommendations"]) == 1


def test_renders_weekly_when_campaign_evidence_is_list_and_structured_channel_analysis():
    artifact = {
        "report_id": "rep-dipua-list-ev",
        "client_id": "dipua",
        "period_start": "2026-11-23",
        "period_end": "2026-11-29",
        "report_type": "weekly",
        "version": 6,
        "status": "READY_FOR_REVIEW",
        "quality_scores": {"data_quality": 96, "data_label": "COMPLETE"},
        "content": {
            "facts": [
                {"metric_key": "ga4_revenue", "value": 276717.81, "state": "READY"},
                {"metric_key": "ga4_purchases", "value": 879, "state": "READY"},
                {"metric_key": "total_spend", "value": 21279.96, "state": "READY"},
                {"metric_key": "meta_spend", "value": 13793.44, "state": "READY"},
                {"metric_key": "meta_conversions", "value": 525, "state": "READY"},
                {"metric_key": "meta_conversion_value", "value": 165969.54, "state": "READY"},
                {"metric_key": "roas_meta", "value": 12.03, "state": "READY"},
                {"metric_key": "cpa_meta", "value": 26.27, "state": "READY"},
                {"metric_key": "google_spend", "value": 7486.52, "state": "READY"},
                {"metric_key": "google_purchase_conversions", "value": 311.81, "state": "READY"},
                {"metric_key": "google_purchase_conversion_value", "value": 110731.36, "state": "READY"},
                {"metric_key": "google_roas_ecommerce", "value": 14.79, "state": "READY"},
                {"metric_key": "google_cpa_ecommerce", "value": 24.01, "state": "READY"},
            ],
            "analysis_layer": {
                "status": "ANALYSIS_COMPLETE",
                "executive_summary": {"bullets": ["Investimento subiu 34% WoW com melhora simultânea de ROAS."]},
                "google_analysis": {
                    "spend_brl": 7486.52,
                    "purchase_conversions": 311.81,
                    "roas_ecommerce": 14.79,
                    "cpa_ecommerce_brl": 24.01,
                    "wow": {"spend_delta_pct": 41.6, "roas_ecommerce_delta_pct": 60.4, "cpa_ecommerce_delta_pct": -50.5},
                    "campaign_evidence": [
                        {
                            "campaign_name": "DP | BR | SEARCH | MARCA | EXATA",
                            "observation": "Maior eficiência e volume de compras do canal.",
                            "volume_sufficient": True,
                        }
                    ],
                    "change_context": {"interpretation": "Cobertura de mudanças Google PARTIAL."},
                    "granularity_limit": "Evidência canônica até nível de campanha.",
                },
                "meta_analysis": {
                    "spend_brl": 13793.44,
                    "conversions": 525,
                    "roas": 12.03,
                    "cpa_brl": 26.27,
                    "wow": {"spend_delta_pct": 30.2, "roas_delta_pct": 60.6, "cpa_delta_pct": -44.0},
                    "campaign_evidence": [
                        {
                            "campaign_name": "DP | VENDAS | CATALOGO | DPA",
                            "observation": "Melhor CPA e maior ROAS entre campanhas Meta.",
                            "volume_sufficient": True,
                        }
                    ],
                    "change_context": {"interpretation": "611 eventos relevantes observados na janela."},
                },
                "diagnosis": [],
                "recommendations": [],
                "priorities_next_week": [],
            },
        },
    }
    html_out, validation = render_weekly_email(artifact)
    assert validation["ok"] is True
    assert "AN&#193;LISE POR CANAL" in html_out
    assert "Google Ads &#8212; Leitura da Semana" in html_out
    assert "Meta Ads &#8212; Leitura da Semana" in html_out
    assert "DP | BR | SEARCH | MARCA | EXATA" in html_out
    assert "DP | VENDAS | CATALOGO | DPA" in html_out
    assert "14,8x" in html_out or "14,79x" in html_out
    assert "611 eventos relevantes observados na janela." in html_out


def test_report_version_accepts_superseded_fields():
    from app.agency_api.v1.canonical_reports import ReportVersion

    rv = ReportVersion(
        client_id="dipua",
        canonical_engine="H7",
        engine_version="abc123",
        version=4,
        generated_at="2026-12-02T17:03:14+00:00",
        period_start="2026-11-23",
        period_end="2026-11-29",
        source_state=[],
        certification_status=[],
        review_status="COMPLETE",
        content={},
        evidence_refs=["snap:1"],
        report_id="f88d139d-bd30-5005-89e8-d58c30cce27a",
        report_type="weekly",
        artifact_hash="a" * 64,
        idempotency_key="b" * 64,
        status="SUPERSEDED",
        superseded_at="2026-12-03T17:27:02+00:00",
        superseded_by_actor="canonical_pilot_run_supersede",
        superseded_by_version=6,
    )
    assert rv.status == "SUPERSEDED"
    assert rv.superseded_by_actor == "canonical_pilot_run_supersede"
    assert rv.superseded_by_version == 6
