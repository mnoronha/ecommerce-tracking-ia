"""Timings for ingest stages. Labels are static and contain no request data."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import logging
import os
from random import random
import re
from time import perf_counter
from uuid import uuid4

logger = logging.getLogger(__name__)
@dataclass
class _Timing:
    trace: str
    stages: list[tuple[str, str, str, float]] = field(default_factory=list)
    emit: bool | None = None


_timing: ContextVar[_Timing | None] = ContextVar("ingest_timing", default=None)
_tracking_path = re.compile(r"^/agency/v1/clients/[^/]+/tracking/events/?$")
_shopify_path = re.compile(r"^/webhook/shopify/[^/]+/?$")


class _SuppressIngestHttpUrls(logging.Filter):
    def filter(self, record):
        # PostgREST encodes equality filters in URLs, including token hashes.
        return _timing.get() is None


def _log_stage(trace, flow, stage, outcome, milliseconds):
    logger.info("ingest_timing trace=%s flow=%s stage=%s outcome=%s duration_ms=%.2f",
                trace, flow, stage, outcome, milliseconds)


@contextmanager
def ingest_stage(flow: str, stage: str):
    timing = _timing.get()
    if timing is None or timing.emit is False:
        yield
        return
    started = perf_counter()
    outcome = "ok"
    try:
        yield
    except Exception:
        outcome = "error"
        raise
    finally:
        values = (flow, stage, outcome, (perf_counter() - started) * 1000)
        if timing.emit:
            _log_stage(timing.trace, *values)
        else:
            timing.stages.append(values)


def tracking_db(stage: str, query):
    with ingest_stage("tracking", stage):
        return query.execute()


class IngestTimingMiddleware:
    def __init__(self, app):
        self.app = app
        try:
            rate = float(os.getenv("INGEST_TIMING_SAMPLE_RATE", "0.05"))
        except ValueError:
            rate = 0.05
        self.sample_rate = rate if 0 <= rate <= 1 else 0.05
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

        timing = _Timing(uuid4().hex)
        token = _timing.set(timing)
        started = perf_counter()

        async def timed_send(message):
            if message["type"] == "http.response.start":
                elapsed = (perf_counter() - started) * 1000
                timing.emit = elapsed > 1000 or random() < self.sample_rate
                if timing.emit:
                    for values in timing.stages:
                        _log_stage(timing.trace, *values)
                    logger.info("ingest_timing trace=%s flow=%s stage=response status=%d duration_ms=%.2f",
                                timing.trace, flow, message["status"], elapsed)
                timing.stages.clear()
            await send(message)

        try:
            await self.app(scope, receive, timed_send)
        finally:
            _timing.reset(token)
