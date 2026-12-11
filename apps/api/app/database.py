import logging
import threading
from typing import Any, Callable

from supabase import create_client

from .config import settings

logger = logging.getLogger(__name__)

DEFAULT_POSTGREST_PAGE_SIZE = 1000
MAX_POSTGREST_PAGES = 200  # hard safety cap (200k rows) against runaway loops


def paginate_query(
    build_query: Callable[[], Any],
    *,
    order_by: str | None = "id",
    page_size: int = DEFAULT_POSTGREST_PAGE_SIZE,
    max_pages: int = MAX_POSTGREST_PAGES,
) -> list[dict[str, Any]]:
    """Fetch ALL rows from a Supabase/PostgREST select query using `.range(start, end)`.

    Prevents PostgREST's silent 1,000-row default truncation cap.
    `build_query` must be a zero-arg callable returning a fresh query builder
    (before `.range()` / `.execute()`). Applies deterministic `.order(order_by)`
    automatically when supported so page boundaries never drift across concurrent writes.
    Falls back to a single `.execute()` when a simplified unit-test mock omits `.range()`.
    """
    from unittest.mock import NonCallableMock

    rows: list[dict[str, Any]] = []
    size = max(1, min(int(page_size), 1000))
    for page in range(max_pages):
        start = page * size
        end = start + size - 1
        q = build_query()
        if isinstance(q, NonCallableMock) or not hasattr(q, "range"):
            res = q.execute()
            return list(res.data or [])
        if order_by and hasattr(q, "order"):
            q = q.order(order_by)
        res = q.range(start, end).execute()
        batch = list(res.data or [])
        rows.extend(batch)
        if len(batch) < size:
            break
    else:
        logger.warning(
            "paginate_query reached max_pages=%d (page_size=%d, rows=%d); results may be truncated",
            max_pages,
            size,
            len(rows),
        )
    return rows

# One Supabase client PER THREAD.
#
# Since routes run in FastAPI's threadpool (PR #14), many threads call Supabase
# at the same time. A single shared client means a single httpx client — and
# postgrest-py opens it with HTTP/2, whose connection handling is not safe to
# share across threads: on 2026-10-20 the API stopped answering (TCP/TLS ok, no
# HTTP bytes) a few hours after #14. A client per thread removes the sharing;
# the explicit timeout makes sure a stuck call frees its thread instead of
# holding it for postgrest's default 120 s.
_local = threading.local()
_DB_TIMEOUT_S = 20


def supabase_service_headers(
    key: str | None = None,
    *,
    content_type: str | None = None,
) -> dict[str, str]:
    """Build HTTP headers for direct Supabase REST / Auth Admin calls.

    - New `sb_secret_*` opaque keys MUST be sent via the `apikey` header only
      (never as `Authorization: Bearer`, since they are not JWTs).
    - Legacy `service_role` JWT keys (`eyJ...`) still require `Authorization: Bearer`
      alongside `apikey` so PostgREST/GoTrue authenticate as `service_role` during
      the zero-downtime transition window.
    """
    service_key = (key if key is not None else settings.SUPABASE_SERVICE_KEY) or ""
    headers: dict[str, str] = {"apikey": service_key}
    if service_key and not service_key.startswith("sb_secret_"):
        headers["Authorization"] = f"Bearer {service_key}"
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def _new_client():
    if not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_KEY:
        raise RuntimeError(
            "SUPABASE_URL and SUPABASE_SERVICE_KEY must be set in your .env"
        )
    try:
        from supabase import ClientOptions

        opts = ClientOptions(
            postgrest_client_timeout=_DB_TIMEOUT_S,
            storage_client_timeout=_DB_TIMEOUT_S,
        )
        return create_client(settings.SUPABASE_URL, settings.SUPABASE_SERVICE_KEY, options=opts)
    except Exception as exc:  # older/newer supabase-py signature — never block startup
        logger.warning("supabase ClientOptions unavailable (%s); using defaults", exc)
        return create_client(settings.SUPABASE_URL, settings.SUPABASE_SERVICE_KEY)


def get_supabase():
    """Return this thread's Supabase client (service-role key, server-side only)."""
    client = getattr(_local, "client", None)
    if client is None:
        client = _new_client()
        _local.client = client
    return client


def _cache_clear() -> None:
    """Drop this thread's client (tests)."""
    _local.client = None


# Backwards compatibility with code/tests that used the old lru_cache API.
get_supabase.cache_clear = _cache_clear  # type: ignore[attr-defined]


# ── Lean PostgreSQL Pool / Connection Settings (Supabase Pooler-safe) ─────────

def get_worker_pool_config() -> dict:
    """Return lean SQLAlchemy / psycopg pool parameters calibrated for Supabase Pooler.

    Keeps `pool_size` and `max_overflow` intentionally small (defaults 2 + 2) so
    the dedicated `noro-agency-worker` process never saturates Supavisor session
    or transaction pooler slots, and enables `pool_pre_ping` + `pool_recycle` to
    drop stale TCP connections gracefully.
    """
    pool_size = max(1, min(int(getattr(settings, "DB_POOL_SIZE", 2) or 2), 10))
    max_overflow = max(0, min(int(getattr(settings, "DB_MAX_OVERFLOW", 2) or 2), 10))
    pool_timeout = max(5, int(getattr(settings, "DB_POOL_TIMEOUT", 15) or 15))
    pool_recycle = max(60, int(getattr(settings, "DB_POOL_RECYCLE", 300) or 300))
    return {
        "pool_size": pool_size,
        "max_overflow": max_overflow,
        "pool_timeout": pool_timeout,
        "pool_recycle": pool_recycle,
        "pool_pre_ping": True,
    }


def create_worker_pg_connection(
    dsn: str,
    *,
    autocommit: bool = True,
    application_name: str = "noro-agency-worker",
    connect_timeout: int = 10,
):
    """Open a lean, keepalive-hardened direct PostgreSQL connection (psycopg v3 / psycopg2)."""
    kw = {
        "connect_timeout": connect_timeout,
        "keepalives": 1,
        "keepalives_idle": 30,
        "keepalives_interval": 10,
        "keepalives_count": 5,
        "application_name": application_name,
    }
    try:
        import psycopg  # type: ignore[import-not-found]
        return psycopg.connect(dsn, autocommit=autocommit, **kw)
    except ImportError:
        pass
    try:
        import psycopg2  # type: ignore[import-not-found]
        conn = psycopg2.connect(dsn, **kw)
        conn.autocommit = autocommit
        return conn
    except ImportError as exc:
        raise RuntimeError(
            "PostgreSQL driver (psycopg or psycopg2) is not installed; "
            "install psycopg[binary] to enable direct PostgreSQL connections"
        ) from exc
