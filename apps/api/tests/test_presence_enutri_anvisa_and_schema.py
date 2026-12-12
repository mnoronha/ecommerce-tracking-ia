"""Isolated unit tests for Anvisa guardrail, supplements prompt templates, and duplicate Product JSON-LD detection."""

from unittest.mock import patch

import pytest

from app.services.noro_presence.anvisa import (
    apply_anvisa_guard,
    find_anvisa_violations,
    is_anvisa_compliant,
    is_anvisa_regulated_client,
)
from app.services.noro_presence.checks import check_schema_product
from app.services.noro_presence.models import FindingSpec
from app.services.prompt_templates import SUPPLEMENTS_TEMPLATES, is_anvisa_compliant_prompt


def test_all_supplements_templates_are_anvisa_compliant_and_cover_three_intents():
    assert len(SUPPLEMENTS_TEMPLATES) == 10
    cats = {t["category"] for t in SUPPLEMENTS_TEMPLATES}
    assert cats == {"marca", "categoria", "comparacao"}
    for t in SUPPLEMENTS_TEMPLATES:
        assert is_anvisa_compliant_prompt(t["prompt_text"]), f"Blocked template: {t['prompt_text']}"


def test_anvisa_guard_flags_regulatory_review_and_blocks_health_claims():
    assert is_anvisa_regulated_client({"client_id": "enutri"}) is True
    assert is_anvisa_regulated_client({"client_id": "lk-sneakers"}) is False
    assert is_anvisa_regulated_client({"client_id": "other"}, onboarding_vertical="supplements") is True

    # Compliant finding -> sets regulatory_review=True on regulated checks
    ok_finding = FindingSpec(
        check_id="geo.appearance",
        entity="rate",
        severity="HIGH",
        owner="NOROLABS_SEO",
        summary="Presença em consultas sem marca de suplementos em 25.0% (8/32).",
        recommendation="Criar páginas informativas com especificações técnicas, com revisão da Anvisa.",
    )
    guarded = apply_anvisa_guard(ok_finding, is_anvisa_regulated=True)
    assert guarded.regulatory_review is True

    # Prohibited health/effect claims -> MUST raise ValueError
    for bad_text in (
        "Este suplemento emagrece rápido e queima gordura.",
        "Suplemento que cura e previne doenças e aumenta a imunidade.",
        "Fórmula anti-idade com resultado garantido e detox.",
    ):
        assert not is_anvisa_compliant(bad_text)
        assert len(find_anvisa_violations(bad_text)) >= 1
        bad_finding = FindingSpec(
            check_id="geo.appearance",
            entity="rate",
            severity="HIGH",
            owner="NOROLABS_SEO",
            summary=bad_text,
            recommendation="Revisar texto.",
        )
        with pytest.raises(ValueError, match="Anvisa guardrail blocked"):
            apply_anvisa_guard(bad_finding, is_anvisa_regulated=True)


def test_check_schema_product_detects_duplicate_judgeme_and_theme_jsonld():
    sitemap_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        b'<url><loc>https://enutri.com.br/products/cubitan-baunilha-200ml-danone</loc></url>'
        b'</urlset>'
    )
    html_with_duplicate = """
    <html><head>
    <script type="application/ld+json">
      {"@context":"https://schema.org","@type":"Product","@id":"https://enutri.com.br/products/cubitan#product",
       "name":"Cubitan Baunilha 200ml","description":"Suplemento alimentar","image":"https://enutri.com.br/img.jpg",
       "offers":{"@type":"Offer","price":"29.90","priceCurrency":"BRL","availability":"https://schema.org/InStock"}}
    </script>
    <script type="application/ld+json">
      {"@context":"https://schema.org","@type":"Product","@id":"https://judge.me/product/123",
       "name":"Cubitan Baunilha 200ml","aggregateRating":{"@type":"AggregateRating","ratingValue":"4.9","reviewCount":"12"}}
    </script>
    </head><body><div class="jdgm-widget"></div></body></html>
    """

    class _FakeResp:
        status_code = 200
        content = sitemap_xml

    with patch("app.services.noro_presence.checks.httpx.get", return_value=_FakeResp()), \
         patch("app.services.noro_presence.checks.schema_auditor._fetch_page", return_value=html_with_duplicate), \
         patch("app.services.noro_presence.checks.time.sleep", return_value=None):
        res = check_schema_product("enutri.com.br", "ecommerce")

    assert res.status == "WARN"
    assert res.evidence_snapshot["duplicate_product_count"] == 1
    assert res.evidence_snapshot["duplicate_product_urls"][0]["has_judgeme_marker"] is True
    assert any(f.entity == "duplicate_jsonld" and "Judge.me" in f.summary for f in res.findings)
