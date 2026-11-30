"""
Isolated unit tests for:
  1. Canonical report artifact_hash normalization across PostgreSQL jsonb round-trips
     (generate -> apply_analysis -> verify_artifact_hash -> dispatch_test_email /
      get_artifact / preview_html), plus strict tamper detection.
  2. Custom period metric resolution in GET /agency/v1/clients/{client_id}/metrics:
     - 100% 1d snapshot aggregation (zero external collector calls)
     - Read-only on-demand collector fallback for view=live (<= 95 days)
     - Explicit preservation of NOT_CONTRACTED / MISSING (never fabricates 0)
     - Certified view & > 95 days guardrails.

Strictly isolated: zero production DB writes, zero external network calls.
"""
from __future__ import annotations

import copy
import importlib
import json
import os
import threading
import uuid
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agency_api.v1.auth import AuthContext, SCOPE_READ_ANY
from app.agency_api.v1.canonical_reports import router as canonical_reports_router
from app.core.canonical_reports import (
    ARTIFACT_HASH_EXCLUDE,
    Flags,
    ReportError,
    Reports,
    compute_artifact_hash,
    digest,
    verify_artifact_hash,
)
from app.core.custom_period_metrics import (
    MAX_CUSTOM_PERIOD_DAYS,
    aggregate_daily_snapshots,
    resolve_custom_period_metrics,
)
from app.core.dqg import CollectionResult
from app.core.report_email_transport import (
    InMemoryTestDeliveryAuditStore,
    dispatch_test_email,
)

v1_router = importlib.import_module("app.agency_api.v1.router")


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════

def _simulate_pg_jsonb_roundtrip(obj):
    """Simulate PostgreSQL jsonb normalization: -0.0 -> 0.0 and int/float round-trip."""
    def _strip_neg_zero(v):
        if isinstance(v, bool) or v is None:
            return v
        if isinstance(v, float) and v == 0.0:
            return 0.0  # Postgres jsonb drops negative sign on -0.0
        if isinstance(v, dict):
            return {k: _strip_neg_zero(val) for k, val in v.items()}
        if isinstance(v, list):
            return [_strip_neg_zero(x) for x in v]
        return v

    return json.loads(json.dumps(_strip_neg_zero(obj), ensure_ascii=False))


class _JsonbSimStore:
    """In-memory CAS store that simulates PostgreSQL jsonb round-trip on every write."""

    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}
        self._lock = threading.RLock()

    def get(self, key: str):
        with self._lock:
            entry = self.rows.get(key)
            return copy.deepcopy(entry) if entry else None

    def cas(self, key: str, revision, document: dict) -> bool:
        with self._lock:
            old = self.rows.get(key)
            if (old["revision"] if old else None) != revision:
                return False
            self.rows[key] = {
                "revision": 1 if old is None else old["revision"] + 1,
                "document": _simulate_pg_jsonb_roundtrip(document),
            }
            return True

    def max_version(self, report_id: str):
        with self._lock:
            prefix = f"report:{report_id}:v"
            versions = [
                int(k[len(prefix):])
                for k in self.rows
                if k.startswith(prefix) and k[len(prefix):].isdigit()
            ]
            return max(versions) if versions else None


def _base_weekly_artifact(client_id: str = "dipua") -> dict:
    return {
        "client_id": client_id,
        "canonical_engine": "H7",
        "engine_version": "a" * 64,
        "version": 1,
        "period_start": "2026-11-23",
        "period_end": "2026-11-29",
        "generated_at": "2026-11-30T08:00:00+00:00",
        "source_state": [{"source": "meta_ads", "source_state": "READY"}],
        "certification_status": [{"metric_key": "meta_spend", "certification_status": "PROVISIONAL"}],
        "review_status": "READY",
        "content": {
            "client_id": client_id,
            "analysis_period": {"start": "2026-11-23", "end": "2026-11-29"},
            "business_truth": "Weekly canonical report.",
            "facts": [
                {"metric_key": "meta_spend", "value": 3743.61, "unit": "BRL", "value_status": "OK"},
                {"metric_key": "meta_conversions", "value": 140.0, "unit": "conversions", "value_status": "OK"},
            ],
            "channels": {"meta": {"spend": 3743.61, "conversions": 140.0, "source_state": "READY"}},
            "hypotheses": [],
            "recommendations": [],
            "limitations": [],
            "status": "READY",
            "core_writes": False,
            "platform_writes": False,
            "analysis_layer": {
                "status": "WAITING_FOR_HERMES_ANALYSIS",
                "anomalies_detected": [],
                "wow_comparison": {"available": False},
                "executive_summary": {"bullets": [], "key_win": None, "key_risk": None},
                "google_analysis": None,
                "meta_analysis": None,
                "diagnosis": [],
                "recommendations": [],
                "change_digest_section": None,
                "priorities_next_week": [],
                "analysis_notes": "Awaiting Hermes",
                "engine_version": "2",
            },
        },
        "evidence_refs": [
            {
                "source": "core_metric_snapshots",
                "client_id": client_id,
                "period_start": "2026-11-23",
                "period_end": "2026-11-29",
                "metric_count": 2,
            }
        ],
    }


