import pytest
from unittest.mock import MagicMock

from app.services.dataforseo_client import DataForSEOClient
from app.services.noro_presence import business_profile


def test_standard_batch_keeps_municipal_and_national_prompts_in_one_call(monkeypatch):
    dfs = object.__new__(DataForSEOClient)
    calls = []

    def post(path, tasks, **kwargs):
        calls.append(tasks)
        return {"tasks": [], "cost": 0}

    monkeypatch.setattr(dfs, "_post", post)
    dfs.post_layer1_standard_batch("gemini", ["local", "national"], keyword_locations={"local": 1001771})
    assert [[task["location_code"] for task in call] for call in calls] == [[1001771, 2076]]


def test_location_selection_uses_client_domain_and_rejects_ambiguous_sites(monkeypatch):
    homes = [
        {"name": "locations/10", "websiteUri": "https://www.example.com"},
        {"name": "locations/20", "websiteUri": "https://other.test"},
    ]

    def pages(url, field, token, **params):
        return iter([{"name": "accounts/5"}] if field == "accounts" else homes)

    monkeypatch.setattr(business_profile, "_pages", pages)
    assert business_profile._location("test-token", "example.com") == "accounts/5/locations/10"
    homes[1]["websiteUri"] = "https://example.com/other-location"
    with pytest.raises(business_profile.BusinessProfileError, match="location_missing_or_ambiguous"):
        business_profile._location("test-token", "example.com")


def test_connection_rejects_unencrypted_storage(monkeypatch):
    monkeypatch.setenv("GOOGLE_BUSINESS_PROFILE_OAUTH_REDIRECT_URI", "https://example.com/callback")
    monkeypatch.setattr(business_profile, "_token", lambda **kwargs: {
        "access_token": "test-access", "refresh_token": "test-refresh", "scope": business_profile.BUSINESS_SCOPE,
    })
    monkeypatch.setattr(business_profile.crypto, "encrypt_secret", lambda value: value)
    with pytest.raises(business_profile.BusinessProfileError, match="storage_encryption_unavailable"):
        business_profile.connect(None, "test-id", "example.com", "test-code")


@pytest.mark.parametrize(("status", "details", "cause"), [
    (429, [{"metadata": {"quota_limit_value": "0"}}], "awaiting_google_approval"),
    (429, [], "google_rate_limit"),
    (403, [{"reason": "SERVICE_DISABLED"}], "api_not_enabled"),
    (403, [], "google_access_denied"),
])
def test_google_listing_errors_are_distinct(status, details, cause):
    assert business_profile._listing_error(status, {"error": {"details": details}}) == cause


@pytest.mark.parametrize(("accounts", "locations", "cause"), [
    ([], [], "accounts_empty"),
    ([{"name": "accounts/5"}], [], "locations_empty"),
    ([{"name": "accounts/5"}], [{"name": "locations/10"}], "website_mismatch"),
])
def test_missing_location_reports_the_failed_stage(monkeypatch, accounts, locations, cause):
    monkeypatch.setattr(business_profile, "_pages", lambda url, field, *a, **kw: (
        accounts if field == "accounts" else locations
    ))
    with pytest.raises(business_profile.BusinessProfileError, match=cause):
        business_profile._location("test-token", "example.com")


@pytest.mark.parametrize(("cause", "retry"), [("awaiting_google_approval", True), ("google_rate_limit", False)])
def test_only_explicit_zero_quota_retains_encrypted_consent_for_retry(monkeypatch, cause, retry):
    sb = MagicMock()
    monkeypatch.setenv("GOOGLE_BUSINESS_PROFILE_OAUTH_REDIRECT_URI", "https://example.com/callback")
    monkeypatch.setattr(business_profile, "_token", lambda **kwargs: {
        "access_token": "test-access", "refresh_token": "test-refresh", "scope": business_profile.BUSINESS_SCOPE,
    })
    monkeypatch.setattr(business_profile.crypto, "encrypt_secret", lambda value: "enc:v1:fixture")

    def reject(*args):
        raise business_profile.BusinessProfileError(cause)

    monkeypatch.setattr(business_profile, "_location", reject)
    with pytest.raises(business_profile.BusinessProfileError, match=cause):
        business_profile.connect(sb, "test-id", "example.com", "test-code")
    sb.table.assert_called_once_with("presence_business_profile_retries")
    saved = sb.table.return_value.upsert.call_args.args[0]
    assert saved["cause"] == cause
    assert saved["refresh_token_encrypted"] == ("enc:v1:fixture" if retry else None)
    assert (saved["next_retry_at"] is not None) is retry
