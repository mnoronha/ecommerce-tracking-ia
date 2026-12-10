"""CFM / regulatory guardrails for the `clinica` vertical."""

from __future__ import annotations

import re

from .models import FindingSpec

# Checks whose findings touch public content, AI answers, GBP, or reviews
CFM_REGULATED_CHECKS: frozenset[str] = frozenset({
    "geo.appearance",
    "local.gbp_complete",
    "rep.reviews",
    "content.faq",
    "geo.citable_content",
    "schema.local",
})

# Patterns prohibited in medical/CFM copy (promotional claims, guaranteed results, before/after)
CFM_PROMOTIONAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bantes\s+e\s+depois\b", re.IGNORECASE),
    re.compile(r"\bresultado(?:s)?\s+garantido(?:s)?\b", re.IGNORECASE),
    re.compile(r"\b100%\s+garantido\b", re.IGNORECASE),
    re.compile(r"\bpromo[çc][ãa]o\b", re.IGNORECASE),
    re.compile(r"\bdesconto(?:s)?\b", re.IGNORECASE),
    re.compile(r"\bpre[çc]o\s+(?:especial|imperd[íi]vel|promocional)\b", re.IGNORECASE),
    re.compile(r"\bmelhor\s+(?:m[ée]dico|cirurgi[ãa]o|cl[íi]nica)\b", re.IGNORECASE),
    re.compile(r"\bsem\s+dor\s+garantid[ao]\b", re.IGNORECASE),
    re.compile(r"\bmarque\s+j[áa]\s+com\s+desconto\b", re.IGNORECASE),
)


def find_cfm_violations(text: str) -> list[str]:
    """Return list of matched prohibited promotional phrases in `text`."""
    if not text:
        return []
    hits: list[str] = []
    for pattern in CFM_PROMOTIONAL_PATTERNS:
        m = pattern.search(text)
        if m:
            hits.append(m.group(0))
    return hits


def is_cfm_compliant(text: str) -> bool:
    return len(find_cfm_violations(text)) == 0


def apply_cfm_guard(finding: FindingSpec, vertical: str) -> FindingSpec:
    """
    Enforce CFM compliance for `clinica` vertical:
    - Automatically flags `regulatory_review = True` for regulated checks.
    - Rejects promotional text in summary/recommendation by raising ValueError
      so non-compliant copy can never be persisted silently.
    """
    if vertical != "clinica":
        return finding

    if finding.check_id in CFM_REGULATED_CHECKS:
        finding.regulatory_review = True

    violations = find_cfm_violations(finding.summary) + find_cfm_violations(finding.recommendation)
    if violations:
        raise ValueError(
            f"CFM guardrail blocked promotional text in {finding.check_id}: {', '.join(violations)}"
        )
    return finding
