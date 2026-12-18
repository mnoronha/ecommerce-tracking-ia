"""
Agency API v1 — dual-path Bearer token auth (Etapa 2).

Service tokens (env vars, server-side only, never in DB):
  agency_admin   → AGENCY_API_ADMIN_KEY   (full read/write)
  hermes_service → AGENCY_API_HERMES_KEY  (reads truth_*/core_*; writes intel_*)
  platform_web   → AGENCY_API_PLATFORM_KEY (reads agency view; writes action-events)

Client sessions (Supabase JWT — NOT a static shared key):
  client_viewer  → valid Supabase Auth JWT signed with SUPABASE_JWT_SECRET
                   user must exist in client_users with a pixel_id row
                   AuthContext.client_ids is set to their allowed pixel_ids
                   Etapa 3 upgrades client_ids to canonical client_id slugs
                   (adds clients.client_id + client_users.client_id columns)

Deliberate: client_viewer has NO static env-var key (PRD §3, decision C from Etapa 1).
AGENCY_API_CLIENT_KEY in config.py is deprecated; auth module does not read it.
"""

from __future__ import annotations

import hmac
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from threading import Lock
from time import monotonic
from typing import Callable

import httpx
from fastapi import BackgroundTasks, Header, HTTPException

from ...config import settings
from ...core.ingest_timing import ingest_stage, tracking_db

try:
    import jwt as pyjwt
    from jwt import InvalidTokenError as _JWTError

    _JWT_AVAILABLE = True
except ImportError:  # pragma: no cover
    _JWT_AVAILABLE = False

logger = logging.getLogger(__name__)


# ── AuthContext ────────────────────────────────────────────────────────────────


@dataclass
class AuthContext:
    """Resolved auth state carried through the request."""

    scope: str
    # For client_viewer: pixel_ids of clients this user may read.
    # None = unrestricted (service tokens have access to all clients).
    # Etapa 3 upgrades to canonical slug-based client_id via clients.client_id.
    client_ids: list[str] | None = field(default=None)
    # Supabase auth.users.id (JWT sub claim). Populated only for JWT auth.
    subject: str | None = field(default=None)
    tracking_client_uuid: str | None = field(default=None)


# ── Service token resolution (sync, no I/O) ──────────────────────────────────

# Deliberately excludes client_viewer — client_viewer is JWT-only (no static key).
_SERVICE_SCOPE_SETTINGS: dict[str, str] = {
    "agency_admin":   "AGENCY_API_ADMIN_KEY",
    "hermes_service": "AGENCY_API_HERMES_KEY",
    "platform_web":   "AGENCY_API_PLATFORM_KEY",
}


def _resolve_service_token(token: str) -> AuthContext | None:
    """Return AuthContext for a matching service token, or None."""
    for scope, attr in _SERVICE_SCOPE_SETTINGS.items():
        expected: str = getattr(settings, attr, "") or ""
        if expected and hmac.compare_digest(token, expected):
            return AuthContext(scope=scope)
    return None


# ── JWT (Supabase Auth) resolution ────────────────────────────────────────────


async def _resolve_jwt(token: str) -> AuthContext | None:
    """
    Validate a Supabase Auth JWT and return AuthContext(scope='client_viewer').

    Steps:
    1. Decode + verify HS256 against SUPABASE_JWT_SECRET (PyJWT handles exp + aud)
    2. Extract email + sub from payload
    3. Query client_users by email to get allowed pixel_ids
    4. Return AuthContext or None if user has no client_users rows

    Returns None (not raises) for any token or lookup failure —
    the caller decides 401 vs 503 based on what else is configured.
    """
    if not _JWT_AVAILABLE:
        return None

    jwt_secret: str = getattr(settings, "SUPABASE_JWT_SECRET", "") or ""
    if not jwt_secret:
        return None

    try:
        payload: dict = pyjwt.decode(
            token,
            jwt_secret,
            algorithms=["HS256"],
            audience="authenticated",
        )
    except _JWTError:
        return None

    email: str = payload.get("email") or ""
    subject: str = payload.get("sub") or ""
    if not email:
        return None

    pixel_ids = await _fetch_pixel_ids_for_email(email)
    if not pixel_ids:
        # JWT is cryptographically valid but this email has no client_users row.
        # Deny access — don't reveal whether the user exists.
        return None

    return AuthContext(scope="client_viewer", client_ids=pixel_ids, subject=subject)


