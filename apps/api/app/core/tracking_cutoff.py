"""D-11: Per-client automatic tracking ingestion cutoff (circuit breaker).

Automatically disables ingestion for a single client (without affecting other clients) when:
  1. Repeated `tracking_single_rpc_fallback > 0` (>= 3 fallbacks within 15 minutes);
  2. Sustained `p95 > 1,500 ms` across >= 15 minutes (min 5 samples in window);
  3. Database CPU or connections exceed threshold (>= 85% CPU or >= 85% connections).

On trip:
  - Activates O(1) in-memory cutoff immediately (0 extra DB load on subsequent events);
  - Sets `clients.tracking_enabled = false` (skipped when `dry_run=True`);
  - Logs CRITICAL alert and enqueues a `critical_alert` in `analysis_requests` (best-effort).
"""
from __future__ import annotations

import logging
import os
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from threading import Lock
from time import monotonic
from typing import Any, Optional

logger = logging.getLogger(__name__)

WINDOW_SECONDS = float(os.environ.get("TRACKING_CUTOFF_WINDOW_SECONDS", "900"))          # 15 min
FALLBACK_THRESHOLD = int(os.environ.get("TRACKING_CUTOFF_FALLBACK_THRESHOLD", "3"))      # >= 3 fallbacks
P95_LIMIT_MS = float(os.environ.get("TRACKING_CUTOFF_P95_LIMIT_MS", "1500.0"))           # > 1,500 ms
P95_MIN_SAMPLES = int(os.environ.get("TRACKING_CUTOFF_P95_MIN_SAMPLES", "5"))
DB_CPU_LIMIT_PCT = float(os.environ.get("TRACKING_CUTOFF_DB_CPU_LIMIT_PCT", "85.0"))
DB_CONN_LIMIT_PCT = float(os.environ.get("TRACKING_CUTOFF_DB_CONN_LIMIT_PCT", "85.0"))


@dataclass
class _ClientWindow:
    fallbacks: deque[float] = field(default_factory=deque)
    latencies: deque[tuple[float, float]] = field(default_factory=deque)  # (ts, duration_ms)
    events: deque[tuple[float, int]] = field(default_factory=deque)       # (ts, event_count)
    p95_exceeded_since: Optional[float] = None
    cutoff_active: bool = False
    cutoff_reason: Optional[str] = None
    cutoff_at: Optional[str] = None
    alert_sent: bool = False


_LOCK = Lock()
_STATE: dict[str, _ClientWindow] = {}


def _prune(win: _ClientWindow, now_t: float) -> None:
    cutoff_ts = now_t - WINDOW_SECONDS
    while win.fallbacks and win.fallbacks[0] < cutoff_ts:
        win.fallbacks.popleft()
    while win.latencies and win.latencies[0][0] < cutoff_ts:
        win.latencies.popleft()
    while win.events and win.events[0][0] < cutoff_ts:
        win.events.popleft()


def record_ingest_volume(client_uuid: str, event_count: int = 1, *, now_t: Optional[float] = None) -> None:
    """Record ingested event count in the sliding 15m window (used to pick top offender on DB pressure)."""
    if event_count <= 0:
        return
    t = monotonic() if now_t is None else now_t
    with _LOCK:
        st = _STATE.setdefault(client_uuid, _ClientWindow())
        _prune(st, t)
        st.events.append((t, int(event_count)))


def select_top_ingest_client(now_t: Optional[float] = None) -> tuple[Optional[str], int, dict[str, int]]:
    """Return `(top_client_uuid, top_events_15m, all_active_volumes)` among non-cut-off clients."""
    t = monotonic() if now_t is None else now_t
    volumes: dict[str, int] = {}
    with _LOCK:
        for cid, st in _STATE.items():
            if st.cutoff_active:
                continue
            _prune(st, t)
            vol = sum(cnt for _, cnt in st.events)
            if vol == 0 and st.latencies:
                vol = len(st.latencies)
            if vol > 0:
                volumes[cid] = vol
    if not volumes:
        return None, 0, {}
    top_cid = max(volumes, key=lambda k: volumes[k])
    return top_cid, volumes[top_cid], volumes


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return s[idx]


def is_ingest_cutoff_active(client_uuid: str) -> tuple[bool, Optional[str]]:
    """O(1) in-memory check used at the entry of `ingest_events`."""
    with _LOCK:
        st = _STATE.get(client_uuid)
        if st and st.cutoff_active:
            return True, st.cutoff_reason
        return False, None


