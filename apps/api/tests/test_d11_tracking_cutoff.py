"""D-11: Per-client automatic tracking ingestion cutoff tests & Enutri dry-run simulation."""
from __future__ import annotations

from types import SimpleNamespace

from app.core.tracking_cutoff import (
    get_cutoff_status,
    is_ingest_cutoff_active,
    record_db_pressure,
    record_rpc_fallback,
    record_rpc_latency,
    reset_ingest_cutoff,
)
from app.core.tracking_ingestion import ingest_events

ENUTRI_UUID = "f7731f1b-d132-4a81-ab9d-1bd37c52b8e5"
LK_UUID = "3e20e8b9-c1b5-449f-bc5c-eb0a00704387"


def test_enutri_simulation_repeated_fallback_trips_cutoff_only_for_enutri():
    reset_ingest_cutoff(ENUTRI_UUID)
    reset_ingest_cutoff(LK_UUID)
    try:
        assert record_rpc_fallback(ENUTRI_UUID, detail="rpc_timeout_1", now_t=1000.0, dry_run=True) is None
        assert record_rpc_fallback(ENUTRI_UUID, detail="rpc_timeout_2", now_t=1010.0, dry_run=True) is None
        tripped = record_rpc_fallback(ENUTRI_UUID, detail="rpc_timeout_3", now_t=1020.0, dry_run=True)
        assert tripped is not None and tripped["tripped"] is True
        assert tripped["dry_run"] is True
        assert "repeated_rpc_fallback" in tripped["reason"]

        # Enutri is cut off; LK is untouched (strict per-client isolation)
        on_enutri, reason = is_ingest_cutoff_active(ENUTRI_UUID)
        on_lk, _ = is_ingest_cutoff_active(LK_UUID)
        assert on_enutri is True and reason is not None
        assert on_lk is False

        # Subsequent ingest_events on Enutri is rejected immediately without touching DB
        ev = SimpleNamespace(event_id="ev-sim-1")
        out = ingest_events(None, ENUTRI_UUID, [ev])
        assert out["events_rejected"] == 1
        assert out["ingest_cutoff"] is True
        assert "tracking_ingest_auto_cutoff" in out["results"][0]["reason"]
    finally:
        reset_ingest_cutoff(ENUTRI_UUID)
        reset_ingest_cutoff(LK_UUID)


def test_enutri_simulation_sustained_p95_above_1500ms_for_15min():
    reset_ingest_cutoff(ENUTRI_UUID)
    try:
        t0 = 5000.0
        # 5 samples at t0 with p95 = 1800ms -> starts timer, does NOT trip yet
        for i in range(5):
            res = record_rpc_latency(ENUTRI_UUID, 1800.0, now_t=t0 + i, dry_run=True)
            assert res is None
        assert is_ingest_cutoff_active(ENUTRI_UUID)[0] is False

        # Sustained high latency across the 15 min window (every 3 min)
        for dt_s in (180.0, 360.0, 540.0, 720.0, 840.0):
            assert record_rpc_latency(ENUTRI_UUID, 1900.0, now_t=t0 + dt_s, dry_run=True) is None

        # 15+ min later (910s >= 900s) with p95 still > 1500ms -> TRIPS cutoff!
        tripped = record_rpc_latency(ENUTRI_UUID, 1950.0, now_t=t0 + 910.0, dry_run=True)
        assert tripped is not None and tripped["tripped"] is True
        assert "sustained_p95_above_1500ms" in tripped["reason"]
        assert get_cutoff_status(ENUTRI_UUID)["cutoff_active"] is True
    finally:
        reset_ingest_cutoff(ENUTRI_UUID)


def test_enutri_simulation_db_pressure_trips_cutoff():
    reset_ingest_cutoff(ENUTRI_UUID)
    try:
        assert record_db_pressure(ENUTRI_UUID, cpu_pct=60.0, connections_pct=50.0, dry_run=True) is None
        tripped = record_db_pressure(ENUTRI_UUID, cpu_pct=91.5, connections_pct=88.0, dry_run=True)
        assert tripped is not None and tripped["tripped"] is True
        assert "db_cpu_above_limit" in tripped["reason"]
        assert is_ingest_cutoff_active(ENUTRI_UUID)[0] is True
    finally:
        reset_ingest_cutoff(ENUTRI_UUID)


def test_db_pressure_cuts_only_top_load_client_never_all_or_low_load():
    from app.core.tracking_cutoff import (
        is_ingest_cutoff_active,
        record_db_pressure,
        record_ingest_volume,
        reset_ingest_cutoff,
    )

    reset_ingest_cutoff(ENUTRI_UUID)
    reset_ingest_cutoff(LK_UUID)
    try:
        t0 = 10_000.0
        record_ingest_volume(ENUTRI_UUID, 300, now_t=t0)
        record_ingest_volume(LK_UUID, 1200, now_t=t0)

        res = record_db_pressure(cpu_pct=90.0, connections_pct=88.0, now_t=t0 + 5.0, dry_run=True)
        assert res is not None and res["tripped"] is True
        assert res["client_uuid"] == LK_UUID
        assert res["metrics"]["top_offender_events_15m"] == 1200
        assert res["metrics"]["compared_clients"] == 2

        assert is_ingest_cutoff_active(LK_UUID)[0] is True
        assert is_ingest_cutoff_active(ENUTRI_UUID)[0] is False
    finally:
        reset_ingest_cutoff(ENUTRI_UUID)
        reset_ingest_cutoff(LK_UUID)


def test_reenable_client_ingestion_clears_cutoff_and_resolves_alert():
    from unittest.mock import MagicMock
    from app.core.tracking_cutoff import (
        is_ingest_cutoff_active,
        record_db_pressure,
        record_ingest_volume,
        reenable_client_ingestion,
        reset_ingest_cutoff,
    )

    reset_ingest_cutoff(LK_UUID)
    try:
        record_ingest_volume(LK_UUID, 500, now_t=20_000.0)
        record_db_pressure(connections_pct=92.0, now_t=20_005.0, dry_run=True)
        assert is_ingest_cutoff_active(LK_UUID)[0] is True

        sb = MagicMock()
        sb.table.return_value.update.return_value.eq.return_value.execute.return_value.data = [{"id": LK_UUID}]
        sb.table.return_value.update.return_value.eq.return_value.eq.return_value.eq.return_value.execute.return_value.data = [{"id": "a1"}]

        out = reenable_client_ingestion(LK_UUID, sb=sb)
        assert out["cutoff_cleared"] is True
        assert out["tracking_enabled_persisted"] is True
        assert out["alerts_resolved"] == 1
        assert is_ingest_cutoff_active(LK_UUID)[0] is False
    finally:
        reset_ingest_cutoff(LK_UUID)
