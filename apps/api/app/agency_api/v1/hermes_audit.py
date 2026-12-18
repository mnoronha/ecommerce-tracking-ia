"""Non-blocking audit middleware recording every `hermes_service` API call into `api_audit_log`.

Invariants:
  - Never stores request/response body, query params, IP address, user-agent, or PII.
  - Only records timestamp (`created_at`), `api_key_name='hermes_service'`, `method`,
    `path`, `client_id` (if present in URL), `status_code`, and `response_time_ms`.
  - Runs DB insert in a background thread (`asyncio.to_thread`) so the event loop never blocks.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from .auth import _resolve_service_token

logger = logging.getLogger(__name__)

_CLIENT_PATH_RE = re.compile(r"/clients/([^/]+)")


def _extract_client_ref(path: str) -> Optional[str]:
    m = _CLIENT_PATH_RE.search(path)
    return m.group(1)[:120] if m else None


def _persist_hermes_audit(
    *,
    method: str,
    path: str,
    client_ref: Optional[str],
    status_code: int,
    duration_ms: int,
) -> None:
    try:
        from ...database import get_supabase

        sb = get_supabase()
        client_uuid = None
        if client_ref:
            try:
                import uuid as _uuid
                try:
                    _uuid.UUID(client_ref)
                    filter_expr = f"id.eq.{client_ref},client_id.eq.{client_ref},pixel_id.eq.{client_ref}"
                except ValueError:
                    filter_expr = f"client_id.eq.{client_ref},pixel_id.eq.{client_ref}"
                crow = (
                    sb.table("clients")
                    .select("id")
                    .or_(filter_expr)
                    .limit(1)
                    .execute()
                ).data or []
                if crow:
                    client_uuid = crow[0].get("id")
            except Exception:
                client_uuid = None

        sb.table("api_audit_log").insert({
            "api_key_name": "hermes_service",
            "method": method[:16],
            "path": path[:512],
            "status_code": int(status_code),
            "response_time_ms": int(duration_ms),
            "client_id": client_uuid,
        }).execute()
    except Exception as exc:
        logger.debug("hermes_audit: failed to write api_audit_log: %s", exc)


class HermesAuditMiddleware(BaseHTTPMiddleware):
    """Audit every request authenticated with the `hermes_service` token."""

    async def dispatch(self, request: Request, call_next):
        auth_hdr = request.headers.get("authorization") or ""
        scheme, _, token = auth_hdr.partition(" ")
        is_hermes = False
        if scheme.lower() == "bearer" and token:
            ctx = _resolve_service_token(token)
            is_hermes = ctx is not None and ctx.scope == "hermes_service"

        if not is_hermes:
            return await call_next(request)

        t0 = time.monotonic()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            duration_ms = max(0, int((time.monotonic() - t0) * 1000))
            asyncio.create_task(
                asyncio.to_thread(
                    _persist_hermes_audit,
                    method=request.method,
                    path=request.url.path,
                    client_ref=_extract_client_ref(request.url.path),
                    status_code=status_code,
                    duration_ms=duration_ms,
                )
            )
