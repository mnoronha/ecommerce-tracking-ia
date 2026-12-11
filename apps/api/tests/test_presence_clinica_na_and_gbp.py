"""Isolated unit tests for non-ecommerce feed NOT_APPLICABLE & GBP pending reason (PR #119)."""

from datetime import date

from app.services.noro_presence.checks import (
    _check_gbp,
    check_feed_attributes,
    check_feed_custom_labels,
    check_feed_disapprovals,
    check_schema_product,
)
from app.services.noro_presence.models import CheckResult
from app.services.noro_presence.scoring import compute_scores


def test_clinica_feed_checks_are_not_applicable_and_excluded_from_coverage():
    client = {"id": "cl-1", "client_id": "clinica-tarcio-caetano", "business_model": "lead_generation"}
    today = date(2026, 12, 11)

    r_dis = check_feed_disapprovals(client, "clinica", today, None, None)
    r_att = check_feed_attributes(client, "clinica", today, None, None)
    r_lbl = check_feed_custom_labels(client, "clinica", today, None, None)
    r_prd = check_schema_product("drtarciocaetano.com.br", "clinica")

    for r in (r_dis, r_att, r_lbl, r_prd):
        assert r.status == "NOT_APPLICABLE", f"{r.check_id} should be NOT_APPLICABLE, got {r.status}"

    # Verify NOT_APPLICABLE checks are strictly excluded from audit_coverage denominator
    pass_check = CheckResult(check_id="access.robots", area="seo", weight=3, status="PASS", confidence="HIGH")
    gbp_check = _check_gbp("clinica-tarcio-caetano", "clinica", today, reviews=False)
    assert gbp_check.status == "UNKNOWN"
    assert gbp_check.evidence_snapshot.get("reason") == "acesso ao Perfil da Empresa pendente"

    scores = compute_scores([r_dis, r_att, r_lbl, r_prd, pass_check, gbp_check])
    # Applicable weight = 3 (robots) + 3 (gbp) = 6; executed = 3 -> coverage = 0.50 (NOT diluted by 11 feed/product weight!)
    assert scores["audit_coverage"] == 0.5
    assert scores["score_total"] == 100.0
