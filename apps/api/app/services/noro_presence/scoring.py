"""Presence Score, weighted coverage, and confidence calculations (PRD v2, scoring_version 1)."""

from __future__ import annotations

from typing import Optional

from .models import CONFIDENCE_RANK, RANK_TO_CONFIDENCE, STATUS_SCORE, CheckResult

PROVISIONAL_COVERAGE_THRESHOLD = 0.60
AREA_MIN_COVERAGE_THRESHOLD = 0.50
AREAS = ("ai", "google", "seo", "local", "measurement")


def compute_scores(results: list[CheckResult]) -> dict:
    """
    Compute Presence Score (0-100), per-area scores, weighted `audit_coverage`,
    `score_is_provisional`, and `confidence`.

    Rules (PRD v2):
    - PASS=1.0, WARN=0.5, FAIL=0.0; UNKNOWN / NOT_APPLICABLE / NOT_TESTED / ERROR
      do NOT enter the score denominator.
    - `audit_coverage` = weight(executed valid checks) / weight(applicable checks).
      UNKNOWN has no score and stays in the applicable denominator only.
    - `score_is_provisional` = True whenever `audit_coverage < 0.60`.
    - An area with coverage < 50% returns None ("dados insuficientes").
    - `confidence` = minimum confidence among executed weight-3 checks,
      downgraded by one level when `audit_coverage < 0.60`.
    """
    applicable = [r for r in results if r.status != "NOT_APPLICABLE"]
    scored = [r for r in applicable if r.status in STATUS_SCORE]

    total_app_weight = sum(r.weight for r in applicable)
    total_scored_weight = sum(r.weight for r in scored)

    if total_app_weight > 0:
        audit_coverage = round(total_scored_weight / total_app_weight, 4)
    else:
        audit_coverage = 0.0

    if total_scored_weight > 0:
        weighted_sum = sum(r.weight * STATUS_SCORE[r.status] for r in scored)
        score_total: Optional[float] = round((weighted_sum / total_scored_weight) * 100.0, 2)
    else:
        score_total = None

    area_scores: dict[str, Optional[float]] = {}
    area_coverages: dict[str, Optional[float]] = {}
    for area in AREAS:
        a_app = [r for r in applicable if r.area == area]
        a_scored = [r for r in scored if r.area == area]
        a_app_w = sum(r.weight for r in a_app)
        a_sc_w = sum(r.weight for r in a_scored)
        if a_app_w == 0:
            area_scores[area] = None
            area_coverages[area] = None
            continue
        cov = a_sc_w / a_app_w
        area_coverages[area] = round(cov, 4)
        if cov < AREA_MIN_COVERAGE_THRESHOLD or a_sc_w == 0:
            area_scores[area] = None
        else:
            a_sum = sum(r.weight * STATUS_SCORE[r.status] for r in a_scored)
            area_scores[area] = round((a_sum / a_sc_w) * 100.0, 2)

    score_is_provisional = audit_coverage < PROVISIONAL_COVERAGE_THRESHOLD

    # Confidence: min confidence among executed weight-3 checks, stepped down if provisional
    w3_ranks = [
        CONFIDENCE_RANK[r.confidence]
        for r in scored
        if r.weight == 3 and r.confidence in CONFIDENCE_RANK
    ]
    if not w3_ranks:
        base_rank = 1  # LOW
    else:
        base_rank = min(w3_ranks)

    if score_is_provisional:
        final_rank = max(1, base_rank - 1)
    else:
        final_rank = base_rank

    return {
        "score_total": score_total,
        "score_ai": area_scores["ai"],
        "score_google": area_scores["google"],
        "score_seo": area_scores["seo"],
        "score_local": area_scores["local"],
        "score_measurement": area_scores["measurement"],
        "audit_coverage": audit_coverage,
        "confidence": RANK_TO_CONFIDENCE[final_rank],
        "score_is_provisional": score_is_provisional,
        "area_coverages": area_coverages,
    }
