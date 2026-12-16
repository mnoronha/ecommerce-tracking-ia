"""Isolated tests for /presence Core API router (auth negative + e-commerce + clinica CFM)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.main import app
from app.routers import presence as presence_router


def test_presence_routes_reject_unauthenticated_requests():
    client = TestClient(app)
    r1 = client.get("/presence/lk-sneakers/latest")
    r2 = client.get("/presence/lk-sneakers/report")
    r3 = client.post("/presence/lk-sneakers/audits/run")
    r4 = client.post("/presence/3e20e8b9-c1b5-449f-bc5c-eb0a00704387/report/approval",
                     json={"version": "0" * 64, "approved": True})
    assert r1.status_code in (401, 403)
    assert r2.status_code in (401, 403)
    assert r3.status_code in (401, 403)
    assert r4.status_code in (401, 403)


def test_presence_latest_and_report_for_ecommerce_and_clinica(monkeypatch):
    def _build_fake_sb(vertical: str):
        is_clinic = vertical == "clinica"
        client_row = {
            "id": "02a2a276-40ce-4154-bc7f-f3b586e13bc9" if is_clinic else "3e20e8b9-c1b5-449f-bc5c-eb0a00704387",
            "name": "Clínica Dr. Tárcio" if is_clinic else "LK Sneakers",
            "pixel_id": "clinica-dr-tarcio-m970" if is_clinic else "lk-sneakers",
            "client_id": "clinica-tarcio-caetano" if is_clinic else "lk-sneakers",
            "client_type": "leads" if is_clinic else "ecommerce",
            "business_model": "lead_generation" if is_clinic else "ecommerce",
            "ecommerce_platform": "wordpress" if is_clinic else "shopify",
            "woo_store_url": "https://drtarciocaetano.com.br/" if is_clinic else None,
            "search_console_site_url": None if is_clinic else "sc-domain:lksneakers.com.br",
            "shopify_store_domain": None,
            "shopify_domain": None if is_clinic else "lk-sneakerss.myshopify.com",
            "merchant_center_id": None if is_clinic else "5297679409",
            "ga4_property_id": "535269006" if is_clinic else "348553567",
            "ga4_reporting_enabled": not is_clinic,
        }
        audit_row = {
            "id": "audit-1",
            "vertical": vertical,
            "audit_type": "connected",
            "status": "done",
            "score_total": 72.73 if is_clinic else 45.45,
            "score_ai": 0.0 if is_clinic else 50.0,
            "score_google": None if is_clinic else 18.75,
            "score_seo": 100.0 if is_clinic else 50.0,
            "score_local": None,
            "score_measurement": None if is_clinic else 100.0,
            "audit_coverage": 0.55 if is_clinic else 0.88,
            "confidence": "MEDIUM" if is_clinic else "HIGH",
            "score_is_provisional": is_clinic,
            "audit_version": "1",
            "scoring_version": "1",
            "checks_version": "1",
            "baseline_period_start": "2026-11-12",
            "baseline_period_end": "2026-12-09",
            "started_at": "2026-12-10T17:42:00Z",
            "finished_at": "2026-12-10T17:43:00Z",
        }
        checks_rows = [
            {
                "id": "chk-geo",
                "check_id": "geo.appearance",
                "status": "FAIL" if is_clinic else "WARN",
                "weight": 3,
                "confidence": "HIGH",
                "sample_coverage": 1.0,
                "evidence_snapshot": {
                    "non_brand_appearance_rate": 0.25 if is_clinic else 0.5938,
                    "non_brand_share_of_voice": 0.0417 if is_clinic else 0.1242,
                    "non_brand_valid_responses": 32,
                    "non_brand_mentioned_count": 8 if is_clinic else 19,
                    "brand_presence_info": {"total": 8, "mentioned": 8, "appearance_rate": 1.0},
                    "by_intent": {
                        "marca": {"total": 8, "mentioned": 8, "appearance_rate": 1.0},
                        "categoria": {"total": 32 if is_clinic else 24, "mentioned": 8 if is_clinic else 17, "appearance_rate": 0.25 if is_clinic else 0.7083},
                        "comparacao": {"total": 0 if is_clinic else 8, "mentioned": 0 if is_clinic else 2, "appearance_rate": None if is_clinic else 0.25},
                    },
                    "by_platform": {
                        "chatgpt": {"non_brand_appearance_rate": 0.5, "non_brand_mentioned": 4, "non_brand_total": 8},
                        "gemini": {"non_brand_appearance_rate": 0.125, "non_brand_mentioned": 1, "non_brand_total": 8},
                    },
                    "non_brand_top_competitors": (
                        [{"domain": "okadacirurgiaplastica.com.br", "mentions": 11}]
                        if is_clinic
                        else [
                            {"domain": "nike.com.br", "mentions": 7},
                            {"domain": "palmtree48.com.br", "mentions": 7},
                            {"domain": "juicysneakers.com.br", "mentions": 6},
                            {"domain": "newbalance.com.br", "mentions": 4},
                        ]
                    ),
                },
                "fetched_at": "2026-12-10T17:43:00Z",
            },
            {
                "id": "chk-track",
                "check_id": "track.ai_sources",
                "status": "UNKNOWN" if is_clinic else "PASS",
                "weight": 2,
                "confidence": "LOW" if is_clinic else "HIGH",
                "sample_coverage": None if is_clinic else 1.0,
                "evidence_snapshot": (
                    {"reason": "GA4 desabilitado."}
                    if is_clinic
                    else {"window_days": 28, "ai_sessions": 1641, "ai_conversions": 43, "ai_purchases": 5, "ai_revenue": 9097.45}
                ),
                "fetched_at": "2026-12-10T17:43:00Z",
            },
            {
                "id": "chk-dis",
                "check_id": "feed.disapprovals",
                "status": "NOT_APPLICABLE" if is_clinic else "WARN",
                "weight": 3,
                "confidence": "HIGH",
                "sample_coverage": 1.0,
                "evidence_snapshot": {} if is_clinic else {
                    "snapshot_date": "2026-12-09",
                    "online": {"total_products": 9685, "approved_only": 9660, "disapproved_products": 19, "products_with_errors": 25, "error_rate": 0.0026},
                    "local": {"total_products": 9435, "products_blocked_or_pending": 9435, "error_rate": 1.0, "root_cause": "store_code / inventário local não verificado"},
                },
                "fetched_at": "2026-12-10T17:43:00Z",
            },
            {
                "id": "chk-rep",
                "check_id": "rep.reviews",
                "status": "UNKNOWN",
                "weight": 3,
                "confidence": "LOW",
                "sample_coverage": None,
                "evidence_snapshot": {"reason": "Sem integração autorizada de avaliações."},
                "fetched_at": "2026-12-10T17:43:00Z",
            },
        ]
        findings_rows = [
            {
                "id": "f-1",
                "fingerprint": f"{client_row['client_id']}:geo.appearance:rate",
                "lifecycle": "OPEN",
                "severity": "HIGH" if is_clinic else "MEDIUM",
                "confidence": "HIGH",
                "owner": "NOROLABS_SEO",
                "summary": "Resumo teste",
                "recommendation": "Recomendação informativa",
                "evidence": {},
                "regulatory_review": is_clinic,
                "regulatory_reviewed_at": None,
                "first_seen_at": "2026-12-10T17:00:00Z",
                "last_seen_at": "2026-12-10T17:43:00Z",
                "resolved_at": None,
            }
        ]

        class _FakeSB:
            def table(self, name):
                q = MagicMock()
                q.select.return_value = q
                q.eq.return_value = q
                q.gte.return_value = q
                q.in_.return_value = q
                q.order.return_value = q
                q.limit.return_value = q
                if name == "clients":
                    q.execute.return_value = SimpleNamespace(data=[client_row])
                elif name == "presence_audits":
                    q.execute.return_value = SimpleNamespace(data=[audit_row])
                elif name == "presence_checks":
                    q.execute.return_value = SimpleNamespace(data=checks_rows)
                elif name == "presence_findings":
                    q.execute.return_value = SimpleNamespace(data=findings_rows)
                elif name == "v_presence_score":
                    q.execute.return_value = SimpleNamespace(data=[])
                elif name == "ai_visibility_metrics":
                    q.execute.return_value = SimpleNamespace(
                        data=[
                            {
                                "prompt_id": "p-1",
                                "platform": "gemini",
                                "collection_location_code": 1001773,
                                "own_brand_mentioned": False,
                                "response_text": "As melhores lojas online de sneakers premium no Brasil incluem ArtWalk e Maze com curadoria oficial de lancamentos e autenticidade garantida.",
                                "date": "2026-12-10",
                            }
                        ]
                    )
                elif name == "ai_visibility_prompts":
                    q.execute.return_value = SimpleNamespace(
                        data=[
                            {
                                "id": "p-1",
                                "prompt_text": "Quais são as melhores lojas online de sneakers premium no Brasil?",
                                "category": "comparacao",
                                "intent": "commercial",
                            }
                        ]
                    )
                return q

        return _FakeSB()

    # 1. E-commerce (LK)
    monkeypatch.setattr(presence_router, "get_supabase", lambda: _build_fake_sb("ecommerce"))
    lk_latest = presence_router.get_latest_presence("lk-sneakers", include_resolved=False)
    assert lk_latest["audit"]["score_total"] == 45.45
    assert lk_latest["audit"]["score_is_provisional"] is False
    assert lk_latest["feed_by_channel"]["online"]["total_products"] == 9685
    assert lk_latest["feed_by_channel"]["local"]["products_blocked_or_pending"] == 9435
    assert "store_code" in lk_latest["feed_by_channel"]["local"]["root_cause"]
    assert "Claude" in lk_latest["methodology_note"]
    assert "Jardins" not in lk_latest["methodology_note"]
    assert "comparacao" in lk_latest["ai_visibility"]["by_intent"]

    lk_report = presence_router.get_presence_report_draft("lk-sneakers")
    assert lk_report["report_status"] == "DRAFT_FOR_REVIEW"
    assert lk_report["approved_for_delivery"] is False
    assert lk_report["cfm_notice"] is None
    cv = lk_report["client_view"]
    assert cv["tracking_status_label"] == "Rastreamento funcionando"
    assert cv["ai_collection_date"] == "10/12/2026"
    assert cv["ai_funnel"]["ai_purchases"] == 5
    assert len(cv["opening_highlights"]) == 5
    assert any("No Gemini" in s and "1 de 8" in s for s in cv["opening_highlights"])
    assert any("8 de 8 respostas" in s for s in cv["opening_highlights"])
    assert any("5 compras" in s for s in cv["opening_highlights"])
    assert "10/12/2026" in cv["methodology_plain"]
    assert "1 resposta válida, 1 sem a marca" in cv["methodology_plain"]
    assert "Gemini — São Paulo (cidade)" in cv["methodology_plain"]
    assert "Perplexity" not in cv["methodology_plain"]
    assert len(cv["missed_examples"]) == 1
    assert cv["missed_examples"][0]["platform"] == "gemini"
    store_names = [s["name"] for s in cv["competitors_split"]["competitor_stores"]]
    brand_names = [b["name"] for b in cv["competitors_split"]["cited_brands"]]
    assert "Palm Tree 48" in store_names and "Nike" not in store_names
    assert "Nike" in brand_names and "New Balance" in brand_names
    # Zero technical jargon and no "Jardins" in LK plain-language client view
    cv_blob = str(cv)
    for forbidden in ("sessionSource", "location_code", "SoV", "PASS", "WARN", "JSON-LD", "Jardins", "348553567"):
        assert forbidden not in cv_blob, f"Unexpected technical token in client_view: {forbidden}"

    # 2. Clínica (Dr. Tárcio)
    monkeypatch.setattr(presence_router, "get_supabase", lambda: _build_fake_sb("clinica"))
    cl_latest = presence_router.get_latest_presence("clinica-dr-tarcio-m970", include_resolved=False)
    assert cl_latest["audit"]["score_is_provisional"] is True
    assert cl_latest["feed_by_channel"] is None
    assert cl_latest["ai_visibility"]["cfm_regulated"] is True
    assert cl_latest["ai_visibility"]["allow_promotional_comparison"] is False
    assert "comparacao" not in cl_latest["ai_visibility"]["by_intent"]
    assert "Jardins, São Paulo" in cl_latest["methodology_note"]
    assert cl_latest["findings_summary"]["cfm_count"] == 1
    google_area = next(a for a in cl_latest["areas"] if a["key"] == "google")
    assert google_area["state"] == "not_applicable"

    cl_report = presence_router.get_presence_report_draft("clinica-dr-tarcio-m970")
    assert cl_report["report_status"] == "DRAFT_FOR_REVIEW"
    assert cl_report["provisional_notice"] is not None
    assert cl_report["cfm_notice"] is not None
    cl_cv = cl_report["client_view"]
    assert cl_cv["tracking_status_label"] == "Rastreamento pendente"
    assert "Gemini — São Paulo (cidade)" in cl_cv["methodology_plain"]
    assert "Jardins" not in cl_cv["methodology_plain"]
    assert cl_cv["missed_examples"] == []  # comparison prompt filtered out for clinic CFM
