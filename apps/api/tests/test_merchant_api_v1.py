from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from app.services import merchant_center as merchant


def test_feed_ranges_cover_tail_and_use_exclusive_lower_bound():
    db = Mock()
    catalog = db.table.return_value.select.return_value.eq.return_value.eq.return_value.order.return_value.limit.return_value
    catalog.execute.return_value.data = [{"product_id": "p250"}]
    catalog.gt.return_value.execute.side_effect = [
        SimpleNamespace(data=[{"product_id": "p500"}]),
        SimpleNamespace(data=[]),
    ]
    base = {"client_id": "client", "snapshot_date": "2026-12-06"}

    assert list(merchant._feed_product_ranges(db, base)) == [
        (None, "p250"), ("p250", "p500"), ("p500", None),
    ]
    assert [call.args for call in catalog.gt.call_args_list] == [
        ("product_id", "p250"), ("product_id", "p500"),
    ]


DAY = date(2026, 12, 4)
PRODUCT = {
    "offerId": "variant:one",
    "legacyLocal": False,
    "contentLanguage": "pt",
    "feedLabel": "BR",
    "productAttributes": {
        "title": "Fixture product",
        "price": {"amountMicros": "125500000", "currencyCode": "BRL"},
        "salePrice": {"amountMicros": "0", "currencyCode": "BRL"},
        "gtins": ["123"],
        "productTypes": ["Sneakers"],
        "availability": "IN_STOCK",
    },
    "productStatus": {
        "destinationStatuses": [{
            "reportingContext": "FREE_LISTINGS", "approvedCountries": ["US"], "disapprovedCountries": ["BR"],
        }],
        "itemLevelIssues": [
            {"code": "size", "reportingContext": "FREE_LISTINGS", "severity": "DISAPPROVED",
             "attribute": "size", "applicableCountries": ["BR"]},
            {"code": "size", "reportingContext": "FREE_LISTINGS", "severity": "NOT_IMPACTED",
             "attribute": "size", "applicableCountries": ["US"]},
        ],
    },
}


def test_catalog_v1_preserves_legacy_identity_issues_and_price():
    products, statuses, issues = merchant._catalog_payload("id", DAY, [PRODUCT])
    product = products[0]
    assert product["product_id"] == "online:pt:BR:variant:one"
    assert (product["price"], product["sale_price"], product["currency"]) == (125.5, 0, "BRL")
    assert (product["availability"], product["gtin"], product["product_type"]) == ("in_stock", "123", "Sneakers")
    assert statuses[0]["destination"] == "surfacesacrossgoogle"
    assert statuses[0]["approval_status"] == "disapproved"
    assert statuses[0]["approved_countries"] == ["US"]
    assert len(issues) == 1 and issues[0]["severity"] == "error"
    assert issues[0]["attribute_name"] == "size" and issues[0]["affected_countries"] == ["BR", "US"]


def test_reports_use_v1_rows_and_skip_unrepresentable_values():
    products, _, _ = merchant._catalog_payload("id", DAY, [PRODUCT])
    row = {
        "offerId": "variant:one", "storeType": "ONLINE_STORE", "marketingMethod": "ORGANIC",
        "clicks": "2", "impressions": "4", "conversions": 0,
        "conversionValue": {"amountMicros": "0", "currencyCode": "BRL"},
    }
    rows, skipped = merchant._performance_payload(
        "id", DAY, [{"productPerformanceView": row}], products, "BRL",
    )
    assert skipped == 0
    assert rows[0]["product_id"] == products[0]["product_id"]
    assert rows[0]["ctr"] == 0.5 and rows[0]["conversion_value"] == 0
    rows, skipped = merchant._performance_payload(
        "id", DAY, [{"productPerformanceView": {**row, "marketingMethod": "ADS", "conversionValue": None}}],
        products, "BRL",
    )
    assert rows == [] and skipped == 1

    split = [{"productPerformanceView": {**row, "conversionValue": {"amountMicros": "0", "currencyCode": ""},
                                         "conversions": 1}},
             {"productPerformanceView": {**row, "impressions": "0", "clicks": "0",
                                         "conversionValue": {"amountMicros": "8500000", "currencyCode": "BRL"}}}]
    rows, skipped = merchant._performance_payload("id", DAY, split, products, "BRL")
    assert skipped == 0
    assert (rows[0]["impressions"], rows[0]["conversions"], rows[0]["conversion_value"]) == (4, 1, 8.5)

    benches = merchant._benchmark_payload("id", DAY, [{"priceCompetitivenessProductView": {
        "id": "pt~BR~variant:one", "reportCountryCode": "BR",
        "price": {"amountMicros": "200000000", "currencyCode": "BRL"},
        "benchmarkPrice": {"amountMicros": "100000000", "currencyCode": "BRL"},
    }}])
    assert benches[0]["product_id"] == products[0]["product_id"]
    assert benches[0]["price_difference_pct"] == 100