async def _fetch_pixel_ids_for_email(email: str) -> list[str]:
    """
    Query client_users for pixel_ids accessible to this email.

    Uses service key so it bypasses RLS — the JWT was already validated;
    we only need the pixel_id list, not the full row.

    Etapa 3: once client_users.client_id is populated this selects client_id instead.
    """
    if not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_KEY:
        return []
    try:
        from ...database import supabase_service_headers

        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(
                f"{settings.SUPABASE_URL}/rest/v1/client_users",
                headers=supabase_service_headers(),
                params={"select": "pixel_id", "email": f"eq.{email}"},
            )
            resp.raise_for_status()
            return [row["pixel_id"] for row in resp.json() if row.get("pixel_id")]
    except Exception:
        logger.exception("client_users lookup failed during JWT auth for %s", email[:3] + "***")
        return []


async def _fetch_agency_member_role(user_id: str) -> str | None:
    """
    Verify that a Supabase Auth user UUID exists in `agency_members` with an
    active agency role ('owner', 'admin', or 'member'). Async httpx only.
    """
    if not user_id or not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_KEY:
        return None
    try:
        from ...database import supabase_service_headers

        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(
                f"{settings.SUPABASE_URL}/rest/v1/agency_members",
                headers=supabase_service_headers(),
                params={
                    "select": "role",
                    "user_id": f"eq.{user_id}",
                    "role": "in.(owner,admin,member)",
                    "limit": "1",
                },
            )
            resp.raise_for_status()
            rows = resp.json() or []
            return str(rows[0]["role"]) if rows and rows[0].get("role") else None
    except Exception:
        logger.exception("agency_members lookup failed during operator JWT auth")
        return None


async def _resolve_operator_jwt(token: str) -> AuthContext | None:
    """
    Validate a Supabase Auth JWT belonging to an internal agency operator
    (`agency_members.role IN ('owner', 'admin', 'member')`).
    """
    if not _JWT_AVAILABLE:
        return None

    jwt_secret: str = getattr(settings, "SUPABASE_JWT_SECRET", "") or ""
    if not jwt_secret:
        return None

    try:
        payload: dict = pyjwt.decode(
            token,
            jwt_secret,
            algorithms=["HS256"],
            audience="authenticated",
        )
    except _JWTError:
        return None

    subject: str = payload.get("sub") or ""
    if not subject:
        return None

    role = await _fetch_agency_member_role(subject)
    if not role:
        return None

    return AuthContext(scope="agency_operator", client_ids=None, subject=subject)


# ── require_scopes factory ─────────────────────────────────────────────────────


def require_scopes(*allowed_scopes: str) -> Callable:
    """
    FastAPI dependency factory — returns an async dependency → AuthContext.

    Resolution order per request:
    1. Service token (env-var match) → agency_admin | hermes_service | platform_web
    2. Supabase JWT → agency_operator (when 'agency_operator' in allowed_scopes)
    3. Supabase JWT → client_viewer   (when 'client_viewer' in allowed_scopes)

    HTTP responses:
      503 — server has no keys configured at all (misconfigured deployment)
      401 — token not recognised / JWT invalid / JWT valid but lacks membership
      403 — token recognised but scope not in allowed_scopes
    """
    if not allowed_scopes:
        raise ValueError("require_scopes: specify at least one scope")

    _try_operator_jwt = "agency_operator" in allowed_scopes
    _try_jwt = "client_viewer" in allowed_scopes

    async def _dep(authorization: str = Header(default="")) -> AuthContext:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(
                status_code=401,
                detail="Missing or malformed Authorization header. Expected: Bearer <token>",
            )

        # 1. Try static service token (no I/O)
        ctx = _resolve_service_token(token)
        if ctx is not None:
            if ctx.scope in allowed_scopes:
                return ctx
            raise HTTPException(
                status_code=403,
                detail=(
                    f"Scope '{ctx.scope}' is not permitted for this endpoint "
                    f"(requires one of: {', '.join(allowed_scopes)})"
                ),
            )

        # 2. Try Supabase operator JWT (async, only when agency_operator is accepted)
        if _try_operator_jwt:
            ctx = await _resolve_operator_jwt(token)
            if ctx is not None:
                return ctx

        # 3. Try Supabase client_viewer JWT (async, only when client_viewer is accepted)
        if _try_jwt:
            ctx = await _resolve_jwt(token)
            if ctx is not None:
                # scope is always client_viewer; already in allowed_scopes
                return ctx

        # Neither path matched — determine 503 vs 401
        any_service_key = any(
            getattr(settings, attr, "") for attr in _SERVICE_SCOPE_SETTINGS.values()
        )
        jwt_configured = bool(getattr(settings, "SUPABASE_JWT_SECRET", "") or "")

        if not any_service_key and not jwt_configured:
            raise HTTPException(
                status_code=503,
                detail="Agency API auth is not configured on this server",
            )
        raise HTTPException(status_code=401, detail="Invalid or unrecognised token")

    return _dep