def _hermes_payload_with_neg_zero(ar_id: str) -> dict:
    return {
        "analysis_request_id": ar_id,
        "report_version": 1,
        "executive_summary": {
            "bullets": [
                "Investimento Meta de R$ 3.743,61 com 140 conversões.",
                "Eficiência manteve CPA sob controle na semana fechada.",
            ],
            "key_win": "ROAS sustentado acima de 12x no Meta.",
            "key_risk": "Contração de volume exige validação humana.",
        },
        "channel_analysis": {"meta": {"spend_context": "Meta R$ 3.743,61"}},
        "performance_drilldown": {
            "channels": {
                "google": {
                    "campaign_ranking": [
                        {
                            "mix_effect_roas": -0.0,
                            "efficiency_effect_roas": -0.0,
                            "roas_change_contribution": 0.0,
                            "conversions": 44.0,
                        }
                    ]
                }
            }
        },
        "diagnosis": [
            {
                "observation": "Volume reduziu com eficiência preservada.",
                "diagnosis": "Contração controlada de escala.",
                "recommended_action": "Revisar orçamento diário de DP | VENDAS | CATEGORIAS.",
            }
        ],
        "recommendations": [
            {
                "problem_or_opportunity": "Retomar escala com controle de CPA",
                "evidence": "140 conversões no Meta com ROAS 12,26x",
                "action": "Revisar limite de orçamento em DP | VENDAS | CATEGORIAS com aprovação humana",
                "priority": "P1",
            }
        ],
        "priorities": [
            {
                "action": "Validar orçamento semanal de Meta Ads",
                "owner": "Media",
            }
        ],
        "limitations": "PROVISIONAL",
        "analysis_quality": 9.0,
        "analysis_engine_metadata": {"model": "gpt-5.6-sol", "provider": "openai-codex"},
    }


# ══════════════════════════════════════════════════════════════════════════════
# 1. Canonical Report Artifact Hash Integrity (Block 2)
# ══════════════════════════════════════════════════════════════════════════════


