"""Data contracts and check catalog metadata for noro_presence."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

AUDIT_VERSION = "1"
SCORING_VERSION = "1"
CHECKS_VERSION = "2"
METHODOLOGY_VERSION = "1"
COLLECTION_VARIATION_NOTE = (
    "As respostas das IAs variam de um dia para outro. Por isso, acompanhamos "
    "a média de várias coletas, e não uma medição isolada."
)

GEO_METHODOLOGY_NOTE = (
    "Coleta de visibilidade em IA (Camada 1) realizada em 4 superfícies ativas: "
    "ChatGPT (Standard), Gemini (Standard), Google AI Mode (Standard) e Perplexity (Live). "
    "Localização efetiva por superfície: Gemini e Google AI Mode em São Paulo cidade (location_code 1001773); "
    "ChatGPT e Perplexity em nível Brasil (location_code 2076). "
    "A superfície Claude permanece desativada por padrão por configuração (custo-benefício), "
    "com código preservado para eventual reativação opt-in por cliente."
)


def build_methodology_note(vertical: str = "ecommerce") -> str:
    """Technical methodology note tailored by vertical (never leaks clinic location into e-commerce)."""
    if vertical == "clinica":
        return (
            "Coleta de visibilidade em IA (Camada 1) realizada em 4 superfícies ativas: "
            "ChatGPT (Standard), Gemini (Standard), Google AI Mode (Standard) e Perplexity (Live). "
            "Localização efetiva por superfície: Gemini e Google AI Mode em São Paulo cidade (location_code 1001773); "
            "ChatGPT e Perplexity em nível Brasil (location_code 2076), com 'Jardins, São Paulo' no texto das perguntas locais. "
            "A superfície Claude permanece desativada por padrão por configuração (custo-benefício), "
            "com código preservado para eventual reativação opt-in por cliente."
        )
    return GEO_METHODOLOGY_NOTE


def build_client_methodology_note(
    vertical: str = "ecommerce",
    *,
    collection_date: Optional[str] = None,
    total_queries: Optional[int] = None,
    non_brand_queries: Optional[int] = None,
    active_surfaces: int = 4,
) -> str:
    """Plain-language methodology note for the client-facing 2-page report (zero technical jargon)."""
    intro_parts: list[str] = []
    if collection_date:
        intro_parts.append(f"Coleta nas IAs realizada em {collection_date}")
    if total_queries and non_brand_queries is not None:
        intro_parts.append(
            f"com amostra de {total_queries} perguntas ({non_brand_queries} sem citar a marca) "
            f"em {active_surfaces} ferramentas de inteligência artificial: ChatGPT, Gemini, Google AI Mode e Perplexity."
        )
    else:
        intro_parts.append(
            f"em {active_surfaces} ferramentas de inteligência artificial: ChatGPT, Gemini, Google AI Mode e Perplexity."
        )
    intro = ", ".join(intro_parts) if collection_date else f"Fizemos consultas {intro_parts[0]}"

    if vertical == "clinica":
        return (
            f"{intro} "
            "No Gemini e no Google AI Mode a consulta foi feita com localização em São Paulo; no ChatGPT e no Perplexity, "
            "em nível Brasil, com 'Jardins, São Paulo' no texto das perguntas. "
            f"O Claude não entrou nesta rodada por decisão de custo-benefício. {COLLECTION_VARIATION_NOTE}"
        )
    return (
        f"{intro} "
        "No Gemini e no Google AI Mode a consulta foi feita com localização em São Paulo; "
        "no ChatGPT e no Perplexity, em nível Brasil. "
        f"O Claude não entrou nesta rodada por decisão de custo-benefício. {COLLECTION_VARIATION_NOTE}"
    )

# Status -> numeric score weight (PRD v2, scoring_version 1)
STATUS_SCORE: dict[str, float] = {
    "PASS": 1.0,
    "WARN": 0.5,
    "FAIL": 0.0,
}

CONFIDENCE_RANK: dict[str, int] = {
    "LOW": 1,
    "MEDIUM": 2,
    "HIGH": 3,
}
RANK_TO_CONFIDENCE: dict[int, str] = {1: "LOW", 2: "MEDIUM", 3: "HIGH"}

# Check catalog: check_id -> (area, default_weight)
CHECK_CATALOG: dict[str, tuple[str, int]] = {
    "geo.appearance": ("ai", 3),
    "geo.bing_indexing": ("seo", 2),
    "geo.citable_content": ("seo", 2),
    "feed.disapprovals": ("google", 3),
    "feed.attributes": ("google", 3),
    "feed.custom_labels": ("google", 2),
    "schema.product": ("seo", 3),
    "schema.local": ("seo", 3),
    "access.robots": ("seo", 3),
    "perf.cwv": ("seo", 2),
    "local.gbp_complete": ("local", 3),
    "rep.reviews": ("local", 3),
    "track.ai_sources": ("measurement", 2),
    "search_console.health": ("measurement", 1),
}


@dataclass
class FindingSpec:
    check_id: str
    entity: str
    severity: str  # LOW | MEDIUM | HIGH | CRITICAL
    owner: str  # NOROLABS_MEDIA | NOROLABS_SEO | NOROLABS_TRACKING | CLIENT | DEVELOPER | ECOMMERCE_PLATFORM | UNKNOWN
    summary: str
    recommendation: str
    evidence: dict[str, Any] = field(default_factory=dict)
    confidence: str = "MEDIUM"  # LOW | MEDIUM | HIGH
    regulatory_review: bool = False

    def fingerprint_for(self, client_slug: str) -> str:
        return f"{client_slug}:{self.check_id}:{self.entity}"


@dataclass
class CheckResult:
    check_id: str
    area: str
    status: str  # PASS | WARN | FAIL | UNKNOWN | NOT_APPLICABLE | NOT_TESTED | ERROR
    weight: int
    confidence: Optional[str] = None  # LOW | MEDIUM | HIGH
    sample_coverage: Optional[float] = None
    evidence_snapshot: dict[str, Any] = field(default_factory=dict)
    findings: list[FindingSpec] = field(default_factory=list)
    check_version: str = CHECKS_VERSION
    methodology_version: str = METHODOLOGY_VERSION