# ── Pre-built scope combinations ──────────────────────────────────────────────
# Import these in router.py via Depends(SCOPE_*).
#
# READ scopes   — for GET endpoints (includes human-relay roles but still excludes client_viewer)
# WRITE scopes  — for POST/PATCH endpoints; READ ≠ WRITE to make grants explicit
#
# Matrix:
#   SCOPE_READ_ANY       = admin + hermes + platform  (GET endpoints)
#   SCOPE_WRITE_ANY      = admin + hermes + platform  (POST endpoints where all three write)
#   SCOPE_HERMES_WRITE   = admin + hermes             (Hermes-authored objects: diagnoses, changes, narratives)
#   SCOPE_PLATFORM_WRITE = admin + platform           (human-authored objects: outcomes, UI decisions)
#   SCOPE_ADMIN_ONLY     = admin                      (system operations, job replay)
#
# Note: SCOPE_READ_ANY and SCOPE_WRITE_ANY have the same grant matrix deliberately.
# They are separate callables so router.py can document intent and tests can override
# read vs. write independently.

SCOPE_READ_ANY              = require_scopes("agency_admin", "hermes_service", "platform_web")
SCOPE_HERMES_WRITE          = require_scopes("agency_admin", "hermes_service")
SCOPE_HERMES_PROPOSAL_WRITE = require_scopes("agency_admin", "hermes_service", "platform_web")
SCOPE_PLATFORM_WRITE        = require_scopes("agency_admin", "platform_web")
SCOPE_ADMIN_ONLY            = require_scopes("agency_admin")
SCOPE_ANY_AUTH          = require_scopes("agency_admin", "hermes_service", "platform_web", "client_viewer")
SCOPE_CLIENT_VIEWER     = require_scopes("agency_admin", "platform_web", "client_viewer")
# Internal legacy/operational routers (PRD §21.2 S2): service tokens (admin/platform)
# OR verified agency_members operator Supabase JWT. Excludes hermes_service & client_viewer.
SCOPE_INTERNAL_OPERATOR = require_scopes("agency_admin", "platform_web", "agency_operator")

# Context Bundle read scope (PRD §8.1 / R05): Hermes service + authorized agency operators/platform/admin.
# Explicitly excludes client_viewer.
SCOPE_CONTEXT_READ = require_scopes("agency_admin", "hermes_service", "platform_web", "agency_operator")

# Narrow scope for the recommendation→task approval bridge.
# Restricted to agency_admin only — hermes_service CANNOT approve recommendations.
SCOPE_RECOMMENDATION_APPROVE = require_scopes("agency_admin")

# Dedicated narrow scope for the real-time analysis_requests queue.
# Allows ONLY listing pending requests and updating status (claimed/done/failed).
SCOPE_ANALYSIS_QUEUE = require_scopes("agency_admin", "hermes_service")


# ── Tracking ingestion auth ───────────────────────────────────────────────────
# Accepts service tokens (agency_admin, platform_web) OR per-client ingest tokens.
# Ingest tokens are stored as SHA-256 hashes in tracking_ingest_tokens; raw token
# is never persisted.  NEVER expose AGENCY_API_ADMIN_KEY / AGENCY_API_PLATFORM_KEY
# in browser snippets — use a dedicated ingest token instead.


import hashlib as _hashlib

_TRACKING_CACHE_TTL = 300
_TRACKING_CACHE_LIMIT = 2048
_tracking_lock = Lock()
_tracking_clients: OrderedDict[str, tuple[float, str]] = OrderedDict()
_tracking_usage: OrderedDict[str, float] = OrderedDict()
_tracking_generation = 0


