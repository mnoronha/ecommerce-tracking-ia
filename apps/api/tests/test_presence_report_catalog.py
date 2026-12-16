from unittest.mock import Mock

from app.services.noro_presence import report_catalog


def test_placeholder_count_only_includes_distinct_variants_of_test_product(monkeypatch):
    rows = [
        {"offer_id": "1", "link": "https://example.com/products/teste?variant=1"},
        {"offer_id": "1", "link": "https://example.com/products/teste?variant=1"},
        {"offer_id": "2", "link": "https://example.com/products/teste?variant=2"},
        {"offer_id": "3", "link": "https://example.com/products/teste-de-outro-produto"},
    ]
    monkeypatch.setattr(report_catalog, "paginate_query", lambda *_: rows)
    assert report_catalog.placeholder_variant_count(Mock(), "tenant", "2026-12-14") == 2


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
    monkeypatch.setattr(report_catalog, "paginate_query", lambda *_: rows)
    summary = report_catalog.build_report_catalog(Mock(), "tenant", "2026-12-14")
    assert summary["approved"] == {"shopping": 1, "free_listings": 2}
    assert summary["ads_only_restricted"] == 1
    assert summary["retail_rejected"] == 1
    assert not summary["same_approved"]
