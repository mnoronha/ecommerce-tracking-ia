"""Timings for ingest stages. Labels are static and contain no request data."""

from contextlib import contextmanager
from contextvars import ContextVar
import logging
import re
from time import perf_counter
from uuid import uuid4

logger = logging.getLogger(__name__)
_trace = ContextVar("ingest_trace", default="-")
_tracking_path = re.compile(r"^/agency/v1/clients/[^/]+/tracking/events/?$")
_shopify_path = re.compile(r"^/webhook/shopify/[^/]+/?$")


class _SuppressIngestHttpUrls(logging.Filter):
    def filter(self, record):
        # PostgREST encodes equality filters in URLs, including token hashes.
        return _trace.get() == "-"


@contextmanager
def ingest_stage(flow: str, stage: str):
    started = perf_counter()
    outcome = "ok"
    try:
        yield
    except Exception:
        outcome = "error"
        raise
    finally:
        logger.info("ingest_timing trace=%s flow=%s stage=%s outcome=%s duration_ms=%.2f",
                    _trace.get(), flow, stage, outcome, (perf_counter() - started) * 1000)


def tracking_db(stage: str, query):
    with ingest_stage("tracking", stage):
        return query.execute()


class IngestTimingMiddleware:
    def __init__(self, app):
        self.app = app
        client_logger = logging.getLogger("httpx")
        if not any(isinstance(item, _SuppressIngestHttpUrls) for item in client_logger.filters):
            client_logger.addFilter(_SuppressIngestHttpUrls())

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        path = scope["path"]
        flow = "tracking" if _tracking_path.fullmatch(path) else "shopify" if _shopify_path.fullmatch(path) else None
        if flow is None:
            return await self.app(scope, receive, send)

        trace = _trace.set(uuid4().hex)
        started = perf_counter()

        async def timed_send(message):
            if message["type"] == "http.response.start":
                logger.info("ingest_timing trace=%s flow=%s stage=response status=%d duration_ms=%.2f",
                            _trace.get(), flow, message["status"], (perf_counter() - started) * 1000)
            await send(message)

        try:
            await self.app(scope, receive, timed_send)
        finally:
            _trace.reset(trace)