def invalidate_tracking_client_cache() -> None:
    global _tracking_generation
    with _tracking_lock:
        _tracking_clients.clear()
        _tracking_generation += 1
    invalidate_tracking_token_cache()


def _get_client_uuid_for_tracking(client_id: str) -> str | None:
    """Resolve pixel_id or slug to clients.id UUID without importing router.py."""
    from ...database import get_supabase
    with _tracking_lock:
        cached = _tracking_clients.get(client_id)
        if cached and cached[0] > monotonic():
            return cached[1]
        generation = _tracking_generation
    sb = get_supabase()
    try:
        for field in ("pixel_id", "client_id"):
            result = tracking_db("db_client_" + field, sb.table("clients").select("id")
                                 .eq(field, client_id).eq("is_active", True).limit(1))
            if result and result.data:
                client_uuid = str(result.data[0]["id"])
                with _tracking_lock:
                    if generation == _tracking_generation:
                        _tracking_clients[client_id] = (monotonic() + _TRACKING_CACHE_TTL, client_uuid)
                        _tracking_clients.move_to_end(client_id)
                        if len(_tracking_clients) > _TRACKING_CACHE_LIMIT:
                            _tracking_clients.popitem(last=False)
                return client_uuid
    except Exception:
        logger.warning("tracking_client_lookup_failed")
    return None


def _touch_tracking_token(client_uuid: str, token_hash: str) -> None:
    from ...database import get_supabase

    try:
        tracking_db("db_token_last_used_background", get_supabase().table("tracking_ingest_tokens")
                    .update({"last_used_at": datetime.now(timezone.utc).isoformat()})
                    .eq("client_id", client_uuid).eq("token_hash", token_hash).eq("is_active", True))
    except Exception:
        logger.warning("tracking_token_last_used_failed")


def _schedule_tracking_token_touch(tasks: BackgroundTasks, client_uuid: str, token_hash: str) -> None:
    with _tracking_lock:
        now = monotonic()
        while _tracking_usage and next(iter(_tracking_usage.values())) <= now:
            _tracking_usage.popitem(last=False)
        if client_uuid in _tracking_usage or len(_tracking_usage) >= _TRACKING_CACHE_LIMIT:
            return
        _tracking_usage[client_uuid] = now + 60
    tasks.add_task(_touch_tracking_token, client_uuid, token_hash)


def require_tracking_write() -> Callable:
    """
    Dependency factory for tracking ingestion endpoints.

    Resolution order:
    1. Service token (agency_admin / platform_web) — no DB lookup
    2. Tracking ingest token — DB lookup in tracking_ingest_tokens, bound to client_id in URL

    The `client_id` path parameter is injected by FastAPI automatically.
    """
    def _dep(client_id: str, background_tasks: BackgroundTasks, authorization: str = Header(default="")) -> AuthContext:
        with ingest_stage("tracking", "authorization"):
            return authorize(client_id, background_tasks, authorization)

    def authorize(client_id: str, background_tasks: BackgroundTasks, authorization: str) -> AuthContext:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(
                status_code=401,
                detail="Missing or malformed Authorization header. Expected: Bearer <token>",
            )

        # 1. Try service token (no I/O)
        ctx = _resolve_service_token(token)
        if ctx is not None:
            if ctx.scope in ("agency_admin", "platform_web"):
                return ctx
            raise HTTPException(
                status_code=403,
                detail=f"Scope '{ctx.scope}' is not permitted for tracking ingestion",
            )

        # 2. Try tracking ingest token (60s in-memory cache + DB lookup fallback)
        import threading as _threading
        import time as _time
        token_hash = _hashlib.sha256(token.encode()).hexdigest()
        now_m = _time.monotonic()
        cached_client_uuid = _get_cached_tracking_token(token_hash, now_m)
        if cached_client_uuid is not None:
            url_client_uuid = _get_cached_tracking_client_uuid(client_id, now_m)
            if url_client_uuid is None:
                with ingest_stage("tracking", "client_resolution"):
                    url_client_uuid = _get_client_uuid_for_tracking(client_id)
                if url_client_uuid:
                    _set_cached_tracking_client_uuid(client_id, url_client_uuid, now_m)
            if not url_client_uuid:
                raise HTTPException(status_code=404, detail=f"Client '{client_id}' not found")
            if url_client_uuid != cached_client_uuid:
                raise HTTPException(status_code=403, detail="Token is not authorized for this client")
            return AuthContext(scope="tracking_ingest", client_ids=[cached_client_uuid],
                               tracking_client_uuid=cached_client_uuid)

        from ...database import get_supabase
        sb = get_supabase()
        try:
            token_row = tracking_db("db_token_lookup",
                sb.table("tracking_ingest_tokens")
                .select("client_id")
                .eq("token_hash", token_hash)
                .eq("is_active", True)
                .maybe_single()
            )
        except Exception:
            logger.warning("tracking_ingest_token_lookup_failed")
            raise HTTPException(status_code=503, detail="Auth service unavailable")

        if not token_row or not token_row.data:
            raise HTTPException(status_code=401, detail="Invalid or unrecognised token")

        token_client_uuid = str(token_row.data["client_id"])

        # Verify the URL client_id resolves to the same UUID the token is bound to
        with ingest_stage("tracking", "client_resolution"):
            url_client_uuid = _get_client_uuid_for_tracking(client_id)
        if not url_client_uuid:
            raise HTTPException(status_code=404, detail=f"Client '{client_id}' not found")
        if url_client_uuid != token_client_uuid:
            raise HTTPException(status_code=403, detail="Token is not authorized for this client")

        _set_cached_tracking_token(token_hash, token_client_uuid, now_m)
        _set_cached_tracking_client_uuid(client_id, url_client_uuid, now_m)
        _schedule_tracking_token_touch(background_tasks, token_client_uuid, token_hash)
        return AuthContext(scope="tracking_ingest", client_ids=[token_client_uuid],
                           tracking_client_uuid=token_client_uuid)

    return _dep


