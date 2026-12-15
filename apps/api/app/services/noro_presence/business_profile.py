"""OAuth and read-only Google Business Profile access for AI Presence."""

from datetime import datetime, timezone
import os
import re
from urllib.parse import urlsplit

import httpx

from ...database import paginate_query
from .. import crypto

BUSINESS_SCOPE = "https://www.googleapis.com/auth/business.manage"
_SITES = "https://mybusinessbusinessinformation.googleapis.com/v1"
_ACCOUNTS = "https://mybusinessaccountmanagement.googleapis.com/v1/accounts"
_TOKEN = "https://oauth2.googleapis.com/token"
_ACCOUNT_REF = re.compile(r"accounts/[0-9]+")
_LOCATION_REF = re.compile(r"locations/[0-9]+")


class BusinessProfileError(Exception):
    pass


def _token(**fields: str) -> dict:
    client_id = os.getenv("GOOGLE_BUSINESS_PROFILE_OAUTH_CLIENT_ID")
    secret = os.getenv("GOOGLE_BUSINESS_PROFILE_OAUTH_CLIENT_SECRET")
    if not client_id or not secret:
        raise BusinessProfileError("not_configured")
    try:
        res = httpx.post(_TOKEN, data={**fields, "client_id": client_id, "client_secret": secret}, timeout=12)
        if res.is_success:
            value = res.json()
            if isinstance(value, dict) and value.get("access_token"):
                return value
    except (httpx.HTTPError, ValueError):
        pass
    raise BusinessProfileError("token_exchange_failed")


def _pages(url: str, field: str, token: str, **params: str):
    for _ in range(12):
        try:
            res = httpx.get(url, params=params, headers={"Authorization": f"Bearer {token}"}, timeout=12)
            value = res.json() if res.is_success else None
        except (httpx.HTTPError, ValueError):
            value = None
        if not isinstance(value, dict):
            raise BusinessProfileError("profile_unavailable")
        yield from value.get(field) or []
        next_page = value.get("nextPageToken")
        if not next_page:
            return
        params["pageToken"] = next_page
    raise BusinessProfileError("too_many_locations")


def _location(token: str, domain: str) -> str:
    matches = set()
    for entry in _pages(_ACCOUNTS, "accounts", token):
        account = entry.get("name") or ""
        if not _ACCOUNT_REF.fullmatch(account):
            continue
        for location in _pages(f"{_SITES}/{account}/locations", "locations", token, readMask="name,websiteUri"):
            name = location.get("name") or ""
            host = urlsplit(location.get("websiteUri") or "").hostname or ""
            if _LOCATION_REF.fullmatch(name) and host.removeprefix("www.") == domain.removeprefix("www."):
                matches.add(f"{account}/{name}")
    if len(matches) != 1:
        raise BusinessProfileError("location_missing_or_ambiguous")
    return matches.pop()


def connect(sb, client_id: str, domain: str, code: str) -> None:
    redirect = os.getenv("GOOGLE_BUSINESS_PROFILE_OAUTH_REDIRECT_URI")
    if not redirect or not domain:
        raise BusinessProfileError("not_configured")
    tokens = _token(code=code, redirect_uri=redirect, grant_type="authorization_code")
    refresh = tokens.get("refresh_token")
    if BUSINESS_SCOPE not in (tokens.get("scope") or "").split() or not refresh:
        raise BusinessProfileError("consent_incomplete")
    encrypted = crypto.encrypt_secret(refresh)
    if not crypto.is_encrypted(encrypted) or encrypted == refresh:
        raise BusinessProfileError("storage_encryption_unavailable")
    location = _location(tokens["access_token"], domain)
    sb.table("presence_business_profile_connections").upsert({
        "client_id": client_id,
        "refresh_token_encrypted": encrypted,
        "location_resource": location,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }, on_conflict="client_id").execute()


def worker_credentials(sb, client_id: str) -> tuple[str, str] | None:
    rows = paginate_query(lambda: sb.table("presence_business_profile_connections")
                          .select("client_id,refresh_token_encrypted,location_resource")
                          .eq("client_id", client_id), order_by="client_id", max_pages=1)
    if not rows:
        return None
    row = rows[0]
    encrypted = row["refresh_token_encrypted"]
    refresh = crypto.decrypt_secret(encrypted)
    if not refresh or refresh == encrypted:
        raise BusinessProfileError("storage_encryption_unavailable")
    tokens = _token(refresh_token=refresh, grant_type="refresh_token")
    return row["location_resource"], tokens["access_token"]
