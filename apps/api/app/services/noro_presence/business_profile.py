"""OAuth and read-only Google Business Profile access for AI Presence."""

from datetime import datetime, timedelta, timezone
import logging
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
_RETRIES = "presence_business_profile_retries"
logger = logging.getLogger(__name__)


class BusinessProfileError(Exception):
    pass


def _listing_error(status: int, value: object) -> str:
    error = value.get("error", {}) if isinstance(value, dict) else {}
    if not isinstance(error, dict):
        error = {}
    if status in {403, 429}:
        details = error.get("details", [])
        if not isinstance(details, list):
            details = []
        for detail in details:
            if not isinstance(detail, dict):
                continue
            metadata = detail.get("metadata")
            if isinstance(metadata, dict) and str(metadata.get("quota_limit_value")) == "0":
                return "awaiting_google_approval"
            for violation in detail.get("violations") or []:
                if isinstance(violation, dict) and str(violation.get("quotaValue")) == "0":
                    return "awaiting_google_approval"
            if detail.get("reason") in {"SERVICE_DISABLED", "ACCESS_NOT_CONFIGURED"}:
                return "api_not_enabled"
        if status == 429:
            return "google_rate_limit"
        return "google_access_denied"
    return "profile_unavailable"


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
        except httpx.HTTPError:
            logger.warning("business_profile list stage=%s cause=profile_unavailable", field)
            raise BusinessProfileError("profile_unavailable") from None
        try:
            value = res.json()
        except ValueError:
            value = None
        if not res.is_success or not isinstance(value, dict):
            cause = _listing_error(res.status_code, value)
            logger.warning("business_profile list stage=%s http_status=%s cause=%s", field, res.status_code, cause)
            raise BusinessProfileError(cause)
        yield from value.get(field) or []
        next_page = value.get("nextPageToken")
        if not next_page:
            return
        params["pageToken"] = next_page
    raise BusinessProfileError("too_many_locations")


def _location(token: str, domain: str) -> str:
    matches = set()
    accounts_found = False
    locations_found = False
    for entry in _pages(_ACCOUNTS, "accounts", token):
        account = entry.get("name") or ""
        if not _ACCOUNT_REF.fullmatch(account):
            continue
        accounts_found = True
        for location in _pages(f"{_SITES}/{account}/locations", "locations", token, readMask="name,websiteUri"):
            name = location.get("name") or ""
            if not _LOCATION_REF.fullmatch(name):
                continue
            locations_found = True
            host = urlsplit(location.get("websiteUri") or "").hostname or ""
            if _LOCATION_REF.fullmatch(name) and host.removeprefix("www.") == domain.removeprefix("www."):
                matches.add(f"{account}/{name}")
    if not accounts_found:
        raise BusinessProfileError("accounts_empty")
    if not locations_found:
        raise BusinessProfileError("locations_empty")
    if not matches:
        raise BusinessProfileError("website_mismatch")
    if len(matches) > 1:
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
    try:
        location = _location(tokens["access_token"], domain)
    except BusinessProfileError as exc:
        logger.warning("business_profile discovery cause=%s", str(exc))
        pending = str(exc) == "awaiting_google_approval"
        tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        sb.table(_RETRIES).upsert({
            "client_id": client_id,
            "cause": str(exc),
            "refresh_token_encrypted": encrypted if pending else None,
            "next_retry_at": tomorrow.isoformat() if pending else None,
        }, on_conflict="client_id").execute()
        raise
    sb.table(_RETRIES).delete().eq("client_id", client_id).execute()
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


def connection_status(sb, client_id: str) -> str | None:
    rows = paginate_query(lambda: sb.table(_RETRIES).select("client_id,cause").eq("client_id", client_id),
                          order_by="client_id", max_pages=1)
    if rows:
        return rows[0]["cause"]
    rows = paginate_query(lambda: sb.table("presence_business_profile_connections").select("client_id")
                          .eq("client_id", client_id), order_by="client_id", max_pages=1)
    return "conectado" if rows else None


def retry_pending_connections() -> dict:
    from ...database import get_supabase
    from .engine import _resolve_client_row, resolve_domain

    sb = get_supabase()
    now = datetime.now(timezone.utc)
    due = paginate_query(lambda: sb.table(_RETRIES).select("client_id,next_retry_at,refresh_token_encrypted")
                         .lte("next_retry_at", now.isoformat()), order_by="client_id")
    retried = connected = 0
    errors = []
    for row in due:
        cid = row["client_id"]
        claim = (now + timedelta(hours=23)).isoformat()
        try:
            claimed = sb.table(_RETRIES).update({"next_retry_at": claim}).eq("client_id", cid).eq(
                "next_retry_at", row["next_retry_at"]
            ).execute()
            if not claimed.data:
                continue
            retried += 1
            domain = resolve_domain(_resolve_client_row(sb, cid))
            encrypted = row["refresh_token_encrypted"]
            refresh = crypto.decrypt_secret(encrypted)
            if not domain or not refresh or refresh == encrypted:
                raise BusinessProfileError("not_configured")
            token = _token(refresh_token=refresh, grant_type="refresh_token")["access_token"]
            location = _location(token, domain)
            res = sb.rpc("complete_presence_business_profile_retry", {
                "p_client_id": cid, "p_claim": claim, "p_location": location,
            }).execute()
            connected += int(res.data is True)
        except BusinessProfileError as exc:
            cause = str(exc)
            if cause not in {"awaiting_google_approval", "google_rate_limit", "profile_unavailable", "not_configured"}:
                sb.table(_RETRIES).update({
                    "cause": cause, "refresh_token_encrypted": None, "next_retry_at": None,
                }).eq("client_id", cid).eq("next_retry_at", claim).execute()
            logger.warning("business_profile retry cause=%s", cause)
        except Exception as exc:
            errors.append(type(exc).__name__)
    return {"clients": retried, "rows": connected, "errors": errors}
