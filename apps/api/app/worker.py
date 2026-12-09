"""
Dedicated APScheduler Worker Entrypoint (PRD §21.4).

Runs all Noro Platform background jobs in an isolated Railway worker process,
completely decoupled from the FastAPI HTTP process (`uvicorn app.main:app`).

Concurrency safety:
  - Acquires a PostgreSQL session-level advisory lock (`pg_try_advisory_lock`)
    BEFORE starting APScheduler.
  - If another worker already holds the lock, refuses to start APScheduler
    (preventing duplicate job execution across deploys or replicas).
  - Monitors lock liveness via periodic heartbeat (`SELECT 1`); if the Postgres
    session drops, stops APScheduler immediately to prevent split-brain.
  - Handles SIGTERM / SIGINT cleanly: stops APScheduler and calls
    `pg_advisory_unlock`.

Usage (Railway worker service):
  python -m app.worker

Required env vars on Railway:
  - Web service:    ENABLE_EMBEDDED_SCHEDULER=false
  - Worker service: DATABASE_URL=<postgres_dsn>  (plus existing SUPABASE_* env vars)
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
import time
from typing import Any, Callable, Optional

from .config import settings
from .core.scheduler_setup import build_scheduler
from .core.worker_lock import DEFAULT_WORKER_LOCK_NAME, PostgresAdvisoryLock

logger = logging.getLogger("app.worker")

DEFAULT_LOCK_ACQUIRE_TIMEOUT_SECONDS = 90.0
DEFAULT_LOCK_RETRY_INTERVAL_SECONDS = 3.0
DEFAULT_LOCK_MAX_RETRY_INTERVAL_SECONDS = 10.0


def _acquire_lock_with_retry(
    worker_lock: PostgresAdvisoryLock,
    *,
    shutdown_evt: threading.Event,
    timeout_seconds: float,
    retry_interval_seconds: float,
    max_retry_interval_seconds: float = DEFAULT_LOCK_MAX_RETRY_INTERVAL_SECONDS,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> tuple[bool, bool]:
    """
    Attempt to acquire `worker_lock`, retrying with capped exponential backoff
    until `timeout_seconds` elapses or `shutdown_evt` is set.

    Returns `(acquired, interrupted_by_shutdown)`.
    """
    start = monotonic_fn()
    deadline = start + max(0.0, timeout_seconds)
    base_interval = max(0.0, retry_interval_seconds)
    cap_interval = max(base_interval, max_retry_interval_seconds)
    attempt = 0

    while True:
        attempt += 1
        if worker_lock.acquire():
            if attempt > 1:
                logger.info(
                    "worker: acquired pg_try_advisory_lock (%s) on attempt %d after %.1fs",
                    worker_lock.lock_name,
                    attempt,
                    max(0.0, monotonic_fn() - start),
                )
            return True, False

        if shutdown_evt.is_set():
            logger.info(
                "worker: shutdown requested while waiting for pg_try_advisory_lock (%s) — exiting cleanly",
                worker_lock.lock_name,
            )
            return False, True

        remaining = deadline - monotonic_fn()
        if remaining <= 0.0:
            logger.error(
                "worker: failed to acquire pg_try_advisory_lock (%s) after %.1fs (%d attempt(s)) — "
                "exiting with code 1 so orchestrator restarts",
                worker_lock.lock_name,
                max(0.0, monotonic_fn() - start),
                attempt,
            )
            return False, False

        backoff = min(cap_interval, base_interval * (1.5 ** (attempt - 1))) if base_interval > 0 else 0.0
        sleep_s = min(remaining, backoff)
        logger.info(
            "worker: pg_try_advisory_lock (%s) busy (attempt %d) — retrying in %.1fs (%.1fs remaining)",
            worker_lock.lock_name,
            attempt,
            sleep_s,
            remaining,
        )
        if sleep_s > 0.0 and shutdown_evt.wait(timeout=sleep_s):
            logger.info(
                "worker: shutdown requested while waiting for pg_try_advisory_lock (%s) — exiting cleanly",
                worker_lock.lock_name,
            )
            return False, True


def run_worker(
    *,
    lock: Optional[PostgresAdvisoryLock] = None,
    scheduler_factory: Optional[Callable[[], tuple[Any, dict]]] = None,
    heartbeat_seconds: float = 30.0,
    stop_event: Optional[threading.Event] = None,
    acquire_timeout_seconds: float = DEFAULT_LOCK_ACQUIRE_TIMEOUT_SECONDS,
    acquire_retry_interval_seconds: float = DEFAULT_LOCK_RETRY_INTERVAL_SECONDS,
    acquire_max_retry_interval_seconds: float = DEFAULT_LOCK_MAX_RETRY_INTERVAL_SECONDS,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> int:
    """
    Acquire the PostgreSQL advisory lock (retrying with backoff during rolling deploys),
    run APScheduler until stopped (or lock lost), and release cleanly on shutdown.

    Returns:
      0 — clean shutdown (SIGTERM/SIGINT)
      1 — failed to acquire lock before timeout or lock connection lost mid-run
          (triggers orchestrator restart)
    """
    worker_lock = lock or PostgresAdvisoryLock(
        lock_name=os.getenv("WORKER_LOCK_NAME", DEFAULT_WORKER_LOCK_NAME),
    )
    shutdown_evt = stop_event or threading.Event()
    make_scheduler = scheduler_factory or build_scheduler

    acquired, interrupted = _acquire_lock_with_retry(
        worker_lock,
        shutdown_evt=shutdown_evt,
        timeout_seconds=acquire_timeout_seconds,
        retry_interval_seconds=acquire_retry_interval_seconds,
        max_retry_interval_seconds=acquire_max_retry_interval_seconds,
        monotonic_fn=monotonic_fn,
    )
    if not acquired:
        return 0 if interrupted else 1

    scheduler = None
    exit_code = 0
    try:
        scheduler, _ = make_scheduler()
        scheduler.start()
        job_count = len(scheduler.get_jobs()) if hasattr(scheduler, "get_jobs") else 0
        logger.info(
            "worker: APScheduler started under advisory lock %s (%d jobs)",
            worker_lock.lock_name,
            job_count,
        )

        while not shutdown_evt.wait(timeout=heartbeat_seconds):
            if not worker_lock.verify_alive():
                logger.error("worker: advisory lock connection lost — stopping APScheduler to avoid split-brain")
                exit_code = 1
                break
    finally:
        if scheduler is not None:
            try:
                scheduler.shutdown(wait=True)
            except Exception as exc:
                logger.warning("worker: scheduler shutdown error: %s", exc)
        worker_lock.release()
        logger.info("worker: stopped cleanly (exit_code=%d)", exit_code)

    return exit_code


def main() -> None:
    logging.basicConfig(
        level=logging.DEBUG if settings.DEBUG else logging.INFO,
        format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    )
    # Never emit INFO outbound request URLs (prevents query-string secret leaks in Railway logs)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    stop_event = threading.Event()

    def _handle_signal(signum, _frame) -> None:
        logger.info("worker: received signal %s — initiating graceful shutdown", signum)
        stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    heartbeat_s = float(os.getenv("WORKER_HEARTBEAT_SECONDS", "30"))
    acquire_timeout_s = float(
        os.getenv("WORKER_LOCK_ACQUIRE_TIMEOUT_SECONDS", str(DEFAULT_LOCK_ACQUIRE_TIMEOUT_SECONDS))
    )
    acquire_retry_s = float(
        os.getenv("WORKER_LOCK_RETRY_INTERVAL_SECONDS", str(DEFAULT_LOCK_RETRY_INTERVAL_SECONDS))
    )
    code = run_worker(
        heartbeat_seconds=heartbeat_s,
        stop_event=stop_event,
        acquire_timeout_seconds=acquire_timeout_s,
        acquire_retry_interval_seconds=acquire_retry_s,
    )
    sys.exit(code)


if __name__ == "__main__":
    main()