def get_cutoff_status(client_uuid: str) -> dict[str, Any]:
    now_t = monotonic()
    with _LOCK:
        st = _STATE.get(client_uuid)
        if not st:
            return {
                "client_uuid": client_uuid,
                "cutoff_active": False,
                "cutoff_reason": None,
                "cutoff_at": None,
                "fallbacks_15m": 0,
                "latency_samples_15m": 0,
                "p95_ms": None,
            }
        _prune(st, now_t)
        durs = [d for _, d in st.latencies]
        return {
            "client_uuid": client_uuid,
            "cutoff_active": st.cutoff_active,
            "cutoff_reason": st.cutoff_reason,
            "cutoff_at": st.cutoff_at,
            "fallbacks_15m": len(st.fallbacks),
            "latency_samples_15m": len(durs),
            "p95_ms": round(_percentile(durs, 95.0), 1) if durs else None,
        }


def reset_ingest_cutoff(client_uuid: str) -> None:
    """Clear in-memory cutoff state for a client (used on manual re-enable or tests)."""
    with _LOCK:
        _STATE.pop(client_uuid, None)


def reenable_client_ingestion(client_uuid: str, *, sb=None) -> dict[str, Any]:
    """Explicit manual re-enable procedure after an automatic cutoff."""
    reset_ingest_cutoff(client_uuid)
    persisted = False
    alerts_resolved = 0
    if sb is not None:
        try:
            sb.table("clients").update({"tracking_enabled": True}).eq("id", client_uuid).execute()
            persisted = True
        except Exception as exc:
            logger.error("tracking_cutoff: failed to re-enable tracking_enabled for %s: %s", client_uuid, exc)
        try:
            now_iso = datetime.now(timezone.utc).isoformat()
            res = (
                sb.table("alerts")
                .update({"status": "resolved", "is_resolved": True, "resolved_at": now_iso})
                .eq("client_id", client_uuid)
                .eq("type", "TR_01")
                .eq("status", "open")
                .execute()
            )
            alerts_resolved = len(res.data or [])
        except Exception as exc:
            logger.warning("tracking_cutoff: failed to resolve TR_01 alerts for %s: %s", client_uuid, exc)
    return {
        "client_uuid": client_uuid,
        "cutoff_cleared": True,
        "tracking_enabled_persisted": persisted,
        "alerts_resolved": alerts_resolved,
    }


def _trip_cutoff(
    client_uuid: str,
    reason: str,
    metrics: dict[str, Any],
    *,
    sb=None,
    dry_run: bool = False,
) -> dict[str, Any]:
    now_iso = datetime.now(timezone.utc).isoformat()
    already_alerted = False
    with _LOCK:
        st = _STATE.setdefault(client_uuid, _ClientWindow())
        st.cutoff_active = True
        st.cutoff_reason = reason
        st.cutoff_at = st.cutoff_at or now_iso
        already_alerted = st.alert_sent
        st.alert_sent = True

    logger.critical(
        "tracking_ingest_auto_cutoff TRIPPED client=%s dry_run=%s reason=%s metrics=%s",
        client_uuid,
        dry_run,
        reason,
        metrics,
    )

    persisted_flag = False
    enqueued_alert = False
    command_center_alert = False
    if not dry_run and sb is not None and not already_alerted:
        try:
            sb.table("clients").update({"tracking_enabled": False}).eq("id", client_uuid).execute()
            persisted_flag = True
        except Exception as exc:
            logger.error("tracking_cutoff: failed to disable tracking_enabled for %s: %s", client_uuid, exc)

        # 1. Command Center visibility (TR_01 open alert in `alerts`)
        try:
            fp = f"tracking_ingest_auto_cutoff:{client_uuid}:{datetime.now(timezone.utc).strftime('%Y-%m-%d-%H')}"
            sb.table("alerts").insert({
                "client_id": client_uuid,
                "type": "TR_01",
                "severity": "critical",
                "status": "open",
                "is_resolved": False,
                "occurrence_count": 1,
                "fingerprint": fp,
                "title": "Ingestão de tracking pausada automaticamente (D-11)",
                "message": f"Corte automático acionado: {reason}",
                "data": {"alert_type": "tracking_ingest_auto_cutoff", "reason": reason, "metrics": metrics},
                "sent_via": ["command_center", "hermes_telegram"],
            }).execute()
            command_center_alert = True
        except Exception as exc:
            logger.warning("tracking_cutoff: failed to insert TR_01 alert for %s: %s", client_uuid, exc)

        # 2. Hermes -> Telegram notification via `analysis_requests`
        try:
            from .analysis_requests import enqueue_analysis_request

            crow = sb.table("clients").select("client_id").eq("id", client_uuid).limit(1).execute().data or []
            slug = str(crow[0].get("client_id") or client_uuid) if crow else client_uuid
            res = enqueue_analysis_request(
                client_uuid,
                slug,
                "critical_alert",
                f"tracking_ingest_cutoff:{datetime.now(timezone.utc).strftime('%Y-%m-%d-%H')}",
                priority=1,
                payload={
                    "alert_type": "tracking_ingest_auto_cutoff",
                    "reason": reason,
                    "metrics": metrics,
                    "notify_telegram": True,
                },
                sb=sb,
            )
            enqueued_alert = bool(res.get("enqueued"))
        except Exception as exc:
            logger.warning("tracking_cutoff: failed to enqueue critical_alert for %s: %s", client_uuid, exc)

    return {
        "tripped": True,
        "dry_run": dry_run,
        "client_uuid": client_uuid,
        "reason": reason,
        "metrics": metrics,
        "persisted_flag": persisted_flag,
        "enqueued_alert": enqueued_alert,
        "command_center_alert": command_center_alert,
        "cutoff_at": now_iso,
    }