class TestArtifactHashNormalizationAndIntegrity:
    def test_post_hermes_report_with_neg_zero_survives_jsonb_roundtrip_across_all_endpoints(self):
        store = _JsonbSimStore()
        flags = Flags(
            CANONICAL_WEEKLY_REVIEW_ENABLED=True,
            CANONICAL_MONTHLY_REVIEW_ENABLED=True,
            REPORT_PUBLISH_ENABLED=True,
            REPORT_DELIVERY_ENABLED=True,
        )
        reports = Reports(store, flags)
        v1 = reports.generate(_base_weekly_artifact("dipua"))
        ar_id = str(uuid.uuid4())
        v2 = reports.apply_analysis(
            v1["report_id"],
            1,
            _hermes_payload_with_neg_zero(ar_id),
            ar_id,
            actor="canonical_analysis_callback",
            at=datetime.now(timezone.utc).isoformat(),
        )
        assert v2["version"] == 2
        assert v2["status"] == "READY_FOR_REVIEW"
        assert verify_artifact_hash(v2) is True

        # 1) dispatch_test_email must pass integrity check and send [TESTE INTERNO]
        audit = InMemoryTestDeliveryAuditStore()
        with patch(
            "app.services.resend.send_email_tracked",
            return_value=(True, "resend_msg_norm_01", None),
        ):
            res = dispatch_test_email(
                report_id=v2["report_id"],
                report_version=2,
                client_id="dipua",
                actor="maico@norolabs.com.br",
                idempotency_key="idem-norm-hash-0001",
                reports=reports,
                audit_store=audit,
            )
        assert res["status"] == "SENT"
        assert res["cta_authorized"] is False

        # 2) get_artifact and preview_html endpoints must both pass integrity check
        app = FastAPI()
        app.include_router(canonical_reports_router)
        app.dependency_overrides[SCOPE_READ_ANY] = lambda: AuthContext(
            scope="platform_web", client_ids=None, subject="maico@norolabs.com.br"
        )
        env = {
            "CANONICAL_WEEKLY_REVIEW_ENABLED": "true",
            "CANONICAL_MONTHLY_REVIEW_ENABLED": "true",
            "REPORT_PUBLISH_ENABLED": "true",
            "REPORT_DELIVERY_ENABLED": "true",
        }
        with patch("app.agency_api.v1.canonical_reports.service", return_value=reports), \
             patch.dict(os.environ, env):
            client = TestClient(app)
            r_art = client.get(f"/agency/v1/canonical-reports/{v2['report_id']}/artifact?version=2")
            assert r_art.status_code == 200, r_art.text
            assert r_art.json()["integrity"] == "VERIFIED"

            r_prev = client.get(f"/agency/v1/canonical-reports/{v2['report_id']}/preview-html?version=2")
            assert r_prev.status_code == 200, r_prev.text

    def test_legacy_raw_digest_report_remains_valid_for_backwards_compat(self):
        doc = _base_weekly_artifact("lk-sneakers")
        doc["report_id"] = "rep-legacy-1"
        doc["report_type"] = "weekly"
        doc["idempotency_key"] = "ik-legacy-1"
        doc["status"] = "PUBLISHED"
        legacy_payload = {k: v for k, v in doc.items() if k not in ARTIFACT_HASH_EXCLUDE}
        doc["artifact_hash"] = digest(legacy_payload)
        assert verify_artifact_hash(doc) is True

    def test_real_content_tampering_is_still_rejected_everywhere(self):
        store = _JsonbSimStore()
        flags = Flags(CANONICAL_WEEKLY_REVIEW_ENABLED=True)
        reports = Reports(store, flags)
        v1 = reports.generate(_base_weekly_artifact("dipua"))

        # Directly tamper stored content without updating artifact_hash
        key = f"report:{v1['report_id']}:v1"
        store.rows[key]["document"]["content"]["facts"][0]["value"] = 999999.99

        tampered = reports.get(v1["report_id"], 1)
        assert verify_artifact_hash(tampered) is False

        audit = InMemoryTestDeliveryAuditStore()
        with pytest.raises(ReportError, match="ARTIFACT_INTEGRITY_ERROR"):
            dispatch_test_email(
                report_id=v1["report_id"],
                report_version=1,
                client_id="dipua",
                actor="maico@norolabs.com.br",
                idempotency_key="idem-tampered-0001",
                reports=reports,
                audit_store=audit,
            )


# ══════════════════════════════════════════════════════════════════════════════
# 2. Custom Period Metric Resolution (Block 3)
# ══════════════════════════════════════════════════════════════════════════════


class _FakeRangeQuery:
    def __init__(self, rows: list[dict]):
        self._rows = list(rows)
        self._eq: list[tuple[str, object]] = []
        self._gte: list[tuple[str, str]] = []
        self._lte: list[tuple[str, str]] = []
        self._order_col: str | None = None
        self._order_desc = False
        self._limit: int | None = None

    def select(self, *_a, **_kw):
        return self

    def eq(self, col: str, val: object):
        self._eq.append((col, val))
        return self

    def gte(self, col: str, val: str):
        self._gte.append((col, val))
        return self

    def lte(self, col: str, val: str):
        self._lte.append((col, val))
        return self

    def order(self, col: str, desc: bool = False):
        self._order_col = col
        self._order_desc = desc
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def execute(self):
        out = []
        for r in self._rows:
            if not all(r.get(c) == v for c, v in self._eq):
                continue
            if not all(str(r.get(c) or "") >= v for c, v in self._gte):
                continue
            if not all(str(r.get(c) or "") <= v for c, v in self._lte):
                continue
            out.append(r)
        if self._order_col:
            out.sort(key=lambda r: str(r.get(self._order_col) or ""), reverse=self._order_desc)
        if self._limit is not None:
            out = out[: self._limit]
        return SimpleNamespace(data=out)


