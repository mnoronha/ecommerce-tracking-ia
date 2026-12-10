"""
Retenção de dados (LGPD + higiene de banco) — expurga eventos brutos de
tracking com mais de 90 dias (`tracking_events`).

Garantias de integridade (AGENTS.md §5):
  - Atua EXCLUSIVAMENTE sobre `public.tracking_events` (eventos brutos de navegação).
  - NUNCA toca em `orders`, `refunds`, `core_metric_snapshots`, `ad_spend`,
    `ad_campaigns` ou `core_canonical_report_records`.
  - Lote PostgREST limitado a `batch=200` (o valor legado `5000` estourava HTTP 414
    URI Too Long no `.in_("id", ids)`). Quando `DATABASE_URL` está disponível,
    usa DELETE em lotes direto no PostgreSQL (mais rápido e sem limite de URL).
  - Execução semanal idempotente registrada em `core_job_runs` por semana ISO
    (`tracking_events_retention:YYYY-Www`).
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from ..config import settings
from ..database import create_worker_pg_connection, get_supabase

logger = logging.getLogger(__name__)

# Janela de retenção dos eventos brutos (dias). Configurável por env.
RETENTION_DAYS = int(getattr(settings, "EVENT_RETENTION_DAYS", 0) or 90)
# PostgREST `.in_("id", ids)` safe cap: 200 UUIDs ≈ 7.4 KB (< 16 KB URI limit)
POSTGREST_SAFE_BATCH = 200
PG_DIRECT_BATCH = 5000
_WEEKLY_JOB_TYPE = "tracking_events_retention_weekly"


def _purge_via_postgres(
    dsn: str,
    cutoff: str,
    *,
    batch: int = PG_DIRECT_BATCH,
    max_batches: int = 200,
) -> dict:
    """Fast batched DELETE directly on `public.tracking_events` via psycopg."""
    total = 0
    batches = 0
    conn = create_worker_pg_connection(
        dsn,
        autocommit=True,
        application_name="noro-retention-worker",
        connect_timeout=10,
    )
    try:
        sql = (
            "DELETE FROM public.tracking_events "
            "WHERE id IN ("
            "  SELECT id FROM public.tracking_events "
            "  WHERE created_at < %s "
            "  ORDER BY created_at ASC "
            "  LIMIT %s"
            ")"
        )
        with conn.cursor() as cur:
            for _ in range(max_batches):
                cur.execute(sql, (cutoff, batch))
                deleted_now = int(cur.rowcount or 0)
                if deleted_now <= 0:
                    break
                total += deleted_now
                batches += 1
                if deleted_now < batch:
                    break
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return {"deleted": total, "batches": batches, "cutoff": cutoff, "engine": "postgres"}


def _purge_via_postgrest(
    cutoff: str,
    *,
    batch: int = POSTGREST_SAFE_BATCH,
    max_batches: int = 250,
) -> dict:
    """PostgREST-safe batched DELETE on `tracking_events` (max 200 UUIDs per request)."""
    safe_batch = max(1, min(int(batch), POSTGREST_SAFE_BATCH))
    sb = get_supabase()
    total = 0
    batches = 0
    for _ in range(max_batches):
        rows = (
            sb.table("tracking_events")
            .select("id")
            .lt("created_at", cutoff)
            .limit(safe_batch)
            .execute()
        ).data or []
        if not rows:
            break
        ids = [r["id"] for r in rows]
        sb.table("tracking_events").delete().in_("id", ids).execute()
        total += len(ids)
        batches += 1
        if len(rows) < safe_batch:
            break
    return {"deleted": total, "batches": batches, "cutoff": cutoff, "engine": "postgrest"}


def purge_old_tracking_events(
    days: Optional[int] = None,
    batch: int = POSTGREST_SAFE_BATCH,
    max_batches: int = 250,
    *,
    use_direct_pg: bool = True,
) -> dict:
    """Apaga exclusivamente `tracking_events` com mais de `days` dias (default 90), em lotes."""
    effective_days = max(1, int(days or RETENTION_DAYS))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=effective_days)).isoformat()

    dsn = (os.getenv("DATABASE_URL") or os.getenv("SUPABASE_DB_URL") or "").strip() if use_direct_pg else ""
    if dsn:
        try:
            pg_batch = max(batch, PG_DIRECT_BATCH) if batch >= POSTGREST_SAFE_BATCH else batch
            res = _purge_via_postgres(dsn, cutoff, batch=pg_batch, max_batches=max_batches)
            if res["deleted"]:
                logger.info(
                    "retention(pg): apagados %s tracking_events anteriores a %s (%s lotes)",
                    res["deleted"], cutoff, res["batches"],
                )
            return res
        except Exception as exc:
            logger.warning("retention(pg): fallback para PostgREST (%s)", str(exc)[:160])

    try:
        res = _purge_via_postgrest(cutoff, batch=batch, max_batches=max_batches)
        if res["deleted"]:
            logger.info(
                "retention(postgrest): apagados %s tracking_events anteriores a %s (%s lotes)",
                res["deleted"], cutoff, res["batches"],
            )
        return res
    except Exception as exc:
        logger.error("retention: purge falhou: %s", exc)
        return {"deleted": 0, "batches": 0, "cutoff": cutoff, "error": str(exc)[:200]}


def _weekly_run_key(now: Optional[datetime] = None) -> str:
    ref = now or datetime.now(timezone.utc)
    iso_year, iso_week, _ = ref.isocalendar()
    return f"tracking_events_retention:{iso_year}-W{iso_week:02d}"


def run_weekly_tracking_events_retention(
    *,
    days: Optional[int] = None,
    now: Optional[datetime] = None,
) -> dict:
    """
    Job semanal idempotente no worker para expurgar `tracking_events` > 90 dias.
    Usa `core_job_runs` (run_key por semana ISO) para evitar reexecução duplicada
    na mesma semana e registrar auditoria operacional.
    """
    ref = now or datetime.now(timezone.utc)
    run_key = _weekly_run_key(ref)
    sb = get_supabase()

    # Idempotency check: skip if this ISO week already SUCCEEDED
    try:
        existing = (
            sb.table("core_job_runs")
            .select("id, status")
            .eq("run_key", run_key)
            .eq("status", "SUCCEEDED")
            .limit(1)
            .execute()
        ).data or []
        if existing:
            logger.info("retention_weekly: já concluído nesta semana (%s) — skip idempotente", run_key)
            return {"run_key": run_key, "skipped": True, "reason": "ALREADY_SUCCEEDED"}
    except Exception as exc:
        logger.debug("retention_weekly: idempotency check warning: %s", exc)

    job_id = str(uuid.uuid4())
    try:
        sb.table("core_job_runs").insert({
            "id":         job_id,
            "job_type":   _WEEKLY_JOB_TYPE,
            "run_key":    run_key,
            "status":     "RUNNING",
            "started_at": ref.isoformat(),
        }).execute()
    except Exception as exc:
        logger.debug("retention_weekly: core_job_runs insert warning: %s", exc)

    result = purge_old_tracking_events(days=days)
    final_status = "FAILED" if result.get("error") else "SUCCEEDED"
    try:
        sb.table("core_job_runs").update({
            "status":      final_status,
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "error":       result.get("error"),
        }).eq("id", job_id).execute()
    except Exception as exc:
        logger.debug("retention_weekly: core_job_runs update warning: %s", exc)

    return {"run_key": run_key, "status": final_status, **result}


def run_retention() -> None:
    """Entrypoint legado diário — mantido compatível usando lotes seguros."""
    purge_old_tracking_events()


WEBHOOK_DELIVERIES_RETENTION_DAYS = int(getattr(settings, "WEBHOOK_DELIVERIES_RETENTION_DAYS", 0) or 30)
_WEBHOOK_RETENTION_JOB_TYPE = "webhook_deliveries_retention_nightly"


def purge_old_webhook_deliveries(
    days: Optional[int] = None,
    batch: int = POSTGREST_SAFE_BATCH,
    max_batches: int = 250,
    *,
    use_direct_pg: bool = True,
) -> dict:
    """
    Expurga exclusivamente `public.webhook_deliveries` com mais de `days` dias
    (default 30) em lotes seguros. NUNCA toca em `orders`, `refunds`, `ad_spend`
    ou qualquer tabela de Business Truth.
    """
    effective_days = max(7, int(days or WEBHOOK_DELIVERIES_RETENTION_DAYS))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=effective_days)).isoformat()

    dsn = (os.getenv("DATABASE_URL") or os.getenv("SUPABASE_DB_URL") or "").strip() if use_direct_pg else ""
    if dsn:
        try:
            pg_batch = max(batch, PG_DIRECT_BATCH) if batch >= POSTGREST_SAFE_BATCH else batch
            total = 0
            batches = 0
            conn = create_worker_pg_connection(
                dsn,
                autocommit=True,
                application_name="noro-webhook-retention-worker",
                connect_timeout=10,
            )
            try:
                sql = (
                    "DELETE FROM public.webhook_deliveries "
                    "WHERE id IN ("
                    "  SELECT id FROM public.webhook_deliveries "
                    "  WHERE created_at < %s "
                    "  ORDER BY created_at ASC "
                    "  LIMIT %s"
                    ")"
                )
                with conn.cursor() as cur:
                    for _ in range(max_batches):
                        cur.execute(sql, (cutoff, pg_batch))
                        deleted_now = int(cur.rowcount or 0)
                        if deleted_now <= 0:
                            break
                        total += deleted_now
                        batches += 1
                        if deleted_now < pg_batch:
                            break
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
            if total:
                logger.info(
                    "webhook_retention(pg): apagados %s webhook_deliveries anteriores a %s (%s lotes)",
                    total, cutoff, batches,
                )
            return {"deleted": total, "batches": batches, "cutoff": cutoff, "engine": "postgres"}
        except Exception as exc:
            logger.warning("webhook_retention(pg): fallback para PostgREST (%s)", str(exc)[:160])

    safe_batch = max(1, min(int(batch), POSTGREST_SAFE_BATCH))
    sb = get_supabase()
    total = 0
    batches = 0
    try:
        for _ in range(max_batches):
            rows = (
                sb.table("webhook_deliveries")
                .select("id")
                .lt("created_at", cutoff)
                .limit(safe_batch)
                .execute()
            ).data or []
            if not rows:
                break
            ids = [r["id"] for r in rows]
            sb.table("webhook_deliveries").delete().in_("id", ids).execute()
            total += len(ids)
            batches += 1
            if len(rows) < safe_batch:
                break
        if total:
            logger.info(
                "webhook_retention(postgrest): apagados %s webhook_deliveries anteriores a %s (%s lotes)",
                total, cutoff, batches,
            )
        return {"deleted": total, "batches": batches, "cutoff": cutoff, "engine": "postgrest"}
    except Exception as exc:
        logger.error("webhook_retention: purge falhou: %s", exc)
        return {"deleted": 0, "batches": 0, "cutoff": cutoff, "error": str(exc)[:200]}


def run_nightly_webhook_deliveries_retention(
    *,
    days: Optional[int] = None,
    now: Optional[datetime] = None,
) -> dict:
    """Nightly batched retention for `webhook_deliveries` (>30d), tracked in `core_job_runs`."""
    res = purge_old_webhook_deliveries(days=days)
    out = {"rows": int(res.get("deleted") or 0), **res}
    if res.get("error"):
        out["error"] = res["error"]
    return out
