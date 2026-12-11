"""
Lightweight execution tracker for scheduled jobs in `core_job_runs`.

Records RUNNING -> SUCCEEDED | FAILED with start/finish timestamps, structured
duration/rows/errors logging, and truncated error detail (never secrets or PII).
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from ..database import get_supabase

logger = logging.getLogger(__name__)


def run_tracked_job(
    job_type: str,
    fn: Callable[[], Any],
    *,
    run_key: Optional[str] = None,
) -> dict:
    """
    Execute a scheduled job callable and persist its lifecycle in `core_job_runs`.

    If `fn()` returns a dict containing optional keys `clients`, `rows`, `errors`:
    - `errors` (list[str] or int) is logged and summarized when non-empty.
    - If `clients > 0` and every client failed (or `fn` raises), marks `FAILED`.
    - Otherwise marks `SUCCEEDED` (preserving any partial error note if present).
    """
    sb = get_supabase()
    started = datetime.now(timezone.utc)
    key = run_key or f"{job_type}:{started.strftime('%Y%m%dT%H%M%S')}"
    t0 = time.monotonic()

    try:
        sb.table("core_job_runs").insert({
            "job_type":   job_type,
            "run_key":    key,
            "status":     "RUNNING",
            "started_at": started.isoformat(),
        }).execute()
    except Exception as exc:
        logger.warning("job_run_tracker: insert failed for %s (%s)", key, type(exc).__name__)

    status = "SUCCEEDED"
    error_text: Optional[str] = None
    warning_text: Optional[str] = None
    rows_count: Optional[int] = None
    clients_count: Optional[int] = None
    errors_count = 0
    warnings_count = 0

    try:
        res = fn()
        if isinstance(res, dict):
            if "rows" in res and res["rows"] is not None:
                rows_count = int(res["rows"])
            if "clients" in res and res["clients"] is not None:
                clients_count = int(res["clients"])
            raw_warnings = res.get("warnings")
            if isinstance(raw_warnings, list) and raw_warnings:
                warnings_count = len(raw_warnings)
                warning_text = "WARNINGS: " + "; ".join(str(w)[:120] for w in raw_warnings[:5])
            raw_errors = res.get("errors")
            if isinstance(raw_errors, list):
                errors_count = len(raw_errors)
                if raw_errors:
                    error_text = "; ".join(str(e)[:120] for e in raw_errors[:5])
            elif isinstance(raw_errors, int) and raw_errors > 0:
                errors_count = raw_errors
                error_text = f"{raw_errors} error(s)"
            if res.get("error"):
                errors_count = max(errors_count, 1)
                error_text = str(res["error"])
                status = "FAILED"
            elif clients_count and errors_count >= clients_count:
                status = "FAILED"
    except Exception as exc:
        status = "FAILED"
        errors_count = max(errors_count, 1)
        error_text = f"{type(exc).__name__}: {str(exc)[:300]}"
        logger.error("job_run_tracker: unhandled error in %s: %s", job_type, error_text)

    duration_ms = round((time.monotonic() - t0) * 1000.0, 1)
    finished = datetime.now(timezone.utc)

    meta_parts = [f"duration_ms={duration_ms}"]
    if clients_count is not None:
        meta_parts.append(f"clients={clients_count}")
    if rows_count is not None:
        meta_parts.append(f"rows={rows_count}")
    if errors_count:
        meta_parts.append(f"errors={errors_count}")
    if warnings_count:
        meta_parts.append(f"warnings={warnings_count}")

    logger.info(
        "core_job_runs: job=%s run_key=%s status=%s %s",
        job_type,
        key,
        status,
        " ".join(meta_parts),
    )

    detail_parts = [p for p in (error_text, warning_text) if p]
    detail_joined = " | ".join(detail_parts)
    persisted_error: Optional[str] = None
    if status == "FAILED" or detail_joined:
        persisted_error = f"{' '.join(meta_parts)} | {detail_joined}"[:500] if detail_joined else " ".join(meta_parts)[:500]

    try:
        sb.table("core_job_runs").update({
            "status":      status,
            "finished_at": finished.isoformat(),
            "error":       persisted_error,
        }).eq("run_key", key).execute()
    except Exception as exc:
        logger.warning("job_run_tracker: finish update failed for %s (%s)", key, type(exc).__name__)

    return {
        "job_type":    job_type,
        "run_key":     key,
        "status":      status,
        "duration_ms": duration_ms,
        "clients":     clients_count,
        "rows":        rows_count,
        "errors":      errors_count,
        "warnings":    warnings_count,
        "error":       persisted_error,
    }