class _FakeRangeDB:
    def __init__(self, snapshots: list[dict], clients: list[dict] | None = None):
        self._snapshots = snapshots
        self._clients = clients or []
        self.write_attempts: list[str] = []

    def table(self, name: str):
        if name == "core_metric_snapshots":
            return _FakeRangeQuery(self._snapshots)
        if name == "clients":
            return _FakeRangeQuery(self._clients)
        if name == "core_client_truth":
            return _FakeRangeQuery([])
        self.write_attempts.append(name)
        return _FakeRangeQuery([])


def _make_1d_snap(day: str, rev: float, orders: int, meta_spend: float, google_spend: float) -> dict:
    return {
        "id": f"snap-{day}",
        "client_id": "lk-sneakers",
        "period_start": day,
        "period_end": day,
        "view": "live",
        "computed_at": f"{day}T23:59:00+00:00",
        "client_truth_version": 2,
        "target_truth_version": 3,
        "conversion_map_version": 1,
        "metrics": [
            {"metric_key": "revenue_business", "value": rev, "value_status": "OK"},
            {"metric_key": "orders_count", "value": orders, "value_status": "OK"},
            {"metric_key": "meta_spend", "value": meta_spend, "value_status": "OK"},
            {"metric_key": "meta_conversions", "value": 10, "value_status": "OK"},
            {"metric_key": "meta_conversion_value", "value": meta_spend * 5, "value_status": "OK"},
            {"metric_key": "google_spend", "value": google_spend, "value_status": "OK"},
            {"metric_key": "google_conversions", "value": 5, "value_status": "OK"},
            {"metric_key": "google_conversion_value", "value": google_spend * 4, "value_status": "OK"},
            {"metric_key": "google_purchase_conversions", "value": 5, "value_status": "OK"},
            {"metric_key": "google_purchase_conversion_value", "value": google_spend * 4, "value_status": "OK"},
            {"metric_key": "ga4_sessions", "value": 1000, "value_status": "OK"},
            {"metric_key": "ga4_purchases", "value": orders, "value_status": "OK"},
            {"metric_key": "ga4_revenue", "value": rev, "value_status": "OK"},
        ],
        "health": {
            "business": "READY",
            "meta_ads": "READY",
            "google_ads": "READY",
            "ga4": "READY",
        },
    }