@pytest.mark.parametrize(("method", "field", "param"), [
    ("GET", "products", "params"), ("POST", "results", "json"),
])
def test_page_tokens_follow_the_original_request(method, field, param, monkeypatch):
    request = Mock(side_effect=[{field: [1], "nextPageToken": "next"}, {field: [2]}])
    monkeypatch.setattr(merchant, "_request", request)
    assert list(merchant._pages(method, "path", "fixture", "operation", field, other="same")) == [1, 2]
    assert request.call_args_list[1].kwargs[param]["pageToken"] == "next"
    assert request.call_args_list[1].kwargs[param]["other"] == "same"


@pytest.fixture
def configured_client(monkeypatch):
    sb = Mock()
    sb.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = SimpleNamespace(
        data=[{"merchant_center_id": "123", "merchant_center_refresh_token": "fixture", "currency": "BRL"}],
    )
    monkeypatch.setattr(merchant, "get_supabase", lambda: sb)
    monkeypatch.setattr(merchant, "_get_access_token", lambda _: "fixture")
    monkeypatch.setattr(merchant.settings, "GOOGLE_ADS_OAUTH_CLIENT_ID", "fixture")
    monkeypatch.setattr(merchant.settings, "GOOGLE_ADS_OAUTH_CLIENT_SECRET", "fixture")
    return sb


def test_failed_second_catalog_page_does_not_write_or_advance_sync(monkeypatch, configured_client):
    sb = configured_client
    monkeypatch.setattr(merchant, "_request", Mock(side_effect=[
        {"products": [PRODUCT], "nextPageToken": "next"}, merchant.MerchantRequestError("list products", 503),
    ]))
    assert merchant.sync_client("id")["error"] == "merchant_api_failed"
    sb.table.assert_called_once_with("clients")
    sb.table.return_value.update.assert_not_called()


def test_complete_sync_uses_only_v1_and_advances_freshness(monkeypatch, configured_client):
    request = Mock(side_effect=[{"products": [PRODUCT]}, {"results": []}, {"results": []}])
    monkeypatch.setattr(merchant, "_request", request)
    save = Mock(side_effect=lambda _, table, rows, keys: len(rows))
    monkeypatch.setattr(merchant, "_batch_upsert", save)
    monkeypatch.setattr(merchant, "detect_resolved_issues", Mock())
    monkeypatch.setattr(merchant, "calculate_feed_health_snapshot", Mock(return_value=80))
    result = merchant.sync_client("id")
    assert (result["products"], result["statuses"], result["issues"], result["feed_health_score"]) == (1, 1, 1, 80)
    assert [call.args[1] for call in request.call_args_list] == [
        "products/v1/accounts/123/products", "reports/v1/accounts/123/reports:search",
        "reports/v1/accounts/123/reports:search",
    ]
    assert "product_performance_view" in request.call_args_list[1].kwargs["json"]["query"]
    assert "price_competitiveness_product_view" in request.call_args_list[2].kwargs["json"]["query"]
    assert [call.args[1] for call in save.call_args_list] == [
        "merchant_products", "merchant_product_statuses", "merchant_product_issues",
        "merchant_product_performance", "merchant_price_benchmarks",
    ]
    assert "merchant_center_last_sync_at" in configured_client.table.return_value.update.call_args.args[0]


def test_register_uses_accounts_v1_and_does_not_return_provider_body(monkeypatch):
    request = Mock(return_value={"response": "fixture"})
    monkeypatch.setattr(merchant, "_request", request)
    assert merchant.register_developer("123", "fixture", "fixture@example.invalid") is None
    request.assert_called_once_with(
        "POST", "accounts/v1/accounts/123/developerRegistration:registerGcp", "fixture",
        "registerGcp", json={"developerEmail": "fixture@example.invalid"},
    )
    with pytest.raises(ValueError):
        merchant.register_developer("123/products", "fixture", "fixture@example.invalid")


def test_http_error_detail_never_contains_response_body(monkeypatch):
    req = httpx.Request("GET", "https://merchantapi.googleapis.com/")
    monkeypatch.setattr(merchant.httpx, "request", Mock(return_value=httpx.Response(403, request=req, text="private")))
    with pytest.raises(merchant.MerchantRequestError, match="^list products: HTTP 403$"):
        merchant._request("GET", "products/v1/accounts/123/products", "fixture", "list products")