def record_rpc_fallback(
    client_uuid: str,
    *,
    detail: str = "",
    sb=None,
    now_t: Optional[float] = None,
    dry_run: bool = False,
) -> Optional[dict[str, Any]]:
    t = monotonic() if now_t is None else now_t
    with _LOCK:
        st = _STATE.setdefault(client_uuid, _ClientWindow())
        _prune(st, t)
        st.fallbacks.append(t)
        cnt = len(st.fallbacks)
    if cnt >= FALLBACK_THRESHOLD:
        return _trip_cutoff(
            client_uuid,
            f"repeated_rpc_fallback ({cnt} in {int(WINDOW_SECONDS // 60)}m)",
            {"fallbacks_15m": cnt, "detail": detail[:200]},
            sb=sb,
            dry_run=dry_run,
        )
    return None


def record_rpc_latency(
    client_uuid: str,
    duration_ms: float,
    *,
    sb=None,
    now_t: Optional[float] = None,
    dry_run: bool = False,
) -> Optional[dict[str, Any]]:
    t = monotonic() if now_t is None else now_t
    should_trip = False
    p95_val = 0.0
    sample_count = 0
    sustained_s = 0.0

    with _LOCK:
        st = _STATE.setdefault(client_uuid, _ClientWindow())
        _prune(st, t)
        st.latencies.append((t, float(duration_ms)))
        durs = [d for _, d in st.latencies]
        sample_count = len(durs)
        if sample_count >= P95_MIN_SAMPLES:
            p95_val = _percentile(durs, 95.0)
            if p95_val > P95_LIMIT_MS:
                if st.p95_exceeded_since is None:
                    st.p95_exceeded_since = t
                sustained_s = t - st.p95_exceeded_since
                if sustained_s >= WINDOW_SECONDS:
                    should_trip = True
            else:
                st.p95_exceeded_since = None

    if should_trip:
        return _trip_cutoff(
            client_uuid,
            f"sustained_p95_above_{int(P95_LIMIT_MS)}ms ({p95_val:.1f}ms for {int(sustained_s)}s)",
            {"p95_ms": round(p95_val, 1), "samples": sample_count, "sustained_seconds": round(sustained_s, 1)},
            sb=sb,
            dry_run=dry_run,
        )
    return None


def record_db_pressure(
    client_uuid: Optional[str] = None,
    *,
    cpu_pct: Optional[float] = None,
    connections_pct: Optional[float] = None,
    sb=None,
    now_t: Optional[float] = None,
    dry_run: bool = False,
) -> Optional[dict[str, Any]]:
    """On DB CPU/connection pressure (>= 85%), cut ONLY the single client with the highest
    ingestion volume in the last 15m window — never all clients and never an arbitrary low-load client.
    """
    over_cpu = cpu_pct is not None and cpu_pct >= DB_CPU_LIMIT_PCT
    over_conn = connections_pct is not None and connections_pct >= DB_CONN_LIMIT_PCT
    if not (over_cpu or over_conn):
        return None

    top_cid, top_vol, volumes = select_top_ingest_client(now_t=now_t)
    target_uuid = top_cid or client_uuid
    if not target_uuid:
        return None

    metrics = {
        "db_cpu_pct": cpu_pct,
        "db_connections_pct": connections_pct,
        "top_offender_events_15m": top_vol,
        "compared_clients": len(volumes),
    }
    if over_cpu:
        return _trip_cutoff(
            target_uuid,
            f"db_cpu_above_limit ({cpu_pct:.1f}% >= {DB_CPU_LIMIT_PCT:.0f}%)",
            metrics,
            sb=sb,
            dry_run=dry_run,
        )
    return _trip_cutoff(
        target_uuid,
        f"db_connections_above_limit ({connections_pct:.1f}% >= {DB_CONN_LIMIT_PCT:.0f}%)",
        metrics,
        sb=sb,
        dry_run=dry_run,
    )