_TRACKING_CACHE_TTL_S = 60.0
_TRACKING_CACHE_LOCK = __import__("threading").Lock()
_TRACKING_TOKEN_CACHE: dict[str, tuple[float, str]] = {}
_TRACKING_CLIENT_UUID_CACHE: dict[str, tuple[float, str]] = {}


def _get_cached_tracking_token(token_hash: str, now_m: float) -> Optional[str]:
    with _TRACKING_CACHE_LOCK:
        entry = _TRACKING_TOKEN_CACHE.get(token_hash)
        if entry and entry[0] > now_m:
            return entry[1]
        _TRACKING_TOKEN_CACHE.pop(token_hash, None)
        return None


def _set_cached_tracking_token(token_hash: str, client_uuid: str, now_m: float) -> None:
    with _TRACKING_CACHE_LOCK:
        _TRACKING_TOKEN_CACHE[token_hash] = (now_m + _TRACKING_CACHE_TTL_S, client_uuid)


def _get_cached_tracking_client_uuid(client_id: str, now_m: float) -> Optional[str]:
    with _TRACKING_CACHE_LOCK:
        entry = _TRACKING_CLIENT_UUID_CACHE.get(client_id)
        if entry and entry[0] > now_m:
            return entry[1]
        _TRACKING_CLIENT_UUID_CACHE.pop(client_id, None)
        return None


def _set_cached_tracking_client_uuid(client_id: str, client_uuid: str, now_m: float) -> None:
    with _TRACKING_CACHE_LOCK:
        _TRACKING_CLIENT_UUID_CACHE[client_id] = (now_m + _TRACKING_CACHE_TTL_S, client_uuid)


def invalidate_tracking_token_cache(
    *,
    client_uuid: Optional[str] = None,
    token_hash: Optional[str] = None,
) -> None:
    """Invalidate cached tracking token entries when a token is rotated or revoked."""
    with _TRACKING_CACHE_LOCK:
        if token_hash:
            _TRACKING_TOKEN_CACHE.pop(token_hash, None)
        if client_uuid:
            drop_keys = [k for k, v in _TRACKING_TOKEN_CACHE.items() if v[1] == client_uuid]
            for k in drop_keys:
                _TRACKING_TOKEN_CACHE.pop(k, None)
        if not token_hash and not client_uuid:
            _TRACKING_TOKEN_CACHE.clear()
            _TRACKING_CLIENT_UUID_CACHE.clear()


SCOPE_TRACKING_WRITE = require_tracking_write()
