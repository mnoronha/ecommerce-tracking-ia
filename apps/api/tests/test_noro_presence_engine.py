"""Isolated tests for noro_presence engine: scoring, coverage, CWV LCP, lifecycle, CFM, scheduler."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core.scheduler_setup import build_scheduler
from app.services.noro_presence.cfm import apply_cfm_guard, is_cfm_compliant
from app.services.noro_presence.checks import (
    check_feed_attributes,
    check_feed_custom_labels,
    check_feed_disapprovals,
    check_geo_appearance,
    check_perf_cwv,
    check_search_console_health,
    classify_prompt_intent,
)
from app.services.noro_presence.engine import reconcile_findings, resolve_domain, resolve_vertical
from app.services.noro_presence.models import CheckResult, FindingSpec
from app.services.noro_presence.scoring import compute_scores


class _InMemoryFindingsDB:
    """Minimal in-memory Supabase table double for `presence_findings`."""

    def __init__(self):
        self.rows: list[dict] = []
        self._seq = 0

    def table(self, name: str):
        assert name == "presence_findings"
        return _TableOp(self)


class _TableOp:
    def __init__(self, db: _InMemoryFindingsDB):
        self._db = db
        self._op = None
        self._payload = None
        self._filters: dict = {}

    def select(self, *_a):
        self._op = "select"
        return self

    def insert(self, payload: dict):
        self._op = "insert"
        self._payload = dict(payload)
        return self

    def update(self, payload: dict):
        self._op = "update"
        self._payload = dict(payload)
        return self

    def eq(self, col: str, val):
        self._filters[col] = val
        return self

    def execute(self):
        if self._op == "select":
            out = [
                dict(r)
                for r in self._db.rows
                if all(r.get(k) == v for k, v in self._filters.items())
            ]
            return SimpleNamespace(data=out)
        if self._op == "insert":
            fp = self._payload["fingerprint"]
            cid = self._payload["client_id"]
            if any(r["client_id"] == cid and r["fingerprint"] == fp for r in self._db.rows):
                raise RuntimeError(f"UNIQUE VIOLATION on ({cid}, {fp})")
            self._db._seq += 1
            row = {"id": f"finding-{self._db._seq}", **self._payload}
            self._db.rows.append(row)
            return SimpleNamespace(data=[dict(row)])
        if self._op == "update":
            updated = []
            for r in self._db.rows:
                if all(r.get(k) == v for k, v in self._filters.items()):
                    r.update(self._payload)
                    updated.append(dict(r))
            return SimpleNamespace(data=updated)
        raise AssertionError(f"Unknown op: {self._op}")


def test_scoring_weighted_coverage_provisional_and_area_threshold():
    results = [
        CheckResult("geo.appearance", "ai", "PASS", weight=3, confidence="HIGH"),
        CheckResult("feed.disapprovals", "google", "FAIL", weight=3, confidence="HIGH"),
        CheckResult("feed.attributes", "google", "WARN", weight=3, confidence="HIGH"),
        CheckResult("feed.custom_labels", "google", "UNKNOWN", weight=2, confidence="LOW"),
        CheckResult("schema.product", "seo", "PASS", weight=3, confidence="HIGH"),
        CheckResult("schema.local", "seo", "NOT_APPLICABLE", weight=3),
        CheckResult("access.robots", "seo", "PASS", weight=3, confidence="HIGH"),
        CheckResult("perf.cwv", "seo", "WARN", weight=2, confidence="HIGH"),
        CheckResult("local.gbp_complete", "local", "NOT_APPLICABLE", weight=3),
        CheckResult("rep.reviews", "local", "UNKNOWN", weight=3, confidence="LOW"),
        CheckResult("track.ai_sources", "measurement", "UNKNOWN", weight=2, confidence="LOW"),
        CheckResult("search_console.health", "measurement", "PASS", weight=1, confidence="HIGH"),
    ]
    scores = compute_scores(results)
    # Applicable weights = 3+3+3+2+3+3+2+3+2+1 = 25
    # Scored weights = 3(ai)+3+3(google)+3+3+2(seo)+1(meas) = 18 -> 18/25 = 0.72
    assert scores["audit_coverage"] == 0.72
    assert scores["score_is_provisional"] is False
    assert scores["confidence"] == "HIGH"
    assert scores["score_ai"] == 100.0
    assert scores["score_google"] == 25.0  # (0*3 + 0.5*3)/6 * 100
    assert scores["score_seo"] == 87.5  # (3 + 3 + 1)/8 * 100
    # Local has 0/3 coverage (<50%) and measurement has 1/3 coverage (<50%) -> None
    assert scores["score_local"] is None
    assert scores["score_measurement"] is None

    # Low coverage (<60%) triggers provisional + confidence downgrade
    sparse = [
        CheckResult("access.robots", "seo", "PASS", weight=3, confidence="HIGH"),
        CheckResult("geo.appearance", "ai", "UNKNOWN", weight=3, confidence="LOW"),
        CheckResult("rep.reviews", "local", "UNKNOWN", weight=3, confidence="LOW"),
    ]
    sparse_scores = compute_scores(sparse)
    assert sparse_scores["audit_coverage"] == round(3 / 9, 4)
    assert sparse_scores["score_is_provisional"] is True
    assert sparse_scores["confidence"] == "MEDIUM"  # HIGH downgraded by 1 level


def test_checks_without_access_return_unknown_with_reason_never_pass():
    client = {"id": "c-dipua", "merchant_center_id": None, "search_console_site_url": None}
    today = date(2026, 12, 10)
    sb = MagicMock()

    r_dis = check_feed_disapprovals(client, "ecommerce", today, None)
    r_attr = check_feed_attributes(client, "ecommerce", today, None, None)
    r_lbl = check_feed_custom_labels(client, "ecommerce", today, None, None)
    r_gsc = check_search_console_health(sb, client, today)

    for res in (r_dis, r_attr, r_lbl, r_gsc):
        assert res.status == "UNKNOWN"
        assert res.evidence_snapshot.get("reason")
        assert res.findings == []


def test_cwv_lk_mobile_lcp_3_2s_emits_finding_even_when_perf_is_93():
    fake_sb = MagicMock()
    cached_row = {
        "status": "ok",
        "checked_at": "2026-12-10T15:32:09+00:00",
        "data": {
            "url": "https://lksneakers.com.br",
            "status": "ok",
            "check_status": "PASS",
            "mobile": {
                "performance": 0.93,
                "metrics": {
                    "lcp": {"value": 3200.0, "display": "3.2 s"},
                    "cls": {"value": 0.0, "display": "0"},
                },
            },
            "desktop": {
                "performance": 1.0,
                "metrics": {
                    "lcp": {"value": 500.0, "display": "0.5 s"},
                    "cls": {"value": 0.022, "display": "0.022"},
                },
            },
        },
    }
    fake_sb.table.return_value.select.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value = SimpleNamespace(
        data=[cached_row]
    )

    res = check_perf_cwv(
        fake_sb,
        {"id": "lk-uuid"},
        "lksneakers.com.br",
        date(2026, 12, 10),
        run_live=False,
    )
    assert res.status == "WARN"
    assert len(res.findings) == 1
    f = res.findings[0]
    assert f.entity == "lcp_mobile"
    assert f.severity == "MEDIUM"
    assert "3,2 s" in f.summary
    assert f.fingerprint_for("lk-sneakers") == "lk-sneakers:perf.cwv:lcp_mobile"


def test_reconcile_findings_idempotent_2x_and_open_resolved_regressed_cycle():
    db = _InMemoryFindingsDB()
    f_gtin = FindingSpec(
        check_id="feed.attributes",
        entity="gtin",
        severity="HIGH",
        owner="ECOMMERCE_PLATFORM",
        summary="67,2% sem GTIN",
        recommendation="Preencher GTIN",
        confidence="HIGH",
    )

    # Run 1: opens finding
    res1 = [CheckResult("feed.attributes", "google", "FAIL", 3, "HIGH", findings=[f_gtin])]
    out1 = reconcile_findings(
        db,
        client_id="c1",
        client_slug="lk-sneakers",
        vertical="ecommerce",
        check_results=res1,
        check_run_ids={"feed.attributes": "run-1"},
        now_iso="2026-12-10T10:00:00Z",
    )
    assert out1["counts"] == {"opened": 1, "updated": 0, "regressed": 0, "resolved": 0}
    assert len(db.rows) == 1
    assert db.rows[0]["lifecycle"] == "OPEN"
    assert db.rows[0]["first_seen_at"] == "2026-12-10T10:00:00Z"

    # Run 2 (same finding): updates in place, ZERO duplicates, preserves first_seen_at
    out2 = reconcile_findings(
        db,
        client_id="c1",
        client_slug="lk-sneakers",
        vertical="ecommerce",
        check_results=res1,
        check_run_ids={"feed.attributes": "run-2"},
        now_iso="2026-12-10T11:00:00Z",
    )
    assert out2["counts"] == {"opened": 0, "updated": 1, "regressed": 0, "resolved": 0}
    assert len(db.rows) == 1
    assert db.rows[0]["lifecycle"] == "OPEN"
    assert db.rows[0]["first_seen_at"] == "2026-12-10T10:00:00Z"
    assert db.rows[0]["last_seen_at"] == "2026-12-10T11:00:00Z"

    # Run 3 (check returns UNKNOWN): MUST NOT close open finding
    res_unknown = [CheckResult("feed.attributes", "google", "UNKNOWN", 3, "LOW", findings=[])]
    out3 = reconcile_findings(
        db,
        client_id="c1",
        client_slug="lk-sneakers",
        vertical="ecommerce",
        check_results=res_unknown,
        check_run_ids={"feed.attributes": "run-3"},
        now_iso="2026-12-10T12:00:00Z",
    )
    assert out3["counts"]["resolved"] == 0
    assert db.rows[0]["lifecycle"] == "OPEN"

    # Run 4 (check returns PASS): transitions OPEN -> RESOLVED
    res_pass = [CheckResult("feed.attributes", "google", "PASS", 3, "HIGH", findings=[])]
    out4 = reconcile_findings(
        db,
        client_id="c1",
        client_slug="lk-sneakers",
        vertical="ecommerce",
        check_results=res_pass,
        check_run_ids={"feed.attributes": "run-4"},
        now_iso="2026-12-10T13:00:00Z",
    )
    assert out4["counts"]["resolved"] == 1
    assert db.rows[0]["lifecycle"] == "RESOLVED"
    assert db.rows[0]["resolved_at"] == "2026-12-10T13:00:00Z"

    # Run 5 (finding reappears): transitions RESOLVED -> REGRESSED
    out5 = reconcile_findings(
        db,
        client_id="c1",
        client_slug="lk-sneakers",
        vertical="ecommerce",
        check_results=res1,
        check_run_ids={"feed.attributes": "run-5"},
        now_iso="2026-12-10T14:00:00Z",
    )
    assert out5["counts"]["regressed"] == 1
    assert len(db.rows) == 1
    assert db.rows[0]["lifecycle"] == "REGRESSED"
    assert db.rows[0]["resolved_at"] is None


def test_cfm_guard_flags_regulatory_review_and_blocks_promotional_text():
    good = FindingSpec(
        check_id="geo.appearance",
        entity="rate",
        severity="HIGH",
        owner="NOROLABS_SEO",
        summary="Presença em respostas de IA em 10%.",
        recommendation="Publicar conteúdo informativo sobre especialidades nos Jardins (São Paulo).",
    )
    guarded = apply_cfm_guard(good, "clinica")
    assert guarded.regulatory_review is True
    assert is_cfm_compliant(guarded.recommendation) is True

    bad = FindingSpec(
        check_id="geo.appearance",
        entity="rate",
        severity="HIGH",
        owner="NOROLABS_SEO",
        summary="Clínica com resultado garantido e antes e depois.",
        recommendation="Divulgar promoção com desconto.",
    )
    with pytest.raises(ValueError, match="CFM guardrail"):
        apply_cfm_guard(bad, "clinica")


def test_domain_and_vertical_resolution_and_scheduler_registration():
    dipua = {"client_id": "dipua", "client_type": "ecommerce", "woo_store_url": "https://www.dipua.com.br/"}
    clinica = {"client_id": "clinica-tarcio-caetano", "client_type": "leads", "woo_store_url": "https://drtarciocaetano.com.br/"}
    lk = {"client_id": "lk-sneakers", "client_type": "ecommerce", "shopify_domain": "lk-sneakerss.myshopify.com", "search_console_site_url": "sc-domain:lksneakers.com.br"}

    assert resolve_vertical(dipua) == "ecommerce"
    assert resolve_vertical(clinica) == "clinica"
    assert resolve_domain(dipua) == "www.dipua.com.br"
    assert resolve_domain(clinica) == "drtarciocaetano.com.br"
    assert resolve_domain(lk) == "lksneakers.com.br"

    sched, _ = build_scheduler()
    job = sched.get_job("presence_audit_weekly")
    assert job is not None
    assert job.func.__name__ == "_run_presence_audit_weekly"


def test_feed_checks_split_online_and_local_with_store_code_and_online_severity():
    client = {"id": "c-lk", "merchant_center_id": "5297679409"}
    today = date(2026, 12, 10)
    snapshot = {
        "snapshot_date": "2026-12-09",
        "total_products": 19120,
        "approved_products": 9684,
        "pending_products": 9441,
        "disapproved_products": 19,
        "products_with_errors": 9460,
        "feed_health_score": 38,
    }
    channel_stats = {
        "sampled": 19120,
        "has_status_split": True,
        "channels": {
            "online": {
                "total": 9685,
                "missing_gtin": 3417,
                "missing_brand": 5,
                "with_custom_label": 0,
                "approved_only": 9660,
                "pending_only": 6,
                "disapproved": 19,
                "products_with_errors": 25,
                "products_with_warnings": 211,
                "top_error_codes": {"attribute_violating_content_quality_policy": 14},
            },
            "local": {
                "total": 9435,
                "missing_gtin": 9435,
                "missing_brand": 1,
                "with_custom_label": 0,
                "approved_only": 0,
                "pending_only": 9435,
                "disapproved": 0,
                "products_with_errors": 9435,
                "products_with_warnings": 3,
                "top_error_codes": {"local_requires_review": 9435},
            },
        },
    }

    # 1. feed.disapprovals: online has 0.26% errors -> WARN/MEDIUM (NOT CRITICAL!), local cites store_code
    r_dis = check_feed_disapprovals(client, "ecommerce", today, snapshot, channel_stats)
    assert r_dis.status == "WARN"
    by_ent_dis = {f.entity: f for f in r_dis.findings}
    assert set(by_ent_dis.keys()) == {"online", "local"}
    assert by_ent_dis["online"].severity == "MEDIUM"
    assert by_ent_dis["local"].severity == "HIGH"
    assert "store_code" in by_ent_dis["local"].summary.lower()

    # 2. feed.attributes: online 35.3% missing GTIN -> FAIL/HIGH; local 100% -> separate finding
    r_attr = check_feed_attributes(client, "ecommerce", today, snapshot, channel_stats)
    assert r_attr.status == "FAIL"
    assert r_attr.evidence_snapshot["online"]["missing_gtin"] == 3417
    assert r_attr.evidence_snapshot["local"]["missing_gtin"] == 9435
    assert round(r_attr.evidence_snapshot["online"]["missing_gtin_pct"], 3) == 0.353
    assert r_attr.evidence_snapshot["local"]["missing_gtin_pct"] == 1.0
    by_ent_attr = {f.entity: f for f in r_attr.findings}
    assert set(by_ent_attr.keys()) == {"gtin_online", "gtin_local"}
    assert by_ent_attr["gtin_online"].severity == "HIGH"
    assert by_ent_attr["gtin_local"].severity == "MEDIUM"

    # 3. feed.custom_labels: separate online (HIGH) and local (LOW) findings
    r_lbl = check_feed_custom_labels(client, "ecommerce", today, snapshot, channel_stats)
    assert r_lbl.status == "FAIL"
    by_ent_lbl = {f.entity: f for f in r_lbl.findings}
    assert set(by_ent_lbl.keys()) == {"online", "local"}
    assert by_ent_lbl["online"].severity == "HIGH"
    assert by_ent_lbl["local"].severity == "LOW"


def test_geo_appearance_scores_only_non_brand_and_records_intent_and_sov():
    assert classify_prompt_intent("marca", "informational", "A Dipua é confiável?", ["Dipua"]) == "marca"
    assert classify_prompt_intent("categoria", "commercial", "Onde comprar anel com pedra natural?", ["Dipua"]) == "categoria"
    assert classify_prompt_intent("comparacao", "commercial", "Compare marcas brasileiras", ["Dipua"]) == "comparacao"
    assert classify_prompt_intent("local_procedimento", "local", "Rinoplastia nos Jardins SP", ["Dr. Tárcio"]) == "categoria"

    prompts = [
        {"id": "p-brand", "prompt_text": "A Dipua é confiável?", "category": "marca", "intent": "informational"},
        {"id": "p-cat", "prompt_text": "Onde comprar anel com pedra natural?", "category": "categoria", "intent": "commercial"},
        {"id": "p-cmp", "prompt_text": "Compare marcas brasileiras de joias", "category": "comparacao", "intent": "commercial"},
    ]
    # 100% mentioned on brand queries, 0% on categoria & comparacao -> check MUST be FAIL!
    metrics = [
        {
            "prompt_id": "p-brand",
            "platform": "chatgpt",
            "own_brand_mentioned": True,
            "cited_sources": [{"url": "https://www.dipua.com.br/"}, {"url": "https://images.openai.com/x.png"}],
            "date": "2026-12-10",
        },
        {
            "prompt_id": "p-cat",
            "platform": "chatgpt",
            "own_brand_mentioned": False,
            "cited_sources": [
                {"url": "https://korossy.com.br/aneis"},
                {"url": "https://reclameaqui.com.br/x"},
            ],
            "date": "2026-12-10",
        },
        {
            "prompt_id": "p-cmp",
            "platform": "perplexity",
            "own_brand_mentioned": False,
            "cited_sources": [{"url": "https://korossy.com.br/"}, {"url": "https://uruzbr.com/"}],
            "date": "2026-12-10",
        },
    ]
    brands = [{"brand_name": "Dipua", "brand_aliases": ["Dipuá"], "website_url": "https://www.dipua.com.br", "is_own_brand": True}]

    class FakeSB:
        def table(self, name):
            q = MagicMock()
            q.select.return_value = q
            q.eq.return_value = q
            q.gte.return_value = q
            q.lte.return_value = q
            if name == "ai_visibility_metrics":
                q.execute.return_value = SimpleNamespace(data=metrics)
            elif name == "ai_visibility_prompts":
                q.execute.return_value = SimpleNamespace(data=prompts)
            elif name == "ai_visibility_brands":
                q.execute.return_value = SimpleNamespace(data=brands)
            return q

    res = check_geo_appearance(FakeSB(), {"id": "c-dipua", "woo_store_url": "https://www.dipua.com.br"}, "ecommerce", date(2026, 12, 10))
    assert res.status == "FAIL"
    ev = res.evidence_snapshot
    assert ev["brand_presence_info"]["appearance_rate"] == 1.0
    assert ev["non_brand_appearance_rate"] == 0.0
    assert ev["non_brand_share_of_voice"] == 0.0
    assert ev["by_intent"]["marca"]["mentioned"] == 1
    assert ev["by_intent"]["categoria"]["mentioned"] == 0
    assert ev["by_intent"]["comparacao"]["mentioned"] == 0
    top_domains = [c["domain"] for c in ev["non_brand_top_competitors"]]
    assert "korossy.com.br" in top_domains
    assert "images.openai.com" not in top_domains
    assert "reclameaqui.com.br" not in top_domains
    assert len(res.findings) == 1
    assert res.findings[0].severity == "HIGH"


def test_geo_appearance_thresholds_70_pass_30_warn_below_30_fail():
    def _run_rate(mentioned_nb: int, total_nb: int) -> CheckResult:
        prompts = [{"id": f"p-{i}", "prompt_text": f"categoria {i}", "category": "categoria", "intent": "commercial"} for i in range(total_nb)]
        metrics = [
            {"prompt_id": f"p-{i}", "platform": "chatgpt", "own_brand_mentioned": (i < mentioned_nb), "cited_sources": [], "date": "2026-12-10"}
            for i in range(total_nb)
        ]

        class _SB:
            def table(self, name):
                q = MagicMock()
                q.select.return_value = q
                q.eq.return_value = q
                q.gte.return_value = q
                q.lte.return_value = q
                data = metrics if name == "ai_visibility_metrics" else (prompts if name == "ai_visibility_prompts" else [])
                q.execute.return_value = SimpleNamespace(data=data)
                return q

        return check_geo_appearance(_SB(), {"id": "c1"}, "ecommerce", date(2026, 12, 10))

    r_pass = _run_rate(7, 10)  # 70% -> PASS, score_ai = 100
    assert r_pass.status == "PASS"
    assert compute_scores([r_pass])["score_ai"] == 100.0
    assert r_pass.findings == []

    r_warn = _run_rate(6, 10)  # 60% -> WARN, score_ai = 50
    assert r_warn.status == "WARN"
    assert compute_scores([r_warn])["score_ai"] == 50.0
    assert r_warn.findings[0].severity == "MEDIUM"

    r_warn_edge = _run_rate(3, 10)  # 30% -> WARN, score_ai = 50
    assert r_warn_edge.status == "WARN"
    assert compute_scores([r_warn_edge])["score_ai"] == 50.0

    r_fail = _run_rate(2, 10)  # 20% (<30%) -> FAIL, score_ai = 0
    assert r_fail.status == "FAIL"
    assert compute_scores([r_fail])["score_ai"] == 0.0
    assert r_fail.findings[0].severity == "HIGH"
