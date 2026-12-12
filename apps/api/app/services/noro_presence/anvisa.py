"""Anvisa / regulatory guardrails for supplements & clinical nutrition e-commerce (RDC 243/2018 & IN 28/2018)."""

from __future__ import annotations

import re

from .models import FindingSpec

# Checks whose findings touch public content, AI answers, product copy, feed titles, or reviews
ANVISA_REGULATED_CHECKS: frozenset[str] = frozenset({
    "geo.appearance",
    "feed.disapprovals",
    "feed.title_optimization",
    "content.faq",
    "geo.citable_content",
    "rep.reviews",
    "schema.product",
})

# Health / therapeutic / weight-loss / effect claims prohibited without explicit Anvisa authorization
ANVISA_PROHIBITED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bemagrece(?:r|mento|dor)?\b", re.IGNORECASE),
    re.compile(r"\bperda\s+de\s+peso\b", re.IGNORECASE),
    re.compile(r"\bqueima\s+(?:de\s+)?gordura\b", re.IGNORECASE),
    re.compile(r"\bseca\s+barriga\b", re.IGNORECASE),
    re.compile(r"\bcura(?:r|tiv[oa])?\b", re.IGNORECASE),
    re.compile(r"\btrata(?:mento)?\s+(?:de|da|do|das|dos|contra)\b", re.IGNORECASE),
    re.compile(r"\bprevine\b", re.IGNORECASE),
    re.compile(r"\bpreven[çc][ãa]o\s+(?:de|da|do|contra)\b", re.IGNORECASE),
    re.compile(r"\bimunidade\b", re.IGNORECASE),
    re.compile(r"\bdesincha(?:r)?\b", re.IGNORECASE),
    re.compile(r"\bdetox\b", re.IGNORECASE),
    re.compile(r"\banti[- ]?idade\b", re.IGNORECASE),
    re.compile(r"\bantienvelhecimento\b", re.IGNORECASE),
    re.compile(r"\brejuvenesce(?:r|dor)?\b", re.IGNORECASE),
    re.compile(r"\bcombate\s+(?:a|o|as|os)?\s*(?:doen[çc]a|inflama[çc][ãa]o|c[âa]ncer|diabetes|infec[çc][ãa]o)\b", re.IGNORECASE),
    re.compile(r"\belimina\s+(?:gordura|toxinas|doen[çc]as|celulite)\b", re.IGNORECASE),
    re.compile(r"\bcicatriza(?:[çc][ãa]o)?\s+(?:r[áa]pida|feridas|garantida)\b", re.IGNORECASE),
    re.compile(r"\bresultado(?:s)?\s+garantido(?:s)?\b", re.IGNORECASE),
    re.compile(r"\b100%\s+garantido\b", re.IGNORECASE),
    re.compile(r"\bmilagros[oa]\b", re.IGNORECASE),
    re.compile(r"\bcomprovado\s+cientificamente\b", re.IGNORECASE),
)

_SUPPLEMENTS_SLUGS: frozenset[str] = frozenset({
    "enutri",
})


def is_anvisa_regulated_client(client: dict, *, onboarding_vertical: str | None = None) -> bool:
    """Return True when the client operates in supplements / clinical nutrition (Anvisa regulated)."""
    ov = (onboarding_vertical or "").strip().lower()
    if ov in ("supplements", "suplementos", "nutricao", "nutrition"):
        return True
    slug = (client.get("client_id") or client.get("pixel_id") or "").strip().lower()
    if any(tok in slug for tok in _SUPPLEMENTS_SLUGS):
        return True
    reg = (client.get("regulatory_vertical") or "").strip().lower()
    return reg in ("anvisa", "supplements", "suplementos")


def find_anvisa_violations(text: str) -> list[str]:
    """Return list of matched prohibited Anvisa health/effect claims in `text`."""
    if not text:
        return []
    hits: list[str] = []
    for pattern in ANVISA_PROHIBITED_PATTERNS:
        m = pattern.search(text)
        if m:
            hits.append(m.group(0))
    return hits


def is_anvisa_compliant(text: str) -> bool:
    return len(find_anvisa_violations(text)) == 0


def apply_anvisa_guard(finding: FindingSpec, *, is_anvisa_regulated: bool) -> FindingSpec:
    """
    Enforce Anvisa compliance for supplements / clinical nutrition clients:
    - Automatically flags `regulatory_review = True` for regulated checks.
    - Rejects health/effect claims in summary/recommendation by raising ValueError
      so non-compliant copy can never be persisted silently.
    """
    if not is_anvisa_regulated:
        return finding

    if finding.check_id in ANVISA_REGULATED_CHECKS:
        finding.regulatory_review = True

    violations = find_anvisa_violations(finding.summary) + find_anvisa_violations(finding.recommendation)
    if violations:
        raise ValueError(
            f"Anvisa guardrail blocked health/effect claim in {finding.check_id}: {', '.join(violations)}"
        )
    return finding