class TestCustomPeriodMetrics:
    def test_full_1d_coverage_aggregates_without_external_collectors(self):
        snaps = [
            _make_1d_snap("2026-11-26", 10000.0, 20, 1000.0, 500.0),
            _make_1d_snap("2026-11-27", 15000.0, 30, 1200.0, 800.0),
            _make_1d_snap("2026-11-28", 20000.0, 40, 1800.0, 700.0),
        ]
        db = _FakeRangeDB(snaps)
        lk_meta = {
            "client_id": "lk-sneakers",
            "business_model": "ecommerce",
            "timezone": "America/Sao_Paulo",
            "currency": "BRL",
        }
        with (
            patch.object(v1_router, "_load_client_meta", return_value=lk_meta),
            patch.object(v1_router, "_get_db", return_value=db),
            patch("app.core.custom_period_metrics.collect_custom_period_readonly") as mock_ondemand,
        ):
            res = v1_router.get_metrics(
                client_id="lk-sneakers",
                period="2026-11-26:2026-11-28",
                view="live",
            )

        mock_ondemand.assert_not_called()
        assert res.period.start == date(2026, 11, 26)
        assert res.period.end == date(2026, 11, 28)
        by_key = {m.metric_key: m for m in res.metrics}
        assert by_key["revenue_business"].value == 45000.0
        assert by_key["orders_count"].value == 90
        assert by_key["meta_spend"].value == 4000.0
        assert by_key["google_spend"].value == 2000.0
        assert by_key["total_spend"].value == 6000.0
        assert by_key["mer"].value == 7.5
        assert by_key["ga4_sessions"].value == 3000

    def test_incomplete_1d_coverage_falls_back_to_readonly_collectors_and_preserves_not_contracted(self):
        client_row = {
            "id": "uuid-dipua-1",
            "client_id": "dipua",
            "name": "Dipua",
            "timezone": "America/Sao_Paulo",
            "currency": "BRL",
            "country": "BR",
            "business_model": "ecommerce",
            "ecommerce_platform": "vnda",
            "shopify_health": None,
            "meta_ad_account_id": "act_123",
            "meta_access_token": "tok_meta",
            "google_ads_customer_id": "1234567890",
            "google_ads_refresh_token": "tok_google",
            "google_ads_login_customer_id": None,
            "ga4_property_id": "999888",
        }
        db = _FakeRangeDB(snapshots=[], clients=[client_row])

        now_utc = datetime.now(timezone.utc)
        meta_coll = CollectionResult(
            source_system="meta_ads",
            semantic_domain="ADS",
            account_id="act_123",
            client_currency="BRL",
            client_timezone="America/Sao_Paulo",
            period_start=date(2026, 11, 1),
            period_end=date(2026, 11, 29),
            rows=[{"spend": 30000.0}],
            aggregates={"meta_spend": 30000.0, "meta_conversions": 800.0, "meta_conversion_value": 240000.0},
            collected_at=now_utc,
        )
        google_coll = CollectionResult(
            source_system="google_ads",
            semantic_domain="ADS",
            account_id="1234567890",
            client_currency="BRL",
            client_timezone="America/Sao_Paulo",
            period_start=date(2026, 11, 1),
            period_end=date(2026, 11, 29),
            rows=[{"spend": 15000.0}],
            aggregates={
                "google_spend": 15000.0,
                "google_conversions": 400.0,
                "google_conversion_value": 120000.0,
                "google_purchase_conversions": 400.0,
                "google_purchase_conversion_value": 120000.0,
            },
            collected_at=now_utc,
        )
        ga4_coll = CollectionResult(
            source_system="ga4",
            semantic_domain="JOURNEY",
            account_id="999888",
            client_currency="BRL",
            client_timezone="America/Sao_Paulo",
            period_start=date(2026, 11, 1),
            period_end=date(2026, 11, 29),
            rows=[{"sessions": 80000}],
            aggregates={"ga4_sessions": 80000, "ga4_purchases": 2100, "ga4_revenue": 650000.0},
            collected_at=now_utc,
        )

        with (
            patch("app.core.custom_period_metrics.crypto.decrypt_client_secrets", lambda c: c),
            patch("app.core.custom_period_metrics.collect_meta_ads", return_value=meta_coll),
            patch("app.core.custom_period_metrics.collect_google_ads", return_value=google_coll),
            patch("app.core.custom_period_metrics.collect_ga4", return_value=ga4_coll),
        ):
            resolved = resolve_custom_period_metrics(
                db, "dipua", date(2026, 11, 1), date(2026, 11, 29), view="live"
            )

        assert resolved is not None
        assert resolved["resolution"] == "on_demand_readonly"
        assert resolved["health"]["business"] == "NOT_CONTRACTED"
        assert resolved["health"]["ga4"] == "READY"
        assert db.write_attempts == []

        by_key = {m["metric_key"]: m for m in resolved["metrics"]}
        # VNDA has no Shopify adapter: MUST stay None + NOT_APPLICABLE, never 0
        assert by_key["revenue_business"]["value"] is None
        assert by_key["revenue_business"]["value_status"] == "NOT_APPLICABLE"
        assert by_key["orders_count"]["value"] is None
        assert by_key["mer"]["value"] is None
        # GA4 and Ads populated accurately
        assert by_key["ga4_revenue"]["value"] == 650000.0
        assert by_key["ga4_purchases"]["value"] == 2100
        assert by_key["total_spend"]["value"] == 45000.0

    def test_certified_view_never_fabricates_on_demand(self):
        db = _FakeRangeDB(snapshots=[], clients=[{"id": "uuid-1", "client_id": "dipua"}])
        with patch("app.core.custom_period_metrics.collect_custom_period_readonly") as mock_collect:
            res = resolve_custom_period_metrics(
                db, "dipua", date(2026, 11, 1), date(2026, 11, 29), view="certified"
            )
        assert res is None
        mock_collect.assert_not_called()

    def test_oversized_range_above_95_days_is_rejected_without_collectors(self):
        db = _FakeRangeDB(snapshots=[], clients=[{"id": "uuid-1", "client_id": "dipua"}])
        with patch("app.core.custom_period_metrics.collect_custom_period_readonly") as mock_collect:
            res = resolve_custom_period_metrics(
                db,
                "dipua",
                date(2026, 1, 1),
                date(2026, 1, 1).replace(month=6),  # > MAX_CUSTOM_PERIOD_DAYS
                view="live",
            )
        assert res is None
        mock_collect.assert_not_called()
        assert MAX_CUSTOM_PERIOD_DAYS == 95
