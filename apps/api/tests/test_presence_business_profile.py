import pytest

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
