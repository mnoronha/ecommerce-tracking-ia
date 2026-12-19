from unittest.mock import Mock

from postgrest.exceptions import APIError

from app.services.noro_presence import report_catalog
from app.routers.presence import _regulated_food_examples


def test_catalog_timeout_preserves_report_with_unknown_eligibility(monkeypatch):
    def timeout(*args, **kwargs):
        raise APIError({"code": "57014", "message": "statement timeout"})

    monkeypatch.setattr(report_catalog, "paginate_query", timeout)
    assert report_catalog.build_report_catalog(Mock(), "tenant", "2026-12-14") is None


def test_enutri_examples_quote_only_the_commercial_fragment():
    prompts = {
        "f": {"category": "categoria", "prompt_text": "Onde comprar Fresubin?"},
        "i": {"category": "categoria", "prompt_text": "Onde comprar Isosource 1.5?"},
    }
    rows = [
        {"prompt_id": "f", "date": "2026-12-15", "platform": "ai_mode",
         "response_text": "Acesse a página Onde Comprar da Fresubin para filtrar distribuidores e parceiros autorizados no seu estado. Cura doenças."},
        {"prompt_id": "i", "date": "2026-12-15", "platform": "perplexity",
         "response_text": "[Isosource 1.5 (1 Litro) - Nestle 1342278 — Drogasil](https://example.com)."},
    ]
    examples = _regulated_food_examples(rows, prompts)
    assert [item["platform"] for item in examples] == ["ai_mode", "perplexity"]
    assert "Cura" not in examples[0]["excerpt"]
    assert examples[1]["excerpt"].endswith("Drogasil")


def test_placeholder_count_only_includes_distinct_variants_of_test_product(monkeypatch):
    rows = [
        {"offer_id": "1", "link": "https://example.com/products/teste?variant=1"},
        {"offer_id": "1", "link": "https://example.com/products/teste?variant=1"},
        {"offer_id": "2", "link": "https://example.com/products/teste?variant=2", "gtin": "123"},
        {"offer_id": "3", "link": "https://example.com/products/teste-de-outro-produto"},
    ]
    monkeypatch.setattr(report_catalog, "paginate_query", lambda *_: rows)
    assert report_catalog.placeholder_variant_counts(Mock(), "tenant", "2026-12-14") == (2, 1)


def test_ads_restrictions_do_not_count_as_retail_rejections(monkeypatch):
    rows = [
        {"product_id": "a", "destination": "shopping", "approval_status": "approved"},
        {"product_id": "a", "destination": "surfacesacrossgoogle", "approval_status": "approved"},
        {"product_id": "a", "destination": "displayads", "approval_status": "disapproved"},
        {"product_id": "a", "destination": "demand_gen_ads", "approval_status": "disapproved"},
        {"product_id": "b", "destination": "shopping", "approval_status": "disapproved"},
        {"product_id": "b", "destination": "surfacesacrossgoogle", "approval_status": "approved"},
        {"product_id": "b", "destination": "demand_gen_ads", "approval_status": "disapproved"},
    ]
    monkeypatch.setattr(report_catalog, "paginate_query", lambda *_, **__: rows)
    summary = report_catalog.build_report_catalog(Mock(), "tenant", "2026-12-14")
    assert summary["approved"] == {"shopping": 1, "free_listings": 2}
    assert summary["ads_only_restricted"] == 1
    assert summary["retail_rejected"] == 1
    assert not summary["same_approved"]
