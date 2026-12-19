"""
Agency API v1 router — stub implementation (Etapa 1).

Every endpoint returns a valid example response that matches its schema.
Real implementation replaces stubs incrementally from Etapa 4 onwards.

Auth: each route declares the allowed scopes via Depends(require_scopes(...)).
Idempotency-Key header is accepted on all write endpoints (ignored in stubs).

Route inventory (48 routes):
  GET  /clients
  GET  /clients/{client_id}/truth
  GET  /clients/{client_id}/health
  GET  /clients/{client_id}/pipeline-health
  GET  /clients/{client_id}/metrics
  GET  /clients/{client_id}/changes
  GET  /clients/{client_id}/recommendations
  GET  /clients/{client_id}/report-contracts
  GET  /clients/{client_id}/reports
  GET  /clients/{client_id}/alerts
  GET  /alerts
  GET  /alerts/{alert_id}
  GET  /alerts/{alert_id}/context
  GET  /alerts/{alert_id}/diagnoses
  GET  /diagnoses/{diagnosis_id}
  GET  /diagnoses/{diagnosis_id}/recommendations
  GET  /recommendations/{recommendation_id}
  GET  /alert-rule-suggestions
  GET  /system/health
  GET  /jobs
  GET  /jobs/{job_id}
  POST /alerts/{alert_id}/diagnoses        [Hermes write]
  POST /diagnoses/{diagnosis_id}/recommendations  [Hermes write]
  POST /changes
  POST /action-events
  POST /alert-feedback
  POST /report-narratives
  POST /report-narratives/{narrative_id}/transitions
  POST /clients/{client_id}/monthly-review/replay
  POST /alert-rule-suggestions/{suggestion_id}/decision
  POST /recommendations/{recommendation_id}/decision  [human-only, PLATFORM_WRITE]
  POST /recommendations/{recommendation_id}/approve   [H10 bridge, RECOMMENDATION_APPROVE]
  POST /learning-candidates
  POST /jobs/{job_id}/replay
  GET  /clients/{client_id}/entity-performance
  GET  /clients/{client_id}/data-source/{source_key}
  GET  /clients/{client_id}/meta/insights         [READ-ONLY diagnostic, SCOPE_READ_ANY]
  GET  /dashboard
  GET  /clients/{client_id}/action-events
  POST /clients/{client_id}/pipeline/trigger
  POST /clients/{client_id}/weekly-review/replay
  GET  /clients/{client_id}/truth/targets
  PUT  /clients/{client_id}/truth/targets  [human-only, PLATFORM_WRITE]
  POST /clients/{client_id}/monthly-review/replay
  GET  /clients/{client_id}/balance           [prepaid ad account balance]
  POST /clients/{client_id}/balance/trigger   [on-demand check, PLATFORM_WRITE]
  GET  /clients/{client_id}/budget/config     [budget configs list, READ_ANY]
  PUT  /clients/{client_id}/budget/config     [upsert budget config, PLATFORM_WRITE]
  GET  /clients/{client_id}/pacing            [budget+target+balance contract, READ_ANY]
"""

from __future__ import annotations

import hashlib
import logging
import uuid as _uuid_mod
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Optional
from uuid import UUID

from ...services.client_memory import ClientMemoryInput, expire_memory, list_memory, save_memory

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request, Response
from ...core.ingest_timing import ingest_stage

logger = logging.getLogger(__name__)

from .auth import (
    SCOPE_ADMIN_ONLY,
    SCOPE_ANY_AUTH,
    SCOPE_CLIENT_VIEWER,
    SCOPE_CONTEXT_READ,
    SCOPE_HERMES_PROPOSAL_WRITE,
    SCOPE_HERMES_WRITE,
    SCOPE_PLATFORM_WRITE,
    SCOPE_READ_ANY,
    SCOPE_RECOMMENDATION_APPROVE,
    SCOPE_ANALYSIS_QUEUE,
    SCOPE_TRACKING_WRITE,
    AuthContext,
    _get_client_uuid_for_tracking,
    require_scopes,
)
from .schemas import (
    ActionEventCreate,
    ActionEventOut,
    ActionEventType,
    BalanceSnapshotOut,
    BalanceTriggerOut,
    ClientBalanceOut,
    EnvVarStatus,
    ErrorOut,
    AlertContext,
    AlertFeedbackCreate,
    AlertOut,
    AlertRuleSuggestionDecision,
    AlertRuleSuggestionOut,
    AlertRuleSuggestionStatus,
    AlertStatus,
    BusinessModel,
    CampaignPerformanceRow,
    CertificationStatus,
    ChangeCreate,
    ChangeConfidence,
    ChangeLogSource,
    ChangeOut,
    ChangeType,
    ManualChangeCreate,
    OptimizationIngestTextIn,
    OptimizationIngestTextOut,
    ClientOut,
    CoreReportContractOut,
    DataHealthEntry,
    DataHealthOut,
    DataSourceDetail,
    DiagnosisCreate,
    DiagnosisOut,
    DiagnosisStatus,
    EntityPerformanceOut,
    EvidenceLevel,
    EvidenceRefs,
    HypothesisType,
    JobOut,
    JobStatus,
    LearningCandidateCreate,
    LearningCandidateOut,
    LearningCandidateStatus,
    LearningScope,
    Level,
    MatchStatus,
    MetaInsightRow,
    MetaInsightsOut,
    MetricContract,
    MetricRef,
    MetricValue,
    NarrativeBlock,
    NarrativeStatus,
    NarrativeTransition,
    OutcomeCreate,
    OutcomeOut,
    Period,
    PipelineHealthOut,
    RecommendationApproval,
    RecommendationApprovalOut,
    RecommendationCreate,
    RecommendationDecision,
    RecommendationDecisionOut,
    RecommendationOut,
    RecommendationStatus,
    ReportNarrativeCreate,
    ReportNarrativeOut,
    ReportType,
    RootCauseHypothesis,
    SchedulerJobStatus,
    ServiceStatus,
    SourceState,
    SystemHealthOut,
    NotificationsConfigOut,
    TargetStatus,
    TextWithRefs,
    TruthOut,
    TruthVersions,
    ValueStatus,
    VisibilityScope,
    WorkerHealth,
    BudgetConfigIn,
    BudgetConfigListOut,
    BudgetConfigOut,
    PacingContract,
    PlatformBudgetPacing,
    PlatformBalanceSummary,
    TargetPacingEntry,
    TargetEntry,
    TargetTruthPatch,
    TargetTruthReadOut,
    TargetTruthWriteOut,
    ActionCreate,
    ActionOut,
    ActionUpdate,
    LearningCandidateDecision,
    KnowledgePromotionCreate,
    KnowledgePromotionOut,
    AgencyKnowledgeOut,
    # Phase 2 — Tasks
    TaskCreate,
    TaskUpdate,
    TaskOut,
    TaskStatus,
    TaskPriority,
    TaskSourceType,
    NotionSyncState,
    OutcomeStatus,
    # Phase 5 — Meetings
    MeetingCreate,
    MeetingOut,
    MeetingParticipant,
    MeetingSummaryOut,
    MeetingProcessCreate,
    MeetingMinutesApproveSendIn,
    MeetingMinutesApproveSendOut,
    MeetingMinutesPreviewOut,
    TranscriptIngestCreate,
    MeetingProvider,
    TranscriptStatus,
    MeetingProcessingStatus,
    # Delivery 3 — Client Learnings & Obsidian Export
    ClientLearningCreate,
    ClientLearningOut,
    ObsidianExportFileOut,
    ObsidianExportOut,
    # Phase 7 — Tracking Ingestion
    TrackingEventBatchIn,
    TrackingIngestOut,
    # Fireflies Admin
    FirefliesStatusOut,
    FireflyMappingCreate,
    FireflyMappingOut,
    FireflyEventOut,
    MappingRuleCreate,
    MappingRuleOut,
)

router = APIRouter(prefix="/agency/v1", tags=["agency-v1"])

_STUB_NOW = datetime(2026, 10, 3, 12, 0, 0, tzinfo=timezone.utc)
_STUB_VERSIONS = TruthVersions(client=1, target=1, conversion_map=1)
_STUB_PERIOD = Period(start=date(2026, 9, 26), end=date(2026, 10, 2))


# ── DB helpers (real reads — Etapa 4) ─────────────────────────────────────────

def _get_db():
    from ...database import get_supabase
    return get_supabase()


def _parse_period(period_param: Optional[str]) -> tuple[date, date]:
    """
    Parse YYYY-MM-DD:YYYY-MM-DD. Defaults to yesterday-6d → yesterday.
    """
    if period_param:
        try:
            parts = period_param.split(":")
            if len(parts) == 2:
                return date.fromisoformat(parts[0]), date.fromisoformat(parts[1])
        except ValueError:
            pass
    today     = datetime.now(timezone.utc).date()
    yesterday = today - timedelta(days=1)
    return yesterday - timedelta(days=6), yesterday


def _source_to_domain(source_system: str) -> str:
    return {
        "shopify":    "business",
        "meta_ads":   "meta_ads",
        "google_ads": "google_ads",
        "ga4":        "ga4",
    }.get(source_system, source_system)


def _load_client_meta(client_id: str) -> Optional[dict]:
    # client_id in URL may be canonical UUID (clients.id), pixel_id ("enutri-4sph"), or slug ("enutri").
    cols = "id, client_id, name, business_model, timezone, currency, country, is_active"
    try:
        if _is_valid_uuid(client_id):
            r_uuid = (
                _get_db().table("clients")
                .select(cols)
                .eq("id", client_id)
                .limit(1)
                .execute()
            )
            if r_uuid and r_uuid.data:
                return r_uuid.data[0]
        r = (
            _get_db().table("clients")
            .select(cols)
            .eq("pixel_id", client_id)
            .limit(1)
            .execute()
        )
        if r and r.data:
            return r.data[0]
        r2 = (
            _get_db().table("clients")
            .select(cols)
            .eq("client_id", client_id)
            .limit(1)
            .execute()
        )
        return r2.data[0] if (r2 and r2.data) else None
    except Exception as exc:
        logger.warning("agency_api: client load failed %s: %s", client_id, exc)
        return None


def _resolve_slug(pixel_id: str) -> Optional[str]:
    """Return the client_id slug (used as FK in core_* tables) for a pixel_id URL param."""
    meta = _load_client_meta(pixel_id)
    return meta.get("client_id") if meta else None


# ── GET /clients ──────────────────────────────────────────────────────────────

@router.get(
    "/clients",
    summary="List active clients with business_model, timezone and currency",
    response_model=list[ClientOut],
)
def list_clients(
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)],
) -> list[ClientOut]:
    try:
        rows = (
            _get_db().table("clients")
            .select("client_id, name, business_model, timezone, currency, country, is_active")
            .not_.is_("client_id", "null")
            .eq("is_active", True)
            .execute()
        )
        return [
            ClientOut(
                client_id=r["client_id"],
                name=r.get("name") or r["client_id"],
                business_model=BusinessModel(r["business_model"]) if r.get("business_model") else BusinessModel.ECOMMERCE,
                timezone=r.get("timezone") or "America/Sao_Paulo",
                currency=r.get("currency") or "BRL",
                country=r.get("country"),
                status="active" if r.get("is_active") else "inactive",
            )
            for r in (rows.data or [])
        ]
    except Exception as exc:
        logger.error("list_clients: DB error: %s", exc)
        raise HTTPException(503, "database unavailable")


# ── GET /clients/{client_id}/truth ────────────────────────────────────────────

@router.get(
    "/clients/{client_id}/truth",
    summary="Client Truth and Target Truth — current versions",
    response_model=TruthOut,
)
def get_client_truth(
    client_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)],
) -> TruthOut:
    slug = _resolve_slug(client_id) or client_id
    try:
        row = (
            _get_db().table("core_client_truth")
            .select("client_id, client_version, client_truth, target_version, target_truth, valid_from")
            .eq("client_id", slug)
            .order("valid_from", desc=True)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("get_client_truth: DB error for %s: %s", client_id, exc)
        raise HTTPException(503, "database unavailable")

    if not row.data:
        raise HTTPException(404, f"truth not found for client {client_id!r}")

    r = row.data[0]
    vf = r.get("valid_from")
    if isinstance(vf, str):
        vf = datetime.fromisoformat(vf.replace("Z", "+00:00"))

    return TruthOut(
        client_id=r["client_id"],
        client_version=r["client_version"],
        client_truth=r["client_truth"],
        target_version=r["target_version"],
        target_truth=r["target_truth"],
        valid_from=vf,
    )


# ── GET /clients/{client_id}/truth/targets ────────────────────────────────────

@router.get(
    "/clients/{client_id}/truth/targets",
    summary="Target Truth — current version enriched with period audit",
    response_model=TargetTruthReadOut,
)
def get_target_truth(
    client_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)],
) -> TargetTruthReadOut:
    slug = _resolve_slug(client_id)
    if not slug:
        raise HTTPException(404, f"truth not found for client {client_id!r}")
    try:
        row = (
            _get_db().table("core_client_truth")
            .select("client_id, target_version, target_truth, valid_from, write_meta")
            .eq("client_id", slug)
            .order("valid_from", desc=True)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("get_target_truth: DB error for %s: %s", client_id, exc)
        raise HTTPException(503, "database unavailable")

    if not row.data:
        raise HTTPException(404, f"truth not found for client {client_id!r}")

    r = row.data[0]
    vf = r.get("valid_from")
    if isinstance(vf, str):
        vf = datetime.fromisoformat(vf.replace("Z", "+00:00"))

    raw_tt: dict = r.get("target_truth") or {}
    if not isinstance(raw_tt, dict):
        raw_tt = {}

    period_audit: dict[str, Optional[str]] = {
        k: (v.get("period") if isinstance(v, dict) else None)
        for k, v in raw_tt.items()
    }

    return TargetTruthReadOut(
        client_id=r["client_id"],
        target_version=r.get("target_version", 1),
        target_truth=raw_tt,
        period_audit=period_audit,
        valid_from=vf,
        write_meta=r.get("write_meta"),
    )


# ── PUT /clients/{client_id}/truth/targets ────────────────────────────────────

@router.put(
    "/clients/{client_id}/truth/targets",
    summary="Merge-patch Target Truth (append-only versioning)",
    response_model=TargetTruthWriteOut,
)
def put_target_truth(
    client_id: str,
    body: TargetTruthPatch,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)],
    idempotency_key: Annotated[Optional[str], Header(alias="idempotency-key")] = None,
) -> TargetTruthWriteOut:
    if not idempotency_key:
        raise HTTPException(422, "Idempotency-Key header is required")

    # Resolve pixel_id URL param to FK-safe client_id slug
    slug = _resolve_slug(client_id)
    if not slug:
        raise HTTPException(404, f"client not found: {client_id}")

    sb = _get_db()

    # Load current row
    try:
        res = (
            sb.table("core_client_truth")
            .select("target_version, target_truth, write_meta, client_version, client_truth, conversion_map_version")
            .eq("client_id", slug)
            .order("valid_from", desc=True)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("put_target_truth: DB error for %s: %s", client_id, exc)
        raise HTTPException(503, "database unavailable")

    current_row = res.data[0] if res.data else None
    prev_version: int = (current_row.get("target_version") or 0) if current_row else 0
    existing_tt: dict = {}
    carry_client_version: int = current_row.get("client_version", 1) if current_row else 1
    carry_client_truth: dict = (current_row.get("client_truth") or {}) if current_row else {}
    carry_conversion_map_version: int = current_row.get("conversion_map_version", 1) if current_row else 1
    if current_row:
        raw = current_row.get("target_truth") or {}
        existing_tt = raw if isinstance(raw, dict) else {}

    # Idempotency check — scan recent rows for matching idempotency_key
    try:
        idem_res = (
            sb.table("core_client_truth")
            .select("target_version, target_truth, write_meta, valid_from")
            .eq("client_id", slug)
            .order("valid_from", desc=True)
            .limit(10)
            .execute()
        )
        for irow in (idem_res.data or []):
            wm = irow.get("write_meta") or {}
            if isinstance(wm, dict) and wm.get("idempotency_key") == idempotency_key:
                idem_tt: dict = irow.get("target_truth") or {}
                idem_vf = irow.get("valid_from")
                if isinstance(idem_vf, str):
                    idem_vf = datetime.fromisoformat(idem_vf.replace("Z", "+00:00"))
                return TargetTruthWriteOut(
                    client_id=client_id,
                    target_version=irow.get("target_version", 1),
                    target_truth=idem_tt,
                    previous_version=prev_version,
                    keys_set=list(body.targets.keys()),
                    keys_removed=list(body.remove_keys),
                    actor=body.actor,
                    reason=body.reason,
                    provenance=body.provenance,
                    valid_from=idem_vf,
                    idempotent_replay=True,
                )
    except Exception as exc:
        logger.warning("put_target_truth: idempotency scan failed for %s: %s", client_id, exc)

    # Merge: apply targets on top of existing, then remove
    new_tt: dict = dict(existing_tt)
    for k, entry in body.targets.items():
        new_tt[k] = entry.model_dump(exclude_none=True)
    for k in body.remove_keys:
        new_tt.pop(k, None)

    new_version = prev_version + 1
    now = datetime.now(timezone.utc)
    write_meta = {
        "actor":            body.actor,
        "provenance":       body.provenance,
        "reason":           body.reason,
        "written_at":       now.isoformat(),
        "idempotency_key":  idempotency_key,
    }

    try:
        insert_res = sb.table("core_client_truth").insert({
            "client_id":                slug,
            "target_version":           new_version,
            "target_truth":             new_tt,
            "write_meta":               write_meta,
            "valid_from":               now.isoformat(),
            "client_version":           carry_client_version,
            "client_truth":             carry_client_truth,
            "conversion_map_version":   carry_conversion_map_version,
        }).execute()
    except Exception as exc:
        logger.error("put_target_truth: insert failed for %s: %s", client_id, exc)
        raise HTTPException(503, "database write failed")

    inserted = insert_res.data[0] if insert_res.data else {}
    inserted_vf = inserted.get("valid_from", now.isoformat())
    if isinstance(inserted_vf, str):
        inserted_vf = datetime.fromisoformat(inserted_vf.replace("Z", "+00:00"))

    logger.info(
        "put_target_truth: %s version %d→%d keys_set=%s keys_removed=%s actor=%s",
        client_id, prev_version, new_version,
        list(body.targets.keys()), list(body.remove_keys), body.actor,
    )

    return TargetTruthWriteOut(
        client_id=client_id,
        target_version=new_version,
        target_truth=new_tt,
        previous_version=prev_version,
        keys_set=list(body.targets.keys()),
        keys_removed=list(body.remove_keys),
        actor=body.actor,
        reason=body.reason,
        provenance=body.provenance,
        valid_from=inserted_vf,
        idempotent_replay=False,
    )


# ── Data Health helpers ───────────────────────────────────────────────────────

# Freshness thresholds per source (reused from DQG defaults)
_FRESHNESS_HOURS_HEALTH: dict[str, int] = {
    "shopify":    24,
    "meta_ads":   48,
    "google_ads": 48,
    "ga4":        72,
}

# RUNNING jobs stuck after this many minutes
_STUCK_RUNNING_MINUTES = 120
# QUEUED jobs stuck after this many minutes
_STUCK_QUEUED_MINUTES = 240


def _collection_status(source_state: str) -> str:
    if source_state in ("READY", "PARTIAL"):
        return "OK"
    if source_state == "NO_DATA":
        return "NO_DATA"
    if source_state == "STALE":
        return "STALE"
    if source_state in ("NOT_CONTRACTED", "NOT_APPLICABLE"):
        return "NOT_APPLICABLE"
    return "ERROR"


def _freshness_status(source_system: str, last_data_at_str: Optional[str], now: datetime) -> str:
    if not last_data_at_str:
        return "UNKNOWN"
    threshold_h = _FRESHNESS_HOURS_HEALTH.get(source_system, 48)
    try:
        dt = datetime.fromisoformat(last_data_at_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_h = (now - dt).total_seconds() / 3600
        return "FRESH" if age_h <= threshold_h else "STALE"
    except ValueError:
        return "UNKNOWN"


def _reconciliation_status(reconciliation_state: Optional[str]) -> str:
    if reconciliation_state is None:
        return "UNKNOWN"
    return "OK" if reconciliation_state == "OK" else "DEGRADED"


def _parse_dt_safe(v: Optional[str]) -> Optional[datetime]:
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


# ── GET /clients/{client_id}/health ──────────────────────────────────────────

@router.get(
    "/clients/{client_id}/health",
    summary="Data Health by domain with source_state and derived statuses",
    response_model=DataHealthOut,
)
def get_client_health(
    client_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)],
) -> DataHealthOut:
    now  = datetime.now(timezone.utc)
    slug = _resolve_slug(client_id) or client_id
    try:
        sources = (
            _get_db().table("core_data_sources")
            .select(
                "source_key, source_system, semantic_domain, source_state, "
                "last_attempt_at, last_data_at, last_validated_at, "
                "last_reconciled_at, reconciliation_state, last_error"
            )
            .eq("client_id", slug)
            .execute()
        )
    except Exception as exc:
        logger.error("get_client_health: DB error for %s: %s", client_id, exc)
        raise HTTPException(503, "database unavailable")

    if not sources.data:
        raise HTTPException(404, f"no sources found for client {client_id!r}")

    entries: list[DataHealthEntry] = []
    for s in sources.data:
        sys = s.get("source_system") or ""
        state_str = s.get("source_state") or "ERROR"
        recon_state = s.get("reconciliation_state")
        checked_at = _parse_dt_safe(s.get("last_validated_at")) or now

        entries.append(DataHealthEntry(
            domain=_source_to_domain(sys),
            source_key=s.get("source_key"),
            source_system=sys,
            semantic_domain=s.get("semantic_domain"),
            source_state=SourceState(state_str),
            collection_status=_collection_status(state_str),
            freshness_status=_freshness_status(sys, s.get("last_data_at"), now),
            reconciliation_status=_reconciliation_status(recon_state),
            last_attempt_at=_parse_dt_safe(s.get("last_attempt_at")),
            last_data_at=_parse_dt_safe(s.get("last_data_at")),
            last_validated_at=_parse_dt_safe(s.get("last_validated_at")),
            last_reconciled_at=_parse_dt_safe(s.get("last_reconciled_at")),
            reconciliation_state=recon_state,
            reason=s.get("last_error"),
            checked_at=checked_at,
        ))

    return DataHealthOut(client_id=client_id, health=entries, checked_at=now)


# ── GET /clients/{client_id}/pipeline-health ─────────────────────────────────

@router.get(
    "/clients/{client_id}/pipeline-health",
    summary="Last collection, certification, alert evaluation, notion sync and report",
    response_model=PipelineHealthOut,
)
def get_pipeline_health(
    client_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)],
) -> PipelineHealthOut:
    now  = datetime.now(timezone.utc)
    slug = _resolve_slug(client_id) or client_id
    try:
        sources_res = (
            _get_db().table("core_data_sources")
            .select(
                "source_key, source_system, semantic_domain, source_state, "
                "last_attempt_at, last_data_at, last_validated_at, "
                "last_reconciled_at, reconciliation_state, last_error"
            )
            .eq("client_id", slug)
            .execute()
        )
        snap = (
            _get_db().table("core_metric_snapshots")
            .select("computed_at, view")
            .eq("client_id", slug)
            .order("computed_at", desc=True)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("get_pipeline_health: DB error for %s: %s", client_id, exc)
        raise HTTPException(503, "database unavailable")

    def _parse_dt(v: Optional[str]) -> Optional[datetime]:
        if not v:
            return None
        return datetime.fromisoformat(v.replace("Z", "+00:00"))

    last_collection: dict[str, Optional[datetime]] = {}
    certification:   dict[str, Optional[str]]      = {}
    source_details:  list[DataSourceDetail]        = []

    for s in (sources_res.data or []):
        domain = _source_to_domain(s["source_system"])
        last_collection[domain] = _parse_dt(s.get("last_data_at"))
        recon = s.get("reconciliation_state")
        if recon == "OK" and s["source_state"] == "READY":
            certification[domain] = CertificationStatus.PROVISIONAL.value
        else:
            certification[domain] = None

        source_details.append(DataSourceDetail(
            source_key=s.get("source_key") or s["source_system"],
            source_system=s["source_system"],
            semantic_domain=s.get("semantic_domain"),
            source_state=SourceState(s["source_state"]),
            last_attempt_at=_parse_dt(s.get("last_attempt_at")),
            last_data_at=_parse_dt(s.get("last_data_at")),
            last_validated_at=_parse_dt(s.get("last_validated_at")),
            last_reconciled_at=_parse_dt(s.get("last_reconciled_at")),
            reconciliation_state=s.get("reconciliation_state"),
            last_error=s.get("last_error"),
        ))

    last_snap_at: Optional[datetime] = None
    if snap.data:
        last_snap_at = _parse_dt(snap.data[0].get("computed_at"))

    return PipelineHealthOut(
        client_id=client_id,
        last_collection=last_collection,
        certification=certification,
        sources=source_details,
        last_report_at=last_snap_at,
        checked_at=now,
    )


# ── GET /clients/{client_id}/metrics ─────────────────────────────────────────

def _load_latest_client_truth(slug: str) -> dict:
    """Load latest `client_truth` JSONB for `slug` (returns {} on absence/error)."""
    try:
        res = (
            _get_db().table("core_client_truth")
            .select("client_truth")
            .eq("client_id", slug)
            .order("valid_from", desc=True)
            .limit(1)
            .execute()
        )
        if res.data and isinstance(res.data[0].get("client_truth"), dict):
            return res.data[0]["client_truth"]
    except Exception as exc:
        logger.debug("_load_latest_client_truth(%s): %s", slug, exc)
    return {}


def _sum_reconciliation_v1_revenue(client_uuid: Optional[str], start: date, end: date) -> Optional[float]:
    """Sum `core_daily_reconciliation.legacy_revenue_v1` across `[start, end]` as fallback for pre-v1 snapshots."""
    if not client_uuid:
        return None
    try:
        rows = (
            _get_db().table("core_daily_reconciliation")
            .select("legacy_revenue_v1")
            .eq("client_id", client_uuid)
            .eq("channel_scope", "online")
            .gte("date", start.isoformat())
            .lte("date", end.isoformat())
            .execute()
        ).data or []
        vals = [float(r["legacy_revenue_v1"]) for r in rows if r.get("legacy_revenue_v1") is not None]
        if vals:
            return round(sum(vals), 2)
    except Exception:
        pass
    return None


@router.get(
    "/clients/{client_id}/metrics",
    summary="Metric contract — live or certified view",
    response_model=MetricContract,
)
def get_metrics(
    client_id: str,
    period: Optional[str] = Query(None, description="YYYY-MM-DD:YYYY-MM-DD"),
    grain: Optional[str] = Query("day"),
    view: Optional[str] = Query("live", pattern="^(live|certified)$"),
    audience: str = Query("agency", pattern="^(agency|portal)$"),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> MetricContract:
    view_str = view or "live"
    period_start, period_end = _parse_period(period)

    # Load client metadata
    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")

    bm_str  = client_meta.get("business_model") or "ecommerce"
    tz_str  = client_meta.get("timezone") or "America/Sao_Paulo"
    cur_str = client_meta.get("currency") or "BRL"
    slug    = client_meta.get("client_id") or client_id

    explicit_period = bool(period and period.strip())
    snap_cols = (
        "id, period_start, period_end, metrics, health, "
        "client_truth_version, target_truth_version, conversion_map_version, "
        "computed_at, view"
    )

    try:
        snap = (
            _get_db().table("core_metric_snapshots")
            .select(snap_cols)
            .eq("client_id", slug)
            .eq("period_start", period_start.isoformat())
            .eq("period_end", period_end.isoformat())
            .eq("view", view_str)
            .order("computed_at", desc=True)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("get_metrics: DB error for %s: %s", client_id, exc)
        raise HTTPException(503, "database unavailable")

    row: Optional[dict] = snap.data[0] if snap.data else None

    if row is None:
        if explicit_period:
            # Strict period contract (PRD §5.1 / AGENTS.md §5):
            # When an explicit period has no single exact snapshot, resolve ONLY that exact
            # window via 1d snapshot aggregation or read-only on-demand collection (<= 95d).
            # NEVER silently substitute a 7d/30d/different-window snapshot.
            from ...core.custom_period_metrics import resolve_custom_period_metrics

            resolved_custom = resolve_custom_period_metrics(
                _get_db(), slug, period_start, period_end, view_str
            )
            if resolved_custom is not None:
                row = {
                    **resolved_custom,
                    "period_start": period_start.isoformat(),
                    "period_end": period_end.isoformat(),
                }
            else:
                return MetricContract(
                    client_id=client_id,
                    business_model=BusinessModel(bm_str),
                    timezone=tz_str,
                    currency=cur_str,
                    period=Period(start=period_start, end=period_end),
                    view=view_str,  # type: ignore[arg-type]
                    truth_versions=TruthVersions(client=1, target=1, conversion_map=1),
                    metrics=[],
                    health={},
                )
        else:
            # No explicit period requested — fall back to most recent snapshot for this client
            # and report that snapshot's actual period_start / period_end.
            try:
                snap = (
                    _get_db().table("core_metric_snapshots")
                    .select(snap_cols)
                    .eq("client_id", slug)
                    .eq("view", view_str)
                    .order("computed_at", desc=True)
                    .limit(1)
                    .execute()
                )
            except Exception as exc:
                logger.error("get_metrics: fallback DB error for %s: %s", client_id, exc)
                raise HTTPException(503, "database unavailable")

            if not snap.data:
                return MetricContract(
                    client_id=client_id,
                    business_model=BusinessModel(bm_str),
                    timezone=tz_str,
                    currency=cur_str,
                    period=Period(start=period_start, end=period_end),
                    view=view_str,  # type: ignore[arg-type]
                    truth_versions=TruthVersions(client=1, target=1, conversion_map=1),
                    metrics=[],
                    health={},
                )
            row = snap.data[0]

    raw_metrics: list[dict] = row.get("metrics") or []
    raw_health:  dict       = row.get("health")  or {}

    snap_start = period_start
    snap_end = period_end
    try:
        if row.get("period_start"):
            snap_start = date.fromisoformat(str(row["period_start"])[:10])
        if row.get("period_end"):
            snap_end = date.fromisoformat(str(row["period_end"])[:10])
    except ValueError:
        pass

    if audience == "portal":
        from ...core.daily_reconciliation import (
            apply_portal_revenue_audience_filter,
            is_portal_revenue_v2_data_health_enabled,
        )
        client_truth = _load_latest_client_truth(slug)
        portal_v2_on = is_portal_revenue_v2_data_health_enabled(client_truth)
        if not portal_v2_on:
            has_v1_in_snap = any(
                isinstance(m, dict) and m.get("metric_key") == "revenue_business_v1" and m.get("value") is not None
                for m in raw_metrics
            )
            v1_fb = None if has_v1_in_snap else _sum_reconciliation_v1_revenue(
                client_meta.get("id"), snap_start, snap_end
            )
            raw_metrics = apply_portal_revenue_audience_filter(
                raw_metrics,
                audience="portal",
                portal_flag_enabled=False,
                v1_fallback=v1_fb,
            )

    metrics = [
        MetricValue(
            metric_key=m["metric_key"],
            value=m.get("value"),
            unit=m.get("unit"),
            currency=m.get("currency"),
            value_status=ValueStatus(m.get("value_status", "UNKNOWN")),
            reason_code=m.get("reason_code"),
            certification_status=CertificationStatus(m["certification_status"]) if m.get("certification_status") else None,
            snapshot_ids=m.get("snapshot_ids", []),
            target=m.get("target"),
            target_status=TargetStatus(m["target_status"]) if m.get("target_status") else None,
            domain=m.get("domain"),
        )
        for m in raw_metrics
    ]

    health_out = {k: SourceState(v) for k, v in raw_health.items() if v}

    return MetricContract(
        client_id=client_id,
        business_model=BusinessModel(bm_str),
        timezone=tz_str,
        currency=cur_str,
        period=Period(start=snap_start, end=snap_end),
        view=view_str,  # type: ignore[arg-type]
        truth_versions=TruthVersions(
            client=row.get("client_truth_version", 1),
            target=row.get("target_truth_version", 1),
            conversion_map=row.get("conversion_map_version", 1),
        ),
        metrics=metrics,
        health=health_out,
    )


# ── GET /clients/{client_id}/data-health & PATCH /portal-flags ───────────────

@router.get(
    "/clients/{client_id}/data-health",
    summary="Data Health + Receita v2 (agency view; portal gated by per-client flag)",
)
def get_client_data_health(
    client_id: str,
    days: int = Query(30, ge=1, le=90),
    channel_scope: str = Query("online", pattern="^(online|pos|all)$"),
    audience: str = Query("agency", pattern="^(agency|portal)$"),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> dict:
    from ...core.daily_reconciliation import (
        is_portal_revenue_v2_data_health_enabled,
        load_client_data_health_view,
    )

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")

    slug = client_meta.get("client_id") or client_id
    client_truth = _load_latest_client_truth(slug)
    portal_flag = is_portal_revenue_v2_data_health_enabled(client_truth)

    if audience == "portal" and not portal_flag:
        raise HTTPException(403, "data_health_portal_disabled")

    return load_client_data_health_view(
        client_uuid=str(client_meta["id"]),
        client_id=slug,
        days=days,
        channel_scope=channel_scope,
        portal_flag_enabled=portal_flag,
        sb=_get_db(),
    )


@router.patch(
    "/clients/{client_id}/portal-flags",
    summary="Toggle per-client portal rollout flags (agency admin only)",
)
def update_client_portal_flags(
    client_id: str,
    payload: dict,
    _auth: Annotated[AuthContext, Depends(SCOPE_ADMIN_ONLY)] = None,
) -> dict:
    from ...core.daily_reconciliation import PORTAL_REVENUE_V2_DATA_HEALTH_FLAG

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")

    if PORTAL_REVENUE_V2_DATA_HEALTH_FLAG not in payload or not isinstance(
        payload[PORTAL_REVENUE_V2_DATA_HEALTH_FLAG], bool
    ):
        raise HTTPException(
            422,
            f"boolean field {PORTAL_REVENUE_V2_DATA_HEALTH_FLAG!r} is required",
        )

    slug = client_meta.get("client_id") or client_id
    new_val = bool(payload[PORTAL_REVENUE_V2_DATA_HEALTH_FLAG])
    db = _get_db()
    latest_res = (
        db.table("core_client_truth")
        .select("client_version, client_truth, target_version, target_truth, conversion_map_version")
        .eq("client_id", slug)
        .order("valid_from", desc=True)
        .limit(1)
        .execute()
    )
    latest = latest_res.data[0] if latest_res.data else {}
    updated_truth = dict(latest.get("client_truth") or {})
    updated_truth[PORTAL_REVENUE_V2_DATA_HEALTH_FLAG] = new_val
    next_version = int(latest.get("client_version") or 0) + 1
    db.table("core_client_truth").insert({
        "client_id": slug,
        "client_version": next_version,
        "client_truth": updated_truth,
        "target_version": int(latest.get("target_version") or 1),
        "target_truth": latest.get("target_truth") or {},
        "conversion_map_version": int(latest.get("conversion_map_version") or 1),
        "write_meta": {
            "source": "portal_flags_patch",
            "flag": PORTAL_REVENUE_V2_DATA_HEALTH_FLAG,
            "value": new_val,
        },
    }).execute()

    return {
        "client_id": slug,
        "client_version": next_version,
        PORTAL_REVENUE_V2_DATA_HEALTH_FLAG: new_val,
    }


@router.get(
    "/clients/{client_id}/revenue-variance",
    summary="Shapley revenue variance decomposition (S x CR x AOV) — agency-only",
)
def get_client_revenue_variance(
    client_id: str,
    days: int = Query(7, ge=1, le=60),
    compare_mode: str = Query("previous_period", pattern="^(previous_period|pre_event|yoy)$"),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> dict:
    if _auth and _auth.scope == "client_viewer":
        raise HTTPException(403, "revenue_variance_agency_only")

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")

    from ...core.revenue_variance import diagnose_client_revenue_variance

    slug = client_meta.get("client_id") or client_id
    return diagnose_client_revenue_variance(
        client_uuid=str(client_meta["id"]),
        client_id=slug,
        days=days,
        compare_mode=compare_mode,
        sb=_get_db(),
    )


@router.get(
    "/clients/{client_id}/command-center",
    summary="Internal Command Center per client (flag-gated, agency-only)",
)
def get_client_command_center(
    client_id: str,
    days: int = Query(30, ge=1, le=90),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> dict:
    if _auth and _auth.scope == "client_viewer":
        raise HTTPException(403, "command_center_agency_only")

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")

    from ...core.command_center import is_command_center_enabled, load_command_center_view

    slug = client_meta.get("client_id") or client_id
    client_truth = _load_latest_client_truth(slug)
    if not is_command_center_enabled(client_truth):
        raise HTTPException(403, "command_center_disabled")

    return load_command_center_view(
        client_uuid=str(client_meta["id"]),
        client_id=slug,
        days=days,
        client_truth=client_truth,
        sb=_get_db(),
    )


@router.get(
    "/clients/{client_id}/economics",
    summary="Client minimum economics (avg margin % and break-even ROAS) — agency-only",
)
def get_client_economics_endpoint(
    client_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> dict:
    if _auth and _auth.scope == "client_viewer":
        raise HTTPException(403, "economics_agency_only")

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")

    from ...core.economics import get_client_economics

    slug = client_meta.get("client_id") or client_id
    return {
        "client_id": slug,
        **get_client_economics(_load_latest_client_truth(slug)),
    }


@router.put(
    "/clients/{client_id}/economics",
    summary="Update client average margin (%) and break-even ROAS — agency-only",
)
def put_client_economics_endpoint(
    client_id: str,
    payload: dict,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> dict:
    if _auth and _auth.scope == "client_viewer":
        raise HTTPException(403, "economics_agency_only")

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")

    from ...core.economics import save_client_economics

    slug = client_meta.get("client_id") or client_id
    if "avg_margin_pct" not in payload:
        raise HTTPException(422, "avg_margin_pct field is required (float or null)")
    try:
        return save_client_economics(
            slug,
            payload["avg_margin_pct"],
            actor=_auth.subject if _auth else None,
            sb=_get_db(),
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get(
    "/clients/{client_id}/new-vs-returning",
    summary="New vs. Returning Customers cohort (email_hash, Receita v2, 30/60/90d) — agency-only",
)
def get_client_new_vs_returning_endpoint(
    client_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> dict:
    if _auth and _auth.scope == "client_viewer":
        raise HTTPException(403, "new_vs_returning_agency_only")

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")

    from ...core.cohort_new_vs_returning import load_client_new_vs_returning

    return load_client_new_vs_returning(
        client_uuid=str(client_meta["id"]),
        client_id=client_meta.get("client_id") or client_id,
        client_timezone=str(client_meta.get("timezone") or "America/Sao_Paulo"),
        sb=_get_db(),
    )


@router.post(
    "/clients/{client_id}/grouped-tasks/{group_key}/complete",
    summary="Mark a grouped Command Center task as completed with date for 14d/30d measurement",
)
def post_complete_grouped_task(
    client_id: str,
    group_key: str,
    payload: dict,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> dict:
    if _auth and _auth.scope == "client_viewer":
        raise HTTPException(403, "command_center_agency_only")

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")

    from ...core.command_center import is_command_center_enabled, mark_grouped_task_completed

    slug = client_meta.get("client_id") or client_id
    if not is_command_center_enabled(_load_latest_client_truth(slug)):
        raise HTTPException(403, "command_center_disabled")

    completed_date = str(payload.get("completed_date") or "").strip()
    if not completed_date:
        raise HTTPException(422, "completed_date is required (YYYY-MM-DD)")
    try:
        return mark_grouped_task_completed(
            client_uuid=str(client_meta["id"]),
            group_key=group_key,
            completed_date_iso=completed_date,
            completed_by=_auth.subject if _auth else None,
            item_keys=payload.get("item_keys") if isinstance(payload.get("item_keys"), list) else [],
            notes=payload.get("notes"),
            sb=_get_db(),
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.patch(
    "/clients/{client_id}/action-queue/{action_key:path}",
    summary="Update state of an internal_action_queue item (agency-only)",
)
def patch_client_action_queue_item(
    client_id: str,
    action_key: str,
    payload: dict,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> dict:
    if _auth and _auth.scope == "client_viewer":
        raise HTTPException(403, "command_center_agency_only")

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")

    from ...core.command_center import is_command_center_enabled, update_action_queue_state

    slug = client_meta.get("client_id") or client_id
    client_truth = _load_latest_client_truth(slug)
    if not is_command_center_enabled(client_truth):
        raise HTTPException(403, "command_center_disabled")

    state = str(payload.get("state") or "").strip().upper()
    try:
        return update_action_queue_state(
            client_uuid=str(client_meta["id"]),
            action_key=action_key,
            state=state,
            sb=_get_db(),
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.patch(
    "/clients/{client_id}/internal-flags",
    summary="Toggle per-client internal feature flags (agency admin only)",
)
def update_client_internal_flags(
    client_id: str,
    payload: dict,
    _auth: Annotated[AuthContext, Depends(SCOPE_ADMIN_ONLY)] = None,
) -> dict:
    from ...core.command_center import COMMAND_CENTER_FLAG

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")

    if COMMAND_CENTER_FLAG not in payload or not isinstance(payload[COMMAND_CENTER_FLAG], bool):
        raise HTTPException(422, f"boolean field {COMMAND_CENTER_FLAG!r} is required")

    slug = client_meta.get("client_id") or client_id
    new_val = bool(payload[COMMAND_CENTER_FLAG])
    db = _get_db()
    latest_res = (
        db.table("core_client_truth")
        .select("client_version, client_truth, target_version, target_truth, conversion_map_version")
        .eq("client_id", slug)
        .order("valid_from", desc=True)
        .limit(1)
        .execute()
    )
    latest = latest_res.data[0] if latest_res.data else {}
    updated_truth = dict(latest.get("client_truth") or {})
    updated_truth[COMMAND_CENTER_FLAG] = new_val
    next_version = int(latest.get("client_version") or 0) + 1
    db.table("core_client_truth").insert({
        "client_id": slug,
        "client_version": next_version,
        "client_truth": updated_truth,
        "target_version": int(latest.get("target_version") or 1),
        "target_truth": latest.get("target_truth") or {},
        "conversion_map_version": int(latest.get("conversion_map_version") or 1),
        "write_meta": {
            "source": "internal_flags_patch",
            "flag": COMMAND_CENTER_FLAG,
            "value": new_val,
        },
    }).execute()

    return {
        "client_id": slug,
        "client_version": next_version,
        COMMAND_CENTER_FLAG: new_val,
    }


# ── GET /clients/{client_id}/entity-performance ──────────────────────────────

@router.get(
    "/clients/{client_id}/entity-performance",
    summary="Campaign-level performance rows (P3 — Wave 1)",
    response_model=EntityPerformanceOut,
)
def get_entity_performance(
    client_id: str,
    period_start: str = Query(..., description="YYYY-MM-DD"),
    period_end: str   = Query(..., description="YYYY-MM-DD"),
    platform: Optional[str] = Query(None, description="meta | google"),
    level: str = Query("campaign", pattern="^campaign$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> EntityPerformanceOut:
    try:
        ps = date.fromisoformat(period_start)
        pe = date.fromisoformat(period_end)
    except ValueError:
        raise HTTPException(422, "period_start and period_end must be YYYY-MM-DD")

    try:
        client_meta = _load_client_meta(client_id)
        if not client_meta:
            raise HTTPException(404, f"client not found: {client_id!r}")

        client_uuid = client_meta.get("id") or client_id

        count_q = (
            _get_db().table("ad_campaigns")
            .select("id", count="exact")
            .eq("client_id", client_uuid)
            .gte("date", ps.isoformat())
            .lte("date", pe.isoformat())
            .is_("ad_id", "null")
        )
        if platform:
            count_q = count_q.eq("platform", platform.lower())
        count_res = count_q.execute()
        total = count_res.count or 0

        offset = (page - 1) * page_size
        rows_q = (
            _get_db().table("ad_campaigns")
            .select(
                "platform, campaign_id, campaign_name, date, "
                "spend, impressions, clicks, conversions, revenue, "
                "roas, cpa, ctr, cpc, cpm"
            )
            .eq("client_id", client_uuid)
            .gte("date", ps.isoformat())
            .lte("date", pe.isoformat())
            .is_("ad_id", "null")
            .order("spend", desc=True)
            .range(offset, offset + page_size - 1)
        )
        if platform:
            rows_q = rows_q.eq("platform", platform.lower())
        rows_res = rows_q.execute()
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("get_entity_performance: DB error for %s: %s", client_id, exc)
        raise HTTPException(503, "database unavailable")

    perf_rows = [
        CampaignPerformanceRow(
            platform=r["platform"],
            campaign_id=r["campaign_id"],
            campaign_name=r.get("campaign_name"),
            date=date.fromisoformat(str(r["date"])),
            spend=float(r["spend"]) if r.get("spend") is not None else None,
            impressions=r.get("impressions"),
            clicks=r.get("clicks"),
            conversions=r.get("conversions"),
            revenue=float(r["revenue"]) if r.get("revenue") is not None else None,
            roas=float(r["roas"]) if r.get("roas") is not None else None,
            cpa=float(r["cpa"]) if r.get("cpa") is not None else None,
            ctr=float(r["ctr"]) if r.get("ctr") is not None else None,
            cpc=float(r["cpc"]) if r.get("cpc") is not None else None,
            cpm=float(r["cpm"]) if r.get("cpm") is not None else None,
        )
        for r in (rows_res.data or [])
    ]

    return EntityPerformanceOut(
        client_id=client_id,
        level="campaign",
        period=Period(start=ps, end=pe),
        platform=platform.lower() if platform else None,
        total_rows=total,
        page=page,
        page_size=page_size,
        rows=perf_rows,
    )


# ── GET /clients/{client_id}/changes ─────────────────────────────────────────

_ACTIVE_STATES_INLINE  = {"ativo", "ativa", "ativo em aprendizado", "active", "exibição iniciada"}
_INACTIVE_STATES_INLINE = {"pausado", "inativo", "desativado", "paused", "inactive", "disabled"}


def _derive_change_type(row: dict, current: ChangeType) -> ChangeType:
    """Promote OTHER rows from PLATFORM_DETECTED to a meaningful ChangeType."""
    if current != ChangeType.OTHER:
        return current
    entity = row.get("entity_type", "")
    before = row.get("before_state") or {}
    after  = row.get("after_state")  or {}
    before_val = before.get("value") if isinstance(before, dict) else None
    after_val  = after.get("value")  if isinstance(after, dict)  else None

    if entity == "CAMPAIGN_GROUP":
        if isinstance(after_val, dict) and after_val.get("type") == "payment_amount":
            return ChangeType.BUDGET
        if isinstance(after_val, str):
            al = after_val.lower()
            if al in _ACTIVE_STATES_INLINE or al in _INACTIVE_STATES_INLINE:
                return ChangeType.ADSET_STATUS_CHANGE

    elif entity == "CAMPAIGN":
        if before_val is None and isinstance(after_val, dict) and "name" in after_val:
            return ChangeType.CAMPAIGN_LAUNCH
        if isinstance(after_val, str):
            al = after_val.lower()
            if al in _ACTIVE_STATES_INLINE:
                return ChangeType.CAMPAIGN_LAUNCH
            if al in _INACTIVE_STATES_INLINE:
                return ChangeType.CAMPAIGN_PAUSE

    elif entity == "ADGROUP":
        if isinstance(after_val, str):
            return ChangeType.AD_STATUS_CHANGE

    return current


def _change_row_to_out(row: dict) -> ChangeOut:
    try:
        change_type = ChangeType(row.get("change_type", "OTHER"))
    except ValueError:
        change_type = ChangeType.OTHER
    change_type = _derive_change_type(row, change_type)
    try:
        source = ChangeLogSource(row.get("source", "HUMAN"))
    except ValueError:
        source = ChangeLogSource.HUMAN
    try:
        confidence = ChangeConfidence(row.get("confidence", "CONFIRMED"))
    except ValueError:
        confidence = ChangeConfidence.CONFIRMED
    match_status = None
    if row.get("match_status"):
        try:
            match_status = MatchStatus(row["match_status"])
        except ValueError:
            pass
    risk_level = None
    if row.get("risk_level"):
        try:
            risk_level = Level(row["risk_level"])
        except ValueError:
            pass
    outcome_status = None
    if row.get("outcome_status"):
        try:
            outcome_status = OutcomeStatus(row["outcome_status"])
        except ValueError:
            pass
    return ChangeOut(
        client_id=str(row.get("client_id", "")),
        occurred_at=_parse_ts_utc(row.get("occurred_at")) or datetime.now(timezone.utc),
        channel=row.get("channel", ""),
        platform_account_id=row.get("platform_account_id", ""),
        entity_type=row.get("entity_type", ""),
        entity_name_at_time=row.get("entity_name_at_time", ""),
        change_type=change_type,
        before=row.get("before_state"),
        after=row.get("after_state"),
        reason=row.get("reason"),
        source=source,
        reported_by=row.get("reported_by"),
        confidence=confidence,
        linked_action_id=str(row["linked_action_id"]) if row.get("linked_action_id") else None,
        campaign_id=row.get("campaign_id"),
        adset_or_adgroup_id=row.get("adset_or_adgroup_id"),
        ad_id=row.get("ad_id"),
        id=str(row["id"]),
        external_change_id=row.get("external_change_id"),
        match_status=match_status,
        matched_change_id=str(row["matched_change_id"]) if row.get("matched_change_id") else None,
        created_at=_parse_ts_utc(row.get("created_at")) or datetime.now(timezone.utc),
        # v2 fields
        entity_id=row.get("entity_id"),
        description=row.get("description"),
        requested_by=row.get("requested_by"),
        approved_by=row.get("approved_by"),
        executed_by=row.get("executed_by"),
        recommendation_id=str(row["recommendation_id"]) if row.get("recommendation_id") else None,
        task_id=str(row["task_id"]) if row.get("task_id") else None,
        report_id=str(row["report_id"]) if row.get("report_id") else None,
        detected_at=_parse_ts_utc(row.get("detected_at")),
        expected_impact=row.get("expected_impact"),
        risk_level=risk_level,
        outcome_status=outcome_status,
        outcome_summary=row.get("outcome_summary"),
        updated_at=_parse_ts_utc(row.get("updated_at")),
    )


@router.get(
    "/clients/{client_id}/changes",
    summary="Change log for a client",
    response_model=list[ChangeOut],
)
def get_changes(
    client_id: str,
    since: Optional[str] = Query(None, description="ISO-8601 filter: occurred_at >="),
    until: Optional[str] = Query(None, description="ISO-8601 filter: occurred_at <="),
    platform: Optional[str] = Query(None, description="Filter by channel/platform (e.g. meta, google)"),
    entity_type: Optional[str] = Query(None, description="Filter by entity_type (e.g. CAMPAIGN, ADSET)"),
    change_type: Optional[str] = Query(None, description="Filter by ChangeType enum value"),
    source: Optional[str] = Query(None, description="Filter by ChangeLogSource enum value"),
    task_id: Optional[str] = Query(None, description="Filter by linked task_id (UUID)"),
    recommendation_id: Optional[str] = Query(None, description="Filter by linked recommendation_id (UUID)"),
    limit: int = Query(100, ge=1, le=500, description="Max records to return"),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[ChangeOut]:
    slug = _resolve_slug(client_id) or client_id
    db   = _get_db()
    try:
        q = (
            db.table("core_change_log")
            .select("*")
            .eq("client_id", slug)
            .order("occurred_at", desc=True)
            .limit(limit)
        )
        if since:
            q = q.gte("occurred_at", since)
        if until:
            q = q.lte("occurred_at", until)
        if platform:
            q = q.eq("channel", platform)
        if entity_type:
            q = q.eq("entity_type", entity_type.upper())
        if change_type:
            q = q.eq("change_type", change_type.upper())
        if source:
            q = q.eq("source", source.upper())
        if task_id:
            q = q.eq("task_id", task_id)
        if recommendation_id:
            q = q.eq("recommendation_id", recommendation_id)
        res = q.execute()
    except Exception as exc:
        logger.error("get_changes: DB error for %s: %s", client_id, exc)
        raise HTTPException(503, "database error")
    return [_change_row_to_out(r) for r in (res.data or [])]


# ── GET /clients/{client_id}/change-digests ───────────────────────────────────

@router.get(
    "/clients/{client_id}/change-digests",
    summary="Latest stored change digests per platform for a client",
)
def get_change_digests(
    client_id: str,
    platform: Optional[str] = Query(None, description="Filter by platform (meta, google, …)"),
    limit: int = Query(10, ge=1, le=50, description="Max records to return"),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[dict]:
    slug = _resolve_slug(client_id) or client_id
    db   = _get_db()
    try:
        q = (
            db.table("core_change_digests")
            .select(
                "id, client_id, platform, period_start, period_end, "
                "engine_version, generated_at, total_raw_count, relevant_count, "
                "noise_count, changes, summary, limitations, updated_at"
            )
            .eq("client_id", slug)
            .order("period_end", desc=True)
            .limit(limit)
        )
        if platform:
            q = q.eq("platform", platform.lower())
        res = q.execute()
    except Exception as exc:
        logger.error("get_change_digests: DB error for %s: %s", client_id, exc)
        raise HTTPException(503, "database error")
    return res.data or []


@router.post(
    "/clients/{client_id}/changes/manual",
    summary="Register a manual change (human-created, agency admin)",
    response_model=ChangeOut,
    status_code=201,
)
def create_manual_change(
    client_id: str,
    body: ManualChangeCreate,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> ChangeOut:
    slug = _resolve_slug(client_id) or client_id
    client = _load_client_meta(client_id)
    if not client:
        raise HTTPException(404, f"client not found: {client_id!r}")
    db = _get_db()

    # Idempotency fingerprint: prevents accidental duplicate submissions.
    change_type_val = body.change_type if isinstance(body.change_type, str) else body.change_type.value
    fp_raw = ":".join([
        slug,
        body.channel.lower(),
        (body.entity_name or "").strip(),
        change_type_val,
        body.occurred_at.isoformat()[:16],  # minute-level granularity
        (body.description or "").strip(),
    ])
    fingerprint = hashlib.sha256(fp_raw.encode("utf-8")).hexdigest()

    try:
        existing = (
            db.table("core_change_log")
            .select("id")
            .eq("client_id", slug)
            .eq("external_change_id", fingerprint)
            .maybe_single()
            .execute()
        )
        if existing and existing.data:
            raise HTTPException(409, "DUPLICATE_MANUAL_CHANGE")
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("create_manual_change: fingerprint check failed %s: %s", client_id, exc)

    # Normalize before/after: plain strings become {"value": str} for classifier compatibility.
    def _normalize_state(v):
        if v is None:
            return None
        if isinstance(v, str) and v.strip():
            return {"value": v.strip()}
        return v

    try:
        ins = db.table("core_change_log").insert({
            "client_id":           slug,
            "occurred_at":         body.occurred_at.isoformat(),
            "channel":             body.channel.lower(),
            "platform_account_id": "manual",
            "entity_type":         (body.entity_type or "OTHER").upper(),
            "entity_name_at_time": body.entity_name,
            "entity_id":           body.entity_id,
            "change_type":         change_type_val,
            "before_state":        _normalize_state(body.before),
            "after_state":         _normalize_state(body.after),
            "reason":              body.reason,
            "description":         body.description,
            "reported_by":         body.reported_by,
            "source":              "MANUAL",
            "confidence":          "CONFIRMED",
            "external_change_id":  fingerprint,
            "recommendation_id":   body.recommendation_id,
            "task_id":             body.task_id,
            "matched_change_id":   body.linked_provider_change_id,
            "match_status":        "MANUAL_LINK" if body.linked_provider_change_id else None,
        }).execute()
    except Exception as exc:
        logger.error("create_manual_change: insert failed for %s: %s", client_id, exc)
        raise HTTPException(503, "database error")
    row = ins.data[0] if (ins and ins.data) else None
    if not row:
        raise HTTPException(503, "insert returned no data")
    return _change_row_to_out(row)


@router.post(
    "/optimizations/ingest-text",
    summary="Parse and register a manual optimization from natural-language text",
    response_model=OptimizationIngestTextOut,
    status_code=201,
)
async def ingest_optimization_text(
    body: OptimizationIngestTextIn,
    response: Response,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> OptimizationIngestTextOut:
    import asyncio
    from ...core.manual_optimizations import (
        ClientResolutionError,
        EmptyOptimizationTextError,
        ingest_manual_optimization_text,
    )

    db = _get_db()
    effective_key = body.idempotency_key or idempotency_key
    effective_reporter = (
        (body.reported_by or "").strip()
        or (_auth.subject if (_auth and _auth.subject) else None)
        or (_auth.scope if _auth else None)
        or "agency_admin"
    )

    try:
        result = await asyncio.to_thread(
            ingest_manual_optimization_text,
            db,
            body.text,
            client_hint=body.client_hint,
            reported_by=effective_reporter,
            occurred_at=body.occurred_at,
            idempotency_key=effective_key,
            use_llm=body.use_llm,
        )
    except (ClientResolutionError, EmptyOptimizationTextError) as exc:
        raise HTTPException(422, str(exc))
    except Exception as exc:
        logger.error("ingest_optimization_text: persistence failed: %s", exc)
        raise HTTPException(503, "database error")

    if result.deduplicated:
        response.status_code = 200

    return OptimizationIngestTextOut(
        id=result.id,
        client_id=result.client_id,
        client_name=result.client_name,
        channel=result.channel,
        channel_label=result.channel_label,
        change_type=ChangeType(result.change_type),
        entity_type=result.entity_type,
        entity_name=result.entity_name,
        description=result.description,
        reason=result.reason,
        reported_by=result.reported_by,
        occurred_at=result.occurred_at,
        source=result.source,
        parser_mode=result.parser_mode,
        deduplicated=result.deduplicated,
        summary_text=result.summary_text,
    )


@router.get(
    "/clients/{client_id}/media-changes/{change_id}",
    summary="Single media change log entry",
    response_model=ChangeOut,
)
def get_change(
    client_id: str,
    change_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> ChangeOut:
    if not _is_valid_uuid(change_id):
        raise HTTPException(404, "change not found")
    slug = _resolve_slug(client_id) or client_id
    db = _get_db()
    try:
        res = (
            db.table("core_change_log")
            .select("*")
            .eq("client_id", slug)
            .eq("id", change_id)
            .maybe_single()
            .execute()
        )
    except Exception as exc:
        logger.error("get_change: DB error for %s/%s: %s", client_id, change_id, exc)
        raise HTTPException(503, "database error")
    row = res.data if res else None
    if isinstance(row, list):
        row = row[0] if row else None
    if not row:
        raise HTTPException(404, "change not found")
    return _change_row_to_out(row)


# ── GET /clients/{client_id}/recommendations ─────────────────────────────────

@router.get(
    "/clients/{client_id}/recommendations",
    summary="Recommendations and their current status",
    response_model=list[RecommendationOut],
)
def get_recommendations(
    client_id: str,
    status: Optional[str] = Query(None, description="PROPOSED | ACCEPTED | REJECTED | DEFERRED | EXECUTED"),
    limit: int = Query(50, ge=1, le=200),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[RecommendationOut]:
    client = _load_client_meta(client_id)
    if not client:
        raise HTTPException(404, f"client not found: {client_id!r}")
    db = _get_db()
    try:
        q = (
            db.table("core_recommendations")
            .select("*")
            .eq("client_id", client["id"])
            .order("created_at", desc=True)
            .limit(limit)
        )
        if status:
            q = q.eq("status", status.upper())
        rows = q.execute().data or []
    except Exception as exc:
        logger.error("get_recommendations: DB error %s: %s", client_id, exc)
        raise HTTPException(503, "database error")
    slug_map = {str(client["id"]): client["client_id"]} if client.get("client_id") else {}
    return [_recommendation_row_to_out(r, slug_map) for r in rows]


# ── GET /clients/{client_id}/report-contracts ─────────────────────────────────
# CCR-013: compatibility adapter — reads from legacy agency_report_contracts.
# Invariants:
#   - provenance_status="REAL" only when backed by a row in agency_report_contracts
#   - empty list = honest absence (no fabrication)
#   - report_type DB (lowercase) ↔ enum (UPPERCASE) mapping here
#   - schema_version "1.1" = Agency API envelope; legacy contract schema_version
#     preserved inside contract["legacy_schema_version"]
#   - Hermes must not access the DB directly; this endpoint is the only boundary

def _parse_ts_utc(s: object) -> Optional[datetime]:
    """Parse Supabase-returned timestamptz string to UTC-aware datetime."""
    if not s:
        return None
    try:
        normalized = str(s).replace(" ", "T")
        if normalized.endswith("+00"):
            normalized += ":00"
        if "+" not in normalized and not normalized.endswith("Z"):
            normalized += "+00:00"
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def _load_truth_versions(client_id: str) -> TruthVersions:
    """Best-effort: fetch latest truth versions from core_client_truth."""
    slug = _resolve_slug(client_id) or client_id
    try:
        row = (
            _get_db()
            .table("core_client_truth")
            .select("client_version, target_version, conversion_map_version")
            .eq("client_id", slug)
            .order("valid_from", desc=True)
            .limit(1)
            .execute()
        )
        if row.data:
            d = row.data[0]
            return TruthVersions(
                client=int(d.get("client_version") or 1),
                target=int(d.get("target_version") or 1),
                conversion_map=int(d.get("conversion_map_version") or 1),
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("CCR-013: truth versions unavailable for %s: %s", client_id, exc)
    return _STUB_VERSIONS


@router.get(
    "/clients/{client_id}/report-contracts",
    summary="Report contracts from legacy agency_report_contracts (CCR-013 compatibility adapter)",
    response_model=list[CoreReportContractOut],
)
def get_report_contracts(
    client_id: str,
    report_type: Optional[str] = Query(None, pattern="^(WEEKLY|MONTHLY)$"),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[CoreReportContractOut]:
    slug = _resolve_slug(client_id) or client_id
    try:
        q = (
            _get_db()
            .table("agency_report_contracts")
            .select(
                "id, client_slug, report_type, "
                "period_start, period_end, "
                "comparison_period_start, comparison_period_end, "
                "schema_version, source_run_id, generated_at, contract"
            )
            .eq("client_slug", slug)
            .order("period_end", desc=True)
            .limit(20)
        )
        if report_type:
            # DB stores lowercase; API query param is UPPERCASE
            q = q.eq("report_type", report_type.lower())
        rows = q.execute()
    except Exception as exc:
        logger.error("CCR-013 get_report_contracts: DB error for %s: %s", client_id, exc)
        raise HTTPException(503, "database unavailable")

    if not rows.data:
        return []  # honest absence — no fabrication, no stub

    truth_versions = _load_truth_versions(client_id)
    today = datetime.now(timezone.utc).date()
    results: list[CoreReportContractOut] = []

    for row in rows.data:
        # Map report_type: DB lowercase → enum UPPERCASE
        try:
            rt = ReportType((row.get("report_type") or "weekly").upper())
        except ValueError:
            rt = ReportType.WEEKLY

        p_start = date.fromisoformat(str(row["period_start"]))
        p_end   = date.fromisoformat(str(row["period_end"]))
        gen_at  = _parse_ts_utc(row.get("generated_at")) or _STUB_NOW

        # period_closed_at: set when the period has ended
        closed_at: Optional[datetime] = gen_at if p_end < today else None

        # Contract body: pass legacy JSONB through; preserve schema lineage
        contract_body: dict = dict(row.get("contract") or {})
        contract_body["legacy_schema_version"] = row.get("schema_version", "")
        if row.get("comparison_period_start"):
            contract_body["comparison_period"] = {
                "start": str(row["comparison_period_start"]),
                "end":   str(row.get("comparison_period_end") or ""),
            }

        results.append(
            CoreReportContractOut(
                report_contract_id=str(row["id"]),
                client_id=client_id,
                report_type=rt,
                period=Period(start=p_start, end=p_end),
                contract=contract_body,
                truth_versions=truth_versions,
                period_closed_at=closed_at,
                certification_coverage=None,
                generated_at=gen_at,
                supersedes_id=None,
                provenance_status="REAL",
            )
        )

    return results


# ── GET /clients/{client_id}/reports ─────────────────────────────────────────

_VALID_TRANSITIONS: dict[NarrativeStatus, set[NarrativeStatus]] = {
    NarrativeStatus.DRAFT:            {NarrativeStatus.READY_FOR_REVIEW},
    NarrativeStatus.READY_FOR_REVIEW: {NarrativeStatus.APPROVED, NarrativeStatus.DRAFT},
    NarrativeStatus.APPROVED:         {NarrativeStatus.PUBLISHED, NarrativeStatus.DRAFT},
    NarrativeStatus.PUBLISHED:        set(),
    NarrativeStatus.SUPERSEDED:       set(),
}


def _narrative_row_to_out(
    row: dict,
    contract: dict | None = None,
    truth_versions: "TruthVersions | None" = None,
) -> ReportNarrativeOut:
    raw_status = row.get("status", "DRAFT")
    try:
        status = NarrativeStatus(raw_status)
    except ValueError:
        status = NarrativeStatus.DRAFT

    period_start = None
    period_end = None
    report_type = None
    if contract:
        try:
            period_start = date.fromisoformat(str(contract["period_start"])) if contract.get("period_start") else None
            period_end   = date.fromisoformat(str(contract["period_end"])) if contract.get("period_end") else None
        except (ValueError, KeyError):
            pass
        try:
            report_type = ReportType((contract.get("report_type") or "weekly").upper())
        except ValueError:
            pass

    contract_jsonb: dict = {}
    if contract and isinstance(contract.get("contract"), dict):
        contract_jsonb = contract["contract"]

    return ReportNarrativeOut(
        id=str(row["id"]),
        report_contract_id=str(row["report_contract_id"]),
        blocks=row.get("blocks") or [],
        visibility_scope=row.get("visibility_scope", "AGENCY_ONLY"),
        status=status,
        approved_by=row.get("approved_by"),
        approved_at=_parse_ts_utc(row.get("approved_at")),
        published_at=_parse_ts_utc(row.get("published_at")),
        created_at=_parse_ts_utc(row.get("created_at")) or datetime.now(timezone.utc),
        client_id=contract.get("client_slug") if contract else None,
        report_type=report_type,
        period_start=period_start,
        period_end=period_end,
        truth_versions=truth_versions,
        executed_actions=contract_jsonb.get("executed_actions") or [],
        open_recommendations=contract_jsonb.get("open_recommendations") or [],
    )


@router.get(
    "/clients/{client_id}/reports",
    summary="Report narratives; client_viewer sees only PUBLISHED",
    response_model=list[ReportNarrativeOut],
)
def get_reports(
    client_id: str,
    status: Optional[str] = Query(None, description="Filter by lifecycle status"),
    report_type: Optional[str] = Query(None, pattern="^(WEEKLY|MONTHLY)$"),
    _auth: Annotated[AuthContext, Depends(SCOPE_ANY_AUTH)] = None,
) -> list[ReportNarrativeOut]:
    slug = _resolve_slug(client_id) or client_id
    if _auth and _auth.scope == "client_viewer":
        allowed = _auth.client_ids or []
        meta = _load_client_meta(client_id)
        if (
            client_id not in allowed
            and slug not in allowed
            and (not meta or meta.get("pixel_id") not in allowed)
        ):
            raise HTTPException(403, detail="not authorised for this client")
    db   = _get_db()
    try:
        # Step 1: contracts for this client (include contract JSONB for actions/recommendations)
        cq = (
            db.table("agency_report_contracts")
            .select("id, client_slug, report_type, period_start, period_end, contract")
            .eq("client_slug", slug)
        )
        if report_type:
            cq = cq.eq("report_type", report_type.lower())
        contracts_res = cq.execute()
    except Exception as exc:
        logger.error("get_reports: contracts DB error for %s: %s", client_id, exc)
        raise HTTPException(503, "database error")

    if not contracts_res.data:
        return []

    contract_ids = [str(r["id"]) for r in contracts_res.data]
    contract_meta = {str(r["id"]): r for r in contracts_res.data}

    try:
        nq = (
            db.table("core_report_narratives")
            .select("*")
            .in_("report_contract_id", contract_ids)
            .order("created_at", desc=True)
        )
        # client_viewer sees only PUBLISHED; agency_admin sees all or filtered
        if _auth and _auth.scope == "client_viewer":
            nq = nq.eq("status", "PUBLISHED")
        elif status:
            nq = nq.eq("status", status.upper())
        narratives_res = nq.execute()
    except Exception as exc:
        logger.error("get_reports: narratives DB error for %s: %s", client_id, exc)
        raise HTTPException(503, "database error")

    truth_versions = _load_truth_versions(client_id)
    return [
        _narrative_row_to_out(r, contract_meta.get(str(r["report_contract_id"])), truth_versions)
        for r in (narratives_res.data or [])
    ]


@router.get(
    "/report-narratives/{narrative_id}",
    summary="Single report narrative by ID",
    response_model=ReportNarrativeOut,
)
def get_report_narrative(
    narrative_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_ANY_AUTH)] = None,
) -> ReportNarrativeOut:
    if not _is_valid_uuid(narrative_id):
        raise HTTPException(404, f"narrative not found: {narrative_id!r}")
    db = _get_db()
    try:
        res = (
            db.table("core_report_narratives")
            .select("*")
            .eq("id", narrative_id)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("get_report_narrative: DB error %s: %s", narrative_id, exc)
        raise HTTPException(503, "database error")
    row = res.data[0] if (res and res.data) else None
    if not row:
        raise HTTPException(404, f"narrative not found: {narrative_id!r}")

    if _auth and _auth.scope == "client_viewer" and row.get("status") != "PUBLISHED":
        raise HTTPException(404, "narrative not found")

    # Fetch contract context
    contract: dict | None = None
    try:
        cr = (
            db.table("agency_report_contracts")
            .select("id, client_slug, report_type, period_start, period_end")
            .eq("id", str(row["report_contract_id"]))
            .limit(1)
            .execute()
        )
        contract = cr.data[0] if (cr and cr.data) else None
    except Exception:
        pass

    if _auth and _auth.scope == "client_viewer":
        allowed = _auth.client_ids or []
        contract_slug = contract.get("client_slug") if contract else None
        meta = _load_client_meta(contract_slug) if contract_slug else None
        if (
            not contract_slug
            or (
                contract_slug not in allowed
                and (not meta or meta.get("pixel_id") not in allowed)
            )
        ):
            raise HTTPException(403, detail="not authorised for this narrative")

    truth_versions = _load_truth_versions(contract["client_slug"]) if contract else None
    return _narrative_row_to_out(row, contract, truth_versions)


# ── Alert helpers ─────────────────────────────────────────────────────────────

from ...core.alert_evaluator import CORE_ALERT_TYPES as _OP_ALERT_TYPES  # noqa: E402
from ...core.budget_pacing_evaluator import BUDGET_ALERT_TYPES as _BUDGET_ALERT_TYPES  # noqa: E402
from ...core.target_pacing_evaluator import TARGET_ALERT_TYPES as _TARGET_ALERT_TYPES  # noqa: E402
from ...core.performance_alert_evaluator import PERF_ALERT_TYPES as _PERF_ALERT_TYPES  # noqa: E402
_CORE_ALERT_TYPES = _OP_ALERT_TYPES | _BUDGET_ALERT_TYPES | _TARGET_ALERT_TYPES | _PERF_ALERT_TYPES


def _alert_row_to_out(row: dict, slug_map: dict[str, str] | None = None) -> AlertOut:
    """Convert an `alerts` table row to AlertOut."""
    data = row.get("data") or {}
    client_uuid = row.get("client_id")
    client_slug: Optional[str] = None
    if slug_map and client_uuid:
        client_slug = slug_map.get(str(client_uuid))
    elif client_uuid:
        client_slug = str(client_uuid)

    raw_status = row.get("status", "OPEN").upper()
    try:
        status = AlertStatus(raw_status)
    except ValueError:
        status = AlertStatus.OPEN

    resolved_raw = row.get("resolved_at")
    resolved_at: Optional[datetime] = None
    if resolved_raw:
        try:
            resolved_at = datetime.fromisoformat(str(resolved_raw).replace("Z", "+00:00"))
        except ValueError:
            pass

    created_raw = row.get("created_at")
    if created_raw:
        try:
            detected_at = datetime.fromisoformat(str(created_raw).replace("Z", "+00:00"))
        except ValueError:
            detected_at = datetime.now(timezone.utc)
    else:
        detected_at = datetime.now(timezone.utc)

    return AlertOut(
        id=str(row.get("id", "")),
        client_id=client_slug,
        alert_type=row.get("type", "UNKNOWN"),
        severity=row.get("severity", "HIGH"),
        status=status,
        platform=data.get("platform"),
        title=row.get("title", ""),
        message=row.get("message", ""),
        dedup_key=row.get("fingerprint", ""),
        source_key=data.get("source_key"),
        job_id=data.get("job_id"),
        evidence=data,
        occurrence_count=row.get("occurrence_count", 1) or 1,
        detected_at=detected_at,
        resolved_at=resolved_at,
    )


def _fetch_slug_map(rows: list[dict]) -> dict[str, str]:
    """Batch-resolve client UUIDs → slug strings."""
    uuids = {str(r["client_id"]) for r in rows if r.get("client_id")}
    if not uuids:
        return {}
    try:
        res = (
            _get_db().table("clients")
            .select("id, client_id")
            .in_("id", list(uuids))
            .execute()
        )
        return {str(r["id"]): r["client_id"] for r in (res.data or [])}
    except Exception:
        return {}


def _diagnosis_row_to_out(row: dict, slug_map: dict[str, str] | None = None) -> DiagnosisOut:
    """Convert a core_diagnoses row to DiagnosisOut."""
    client_uuid = row.get("client_id")
    client_slug: Optional[str] = None
    if slug_map and client_uuid:
        client_slug = slug_map.get(str(client_uuid))
    elif client_uuid:
        client_slug = str(client_uuid)  # fallback: caller should provide slug_map
    return DiagnosisOut(
        id=str(row["id"]),
        alert_id=str(row["alert_id"]),
        client_id=client_slug,
        status=row.get("status", "DRAFT"),
        summary=row.get("summary", ""),
        root_cause_hypotheses=row.get("root_cause_hypotheses") or [],
        evidence=row.get("evidence") or {},
        confidence=row.get("confidence"),
        limitations=row.get("limitations"),
        fingerprint=row.get("fingerprint"),
        created_at=row["created_at"],
        created_by=row.get("created_by", "hermes"),
    )


def _recommendation_row_to_out(row: dict, slug_map: dict[str, str] | None = None) -> RecommendationOut:
    """Convert a core_recommendations row to RecommendationOut."""
    client_uuid = row.get("client_id")
    client_slug: Optional[str] = None
    if slug_map and client_uuid:
        client_slug = slug_map.get(str(client_uuid))
    elif client_uuid:
        client_slug = str(client_uuid)  # fallback: caller should provide slug_map
    return RecommendationOut(
        id=str(row["id"]),
        diagnosis_id=str(row["diagnosis_id"]),
        alert_id=str(row["alert_id"]),
        client_id=client_slug,
        title=row.get("title", ""),
        action=row.get("action", ""),
        rationale=row.get("rationale", ""),
        priority=row.get("priority", "MEDIUM"),
        risk=row.get("risk"),
        expected_impact=row.get("expected_impact"),
        requires_human_approval=row.get("requires_human_approval", True),
        status=row.get("status", "PROPOSED"),
        fingerprint=row.get("fingerprint"),
        created_at=row["created_at"],
        created_by=row.get("created_by", "hermes"),
    )


def _is_valid_uuid(value: str) -> bool:
    try:
        _uuid_mod.UUID(value)
        return True
    except ValueError:
        return False


# ── GET /clients/{client_id}/alerts ───────────────────────────────────────────

@router.get(
    "/clients/{client_id}/alerts",
    summary="Core operational alerts for a specific client",
    response_model=list[AlertOut],
)
def get_client_alerts(
    client_id: str,
    status: Optional[str] = Query("open", description="OPEN | ACKNOWLEDGED | RESOLVED"),
    limit: int = Query(50, ge=1, le=200),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[AlertOut]:
    client = _load_client_meta(client_id)
    if not client:
        raise HTTPException(404, f"client not found: {client_id!r}")

    status_filter = (status or "OPEN").upper()
    db = _get_db()
    try:
        q = (
            db.table("alerts")
            .select("*")
            .eq("client_id", client["id"])
            .in_("type", list(_CORE_ALERT_TYPES))
            .order("created_at", desc=True)
            .limit(limit)
        )
        if status_filter in ("OPEN", "ACKNOWLEDGED", "RESOLVED"):
            q = q.eq("status", status_filter)
        rows = q.execute().data or []
    except Exception as exc:
        logger.error("agency_api: client alerts query failed %s: %s", client_id, exc)
        raise HTTPException(503, "database error")

    slug_map = {str(client["id"]): client["client_id"]}
    return [_alert_row_to_out(r, slug_map) for r in rows]


# ── GET /alerts ───────────────────────────────────────────────────────────────

@router.get(
    "/alerts",
    summary="Core operational alerts — all clients or filtered",
    response_model=list[AlertOut],
)
def list_alerts(
    status: Optional[str] = Query(
        "open",
        description="Alert status filter: OPEN | ACKNOWLEDGED | RESOLVED",
    ),
    client_id: Optional[str] = Query(None, description="Filter by client slug"),
    limit: int = Query(50, ge=1, le=200),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[AlertOut]:
    db = _get_db()
    status_filter = (status or "OPEN").upper()

    try:
        q = (
            db.table("alerts")
            .select("*")
            .in_("type", list(_CORE_ALERT_TYPES))
            .order("created_at", desc=True)
            .limit(limit)
        )
        if status_filter in ("OPEN", "ACKNOWLEDGED", "RESOLVED"):
            q = q.eq("status", status_filter)

        if client_id:
            meta = _load_client_meta(client_id)
            if meta:
                q = q.eq("client_id", meta["id"])
            else:
                return []

        rows = q.execute().data or []
    except Exception as exc:
        logger.error("agency_api: list_alerts failed: %s", exc)
        raise HTTPException(503, "database error")

    slug_map = _fetch_slug_map(rows)
    return [_alert_row_to_out(r, slug_map) for r in rows]


# ── GET /alerts/{alert_id} ────────────────────────────────────────────────────

@router.get(
    "/alerts/{alert_id}",
    summary="Single alert by ID",
    response_model=AlertOut,
)
def get_alert_by_id(
    alert_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> AlertOut:
    db = _get_db()
    try:
        res = (
            db.table("alerts")
            .select("*")
            .eq("id", alert_id)
            .in_("type", list(_CORE_ALERT_TYPES))
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("agency_api: get_alert_by_id failed %s: %s", alert_id, exc)
        raise HTTPException(503, "database error")

    row = res.data[0] if (res and res.data) else None
    if not row:
        raise HTTPException(404, f"alert not found: {alert_id!r}")

    slug_map = _fetch_slug_map([row])
    return _alert_row_to_out(row, slug_map)


# ── GET /alerts/{alert_id}/context ───────────────────────────────────────────

@router.get(
    "/alerts/{alert_id}/context",
    summary="Full context package for a single alert (for Hermes diagnosis)",
    response_model=AlertContext,
)
def get_alert_context(
    alert_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> AlertContext:
    db = _get_db()
    try:
        res = (
            db.table("alerts")
            .select("*")
            .eq("id", alert_id)
            .in_("type", list(_CORE_ALERT_TYPES))
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("agency_api: alert context query failed %s: %s", alert_id, exc)
        raise HTTPException(503, "database error")

    row = res.data[0] if (res and res.data) else None
    if not row:
        raise HTTPException(404, f"alert not found: {alert_id!r}")

    # resolve slug
    client_uuid = row.get("client_id")
    slug_map: dict[str, str] = {}
    if client_uuid:
        try:
            cr = db.table("clients").select("id, client_id").eq("id", client_uuid).limit(1).execute()
            if cr and cr.data:
                slug_map[str(cr.data[0]["id"])] = cr.data[0]["client_id"]
        except Exception:
            pass

    alert_out = _alert_row_to_out(row, slug_map)
    data = row.get("data") or {}

    recent_jobs: list[dict] = []
    if data.get("job_id"):
        try:
            jr = (
                db.table("core_job_runs")
                .select("*")
                .eq("id", data["job_id"])
                .limit(1)
                .execute()
            )
            if jr and jr.data:
                recent_jobs = [_job_row_to_out(jr.data[0]).model_dump(mode="json")]
        except Exception:
            pass
    elif client_uuid and slug_map.get(str(client_uuid)):
        client_slug = slug_map[str(client_uuid)]
        try:
            cutoff = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
            jr = (
                db.table("core_job_runs")
                .select("*")
                .like("run_key", f"core_pipeline:{client_slug}:%")
                .gte("started_at", cutoff)
                .order("started_at", desc=True)
                .limit(3)
                .execute()
            )
            recent_jobs = [_job_row_to_out(r).model_dump(mode="json") for r in (jr.data or [])]
        except Exception:
            pass

    return AlertContext(
        alert=alert_out,
        metrics=[],
        recent_jobs=recent_jobs,
        evidence=data,
    )


# ── GET /dashboard ───────────────────────────────────────────────────────────

@router.get(
    "/dashboard",
    summary="Agency dashboard — per-client aggregates via get_agency_dashboard RPC",
    response_model=list[dict],
)
def get_agency_dashboard_summary(
    agency_id: str = Query(..., description="Agency UUID"),
    days: int = Query(30, ge=1, le=90),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[dict]:
    try:
        res = _get_db().rpc("get_agency_dashboard", {
            "p_agency_id": agency_id,
            "p_days": days,
        }).execute()
        return res.data or []
    except Exception as exc:
        logger.error("get_agency_dashboard_summary: RPC error: %s", exc)
        raise HTTPException(503, "database unavailable")


# ── GET /alert-rule-suggestions ───────────────────────────────────────────────

# CCR-014: no alert rule suggestions yet → honest empty list.
@router.get(
    "/alert-rule-suggestions",
    summary="Alert rule recalibration suggestions pending review",
    response_model=list[AlertRuleSuggestionOut],
)
def list_alert_rule_suggestions(
    status: Optional[str] = Query("PENDING"),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[AlertRuleSuggestionOut]:
    return []


# ── GET /system/health ────────────────────────────────────────────────────────

@router.get(
    "/system/health",
    summary="API, database, scheduler, queues and stuck jobs",
    response_model=SystemHealthOut,
)
def system_health(
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> SystemHealthOut:
    from ...core.scheduler_registry import get_job_runs, get_scheduler

    now = datetime.now(timezone.utc)
    db = _get_db()

    # ── 1. DB connectivity ────────────────────────────────────────────────────
    db_status = ServiceStatus.UP
    try:
        db.table("core_job_runs").select("id").limit(1).execute()
    except Exception as exc:
        logger.error("system_health: DB probe failed: %s", exc)
        db_status = ServiceStatus.DOWN

    # ── 2. Scheduler status + scheduled jobs ─────────────────────────────────
    sch = get_scheduler()
    job_runs_cache = get_job_runs()
    scheduler_status = ServiceStatus.UP if (sch and sch.running) else ServiceStatus.DOWN

    scheduled_jobs: list[SchedulerJobStatus] = []
    if sch:
        for j in sch.get_jobs():
            cache = job_runs_cache.get(j.id, {})
            scheduled_jobs.append(SchedulerJobStatus(
                job_id=j.id,
                trigger=str(j.trigger),
                next_run_time=getattr(j, "next_run_time", None),
                last_run_status=cache.get("last_status"),
                last_run_at=cache.get("last_run"),
            ))

    # ── 3. Job metrics from core_job_runs ─────────────────────────────────────
    running_jobs = 0
    queued_jobs = 0
    failed_jobs_last_24h = 0
    stuck_jobs: list[JobOut] = []
    last_successful_pipeline_run: Optional[datetime] = None
    last_pipeline_error: Optional[str] = None

    if db_status == ServiceStatus.UP:
        try:
            # RUNNING and QUEUED (for stuck detection — no time filter; these should be rare)
            active_res = (
                db.table("core_job_runs")
                .select("*")
                .in_("status", ["RUNNING", "QUEUED"])
                .order("started_at", desc=True)
                .execute()
            )
            for r in (active_res.data or []):
                st = r.get("status", "")
                started_at_str = r.get("started_at")

                if st == "RUNNING":
                    running_jobs += 1
                    threshold_min = _STUCK_RUNNING_MINUTES
                elif st == "QUEUED":
                    queued_jobs += 1
                    threshold_min = _STUCK_QUEUED_MINUTES
                else:
                    continue

                if started_at_str:
                    started = _parse_dt_safe(str(started_at_str))
                    if started:
                        if started.tzinfo is None:
                            started = started.replace(tzinfo=timezone.utc)
                        age_min = (now - started).total_seconds() / 60
                        if age_min > threshold_min:
                            stuck_jobs.append(_job_row_to_out(r))

            # FAILED in last 24h
            cutoff_24h = (now - timedelta(hours=24)).isoformat()
            failed_res = (
                db.table("core_job_runs")
                .select("id")
                .eq("status", "FAILED")
                .gte("started_at", cutoff_24h)
                .execute()
            )
            failed_jobs_last_24h = len(failed_res.data or [])

            # Last successful core_pipeline run
            ok_res = (
                db.table("core_job_runs")
                .select("finished_at")
                .eq("job_type", "core_pipeline")
                .eq("status", "SUCCEEDED")
                .order("finished_at", desc=True)
                .limit(1)
                .execute()
            )
            if ok_res.data:
                last_successful_pipeline_run = _parse_dt_safe(ok_res.data[0].get("finished_at"))

            # Last core_pipeline error
            err_res = (
                db.table("core_job_runs")
                .select("error")
                .eq("job_type", "core_pipeline")
                .eq("status", "FAILED")
                .order("finished_at", desc=True)
                .limit(1)
                .execute()
            )
            if err_res.data:
                last_pipeline_error = err_res.data[0].get("error")

        except Exception as exc:
            logger.error("system_health: job metrics query failed: %s", exc)

    # ── 4. Overall status ─────────────────────────────────────────────────────
    if db_status == ServiceStatus.DOWN or scheduler_status == ServiceStatus.DOWN:
        overall_status = ServiceStatus.DOWN
    elif stuck_jobs or failed_jobs_last_24h > 0:
        overall_status = ServiceStatus.DEGRADED
    else:
        overall_status = ServiceStatus.UP

    return SystemHealthOut(
        overall_status=overall_status,
        api="UP",
        database=db_status,
        scheduler=scheduler_status,
        scheduled_jobs=scheduled_jobs,
        workers=[],  # APScheduler is the worker; no separate worker processes
        running_jobs=running_jobs,
        queued_jobs=queued_jobs,
        failed_jobs_last_24h=failed_jobs_last_24h,
        stuck_jobs=stuck_jobs,
        dead_jobs=stuck_jobs,  # backward compat alias
        last_successful_pipeline_run=last_successful_pipeline_run,
        last_pipeline_error=last_pipeline_error,
        checked_at=now,
    )


# ── GET /system/notifications-config ─────────────────────────────────────────

@router.get(
    "/system/notifications-config",
    summary="Telegram env var presence/length — never exposes secret values",
    response_model=NotificationsConfigOut,
)
def system_notifications_config(
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> NotificationsConfigOut:
    import os
    from ...config import settings

    bot_token = settings.TELEGRAM_BOT_TOKEN or ""
    chat_id   = settings.TELEGRAM_CHAT_ID or ""
    opt_chat  = settings.TELEGRAM_OPTIMIZATIONS_CHAT_ID or ""

    return NotificationsConfigOut(
        railway_service=os.environ.get("RAILWAY_SERVICE_NAME") or os.environ.get("RAILWAY_SERVICE_ID"),
        telegram_bot_token=EnvVarStatus(present=bool(bot_token), length=len(bot_token)),
        telegram_chat_id=EnvVarStatus(present=bool(chat_id), length=len(chat_id)),
        telegram_optimizations_chat_id=EnvVarStatus(present=bool(opt_chat), length=len(opt_chat)),
        checked_at=datetime.now(timezone.utc),
    )


# ── Jobs helpers ──────────────────────────────────────────────────────────────

def _job_row_to_out(row: dict) -> JobOut:
    def _dt(v) -> Optional[datetime]:
        if v is None:
            return None
        if isinstance(v, datetime):
            return v
        try:
            return datetime.fromisoformat(str(v))
        except ValueError:
            return None

    return JobOut(
        id=str(row["id"]),
        job_type=row.get("job_type") or "core_pipeline",
        run_key=row.get("run_key") or "",
        status=JobStatus(row.get("status", "RUNNING")),
        attempt=row.get("attempt") or 1,
        next_retry_at=_dt(row.get("next_retry_at")),
        started_at=_dt(row.get("started_at")),
        finished_at=_dt(row.get("finished_at")),
        error=row.get("error"),
        replay_of=str(row["replay_of"]) if row.get("replay_of") else None,
    )


# ── GET /jobs ─────────────────────────────────────────────────────────────────

@router.get(
    "/jobs",
    summary="List recent job executions",
    response_model=list[JobOut],
)
def list_jobs(
    status: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    _auth: Annotated[AuthContext, Depends(SCOPE_ADMIN_ONLY)] = None,
) -> list[JobOut]:
    try:
        q = _get_db().table("core_job_runs").select("*").order("started_at", desc=True).limit(limit)
        if status:
            q = q.eq("status", status.upper())
        rows = q.execute().data or []
    except Exception as exc:
        logger.error("list_jobs: DB error: %s", exc)
        raise HTTPException(503, detail="database unavailable")
    return [_job_row_to_out(r) for r in rows]


# ── GET /jobs/{job_id} ────────────────────────────────────────────────────────

@router.get(
    "/jobs/{job_id}",
    summary="Single job execution detail",
    response_model=JobOut,
)
def get_job(
    job_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_ADMIN_ONLY)] = None,
) -> JobOut:
    try:
        res = _get_db().table("core_job_runs").select("*").eq("id", job_id).limit(1).execute()
        row = res.data[0] if (res and res.data) else None
    except Exception as exc:
        logger.error("get_job: DB error: %s", exc)
        raise HTTPException(503, detail="database unavailable")
    if not row:
        raise HTTPException(404, detail=f"job not found: {job_id!r}")
    return _job_row_to_out(row)


# ── Intel chain: GET endpoints (real DB reads) ────────────────────────────────

@router.get(
    "/alerts/{alert_id}/diagnoses",
    summary="Diagnoses linked to an alert (FK: core_diagnoses.alert_id)",
    response_model=list[DiagnosisOut],
)
def get_alert_diagnoses(
    alert_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[DiagnosisOut]:
    if not _is_valid_uuid(alert_id):
        return []
    db = _get_db()
    try:
        res = (
            db.table("core_diagnoses")
            .select("*")
            .eq("alert_id", alert_id)
            .order("created_at", desc=True)
            .execute()
        )
        rows = res.data or []
        slug_map = _fetch_slug_map(rows)
        return [_diagnosis_row_to_out(r, slug_map) for r in rows]
    except Exception as exc:
        logger.error("get_alert_diagnoses: DB error %s: %s", alert_id, exc)
        raise HTTPException(503, "database error")


@router.get(
    "/diagnoses/{diagnosis_id}",
    summary="Single diagnosis by ID",
    response_model=DiagnosisOut,
)
def get_diagnosis(
    diagnosis_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> DiagnosisOut:
    if not _is_valid_uuid(diagnosis_id):
        raise HTTPException(404, f"diagnosis not found: {diagnosis_id!r}")
    db = _get_db()
    try:
        res = (
            db.table("core_diagnoses")
            .select("*")
            .eq("id", diagnosis_id)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("get_diagnosis: DB error %s: %s", diagnosis_id, exc)
        raise HTTPException(503, "database error")
    row = res.data[0] if (res and res.data) else None
    if not row:
        raise HTTPException(404, f"diagnosis not found: {diagnosis_id!r}")
    return _diagnosis_row_to_out(row, _fetch_slug_map([row]))


@router.get(
    "/diagnoses/{diagnosis_id}/recommendations",
    summary="Recommendations linked to a diagnosis (FK: core_recommendations.diagnosis_id)",
    response_model=list[RecommendationOut],
)
def get_diagnosis_recommendations(
    diagnosis_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[RecommendationOut]:
    if not _is_valid_uuid(diagnosis_id):
        return []
    db = _get_db()
    try:
        res = (
            db.table("core_recommendations")
            .select("*")
            .eq("diagnosis_id", diagnosis_id)
            .order("created_at", desc=True)
            .execute()
        )
        rows = res.data or []
        slug_map = _fetch_slug_map(rows)
        return [_recommendation_row_to_out(r, slug_map) for r in rows]
    except Exception as exc:
        logger.error("get_diagnosis_recommendations: DB error %s: %s", diagnosis_id, exc)
        raise HTTPException(503, "database error")


@router.get(
    "/recommendations/{recommendation_id}",
    summary="Single recommendation by ID",
    response_model=RecommendationOut,
)
def get_recommendation(
    recommendation_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> RecommendationOut:
    if not _is_valid_uuid(recommendation_id):
        raise HTTPException(404, f"recommendation not found: {recommendation_id!r}")
    db = _get_db()
    try:
        res = (
            db.table("core_recommendations")
            .select("*")
            .eq("id", recommendation_id)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("get_recommendation: DB error %s: %s", recommendation_id, exc)
        raise HTTPException(503, "database error")
    row = res.data[0] if (res and res.data) else None
    if not row:
        raise HTTPException(404, f"recommendation not found: {recommendation_id!r}")
    return _recommendation_row_to_out(row, _fetch_slug_map([row]))


# ── Approval orchestration helper ────────────────────────────────────────────

def _orchestrate_accepted_recommendation(
    db,
    rec_row: dict,
    actor: str,
    reason: Optional[str],
) -> dict:
    """
    Server-side orchestration triggered when a human decision=ACCEPTED lands.

    Idempotent: safe to call multiple times — returns existing task if already
    created. Non-fatal callers should catch all exceptions.

    Returns:
      {"task_id": str, "task_created": bool, "notion_sync_status": str}
    """
    recommendation_id = str(rec_row["id"])
    now_utc = datetime.now(timezone.utc)

    # 1. Idempotency: return existing task without side effects
    existing = _find_task_for_recommendation(db, recommendation_id)
    if existing:
        notion_status = "unknown"
        try:
            t = db.table("core_tasks").select("sync_state").eq("id", str(existing["id"])).limit(1).execute()
            if t and t.data:
                notion_status = t.data[0].get("sync_state", "none")
        except Exception:
            pass
        return {"task_id": str(existing["id"]), "task_created": False, "notion_sync_status": notion_status}

    # 2. Create task
    task_row = {
        "client_id":        rec_row["client_id"],
        "title":            rec_row["title"],
        "description":      _build_task_description_from_rec(rec_row),
        "status":           "OPEN",
        "priority":         _map_rec_priority_to_task(rec_row.get("priority", "MEDIUM")),
        "source_type":      "recommendation",
        "source_id":        recommendation_id,
        "visibility_scope": "AGENCY_ONLY",
        "sync_state":       "none",
        "created_at":       now_utc.isoformat(),
        "updated_at":       now_utc.isoformat(),
    }
    task_res = db.table("core_tasks").insert(task_row).execute()
    task = task_res.data[0]
    task_id = str(task["id"])

    # 3. Approval audit record (non-fatal)
    try:
        db.table("core_recommendation_approvals").insert({
            "recommendation_id": recommendation_id,
            "task_id":           task_id,
            "actor":             actor,
            "reason":            reason,
            "approved_at":       now_utc.isoformat(),
        }).execute()
    except Exception as exc:
        logger.warning("_orchestrate_accepted: approval insert failed (non-fatal) %s: %s", recommendation_id, exc)

    # 4. Notion sync (non-fatal)
    notion_sync_status = "pending"
    try:
        from ...core.notion_adapter import NotionTaskAdapter
        from ...database import get_supabase
        adapter = NotionTaskAdapter(supabase=get_supabase())
        result  = adapter.sync_task_to_notion(task_id)
        notion_sync_status = result.get("status", "error")
    except Exception as exc:
        logger.warning("_orchestrate_accepted: notion sync failed (non-fatal) %s: %s", task_id, exc)

    logger.info(
        "_orchestrate_accepted: rec=%s task=%s actor=%s notion=%s",
        recommendation_id, task_id, actor, notion_sync_status,
    )
    return {"task_id": task_id, "task_created": True, "notion_sync_status": notion_sync_status}


# ── POST /recommendations/{recommendation_id}/decision ───────────────────────
#
# Human Decision Contract — Core invariants:
#   1. Scope SCOPE_PLATFORM_WRITE: agency_admin + platform_web only.
#      hermes_service is DENIED at the auth layer — Hermes cannot approve autonomously.
#   2. Decision is always human: `actor` in body MUST be a human identifier.
#   3. DEFERRED ≠ ACCEPTED: DEFERRED does not authorise any external write or Change.
#   4. Idempotency via Idempotency-Key header: fingerprint stored in decision_fingerprint.
#   5. Audit trail: every decision writes a core_action_events row with actor + timestamp.
#   6. Terminal states (APPROVED, REJECTED, EXECUTED) block further decisions (422).
#   7. When decision=ACCEPTED: downstream orchestration (task + Notion) runs server-side.

_VALID_DECISION_SOURCES: frozenset[str] = frozenset({"PROPOSED", "DEFERRED"})

_DECISION_TO_STATUS: dict[str, str] = {
    "ACCEPTED": "APPROVED",
    "REJECTED": "REJECTED",
    "DEFERRED": "DEFERRED",
}

_DECISION_TO_EVENT: dict[str, str] = {
    "ACCEPTED": "APPROVED",
    "REJECTED": "REJECTED",
    "DEFERRED": "DEFERRED",
}


@router.post(
    "/recommendations/{recommendation_id}/decision",
    summary="Record a human decision on a recommendation (ACCEPTED / REJECTED / DEFERRED)",
    response_model=RecommendationDecisionOut,
)
def decide_recommendation(
    recommendation_id: str,
    body: RecommendationDecision,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> RecommendationDecisionOut:
    if not _is_valid_uuid(recommendation_id):
        raise HTTPException(404, f"recommendation not found: {recommendation_id!r}")
    db = _get_db()

    # Load current recommendation
    try:
        res = (
            db.table("core_recommendations")
            .select("*")
            .eq("id", recommendation_id)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("decide_recommendation: fetch failed %s: %s", recommendation_id, exc)
        raise HTTPException(503, "database error")
    row = res.data[0] if (res and res.data) else None
    if not row:
        raise HTTPException(404, f"recommendation not found: {recommendation_id!r}")

    # Idempotency: if same Idempotency-Key already stored, return current row unchanged
    fingerprint: Optional[str] = None
    if idempotency_key:
        fingerprint = f"dec:{recommendation_id}:{idempotency_key}"
        if row.get("decision_fingerprint") == fingerprint:
            base = _recommendation_row_to_out(row, _fetch_slug_map([row]))
            existing_task = _find_task_for_recommendation(db, recommendation_id)
            return RecommendationDecisionOut(
                **base.model_dump(),
                task_id=str(existing_task["id"]) if existing_task else None,
                task_created=False,
                notion_sync_status=None,
            )

    # State machine: only PROPOSED and DEFERRED accept a new decision
    current_status = row.get("status", "PROPOSED")
    if current_status not in _VALID_DECISION_SOURCES:
        raise HTTPException(
            422,
            f"recommendation {recommendation_id!r} is in terminal state {current_status!r}; "
            "decisions can only be made on PROPOSED or DEFERRED recommendations",
        )

    decision   = body.decision
    new_status = _DECISION_TO_STATUS[decision]
    event_type = _DECISION_TO_EVENT[decision]
    now_utc    = datetime.now(timezone.utc)

    # Persist status change (+ idempotency fingerprint if key supplied)
    update_payload: dict = {"status": new_status, "updated_at": now_utc.isoformat()}
    if fingerprint:
        update_payload["decision_fingerprint"] = fingerprint
    try:
        upd = (
            db.table("core_recommendations")
            .update(update_payload)
            .eq("id", recommendation_id)
            .execute()
        )
    except Exception as exc:
        logger.error("decide_recommendation: update failed %s: %s", recommendation_id, exc)
        raise HTTPException(503, "database error")
    updated_row = (upd.data[0] if (upd and upd.data) else None) or {**row, **update_payload}
    rec_slug_map = _fetch_slug_map([updated_row])

    # Audit trail: insert action event (non-fatal on failure — rec already updated)
    try:
        db.table("core_action_events").insert({
            "recommendation_id": recommendation_id,
            "event_type":        event_type,
            "actor":             body.actor,
            "occurred_at":       now_utc.isoformat(),
            "note":              body.reason,
        }).execute()
    except Exception as exc:
        logger.warning(
            "decide_recommendation: audit event insert failed (status already updated) %s: %s",
            recommendation_id, exc,
        )

    logger.info(
        "decide_recommendation: %s %s→%s actor=%s scope=%s",
        recommendation_id, current_status, new_status, body.actor,
        getattr(_auth, "scope", "unknown") if _auth else "unknown",
    )

    base = _recommendation_row_to_out(updated_row, rec_slug_map)

    # When ACCEPTED: orchestrate approval record, task creation, and Notion sync
    # server-side. Non-fatal — the human decision is already persisted above.
    orch: dict = {}
    if decision == "ACCEPTED" and updated_row.get("requires_human_approval", True):
        try:
            orch = _orchestrate_accepted_recommendation(db, updated_row, body.actor, body.reason)
        except Exception as exc:
            logger.error(
                "decide_recommendation: orchestration failed (non-fatal) %s: %s",
                recommendation_id, exc,
            )

    return RecommendationDecisionOut(
        **base.model_dump(),
        task_id=orch.get("task_id"),
        task_created=orch.get("task_created"),
        notion_sync_status=orch.get("notion_sync_status"),
    )


# ── POST /recommendations/{recommendation_id}/approve ─────────────────────────
#
# H10 Core Bridge — Hermes-approved recommendation → canonical Core Task.
#
# Invariants:
#   1. SCOPE_RECOMMENDATION_APPROVE: agency_admin + hermes_service.
#      platform_web is DENIED — use /decision for human approvals.
#   2. Generic POST /tasks remains blocked to hermes_service. This endpoint
#      is the ONLY path for hermes_service to create a task.
#   3. Validation: recommendation must exist, be PROPOSED/DEFERRED, and have
#      requires_human_approval=True.
#   4. Idempotency: source_type=recommendation + source_id=rec_id unique index.
#      Repeat call returns the existing task_id with created=False.
#   5. Priority escalation: HIGH→URGENT, MEDIUM→HIGH, LOW→MEDIUM.
#   6. Audit: core_recommendation_approvals row always written.
#   7. No Media Change, no platform writes, no Notion scheduler change.

_REC_APPROVABLE_STATES: frozenset[str] = frozenset({"PROPOSED", "DEFERRED"})
_REC_ALREADY_APPROVED: frozenset[str]  = frozenset({"APPROVED", "EXECUTED"})

_REC_PRIORITY_TO_TASK: dict[str, str] = {
    "HIGH":   "URGENT",
    "MEDIUM": "HIGH",
    "LOW":    "MEDIUM",
}


def _map_rec_priority_to_task(rec_priority: str) -> str:
    return _REC_PRIORITY_TO_TASK.get(rec_priority.upper(), "MEDIUM")


def _build_task_description_from_rec(rec: dict) -> str:
    parts: list[str] = []
    if rec.get("action"):
        parts.append(f"**Action:** {rec['action']}")
    if rec.get("rationale"):
        parts.append(f"**Rationale:** {rec['rationale']}")
    if rec.get("risk"):
        parts.append(f"**Risk:** {rec['risk']}")
    if rec.get("expected_impact"):
        parts.append(f"**Expected Impact:** {rec['expected_impact']}")
    parts.append(f"*Source: recommendation/{rec['id']}*")
    return "\n\n".join(parts)


def _find_task_for_recommendation(db, recommendation_id: str) -> dict | None:
    try:
        res = (
            db.table("core_tasks")
            .select("id")
            .eq("source_type", "recommendation")
            .eq("source_id", recommendation_id)
            .limit(1)
            .execute()
        )
        return res.data[0] if (res and res.data) else None
    except Exception:
        return None


@router.post(
    "/recommendations/{recommendation_id}/approve",
    response_model=RecommendationApprovalOut,
    status_code=201,
    summary="Approve a recommendation → creates exactly one canonical Core Task (H10 bridge)",
)
async def approve_recommendation(
    recommendation_id: str,
    body: RecommendationApproval,
    _auth: Annotated[AuthContext, Depends(SCOPE_RECOMMENDATION_APPROVE)] = None,
) -> RecommendationApprovalOut:
    if not _is_valid_uuid(recommendation_id):
        raise HTTPException(404, f"recommendation not found: {recommendation_id!r}")
    db = _get_db()

    # Load recommendation
    try:
        res = (
            db.table("core_recommendations")
            .select("*")
            .eq("id", recommendation_id)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("approve_recommendation: fetch failed %s: %s", recommendation_id, exc)
        raise HTTPException(503, "database error")
    row = (res.data[0] if (res and res.data) else None)
    if not row:
        raise HTTPException(404, f"recommendation not found: {recommendation_id!r}")

    current_status = row.get("status", "PROPOSED")

    # Already approved: idempotent — return existing task without side effects
    if current_status in _REC_ALREADY_APPROVED:
        existing = _find_task_for_recommendation(db, recommendation_id)
        if existing:
            return RecommendationApprovalOut(
                recommendation_id=recommendation_id,
                task_id=str(existing["id"]),
                client_id=row.get("client_id", ""),
                actor=body.actor,
                approved_at=datetime.now(timezone.utc),
                created=False,
            )
        # Approved but no task — fall through to create it

    # State guard: REJECTED and DEFERRED-then-REJECTED block approval
    if current_status == "REJECTED":
        raise HTTPException(
            422,
            f"recommendation {recommendation_id!r} has been rejected; "
            "it cannot be approved without an explicit state transition",
        )

    if current_status not in _REC_APPROVABLE_STATES and current_status not in _REC_ALREADY_APPROVED:
        raise HTTPException(
            422,
            f"recommendation {recommendation_id!r} is in state {current_status!r}; "
            "only PROPOSED or DEFERRED recommendations can be approved",
        )

    # Must require human approval (auto-execute recommendations are not bridged here)
    if not row.get("requires_human_approval", True):
        raise HTTPException(
            422,
            f"recommendation {recommendation_id!r} has requires_human_approval=false; "
            "only recommendations requiring approval can use this bridge",
        )

    # Idempotency check: task already exists for this recommendation
    existing = _find_task_for_recommendation(db, recommendation_id)
    if existing:
        return RecommendationApprovalOut(
            recommendation_id=recommendation_id,
            task_id=str(existing["id"]),
            client_id=row.get("client_id", ""),
            actor=body.actor,
            approved_at=datetime.now(timezone.utc),
            created=False,
        )

    # Create task
    now_utc = datetime.now(timezone.utc)
    task_row = {
        "client_id":        row["client_id"],
        "title":            row["title"],
        "description":      _build_task_description_from_rec(row),
        "status":           "OPEN",
        "priority":         _map_rec_priority_to_task(row.get("priority", "MEDIUM")),
        "source_type":      "recommendation",
        "source_id":        recommendation_id,
        "visibility_scope": "AGENCY_ONLY",
        "sync_state":       "none",
        "created_at":       now_utc.isoformat(),
        "updated_at":       now_utc.isoformat(),
    }
    try:
        task_res = _get_db().table("core_tasks").insert(task_row).execute()
        task = task_res.data[0]
    except Exception as exc:
        logger.error("approve_recommendation: task insert failed %s: %s", recommendation_id, exc)
        raise HTTPException(503, "task creation failed")

    task_id = str(task["id"])

    # Transition recommendation → APPROVED (non-fatal if it fails; task is canonical)
    try:
        _get_db().table("core_recommendations").update({
            "status":     "APPROVED",
            "updated_at": now_utc.isoformat(),
        }).eq("id", recommendation_id).execute()
    except Exception as exc:
        logger.warning(
            "approve_recommendation: status update failed (task created, non-fatal) %s: %s",
            recommendation_id, exc,
        )

    # Audit trail (non-fatal)
    try:
        _get_db().table("core_recommendation_approvals").insert({
            "recommendation_id": recommendation_id,
            "task_id":           task_id,
            "actor":             body.actor,
            "reason":            body.reason,
            "approved_at":       now_utc.isoformat(),
        }).execute()
    except Exception as exc:
        logger.warning(
            "approve_recommendation: audit insert failed (non-fatal) %s: %s",
            recommendation_id, exc,
        )

    logger.info(
        "approve_recommendation: rec=%s task=%s actor=%s scope=%s",
        recommendation_id, task_id, body.actor,
        getattr(_auth, "scope", "unknown") if _auth else "unknown",
    )
    return RecommendationApprovalOut(
        recommendation_id=recommendation_id,
        task_id=task_id,
        client_id=row["client_id"],
        actor=body.actor,
        approved_at=now_utc,
        created=True,
    )


# ── Intel chain: POST endpoints (Hermes write) ────────────────────────────────

@router.post(
    "/alerts/{alert_id}/diagnoses",
    summary="Create a structured diagnosis for an alert (Hermes write)",
    response_model=DiagnosisOut,
    status_code=201,
)
def create_diagnosis_for_alert(
    alert_id: str,
    body: DiagnosisCreate,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    _auth: Annotated[AuthContext, Depends(SCOPE_HERMES_WRITE)] = None,
) -> DiagnosisOut:
    db = _get_db()

    # Verify alert exists; read client_id for propagation
    try:
        alert_res = (
            db.table("alerts")
            .select("id, client_id")
            .eq("id", alert_id)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("create_diagnosis: alert lookup failed %s: %s", alert_id, exc)
        raise HTTPException(503, "database error")

    alert_row = alert_res.data[0] if (alert_res and alert_res.data) else None
    if not alert_row:
        raise HTTPException(404, f"alert not found: {alert_id!r}")

    client_uuid = alert_row.get("client_id")

    # Idempotency: if key provided, check for existing diagnosis with same fingerprint
    fingerprint: Optional[str] = None
    if idempotency_key:
        fingerprint = f"diag:{alert_id}:{idempotency_key}"
        try:
            dup = (
                db.table("core_diagnoses")
                .select("*")
                .eq("fingerprint", fingerprint)
                .limit(1)
                .execute()
            )
            if dup and dup.data:
                return _diagnosis_row_to_out(dup.data[0], _fetch_slug_map([dup.data[0]]))
        except Exception:
            pass  # dedup lookup failed — proceed with insert

    created_by = getattr(_auth, "scope", "hermes") if _auth else "hermes"
    try:
        ins = db.table("core_diagnoses").insert({
            "alert_id":              alert_id,
            "client_id":             client_uuid,
            "status":                body.status if isinstance(body.status, str) else body.status.value,
            "summary":               body.summary,
            "root_cause_hypotheses": [h.model_dump(mode="json") for h in body.root_cause_hypotheses],
            "evidence":              body.evidence.model_dump(mode="json"),
            "confidence":            body.confidence if isinstance(body.confidence, str) or body.confidence is None else body.confidence.value,
            "limitations":           body.limitations,
            "fingerprint":           fingerprint,
            "created_by":            created_by,
        }).execute()
    except Exception as exc:
        logger.error("create_diagnosis: insert failed %s: %s", alert_id, exc)
        raise HTTPException(503, "database error")

    row = ins.data[0] if (ins and ins.data) else None
    if not row:
        raise HTTPException(503, "insert returned no data")
    return _diagnosis_row_to_out(row, _fetch_slug_map([row]))


@router.post(
    "/diagnoses/{diagnosis_id}/recommendations",
    summary="Create a recommendation for a diagnosis (Hermes write)",
    response_model=RecommendationOut,
    status_code=201,
)
def create_recommendation_for_diagnosis(
    diagnosis_id: str,
    body: RecommendationCreate,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    _auth: Annotated[AuthContext, Depends(SCOPE_HERMES_WRITE)] = None,
) -> RecommendationOut:
    db = _get_db()

    # Verify diagnosis exists; inherit alert_id + client_id
    try:
        diag_res = (
            db.table("core_diagnoses")
            .select("id, alert_id, client_id")
            .eq("id", diagnosis_id)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("create_recommendation: diag lookup failed %s: %s", diagnosis_id, exc)
        raise HTTPException(503, "database error")

    diag_row = diag_res.data[0] if (diag_res and diag_res.data) else None
    if not diag_row:
        raise HTTPException(404, f"diagnosis not found: {diagnosis_id!r}")

    alert_id   = str(diag_row["alert_id"])
    client_uuid = diag_row.get("client_id")

    # Idempotency
    fingerprint: Optional[str] = None
    if idempotency_key:
        fingerprint = f"rec:{diagnosis_id}:{idempotency_key}"
        try:
            dup = (
                db.table("core_recommendations")
                .select("*")
                .eq("fingerprint", fingerprint)
                .limit(1)
                .execute()
            )
            if dup and dup.data:
                return _recommendation_row_to_out(dup.data[0], _fetch_slug_map([dup.data[0]]))
        except Exception:
            pass

    created_by = getattr(_auth, "scope", "hermes") if _auth else "hermes"
    priority_val = body.priority if isinstance(body.priority, str) else body.priority.value
    try:
        ins = db.table("core_recommendations").insert({
            "diagnosis_id":            diagnosis_id,
            "alert_id":                alert_id,
            "client_id":               client_uuid,
            "title":                   body.title,
            "action":                  body.action,
            "rationale":               body.rationale,
            "priority":                priority_val,
            "risk":                    body.risk,
            "expected_impact":         body.expected_impact,
            "requires_human_approval": body.requires_human_approval,
            "status":                  "PROPOSED",
            "fingerprint":             fingerprint,
            "created_by":              created_by,
        }).execute()
    except Exception as exc:
        logger.error("create_recommendation: insert failed %s: %s", diagnosis_id, exc)
        raise HTTPException(503, "database error")

    row = ins.data[0] if (ins and ins.data) else None
    if not row:
        raise HTTPException(503, "insert returned no data")
    return _recommendation_row_to_out(row, _fetch_slug_map([row]))


# ── POST /changes ─────────────────────────────────────────────────────────────

@router.post(
    "/changes",
    summary="Record a HUMAN change log entry",
    response_model=ChangeOut,
    status_code=201,
)
def create_change(
    body: ChangeCreate,
    idempotency_key: Optional[str] = Header(default=None),
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> ChangeOut:
    db = _get_db()
    try:
        ins = db.table("core_change_log").insert({
            "client_id":           body.client_id,
            "occurred_at":         body.occurred_at.isoformat(),
            "channel":             body.channel,
            "platform_account_id": body.platform_account_id,
            "entity_type":         body.entity_type,
            "entity_name_at_time": body.entity_name_at_time,
            "change_type":         body.change_type if isinstance(body.change_type, str) else body.change_type.value,
            "confidence":          body.confidence if isinstance(body.confidence, str) else body.confidence.value,
            "source":              body.source if isinstance(body.source, str) else body.source.value,
            "campaign_id":         body.campaign_id,
            "adset_or_adgroup_id": body.adset_or_adgroup_id,
            "ad_id":               body.ad_id,
            "before_state":        body.before,
            "after_state":         body.after,
            "reason":              body.reason,
            "reported_by":         body.reported_by,
            "linked_action_id":    body.linked_action_id,
            # v2 fields
            "entity_id":           body.entity_id,
            "description":         body.description,
            "requested_by":        body.requested_by,
            "approved_by":         body.approved_by,
            "executed_by":         body.executed_by,
            "recommendation_id":   body.recommendation_id,
            "task_id":             body.task_id,
            "report_id":           body.report_id,
            "detected_at":         body.detected_at.isoformat() if body.detected_at else None,
            "expected_impact":     body.expected_impact,
            "risk_level":          body.risk_level if isinstance(body.risk_level, str) else (body.risk_level.value if body.risk_level else None),
            "outcome_status":      body.outcome_status if isinstance(body.outcome_status, str) else (body.outcome_status.value if body.outcome_status else None),
            "outcome_summary":     body.outcome_summary,
        }).execute()
    except Exception as exc:
        logger.error("create_change: insert failed: %s", exc)
        raise HTTPException(503, "database error")
    row = ins.data[0] if (ins and ins.data) else None
    if not row:
        raise HTTPException(503, "insert returned no data")
    return _change_row_to_out(row)


# ── GET /recommendations/{recommendation_id}/action-events ───────────────────

@router.get(
    "/recommendations/{recommendation_id}/action-events",
    summary="Action events for a recommendation",
    response_model=list[ActionEventOut],
)
def get_recommendation_action_events(
    recommendation_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[ActionEventOut]:
    if not _is_valid_uuid(recommendation_id):
        return []
    db = _get_db()
    try:
        res = (
            db.table("core_action_events")
            .select("*")
            .eq("recommendation_id", recommendation_id)
            .order("occurred_at", desc=True)
            .execute()
        )
    except Exception as exc:
        logger.error("get_recommendation_action_events: DB error %s: %s", recommendation_id, exc)
        raise HTTPException(503, "database error")
    return [_action_event_row_to_out(r) for r in (res.data or [])]


# ── GET /clients/{client_id}/action-events ────────────────────────────────────

@router.get(
    "/clients/{client_id}/action-events",
    summary="Flat action events list for a client (2-step: recommendations → events)",
    response_model=list[ActionEventOut],
)
def get_client_action_events(
    client_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[ActionEventOut]:
    client = _load_client_meta(client_id)
    if not client:
        raise HTTPException(404, f"client not found: {client_id!r}")

    db = _get_db()
    try:
        recs_res = (
            db.table("core_recommendations")
            .select("id")
            .eq("client_id", client["id"])
            .execute()
        )
    except Exception as exc:
        logger.error("get_client_action_events: recs query failed for %s: %s", client_id, exc)
        raise HTTPException(503, "database error")

    rec_ids = [str(r["id"]) for r in (recs_res.data or [])]
    if not rec_ids:
        return []

    try:
        events_res = (
            db.table("core_action_events")
            .select("*")
            .in_("recommendation_id", rec_ids)
            .order("occurred_at", desc=True)
            .limit(100)
            .execute()
        )
    except Exception as exc:
        logger.error("get_client_action_events: events query failed for %s: %s", client_id, exc)
        raise HTTPException(503, "database error")

    return [_action_event_row_to_out(r) for r in (events_res.data or [])]


# ── POST /action-events ───────────────────────────────────────────────────────

def _action_event_row_to_out(row: dict) -> ActionEventOut:
    return ActionEventOut(
        recommendation_id=str(row["recommendation_id"]),
        event_type=row.get("event_type", "APPROVED"),
        actor=row.get("actor", ""),
        occurred_at=_parse_ts_utc(row.get("occurred_at")),
        note=row.get("note"),
        change_id=str(row["change_id"]) if row.get("change_id") else None,
        id=str(row["id"]),
        created_at=_parse_ts_utc(row.get("created_at")) or datetime.now(timezone.utc),
    )


@router.post(
    "/action-events",
    summary="Record a decision event (approved, ignored, executed, etc.)",
    response_model=ActionEventOut,
    status_code=201,
)
def create_action_event(
    body: ActionEventCreate,
    idempotency_key: Optional[str] = Header(default=None),
    _auth: Annotated[AuthContext, Depends(SCOPE_HERMES_PROPOSAL_WRITE)] = None,
) -> ActionEventOut:
    db = _get_db()
    occurred = (body.occurred_at or datetime.now(timezone.utc)).isoformat()
    try:
        ins = db.table("core_action_events").insert({
            "recommendation_id": body.recommendation_id,
            "event_type":        body.event_type if isinstance(body.event_type, str) else body.event_type.value,
            "actor":             body.actor,
            "occurred_at":       occurred,
            "note":              body.note,
            "change_id":         body.change_id,
        }).execute()
    except Exception as exc:
        logger.error("create_action_event: insert failed: %s", exc)
        raise HTTPException(503, "database error")
    row = ins.data[0] if (ins and ins.data) else None
    if not row:
        raise HTTPException(503, "insert returned no data")
    return _action_event_row_to_out(row)


# ── POST /alert-feedback ──────────────────────────────────────────────────────

@router.post(
    "/alert-feedback",
    summary="Mark an alert as useful or noise (Hermes)",
    status_code=204,
)
def create_alert_feedback(
    body: AlertFeedbackCreate,
    idempotency_key: Optional[str] = Header(default=None),
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> None:
    return None


# ── POST /report-narratives ───────────────────────────────────────────────────

@router.post(
    "/report-narratives",
    summary="Create a narrative (DRAFT) referencing a report contract (Hermes)",
    response_model=ReportNarrativeOut,
    status_code=201,
)
def create_report_narrative(
    body: ReportNarrativeCreate,
    idempotency_key: Optional[str] = Header(default=None),
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> ReportNarrativeOut:
    db = _get_db()
    # Verify the contract exists
    if not _is_valid_uuid(body.report_contract_id):
        raise HTTPException(422, f"invalid report_contract_id: {body.report_contract_id!r}")
    try:
        cr = (
            db.table("agency_report_contracts")
            .select("id, client_slug, report_type, period_start, period_end")
            .eq("id", body.report_contract_id)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("create_report_narrative: contract lookup failed: %s", exc)
        raise HTTPException(503, "database error")
    contract = cr.data[0] if (cr and cr.data) else None
    if not contract:
        raise HTTPException(404, f"report_contract not found: {body.report_contract_id!r}")

    try:
        ins = db.table("core_report_narratives").insert({
            "report_contract_id": body.report_contract_id,
            "blocks":             [b.model_dump(mode="json") for b in body.blocks],
            "visibility_scope":   body.visibility_scope if isinstance(body.visibility_scope, str) else body.visibility_scope.value,
            "status":             "DRAFT",
        }).execute()
    except Exception as exc:
        logger.error("create_report_narrative: insert failed: %s", exc)
        raise HTTPException(503, "database error")
    row = ins.data[0] if (ins and ins.data) else None
    if not row:
        raise HTTPException(503, "insert returned no data")
    truth_versions = _load_truth_versions(contract.get("client_slug", ""))
    return _narrative_row_to_out(row, contract, truth_versions)


# ── POST /report-narratives/{narrative_id}/transitions ───────────────────────


def _trigger_report_delivery(
    narrative_id: str,
    contract_id: str,
    approved_by: str,
    recipient_override: Optional[str] = None,
) -> None:
    """Background delivery task fired when a narrative transitions to PUBLISHED."""
    try:
        from ...core.report_publisher import publish_narrative_report
        publish_narrative_report(narrative_id, contract_id, approved_by, recipient_override=recipient_override)
    except Exception as exc:
        logger.error(
            "_trigger_report_delivery: failed narrative=%s contract=%s: %s",
            narrative_id, contract_id, exc,
        )


@router.post(
    "/report-narratives/{narrative_id}/transitions",
    summary="Transition narrative lifecycle: DRAFT→READY_FOR_REVIEW→APPROVED→PUBLISHED",
    response_model=ReportNarrativeOut,
)
def transition_narrative(
    narrative_id: str,
    body: NarrativeTransition,
    background_tasks: BackgroundTasks,
    idempotency_key: Optional[str] = Header(default=None, alias="idempotency-key"),
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> ReportNarrativeOut:
    if not _is_valid_uuid(narrative_id):
        raise HTTPException(404, f"narrative not found: {narrative_id!r}")
    db = _get_db()

    # Fetch current narrative
    try:
        res = (
            db.table("core_report_narratives")
            .select("*")
            .eq("id", narrative_id)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("transition_narrative: fetch failed %s: %s", narrative_id, exc)
        raise HTTPException(503, "database error")
    row = res.data[0] if (res and res.data) else None
    if not row:
        raise HTTPException(404, f"narrative not found: {narrative_id!r}")

    try:
        current = NarrativeStatus(row.get("status", "DRAFT"))
    except ValueError:
        current = NarrativeStatus.DRAFT
    target = body.target_status

    # target may be a plain str (use_enum_values=True on _Base) or NarrativeStatus
    target_str = str(target)
    try:
        target_enum = NarrativeStatus(target_str)
    except ValueError:
        raise HTTPException(422, f"unknown target_status: {target_str!r}")

    allowed = _VALID_TRANSITIONS.get(current, set())
    if target_enum not in allowed:
        raise HTTPException(
            422,
            f"invalid transition {current.value!r} → {target_str!r}; "
            f"allowed from {current.value!r}: {[s.value for s in allowed] or 'none'}"
        )

    # Governance: hermes_service may flag READY_FOR_REVIEW but cannot approve or publish.
    # Approval/publication require a human-bearing scope (agency_admin or platform_web).
    _caller_scope = getattr(_auth, "scope", "") if _auth else ""
    if target_enum in (NarrativeStatus.APPROVED, NarrativeStatus.PUBLISHED):
        if _caller_scope == "hermes_service":
            raise HTTPException(
                403,
                f"hermes_service cannot perform {target_str!r} transition; "
                "approval and publication require agency_admin or platform_web"
            )

    now_utc = datetime.now(timezone.utc)
    updates: dict = {"status": target_str}
    if target_enum == NarrativeStatus.APPROVED:
        updates["approved_by"] = body.actor
        updates["approved_at"] = now_utc.isoformat()
    elif target_enum == NarrativeStatus.PUBLISHED:
        updates["published_at"] = now_utc.isoformat()

    try:
        upd = (
            db.table("core_report_narratives")
            .update(updates)
            .eq("id", narrative_id)
            .execute()
        )
    except Exception as exc:
        logger.error("transition_narrative: update failed %s: %s", narrative_id, exc)
        raise HTTPException(503, "database error")

    updated_row = (upd.data[0] if (upd and upd.data) else None) or {**row, **updates}

    # On PUBLISHED: supersede previous PUBLISHED narrative + fire delivery
    if target_enum == NarrativeStatus.PUBLISHED:
        try:
            db.table("core_report_narratives").update({"status": "SUPERSEDED"}).eq(
                "report_contract_id", str(row["report_contract_id"])
            ).eq("status", "PUBLISHED").neq("id", narrative_id).execute()
        except Exception as exc:
            logger.warning("transition_narrative: supersede failed: %s", exc)
        background_tasks.add_task(
            _trigger_report_delivery,
            narrative_id=narrative_id,
            contract_id=str(row["report_contract_id"]),
            approved_by=body.actor,
            recipient_override=body.recipient_override or None,
        )

    contract: dict | None = None
    try:
        cr = (
            db.table("agency_report_contracts")
            .select("id, client_slug, report_type, period_start, period_end")
            .eq("id", str(row["report_contract_id"]))
            .limit(1)
            .execute()
        )
        contract = cr.data[0] if (cr and cr.data) else None
    except Exception:
        pass

    truth_versions = _load_truth_versions(contract["client_slug"]) if contract else None
    return _narrative_row_to_out(updated_row, contract, truth_versions)


# ── GET /action-events/{action_event_id}/outcomes ────────────────────────────

@router.get(
    "/action-events/{action_event_id}/outcomes",
    summary="Outcomes measured for an action event",
    response_model=list[OutcomeOut],
)
def get_action_event_outcomes(
    action_event_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[OutcomeOut]:
    if not _is_valid_uuid(action_event_id):
        return []
    db = _get_db()
    try:
        res = (
            db.table("core_outcomes")
            .select("*")
            .eq("action_event_id", action_event_id)
            .order("created_at", desc=True)
            .execute()
        )
    except Exception as exc:
        logger.error("get_action_event_outcomes: DB error %s: %s", action_event_id, exc)
        raise HTTPException(503, "database error")
    return [_outcome_row_to_out(r) for r in (res.data or [])]


# ── POST /outcomes ────────────────────────────────────────────────────────────

def _outcome_row_to_out(row: dict, reused: bool = False) -> OutcomeOut:
    from .enums import OutcomeStatus as _OutcomeStatus
    try:
        status = _OutcomeStatus(row.get("status", "PENDING"))
    except ValueError:
        status = _OutcomeStatus.PENDING
    return OutcomeOut(
        action_event_id=str(row["action_event_id"]) if row.get("action_event_id") else None,
        evaluation_window_days=row.get("evaluation_window_days"),
        measurement_period=row.get("measurement_period") or {},
        metric_refs=row.get("metric_refs") or [],
        before_state=row.get("before_state"),
        after_state=row.get("after_state"),
        delta=row.get("delta"),
        status=status,
        measured_at=_parse_ts_utc(row.get("measured_at")),
        id=str(row["id"]),
        action_id=str(row["action_id"]) if row.get("action_id") else None,
        recommendation_id=str(row["recommendation_id"]) if row.get("recommendation_id") else None,
        client_id=str(row["client_id"]) if row.get("client_id") else None,
        confidence=row.get("confidence"),
        data_health=row.get("data_health") or {},
        reused=reused,
        created_at=_parse_ts_utc(row.get("created_at")) or datetime.now(timezone.utc),
        created_by=row.get("created_by", "human"),
    )


@router.post(
    "/outcomes",
    summary="Record a measured outcome for an action event",
    response_model=OutcomeOut,
    status_code=201,
)
def create_outcome(
    body: OutcomeCreate,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> OutcomeOut:
    db = _get_db()

    # Idempotency: same (action_event_id, evaluation_window_days) → return existing
    if body.action_event_id:
        try:
            q = (
                db.table("core_outcomes")
                .select("*")
                .eq("action_event_id", body.action_event_id)
            )
            if body.evaluation_window_days is not None:
                q = q.eq("evaluation_window_days", body.evaluation_window_days)
            existing = q.limit(1).execute()
            if existing and existing.data:
                return _outcome_row_to_out(existing.data[0], reused=True)
        except Exception:
            pass  # idempotency check failure is non-fatal; attempt insert below

    insert_row = {
        "action_event_id":        body.action_event_id,
        "evaluation_window_days": body.evaluation_window_days,
        "measurement_period":     body.measurement_period,
        "metric_refs":            body.metric_refs,
        "before_state":           body.before_state,
        "after_state":            body.after_state,
        "delta":                  body.delta,
        "status":                 body.status if isinstance(body.status, str) else body.status.value,
        "measured_at":            body.measured_at.isoformat() if body.measured_at else None,
    }
    try:
        ins = db.table("core_outcomes").insert(insert_row).execute()
    except Exception as exc:
        exc_str = str(exc).lower()
        # Unique constraint violation (race condition) — re-fetch the winning row
        if "unique" in exc_str or "23505" in exc_str:
            try:
                q = (
                    db.table("core_outcomes")
                    .select("*")
                    .eq("action_event_id", body.action_event_id)
                )
                if body.evaluation_window_days is not None:
                    q = q.eq("evaluation_window_days", body.evaluation_window_days)
                refetch = q.limit(1).execute()
                if refetch and refetch.data:
                    return _outcome_row_to_out(refetch.data[0], reused=True)
            except Exception:
                pass
        logger.error("create_outcome: insert failed: %s", exc)
        raise HTTPException(503, "database error")
    row = ins.data[0] if (ins and ins.data) else None
    if not row:
        raise HTTPException(503, "insert returned no data")
    return _outcome_row_to_out(row)


# ── POST /alert-rule-suggestions/{suggestion_id}/decision ────────────────────
#
# CCR-001: hermes_service ADDED — acts as transport for a human decision made in
#   Telegram. The `actor` field in the body MUST contain the human actor_id, never
#   the service identity. Enforcement of this invariant is a Core concern (Etapa 4).
#   audit_log must record both: auth_scope=hermes_service AND actor=<human_id>.
#
# Governance: Hermes CANNOT decide autonomously. If it did, the audit trail would
#   expose it (actor would be a service name). No breaking schema change now;
#   `approval_event_id` field planned for v1.2 to reference the canonical audit event.

@router.post(
    "/alert-rule-suggestions/{suggestion_id}/decision",
    summary="Approve or reject a rule recalibration suggestion",
    response_model=AlertRuleSuggestionOut,
)
def decide_alert_rule_suggestion(
    suggestion_id: str,
    body: AlertRuleSuggestionDecision,
    idempotency_key: Optional[str] = Header(default=None, alias="idempotency-key"),
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> AlertRuleSuggestionOut:
    new_status = (
        AlertRuleSuggestionStatus.APPROVED
        if body.decision == "APPROVED"
        else AlertRuleSuggestionStatus.REJECTED
    )
    return AlertRuleSuggestionOut(
        id=suggestion_id,
        client_id="lk-sneakers",
        rule_key="cpa_increase",
        current_version="v1",
        proposed_params={},
        evidence=[],
        status=new_status,
        created_at=_STUB_NOW,
    )


# ── Action helpers ────────────────────────────────────────────────────────────

def _action_row_to_out(row: dict) -> ActionOut:
    return ActionOut(
        id=str(row["id"]),
        client_id=str(row.get("client_id", "")),
        recommendation_id=str(row.get("recommendation_id", "")),
        diagnosis_id=str(row["diagnosis_id"]) if row.get("diagnosis_id") else None,
        alert_id=row.get("alert_id"),
        action_type=row.get("action_type", "MANUAL_EXTERNAL_ACTION"),
        platform=row.get("platform"),
        entity_type=row.get("entity_type"),
        entity_id=row.get("entity_id"),
        status=row.get("status", "PLANNED"),
        executed_by=row.get("executed_by"),
        executed_at=_parse_ts_utc(row.get("executed_at")),
        evaluation_window_days=int(row.get("evaluation_window_days") or 7),
        before_state=row.get("before_state") or {},
        after_state=row.get("after_state") or {},
        reason=row.get("reason"),
        provenance=row.get("provenance") or {},
        requires_external_write=bool(row.get("requires_external_write", False)),
        change_log_id=str(row["change_log_id"]) if row.get("change_log_id") else None,
        action_event_id=str(row["action_event_id"]) if row.get("action_event_id") else None,
        task_id=str(row["task_id"]) if row.get("task_id") else None,
        created_at=_parse_ts_utc(row.get("created_at")) or datetime.now(timezone.utc),
    )


# ── POST /recommendations/{recommendation_id}/actions ─────────────────────────

@router.post(
    "/recommendations/{recommendation_id}/actions",
    summary="Register a structured action for an accepted recommendation",
    response_model=ActionOut,
    status_code=201,
)
def create_recommendation_action(
    recommendation_id: str,
    body: ActionCreate,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> ActionOut:
    if not _is_valid_uuid(recommendation_id):
        raise HTTPException(422, f"invalid recommendation_id: {recommendation_id!r}")
    db = _get_db()

    # Load recommendation to get client + diagnosis + alert context
    try:
        rec_res = (
            db.table("core_recommendations")
            .select("id, client_id, diagnosis_id, alert_id, status")
            .eq("id", recommendation_id)
            .limit(1)
            .execute()
        )
        rec = rec_res.data[0] if (rec_res and rec_res.data) else None
    except Exception as exc:
        raise HTTPException(503, f"recommendation lookup failed: {exc}")
    if not rec:
        raise HTTPException(404, f"recommendation not found: {recommendation_id!r}")
    if rec.get("status") not in ("APPROVED", "PROPOSED", "ACCEPTED"):
        pass  # allow action registration for any status — human knows their intent

    # Idempotency: check existing action with same recommendation + type
    if idempotency_key:
        try:
            dup = (
                db.table("core_actions")
                .select("*")
                .eq("recommendation_id", recommendation_id)
                .eq("action_type", body.action_type)
                .limit(1)
                .execute()
            )
            if dup and dup.data:
                return _action_row_to_out(dup.data[0])
        except Exception:
            pass

    row = {
        "client_id": str(rec["client_id"]),
        "recommendation_id": recommendation_id,
        "diagnosis_id": str(rec["diagnosis_id"]) if rec.get("diagnosis_id") else None,
        "alert_id": str(rec.get("alert_id", "") or ""),
        "action_type": str(body.action_type),
        "platform": body.platform,
        "entity_type": body.entity_type,
        "entity_id": body.entity_id,
        "status": "PLANNED",
        "evaluation_window_days": body.evaluation_window_days,
        "before_state": body.before_state,
        "reason": body.reason,
        "provenance": body.provenance,
        "requires_external_write": body.requires_external_write,
        "action_event_id": str(body.action_event_id) if body.action_event_id else None,
        "task_id": str(body.task_id) if body.task_id else None,
    }
    try:
        ins = db.table("core_actions").insert(row).execute()
        action_row = ins.data[0] if (ins and ins.data) else None
    except Exception as exc:
        logger.error("create_recommendation_action: insert failed %s: %s", recommendation_id, exc)
        raise HTTPException(503, "database error")
    if not action_row:
        raise HTTPException(503, "insert returned no data")
    return _action_row_to_out(action_row)


# ── GET /recommendations/{recommendation_id}/actions ──────────────────────────

@router.get(
    "/recommendations/{recommendation_id}/actions",
    summary="List actions registered for a recommendation",
    response_model=list[ActionOut],
)
def get_recommendation_actions(
    recommendation_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[ActionOut]:
    if not _is_valid_uuid(recommendation_id):
        return []
    db = _get_db()
    try:
        res = (
            db.table("core_actions")
            .select("*")
            .eq("recommendation_id", recommendation_id)
            .order("created_at", desc=True)
            .execute()
        )
    except Exception as exc:
        logger.error("get_recommendation_actions: DB error %s: %s", recommendation_id, exc)
        raise HTTPException(503, "database error")
    return [_action_row_to_out(r) for r in (res.data or [])]


# ── GET /actions/{action_id} ──────────────────────────────────────────────────

@router.get(
    "/actions/{action_id}",
    summary="Single action by ID",
    response_model=ActionOut,
)
def get_action(
    action_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> ActionOut:
    if not _is_valid_uuid(action_id):
        raise HTTPException(404, f"action not found: {action_id!r}")
    db = _get_db()
    try:
        res = db.table("core_actions").select("*").eq("id", action_id).limit(1).execute()
    except Exception as exc:
        raise HTTPException(503, "database error")
    row = res.data[0] if (res and res.data) else None
    if not row:
        raise HTTPException(404, f"action not found: {action_id!r}")
    return _action_row_to_out(row)


# ── PUT /actions/{action_id} ──────────────────────────────────────────────────

@router.put(
    "/actions/{action_id}",
    summary="Update action status (PLANNED→EXECUTED|FAILED|CANCELLED)",
    response_model=ActionOut,
)
def update_action(
    action_id: str,
    body: ActionUpdate,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> ActionOut:
    if not _is_valid_uuid(action_id):
        raise HTTPException(404, f"action not found: {action_id!r}")
    db = _get_db()

    try:
        existing_res = db.table("core_actions").select("*").eq("id", action_id).limit(1).execute()
        existing = existing_res.data[0] if (existing_res and existing_res.data) else None
    except Exception as exc:
        raise HTTPException(503, "database error")
    if not existing:
        raise HTTPException(404, f"action not found: {action_id!r}")

    current_status = existing.get("status", "PLANNED")
    new_status = str(body.status)

    # State machine: PLANNED → EXECUTED|FAILED|CANCELLED; FAILED → CANCELLED
    valid_transitions = {
        "PLANNED": {"EXECUTED", "FAILED", "CANCELLED"},
        "FAILED": {"CANCELLED"},
    }
    if current_status not in valid_transitions or new_status not in valid_transitions.get(current_status, set()):
        raise HTTPException(422, f"invalid transition: {current_status} → {new_status}")

    patch: dict = {
        "status": new_status,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    if body.reason:
        patch["reason"] = body.reason
    if body.after_state:
        patch["after_state"] = body.after_state
    if new_status == "EXECUTED":
        patch["executed_at"] = datetime.now(timezone.utc).isoformat()
        patch["executed_by"] = body.executed_by or (getattr(_auth, "scope", None) or "platform_web")

    try:
        upd = db.table("core_actions").update(patch).eq("id", action_id).execute()
        updated_row = upd.data[0] if (upd and upd.data) else None
    except Exception as exc:
        logger.error("update_action: DB error %s: %s", action_id, exc)
        raise HTTPException(503, "database error")

    if not updated_row:
        raise HTTPException(503, "update returned no data")

    # Write change_log when action is EXECUTED
    if new_status == "EXECUTED":
        _write_action_change_log(db, updated_row)

    return _action_row_to_out(updated_row)


def _write_action_change_log(db, action: dict) -> None:
    """Create a core_change_log entry for an EXECUTED action (best-effort)."""
    try:
        # Resolve canonical slug from client_id UUID
        client_res = (
            db.table("clients")
            .select("client_id")
            .eq("id", str(action["client_id"]))
            .limit(1)
            .execute()
        )
        slug = client_res.data[0]["client_id"] if (client_res and client_res.data) else None
        if not slug:
            logger.warning("_write_action_change_log: client slug not found for UUID %s", action["client_id"])
            return

        change_type_map = {
            "GOOGLE_BALANCE_RECHARGE": "OTHER",
            "META_BALANCE_RECHARGE": "OTHER",
            "BUDGET": "BUDGET",
            "TARGET_ROAS": "TARGET_ROAS",
            "TARGET_CPA": "TARGET_CPA",
            "BID_STRATEGY": "BID_STRATEGY",
        }
        entity_type = (action.get("entity_type") or "").upper()
        change_type = change_type_map.get(entity_type, "OTHER")

        cl_row = {
            "client_id": slug,
            "occurred_at": action.get("executed_at") or datetime.now(timezone.utc).isoformat(),
            "channel": action.get("platform") or "manual",
            "platform_account_id": action.get("entity_id") or "manual",
            "entity_type": entity_type or "OTHER",
            "entity_name_at_time": action.get("entity_id") or action.get("action_type") or "manual",
            "change_type": change_type,
            "confidence": "CONFIRMED",
            "source": "HUMAN",
            "before_state": action.get("before_state"),
            "after_state": action.get("after_state"),
            "reason": action.get("reason"),
            "reported_by": action.get("executed_by"),
            "linked_action_id": str(action["id"]),
        }
        cl_res = db.table("core_change_log").insert(cl_row).execute()
        if cl_res and cl_res.data:
            change_log_id = str(cl_res.data[0]["id"])
            db.table("core_actions").update({"change_log_id": change_log_id}).eq("id", str(action["id"])).execute()
    except Exception as exc:
        logger.error("_write_action_change_log: failed for action %s: %s", action.get("id"), exc)


# ── GET /actions/{action_id}/outcome ──────────────────────────────────────────

@router.get(
    "/actions/{action_id}/outcome",
    summary="Outcome evaluation for an action",
    response_model=Optional[OutcomeOut],
)
def get_action_outcome(
    action_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> Optional[OutcomeOut]:
    if not _is_valid_uuid(action_id):
        return None
    db = _get_db()
    try:
        res = (
            db.table("core_outcomes")
            .select("*")
            .eq("action_id", action_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        raise HTTPException(503, "database error")
    row = res.data[0] if (res and res.data) else None
    if not row:
        return None
    return _outcome_row_to_out(row)


# ── GET /clients/{client_id}/learning-candidates ──────────────────────────────

@router.get(
    "/clients/{client_id}/learning-candidates",
    summary="Learning candidates for a client",
    response_model=list[LearningCandidateOut],
)
def get_client_learning_candidates(
    client_id: str,
    status: Optional[str] = Query(None, description="PENDING | APPROVED | REJECTED | SUPERSEDED"),
    limit: int = Query(50, ge=1, le=200),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[LearningCandidateOut]:
    client = _load_client_meta(client_id)
    if not client:
        raise HTTPException(404, f"client not found: {client_id!r}")
    db = _get_db()
    try:
        q = (
            db.table("core_learning_candidates")
            .select("*")
            .eq("client_id", client["id"])
            .order("created_at", desc=True)
            .limit(limit)
        )
        if status:
            q = q.eq("status", status.upper())
        rows = q.execute().data or []
    except Exception as exc:
        logger.error("get_client_learning_candidates: DB error %s: %s", client_id, exc)
        raise HTTPException(503, "database error")
    return [_learning_candidate_row_to_out(r) for r in rows]


def _learning_candidate_row_to_out(row: dict, reused: bool = False) -> LearningCandidateOut:
    return LearningCandidateOut(
        id=str(row["id"]),
        statement=row.get("statement", ""),
        scope=row.get("scope", "CLIENT_ONLY"),
        evidence_level=row.get("evidence_level", "OBSERVATION"),
        evidence_refs=row.get("evidence_refs") or [],
        context=row.get("context") or {},
        client_id=str(row["client_id"]) if row.get("client_id") else None,
        visibility_scope=row.get("visibility_scope", "AGENCY_ONLY"),
        source_action_id=str(row["source_action_id"]) if row.get("source_action_id") else None,
        source_recommendation_id=str(row["source_recommendation_id"]) if row.get("source_recommendation_id") else None,
        outcome_id=str(row["outcome_id"]) if row.get("outcome_id") else None,
        status=row.get("status", "PENDING"),
        pattern=row.get("pattern"),
        observed_outcome=row.get("observed_outcome") or {},
        reused=reused,
        created_at=_parse_ts_utc(row.get("created_at")) or datetime.now(timezone.utc),
    )


# ── POST /learning-candidates/{id}/decision ───────────────────────────────────

@router.post(
    "/learning-candidates/{learning_candidate_id}/decision",
    summary="Approve / reject / supersede a learning candidate (human-only)",
    response_model=LearningCandidateOut,
)
def decide_learning_candidate(
    learning_candidate_id: str,
    body: LearningCandidateDecision,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> LearningCandidateOut:
    if not _is_valid_uuid(learning_candidate_id):
        raise HTTPException(404, f"learning candidate not found: {learning_candidate_id!r}")
    db = _get_db()
    try:
        res = db.table("core_learning_candidates").select("*").eq("id", learning_candidate_id).limit(1).execute()
        row = res.data[0] if (res and res.data) else None
    except Exception as exc:
        raise HTTPException(503, "database error")
    if not row:
        raise HTTPException(404, f"learning candidate not found: {learning_candidate_id!r}")

    current_status = row.get("status", "PENDING")
    new_status = body.decision

    # Only PENDING candidates can be decided (APPROVED keeps APPROVED)
    if current_status not in ("PENDING",) and new_status != "SUPERSEDED":
        raise HTTPException(422, f"learning candidate already decided: {current_status}")

    try:
        upd = (
            db.table("core_learning_candidates")
            .update({"status": new_status})
            .eq("id", learning_candidate_id)
            .execute()
        )
        updated = upd.data[0] if (upd and upd.data) else None
    except Exception as exc:
        logger.error("decide_learning_candidate: DB error %s: %s", learning_candidate_id, exc)
        raise HTTPException(503, "database error")
    if not updated:
        raise HTTPException(503, "update returned no data")
    return _learning_candidate_row_to_out(updated)


# ── POST /learning-candidates ─────────────────────────────────────────────────

@router.post(
    "/learning-candidates",
    summary="Propose a learning candidate (Hermes)",
    response_model=LearningCandidateOut,
    status_code=201,
)
def create_learning_candidate(
    body: LearningCandidateCreate,
    idempotency_key: Optional[str] = Header(default=None),
    _auth: Annotated[AuthContext, Depends(SCOPE_HERMES_WRITE)] = None,
) -> LearningCandidateOut:
    db = _get_db()
    scope_str = str(body.scope)

    canonical_client_id = None
    if body.client_id is not None:
        if _is_valid_uuid(body.client_id):
            result = db.table("clients").select("id").eq("id", body.client_id).limit(1).execute()
            client = result.data[0] if result.data else None
        else:
            client = _load_client_meta(body.client_id)
        if not client:
            raise HTTPException(404, "client not found")
        canonical_client_id = str(client["id"])

    def _lc_lookup(sa_id, sr_id, out_id):
        """SELECT-before-INSERT using the canonical 060 index key."""
        try:
            if sa_id:
                q = (
                    db.table("core_learning_candidates")
                    .select("*")
                    .eq("source_action_id", sa_id)
                    .eq("scope", scope_str)
                )
                if out_id:
                    q = q.eq("outcome_id", out_id)
                else:
                    q = q.is_("outcome_id", "null")
                if canonical_client_id:
                    q = q.eq("client_id", canonical_client_id)
                res = q.limit(1).execute()
            elif sr_id:
                q = (
                    db.table("core_learning_candidates")
                    .select("*")
                    .eq("source_recommendation_id", sr_id)
                    .is_("source_action_id", "null")
                    .eq("scope", scope_str)
                )
                if out_id:
                    q = q.eq("outcome_id", out_id)
                else:
                    q = q.is_("outcome_id", "null")
                if canonical_client_id:
                    q = q.eq("client_id", canonical_client_id)
                res = q.limit(1).execute()
            else:
                return None
            return res.data[0] if (res and res.data) else None
        except Exception:
            return None

    existing_row = _lc_lookup(body.source_action_id, body.source_recommendation_id, body.outcome_id)
    if existing_row:
        return _learning_candidate_row_to_out(existing_row, reused=True)

    insert_row = {
        "statement":                body.statement,
        "scope":                    scope_str,
        "evidence_level":           body.evidence_level.value if hasattr(body.evidence_level, "value") else str(body.evidence_level),
        "evidence_refs":            body.evidence_refs,
        "context":                  body.context,
        "client_id":                canonical_client_id,
        "visibility_scope":         body.visibility_scope.value if hasattr(body.visibility_scope, "value") else str(body.visibility_scope),
        "source_action_id":         body.source_action_id,
        "source_recommendation_id": body.source_recommendation_id,
        "outcome_id":               body.outcome_id,
        "status":                   "PENDING",
    }
    try:
        ins = db.table("core_learning_candidates").insert(insert_row).execute()
        inserted = ins.data[0] if (ins and ins.data) else None
    except Exception as exc:
        exc_str = str(exc).lower()
        if "unique" in exc_str or "23505" in exc_str:
            # Race: re-fetch the winning row using the same canonical key
            refetched = _lc_lookup(body.source_action_id, body.source_recommendation_id, body.outcome_id)
            if refetched:
                return _learning_candidate_row_to_out(refetched, reused=True)
        logger.error("create_learning_candidate: DB error: %s", exc)
        raise HTTPException(503, "database error")
    if not inserted:
        raise HTTPException(503, "insert returned no data")
    return _learning_candidate_row_to_out(inserted)


# ── POST /learning-candidates/{id}/promote ────────────────────────────────────

@router.post(
    "/learning-candidates/{learning_candidate_id}/promote",
    summary="Promote an APPROVED learning candidate to Agency Knowledge (human-only)",
    response_model=KnowledgePromotionOut,
    status_code=201,
)
def promote_learning_candidate(
    learning_candidate_id: str,
    body: KnowledgePromotionCreate,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> KnowledgePromotionOut:
    if not _is_valid_uuid(learning_candidate_id):
        raise HTTPException(404, f"learning candidate not found: {learning_candidate_id!r}")

    # Derive actor from auth context — never accept actor from request body
    actor = getattr(_auth, "subject", None) or getattr(_auth, "scope", None) or "platform_web"

    # Reject if Hermes is calling (hermes_service must not promote)
    if getattr(_auth, "scope", "") == "hermes_service":
        raise HTTPException(403, "hermes_service cannot promote learning candidates")

    from ...core.obsidian_writer import promote_to_knowledge

    result = promote_to_knowledge(
        learning_candidate_id=learning_candidate_id,
        actor=actor,
        reason=body.reason,
        idempotency_key=idempotency_key,
        force_new_version=body.force_new_version,
    )

    if result["status"] == "FAILED":
        error_msg = result.get("error", "promotion failed")
        # APPROVED guard violation → 422; other failures → 503
        if "not APPROVED" in error_msg or "not found" in error_msg:
            status_code = 422
        else:
            status_code = 503
        raise HTTPException(status_code, error_msg)

    return _promotion_result_to_out(result, learning_candidate_id, actor, body.reason)


def _promotion_result_to_out(result: dict, candidate_id: str, actor: str, reason: Optional[str]) -> KnowledgePromotionOut:
    from .enums import PromotionStatus as _PS, ObsidianStatus as _OS
    try:
        promo_status = _PS(result["status"])
    except ValueError:
        promo_status = _PS.FAILED
    try:
        obs_status = _OS(result.get("obsidian_status", "PENDING"))
    except ValueError:
        obs_status = _OS.PENDING

    return KnowledgePromotionOut(
        id=str(result.get("promotion_id") or ""),
        learning_candidate_id=candidate_id,
        knowledge_id=result.get("knowledge_id"),
        actor=actor,
        reason=reason,
        status=promo_status,
        destination="agency_knowledge",
        document_path=result.get("document_path"),
        document_version=result.get("document_version", 1),
        obsidian_status=obs_status,
        obsidian_url=result.get("obsidian_url"),
        existing_knowledge_id=None,
        error=result.get("error"),
        promoted_at=datetime.now(timezone.utc) if promo_status in (_PS.COMPLETED, _PS.NEW_VERSION) else None,
        created_at=datetime.now(timezone.utc),
    )


# ── GET /learning-candidates/{id}/promotion ───────────────────────────────────

@router.get(
    "/learning-candidates/{learning_candidate_id}/promotion",
    summary="Get promotion status for a learning candidate",
    response_model=Optional[KnowledgePromotionOut],
)
def get_learning_candidate_promotion(
    learning_candidate_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> Optional[KnowledgePromotionOut]:
    if not _is_valid_uuid(learning_candidate_id):
        return None
    db = _get_db()
    try:
        res = (
            db.table("core_knowledge_promotions")
            .select("*")
            .eq("learning_candidate_id", learning_candidate_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
    except Exception:
        raise HTTPException(503, "database error")
    row = res.data[0] if (res and res.data) else None
    if not row:
        return None
    return _promotion_row_to_out(row)


def _promotion_row_to_out(row: dict) -> KnowledgePromotionOut:
    from .enums import PromotionStatus as _PS, ObsidianStatus as _OS
    try:
        promo_status = _PS(row.get("status", "PENDING"))
    except ValueError:
        promo_status = _PS.FAILED
    return KnowledgePromotionOut(
        id=str(row["id"]),
        learning_candidate_id=str(row["learning_candidate_id"]),
        knowledge_id=str(row["knowledge_id"]) if row.get("knowledge_id") else None,
        actor=row.get("actor", ""),
        reason=row.get("reason"),
        status=promo_status,
        destination=row.get("destination", "agency_knowledge"),
        document_path=row.get("document_path"),
        document_version=row.get("document_version", 1),
        obsidian_status=_OS.SKIPPED,
        obsidian_url=None,
        existing_knowledge_id=str(row["existing_knowledge_id"]) if row.get("existing_knowledge_id") else None,
        error=row.get("error"),
        promoted_at=_parse_ts_utc(row.get("promoted_at")),
        created_at=_parse_ts_utc(row.get("created_at")) or datetime.now(timezone.utc),
    )


# ── GET /agency-knowledge ─────────────────────────────────────────────────────
# Hermes reads this as trusted intelligence (SCOPE_READ_ANY).
# Only COMPLETED + NEW_VERSION promotions surface here.

@router.get(
    "/agency-knowledge",
    summary="List Agency Knowledge (Hermes intelligence, human-approved)",
    response_model=list[AgencyKnowledgeOut],
)
def list_agency_knowledge(
    scope: Optional[str] = Query(None, description="CLIENT_ONLY | BUSINESS_MODEL | PLATFORM | AGENCY_WIDE_CANDIDATE"),
    platform: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[AgencyKnowledgeOut]:
    db = _get_db()
    try:
        q = (
            db.table("core_agency_knowledge")
            .select("*")
            .order("promoted_at", desc=True)
            .limit(limit)
        )
        if scope:
            q = q.eq("scope", scope.upper())
        if platform:
            q = q.eq("platform", platform.lower())
        rows = q.execute().data or []
    except Exception as exc:
        logger.error("list_agency_knowledge: DB error: %s", exc)
        raise HTTPException(503, "database error")
    return [_knowledge_row_to_out(r) for r in rows]


# ── GET /agency-knowledge/{id} ────────────────────────────────────────────────

@router.get(
    "/agency-knowledge/{knowledge_id}",
    summary="Single Agency Knowledge document",
    response_model=AgencyKnowledgeOut,
)
def get_agency_knowledge(
    knowledge_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> AgencyKnowledgeOut:
    if not _is_valid_uuid(knowledge_id):
        raise HTTPException(404, f"knowledge not found: {knowledge_id!r}")
    db = _get_db()
    try:
        res = db.table("core_agency_knowledge").select("*").eq("id", knowledge_id).limit(1).execute()
    except Exception:
        raise HTTPException(503, "database error")
    row = res.data[0] if (res and res.data) else None
    if not row:
        raise HTTPException(404, f"knowledge not found: {knowledge_id!r}")
    return _knowledge_row_to_out(row)


def _knowledge_row_to_out(row: dict) -> AgencyKnowledgeOut:
    return AgencyKnowledgeOut(
        id=str(row["id"]),
        learning_candidate_id=str(row["learning_candidate_id"]) if row.get("learning_candidate_id") else None,
        title=row.get("title", ""),
        statement=row.get("statement", ""),
        pattern=row.get("pattern"),
        context=row.get("context") or {},
        observed_outcome=row.get("observed_outcome") or {},
        evidence_refs=row.get("evidence_refs") or [],
        evidence_level=row.get("evidence_level", "OBSERVATION"),
        confidence=row.get("confidence"),
        scope=row.get("scope", "CLIENT_ONLY"),
        client_id=str(row["client_id"]) if row.get("client_id") else None,
        business_model=row.get("business_model"),
        platform=row.get("platform"),
        when_to_apply=row.get("when_to_apply"),
        when_not_to_apply=row.get("when_not_to_apply"),
        limitations=row.get("limitations"),
        source_alert_id=row.get("source_alert_id"),
        source_diagnosis_id=row.get("source_diagnosis_id"),
        source_recommendation_id=row.get("source_recommendation_id"),
        source_action_id=row.get("source_action_id"),
        source_outcome_id=row.get("source_outcome_id"),
        approved_by=row.get("approved_by", ""),
        approved_at=str(row.get("approved_at", "")),
        promoted_by=row.get("promoted_by", ""),
        document_path=row.get("document_path"),
        document_version=row.get("document_version", 1),
        obsidian_status=row.get("obsidian_status", "PENDING"),
        obsidian_url=row.get("obsidian_url"),
        promoted_at=_parse_ts_utc(row.get("promoted_at")) or datetime.now(timezone.utc),
        created_at=_parse_ts_utc(row.get("created_at")) or datetime.now(timezone.utc),
    )


# ── GET /obsidian/readiness ───────────────────────────────────────────────────
# Read-only runtime check: token present, repo exists, branch accessible,
# write permission. Never exposes the token value.

@router.get(
    "/obsidian/readiness",
    summary="Read-only GitHub/Obsidian config check (no file written)",
)
def obsidian_readiness(
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> dict:
    from ...core.obsidian_writer import check_obsidian_readiness
    return check_obsidian_readiness()


@router.post(
    "/knowledge/{knowledge_id}/retry-obsidian",
    summary="Safely retry Obsidian GitHub write for an existing knowledge record without duplicating it (R08)",
)
def retry_knowledge_obsidian_sync(
    knowledge_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> dict:
    if not _is_valid_uuid(knowledge_id):
        raise HTTPException(404, f"knowledge not found: {knowledge_id!r}")
    actor = getattr(_auth, "subject", None) or getattr(_auth, "scope", None) or "platform_web"
    from ...core.obsidian_writer import retry_obsidian_sync

    result = retry_obsidian_sync(knowledge_id, actor=actor)
    if result.get("status") == "NOT_FOUND":
        raise HTTPException(404, result.get("error") or "knowledge not found")
    return result


# ── POST /jobs/{job_id}/replay ────────────────────────────────────────────────
#
# CCR-001: platform_web ADDED — platform operators may trigger replay from the
#   dashboard. hermes_service remains DENIED: Hermes alerts and recommends but does
#   not execute operational retries directly.
#
# audit_log gap (Etapa 4): when called via platform_web, the auth_scope is
#   "platform_web" but the individual human user is not yet available in this
#   endpoint (no session/actor parameter). The implementation MUST record:
#     auth_scope = platform_web | agency_admin
#     actor_id   = dashboard user (available once session auth is wired, Etapa 4)
#     job_replay_of = job_id
#   Until then, actor_id is the scope string — document the gap, do not invent identity.

@router.post(
    "/jobs/{job_id}/replay",
    summary="Re-execute a failed or DEAD job",
    response_model=JobOut,
)
def replay_job(
    job_id: str,
    background_tasks: BackgroundTasks,
    _auth: Annotated[AuthContext, Depends(require_scopes("agency_admin", "platform_web"))] = None,
) -> JobOut:
    # Fetch original job
    try:
        res = _get_db().table("core_job_runs").select("*").eq("id", job_id).limit(1).execute()
        original = res.data[0] if (res and res.data) else None
    except Exception as exc:
        logger.error("replay_job: DB error looking up %s: %s", job_id, exc)
        raise HTTPException(503, detail="database unavailable")
    if not original:
        raise HTTPException(404, detail=f"job not found: {job_id!r}")

    # Parse run_key: core_pipeline:{client_id}:{period_end}[:{any suffix}]
    # Suffix present on replay jobs (e.g. :replay:{id[:8]}) — ignored for parsing.
    run_key = original.get("run_key", "")
    parts = run_key.split(":")
    if len(parts) < 3 or parts[0] != "core_pipeline":
        raise HTTPException(422, detail=f"run_key format not replayable: {run_key!r}")
    client_id = parts[1]
    try:
        from datetime import date as _date
        period_end = _date.fromisoformat(parts[2])
    except ValueError:
        raise HTTPException(422, detail=f"run_key has invalid period_end: {parts[2]!r}")
    period_start = period_end - timedelta(days=6)

    # Insert QUEUED replay record
    from ...core.core_scheduler import _insert_queued_replay, run_core_pipeline_for_client
    new_job_id = _insert_queued_replay(_get_db(), client_id, period_end, replay_of=job_id)

    # Schedule background execution
    background_tasks.add_task(run_core_pipeline_for_client, new_job_id, client_id, period_start, period_end)

    logger.info("replay_job: queued replay %s → new job %s for %s", job_id, new_job_id, client_id)
    return JobOut(
        id=new_job_id,
        job_type="core_pipeline",
        run_key=f"core_pipeline:{client_id}:{period_end.isoformat()}",
        status=JobStatus.QUEUED,
        attempt=1,
        replay_of=job_id,
    )


# ── POST /clients/{client_id}/pipeline/trigger ────────────────────────────────
#
# First-run trigger — creates a new QUEUED job without requiring an existing job.
# Used for multi-client onboarding before the daily scheduler has ever run.
# period_end default: today - 1 (e.g. 2026-10-05 when today=2026-10-06).
# period_start: period_end - 6 days (e.g. 2026-09-29→2026-10-05 for default).
# For LK-equivalent window pass period_end=2026-10-04 → 2026-09-28→2026-10-04.

@router.post(
    "/clients/{client_id}/pipeline/trigger",
    summary="Trigger a first (or fresh) Core pipeline run for a client",
    response_model=JobOut,
)
def trigger_pipeline(
    client_id: str,
    background_tasks: BackgroundTasks,
    period_end_str: Optional[str] = Query(
        None,
        alias="period_end",
        description="ISO date for period_end (default: yesterday). period_start = period_end - 6d.",
    ),
    _auth: Annotated[AuthContext, Depends(require_scopes("agency_admin", "platform_web"))] = None,
) -> JobOut:
    from datetime import date as _date
    from ...core.core_scheduler import run_core_pipeline_for_client

    # Resolve period
    if period_end_str:
        try:
            period_end = _date.fromisoformat(period_end_str)
        except ValueError:
            raise HTTPException(422, detail=f"invalid period_end: {period_end_str!r}")
    else:
        period_end = _date.today() - timedelta(days=1)
    period_start = period_end - timedelta(days=6)

    # Resolve canonical slug (URL may be pixel_id or slug)
    _meta = _load_client_meta(client_id)
    if not _meta:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")
    slug = _meta["client_id"]

    # Insert QUEUED job (no replay_of — first run)
    run_key = f"core_pipeline:{slug}:{period_end.isoformat()}"
    job_id  = str(_uuid_mod.uuid4())
    try:
        ins = _get_db().table("core_job_runs").insert({
            "id":         job_id,
            "job_type":   "core_pipeline",
            "run_key":    run_key,
            "status":     "QUEUED",
            "attempt":    1,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }).execute()
        job_id = ins.data[0]["id"] if ins.data else job_id
    except Exception as exc:
        # Unique constraint = same period already queued/ran; return existing
        logger.warning("trigger_pipeline: job insert failed for %s (%s): %s", slug, run_key, exc)
        try:
            ex = _get_db().table("core_job_runs").select("*").eq("run_key", run_key).limit(1).execute()
            if ex.data:
                row = ex.data[0]
                return JobOut(
                    id=row["id"], job_type=row["job_type"], run_key=row["run_key"],
                    status=JobStatus(row["status"]), attempt=row["attempt"],
                )
        except Exception:
            pass
        raise HTTPException(409, detail=f"job already exists for period {period_end.isoformat()}")

    background_tasks.add_task(run_core_pipeline_for_client, job_id, slug, period_start, period_end)
    logger.info("trigger_pipeline: queued %s for %s (%s→%s)", job_id, slug, period_start, period_end)

    return JobOut(
        id=job_id,
        job_type="core_pipeline",
        run_key=run_key,
        status=JobStatus.QUEUED,
        attempt=1,
    )


# ── GET /clients/{client_id}/meta/insights ────────────────────────────────────
#
# READ-ONLY diagnostic — reads from meta_ad_attributions (pre-aggregated by the
# legacy collector).  Never loads Meta access tokens.  Never writes.
# Hermes cannot reach this endpoint (SCOPE_READ_ANY excludes hermes_service on
# any path that would expose client secrets, but here there are no secrets anyway
# — keeping SCOPE_READ_ANY consistent with other diagnostic routes).

_META_VALID_AGGREGATIONS = frozenset({"daily", "monthly"})
_META_VALID_LEVELS       = frozenset({"account", "campaign", "adset", "ad"})
_META_DB_FETCH_LIMIT     = 50_000   # hard safety cap on total raw rows fetched
_META_PAGE_SIZE          = 1_000    # PostgREST max_rows is typically 1000


@router.get(
    "/clients/{client_id}/meta/insights",
    summary="Meta Ads diagnostic — READ-ONLY insights from meta_ad_attributions",
    response_model=MetaInsightsOut,
)
def get_meta_insights(
    client_id: str,
    date_from: str = Query(..., description="YYYY-MM-DD inclusive start"),
    date_to:   str = Query(..., description="YYYY-MM-DD inclusive end"),
    aggregation: str = Query("daily",    pattern="^(daily|monthly)$"),
    level:       str = Query("campaign", pattern="^(account|campaign|adset|ad)$"),
    limit: int = Query(500, ge=1, le=2000, description="Max rows in response"),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> MetaInsightsOut:
    from collections import defaultdict

    # ── 1. Validate date params ───────────────────────────────────────────────
    try:
        d_from = date.fromisoformat(date_from)
        d_to   = date.fromisoformat(date_to)
    except ValueError:
        raise HTTPException(422, "date_from and date_to must be YYYY-MM-DD")
    if d_from > d_to:
        raise HTTPException(422, "date_from must be <= date_to")

    # ── 2. Resolve client UUID (no token) ─────────────────────────────────────
    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")
    client_uuid = client_meta["id"]

    # ── 3. Load account_id (no token) ────────────────────────────────────────
    account_id = "unknown"
    try:
        acc_res = (
            _get_db().table("clients")
            .select("meta_ad_account_id")
            .eq("id", client_uuid)
            .limit(1)
            .execute()
        )
        if acc_res.data and acc_res.data[0].get("meta_ad_account_id"):
            raw_acc = acc_res.data[0]["meta_ad_account_id"]
            account_id = raw_acc if str(raw_acc).startswith("act_") else f"act_{raw_acc}"
    except Exception as exc:
        logger.warning("get_meta_insights: could not load account_id for %s: %s", client_id, exc)

    # ── 4. Fetch raw rows from meta_ad_attributions (paginated) ──────────────
    # PostgREST silently caps .limit() at its server-side max_rows (typically
    # 1000).  Use .range() in a loop so every page is an explicit window that
    # PostgREST must honour, ensuring no rows are silently dropped.
    raw_rows: list[dict] = []
    try:
        db = _get_db()
        offset = 0
        while len(raw_rows) < _META_DB_FETCH_LIMIT:
            page_res = (
                db.table("meta_ad_attributions")
                .select(
                    "date, campaign_id, campaign_name, "
                    "adset_id, adset_name, ad_id, ad_name, "
                    "spend, impressions, clicks, purchases, purchase_value"
                )
                .eq("client_id", client_uuid)
                .gte("date", d_from.isoformat())
                .lte("date", d_to.isoformat())
                .order("date", desc=False)
                .range(offset, offset + _META_PAGE_SIZE - 1)
                .execute()
            )
            batch = page_res.data or []
            raw_rows.extend(batch)
            if len(batch) < _META_PAGE_SIZE:
                break   # last page — no more rows
            offset += _META_PAGE_SIZE
    except Exception as exc:
        logger.error("get_meta_insights: DB error for %s: %s", client_id, exc)
        raise HTTPException(503, "database unavailable")

    # ── 5. NO_DATA short-circuit ──────────────────────────────────────────────
    request_id = str(_uuid_mod.uuid4())
    if not raw_rows:
        return MetaInsightsOut(
            client_id=client_id,
            account_id=account_id,
            date_from=date_from,
            date_to=date_to,
            aggregation=aggregation,
            level=level,
            rows=[],
            row_count=0,
            note=f"NO_DATA: no rows in meta_ad_attributions for {client_id!r} between {date_from} and {date_to}",
            request_id=request_id,
        )

    # ── 6. Aggregate in Python ───────────────────────────────────────────────
    # key: (period_str, campaign_id|None, campaign_name|None,
    #        adset_id|None, adset_name|None, ad_id|None, ad_name|None)
    # The level controls which entity fields are kept (others set to None).

    def _period_key(row_date: str) -> str:
        if aggregation == "monthly":
            return row_date[:7]   # YYYY-MM
        return row_date           # YYYY-MM-DD

    def _entity_key(r: dict) -> tuple:
        if level == "account":
            return (None, None, None, None, None, None)
        if level == "campaign":
            return (r.get("campaign_id"), r.get("campaign_name"), None, None, None, None)
        if level == "adset":
            return (
                r.get("campaign_id"), r.get("campaign_name"),
                r.get("adset_id"), r.get("adset_name"),
                None, None,
            )
        # ad
        return (
            r.get("campaign_id"), r.get("campaign_name"),
            r.get("adset_id"), r.get("adset_name"),
            r.get("ad_id"), r.get("ad_name"),
        )

    Bucket = dict  # typed alias for clarity
    buckets: dict[tuple, Bucket] = defaultdict(lambda: {
        "spend": 0.0, "impressions": 0, "clicks": 0,
        "purchases": 0.0, "purchase_value": 0.0,
        "has_any": False,
    })

    for r in raw_rows:
        pk  = _period_key(str(r["date"]))
        ek  = _entity_key(r)
        key = (pk, *ek)
        b   = buckets[key]
        b["spend"]          += float(r.get("spend") or 0)
        b["impressions"]    += int(r.get("impressions") or 0)
        b["clicks"]         += int(r.get("clicks") or 0)
        b["purchases"]      += float(r.get("purchases") or 0)
        b["purchase_value"] += float(r.get("purchase_value") or 0)
        b["has_any"] = True

    # Sort keys for deterministic output
    sorted_keys = sorted(buckets.keys())
    row_count   = len(sorted_keys)
    truncated   = row_count > limit
    output_keys = sorted_keys[:limit]

    out_rows: list[MetaInsightRow] = []
    for key in output_keys:
        pk, cid, cname, sid, sname, aid, aname = key
        b = buckets[key]
        purchases      = round(b["purchases"], 2)
        purchase_value = round(b["purchase_value"], 2)
        out_rows.append(MetaInsightRow(
            period=pk,
            campaign_id=cid,
            campaign_name=cname,
            adset_id=sid,
            adset_name=sname,
            ad_id=aid,
            ad_name=aname,
            spend=round(b["spend"], 2),
            impressions=b["impressions"],
            clicks=b["clicks"],
            conversions=purchases if purchases > 0 else None,
            conversion_value=purchase_value if purchase_value > 0 else None,
        ))

    note: Optional[str] = None
    if truncated:
        note = f"TRUNCATED: response limited to {limit} rows; {row_count} total available"
    if len(raw_rows) >= _META_DB_FETCH_LIMIT:
        fetch_note = f"DB_FETCH_LIMIT_HIT: only {_META_DB_FETCH_LIMIT} raw rows were loaded; widen date range with care"
        note = f"{note}; {fetch_note}" if note else fetch_note

    return MetaInsightsOut(
        client_id=client_id,
        account_id=account_id,
        date_from=date_from,
        date_to=date_to,
        aggregation=aggregation,
        level=level,
        rows=out_rows,
        row_count=row_count,
        note=note,
        request_id=request_id,
    )


# ── POST /clients/{client_id}/weekly-review/replay ────────────────────────────
#
# Trigger a fresh Weekly Account Review contract for a client.
# Defaults to the most recently completed Mon-Sun week (auto-detected from UTC date).
# Optional period_end param forces a specific week (useful for backfill / testing).
#
# Scope: agency_admin or platform_web (same as pipeline replay).
# Returns: QUEUED job record; execution runs in BackgroundTasks.
# Idempotency: contract write is delete+insert on (client_slug, report_type, period_end).

@router.post(
    "/clients/{client_id}/weekly-review/replay",
    summary="Trigger (or replay) a Weekly Account Review for a client",
    response_model=JobOut,
    status_code=202,
)
def replay_weekly_review(
    client_id: str,
    background_tasks: BackgroundTasks,
    period_end_str: Optional[str] = Query(
        None,
        description="ISO date for period_end (Sunday). Defaults to last completed Sunday.",
    ),
    _auth: Annotated[AuthContext, Depends(require_scopes("agency_admin", "platform_web"))] = None,
) -> JobOut:
    from ...core.weekly_review import (
        execute_weekly_review_replay,
        queue_weekly_review_replay,
        _last_completed_week,
    )

    # Determine period
    if period_end_str:
        try:
            period_end = date.fromisoformat(period_end_str)
        except ValueError:
            raise HTTPException(422, detail=f"invalid period_end: {period_end_str!r}")
    else:
        _, period_end = _last_completed_week()

    period_start = period_end - timedelta(days=6)

    # Resolve canonical slug (URL may be pixel_id or slug)
    _meta = _load_client_meta(client_id)
    if not _meta:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")
    slug = _meta["client_id"]

    # Look for the most recent prior job for this client+period to link as replay_of.
    # If none exists (first-ever run), replay_of stays None — the FK is nullable.
    replay_of: Optional[str] = None
    try:
        prior = (
            _get_db().table("core_job_runs")
            .select("id")
            .eq("job_type", "weekly_review")
            .like("run_key", f"weekly_review:{slug}:{period_end.isoformat()}%")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        if prior and prior.data:
            replay_of = prior.data[0]["id"]
    except Exception as exc:
        logger.warning("replay_weekly_review: prior-job lookup failed for %s: %s", slug, exc)

    # Queue and execute in background
    db = _get_db()
    try:
        new_job_id = queue_weekly_review_replay(db, slug, period_end, replay_of)
    except Exception as exc:
        logger.error("replay_weekly_review: job insert failed for %s: %s", slug, exc)
        raise HTTPException(503, detail=f"failed to queue weekly review job: {exc}")

    background_tasks.add_task(execute_weekly_review_replay, new_job_id, slug, period_end)

    # run_key mirrors _insert_queued_replay format (uses new job_id[:8] suffix)
    run_key = f"weekly_review:{slug}:{period_end.isoformat()}:replay:{new_job_id[:8]}"
    logger.info(
        "replay_weekly_review: queued %s for %s (%s→%s, replay_of=%s)",
        new_job_id, slug, period_start, period_end, replay_of,
    )
    return JobOut(
        id=new_job_id,
        job_type="weekly_review",
        run_key=run_key,
        status=JobStatus.QUEUED,
        attempt=1,
        replay_of=replay_of,
    )


# ── POST /clients/{client_id}/monthly-review/replay ───────────────────────────
#
# Trigger a fresh Monthly Account Review contract for a client.
# Defaults to the most recently completed calendar month (auto-detected from UTC date).
# Optional year/month params force a specific month (useful for backfill / testing).
#
# Scope: agency_admin or platform_web.
# Returns: QUEUED job record; execution runs in BackgroundTasks.
# Idempotency: contract write is delete+insert on (client_slug, report_type='monthly', period_end).

@router.post(
    "/clients/{client_id}/monthly-review/replay",
    summary="Trigger (or replay) a Monthly Account Review for a client",
    response_model=JobOut,
    status_code=202,
)
def replay_monthly_review(
    client_id: str,
    background_tasks: BackgroundTasks,
    year: Optional[int] = Query(None, description="Year of the closed month. Defaults to last completed month."),
    month: Optional[int] = Query(None, description="Month (1-12) of the closed month. Defaults to last completed month."),
    _auth: Annotated[AuthContext, Depends(require_scopes("agency_admin", "platform_web"))] = None,
) -> JobOut:
    from ...core.monthly_review import (
        execute_monthly_review_replay,
        queue_monthly_review_replay,
        _last_completed_month,
        _month_bounds,
    )

    if (year is None) != (month is None):
        raise HTTPException(422, detail="year and month must both be provided or both omitted")

    if year is not None and month is not None:
        if not (1 <= month <= 12):
            raise HTTPException(422, detail=f"invalid month: {month!r}")
        if year < 2020 or year > 2100:
            raise HTTPException(422, detail=f"invalid year: {year!r}")
    else:
        year, month = _last_completed_month()

    # Resolve canonical slug (URL may be pixel_id or slug)
    _meta = _load_client_meta(client_id)
    if not _meta:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")
    slug = _meta["client_id"]

    _, period_end = _month_bounds(year, month)

    # Look for the most recent prior job for this client+period to link as replay_of.
    # If none exists (first-ever run), replay_of stays None — the FK is nullable.
    replay_of: Optional[str] = None
    try:
        prior = (
            _get_db().table("core_job_runs")
            .select("id")
            .eq("job_type", "monthly_review")
            .like("run_key", f"monthly_review:{slug}:{period_end.isoformat()}%")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        if prior and prior.data:
            replay_of = prior.data[0]["id"]
    except Exception as exc:
        logger.warning("replay_monthly_review: prior-job lookup failed for %s: %s", slug, exc)

    db = _get_db()
    try:
        new_job_id = queue_monthly_review_replay(db, slug, year, month, replay_of)
    except Exception as exc:
        logger.error("replay_monthly_review: job insert failed for %s: %s", slug, exc)
        raise HTTPException(503, detail=f"failed to queue monthly review job: {exc}")

    background_tasks.add_task(execute_monthly_review_replay, new_job_id, slug, year, month)

    # run_key mirrors _insert_queued_replay format (uses new job_id[:8] suffix)
    run_key = f"monthly_review:{slug}:{period_end.isoformat()}:replay:{new_job_id[:8]}"
    logger.info(
        "replay_monthly_review: queued %s for %s (%d-%02d, replay_of=%s)",
        new_job_id, slug, year, month, replay_of,
    )
    return JobOut(
        id=new_job_id,
        job_type="monthly_review",
        run_key=run_key,
        status=JobStatus.QUEUED,
        attempt=1,
        replay_of=replay_of,
    )


# ── Balance monitoring ─────────────────────────────────────────────────────────

@router.get(
    "/clients/{client_id}/balance",
    response_model=ClientBalanceOut,
    summary="Latest balance snapshots for a client's prepaid ad accounts",
)
def get_client_balance(
    client_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> ClientBalanceOut:
    db = _get_db()

    # Resolve client (URL may be pixel_id or canonical slug)
    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")
    slug = client_meta["client_id"]

    try:
        client_res = (
            db.table("clients")
            .select("google_prepaid, meta_prepaid")
            .eq("client_id", slug)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        logger.error("get_client_balance: DB error for %s: %s", client_id, exc)
        raise HTTPException(503, detail="database unavailable")

    client_row  = client_res.data[0] if (client_res and client_res.data) else {}
    any_prepaid = bool(client_row.get("google_prepaid") or client_row.get("meta_prepaid"))

    try:
        snaps_res = (
            db.table("core_balance_snapshots")
            .select(
                "platform, billing_model, collection_status, balance, balance_status, "
                "threshold_low, threshold_critical, currency, snapshot_at, error, "
                "avg_daily_spend, spend_avg_window_days, spend_data_days, estimated_days_remaining"
            )
            .eq("client_id", slug)
            .order("snapshot_at", desc=True)
            .limit(20)
            .execute()
        )
        rows = snaps_res.data or []
    except Exception as exc:
        logger.error("get_client_balance: snapshot load failed %s: %s", client_id, exc)
        raise HTTPException(503, detail="database unavailable")

    seen: set[str] = set()
    snapshots: list[BalanceSnapshotOut] = []
    for row in rows:
        p = row.get("platform", "")
        if p in seen:
            continue
        seen.add(p)
        snapshots.append(BalanceSnapshotOut(
            platform=p,
            billing_model=row.get("billing_model"),
            collection_status=row.get("collection_status"),
            balance_available=row.get("balance"),
            balance_status=row.get("balance_status", "NO_DATA"),
            threshold_low=row.get("threshold_low"),
            threshold_critical=row.get("threshold_critical"),
            currency=row.get("currency"),
            spend_daily_reference=row.get("avg_daily_spend"),
            spend_avg_window_days=row.get("spend_avg_window_days"),
            spend_data_days=row.get("spend_data_days"),
            estimated_days_remaining=row.get("estimated_days_remaining"),
            source_state=row.get("collection_status"),
            collected_at=row.get("snapshot_at"),
            error=row.get("error"),
        ))

    return ClientBalanceOut(
        client_id=client_id,
        snapshots=snapshots,
        any_prepaid=any_prepaid,
        monitoring_enabled=any_prepaid,
    )


@router.post(
    "/clients/{client_id}/balance/trigger",
    response_model=BalanceTriggerOut,
    status_code=200,
    summary="Run an on-demand balance check for a client (synchronous)",
)
def trigger_client_balance(
    client_id: str,
    platform: Optional[str] = Query(None, description="google | meta — omit to check all prepaid"),
    _auth: Annotated[AuthContext, Depends(require_scopes("agency_admin", "platform_web"))] = None,
) -> BalanceTriggerOut:
    if platform and platform not in ("google", "meta"):
        raise HTTPException(422, detail=f"platform must be 'google' or 'meta', got {platform!r}")

    from ...core.balance_monitor import trigger_balance_check

    result = trigger_balance_check(client_id, platform=platform)
    if "error" in result and not result.get("platforms"):
        if "not found" in str(result.get("error", "")):
            raise HTTPException(404, detail=result["error"])
        raise HTTPException(503, detail=result["error"])

    return BalanceTriggerOut(
        client_id=client_id,
        triggered_at=datetime.now(timezone.utc),
        platforms=result.get("platforms", {}),
    )


# ── GET /clients/{client_id}/budget/config ─────────────────────────────────────

@router.get(
    "/clients/{client_id}/budget/config",
    summary="List budget configs for a client",
    response_model=BudgetConfigListOut,
)
def get_budget_config(
    client_id: str,
    period_label: Optional[str] = Query(default=None, description="Filter by YYYY-MM"),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> BudgetConfigListOut:
    slug = _resolve_slug(client_id)
    if not slug:
        raise HTTPException(404, detail=f"client not found: {client_id}")
    sb = _get_db()
    try:
        q = (
            sb.table("core_budget_config")
            .select("id, client_id, platform, period_label, monthly_budget, currency, monitoring_enabled, write_meta, created_at, updated_at")
            .eq("client_id", slug)
            .order("period_label", desc=True)
        )
        if period_label:
            q = q.eq("period_label", period_label)
        res = q.execute()
        rows = res.data or []
    except Exception as exc:
        raise HTTPException(503, detail=f"budget config load failed: {exc}")

    configs = [
        BudgetConfigOut(
            id=str(r["id"]),
            client_id=r["client_id"],
            platform=r["platform"],
            period_label=r["period_label"],
            monthly_budget=float(r["monthly_budget"]),
            currency=r.get("currency") or "BRL",
            monitoring_enabled=bool(r.get("monitoring_enabled", True)),
            write_meta=r.get("write_meta"),
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )
        for r in rows
    ]
    return BudgetConfigListOut(client_id=client_id, configs=configs)


# ── PUT /clients/{client_id}/budget/config ─────────────────────────────────────

@router.put(
    "/clients/{client_id}/budget/config",
    summary="Upsert budget config for a client/platform/period",
    response_model=BudgetConfigOut,
)
def put_budget_config(
    client_id: str,
    body: BudgetConfigIn,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> BudgetConfigOut:
    # Resolve pixel_id URL param to FK-safe client_id slug
    slug = _resolve_slug(client_id)
    if not slug:
        raise HTTPException(404, detail=f"client not found: {client_id}")
    sb = _get_db()

    write_meta = {
        "actor":      body.actor,
        "provenance": body.provenance,
        "reason":     body.reason,
        "written_at": datetime.now(timezone.utc).isoformat(),
    }
    if idempotency_key:
        write_meta["idempotency_key"] = idempotency_key

    payload = {
        "client_id":          slug,
        "platform":           body.platform,
        "period_label":       body.period_label,
        "monthly_budget":     body.monthly_budget,
        "currency":           body.currency,
        "monitoring_enabled": body.monitoring_enabled,
        "write_meta":         write_meta,
        "updated_at":         datetime.now(timezone.utc).isoformat(),
    }

    try:
        res = (
            sb.table("core_budget_config")
            .upsert(payload, on_conflict="client_id,platform,period_label")
            .execute()
        )
        row = res.data[0] if res.data else None
    except Exception as exc:
        raise HTTPException(503, detail=f"budget config upsert failed: {exc}")

    if not row:
        raise HTTPException(503, detail="upsert returned no row")

    return BudgetConfigOut(
        id=str(row["id"]),
        client_id=row["client_id"],
        platform=row["platform"],
        period_label=row["period_label"],
        monthly_budget=float(row["monthly_budget"]),
        currency=row.get("currency") or "BRL",
        monitoring_enabled=bool(row.get("monitoring_enabled", True)),
        write_meta=row.get("write_meta"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


# ── GET /clients/{client_id}/pacing ───────────────────────────────────────────

@router.get(
    "/clients/{client_id}/pacing",
    summary="Pacing contract — budget + target + balance for current month",
    response_model=PacingContract,
)
def get_pacing_contract(
    client_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> PacingContract:
    import calendar as _cal

    sb    = _get_db()
    now   = datetime.now(timezone.utc)
    today = now.date()
    year, month        = today.year, today.month
    days_in_month      = _cal.monthrange(year, month)[1]
    days_elapsed       = today.day - 1
    period_label       = f"{year:04d}-{month:02d}"
    first_day          = today.replace(day=1)
    elapsed_pct        = days_elapsed / days_in_month if days_in_month > 0 else 0.0

    # Resolve client (URL may be pixel_id or canonical slug)
    client_row = _load_client_meta(client_id)
    if not client_row:
        raise HTTPException(404, detail=f"client not found: {client_id}")
    client_uuid: str = client_row["id"]
    slug        = client_row.get("client_id") or client_id

    # ── Budget configs ────────────────────────────────────────────────────────
    try:
        cfg_res = (
            sb.table("core_budget_config")
            .select("platform, monthly_budget, currency, monitoring_enabled")
            .eq("client_id", slug)
            .eq("period_label", period_label)
            .execute()
        )
        cfg_rows = cfg_res.data or []
    except Exception:
        cfg_rows = []

    # ── MTD spend per channel ─────────────────────────────────────────────────
    try:
        spend_res = (
            sb.table("ad_spend")
            .select("channel, spend, conversions, conversion_value")
            .eq("client_id", client_uuid)
            .gte("date", first_day.isoformat())
            .lt("date", today.isoformat())
            .execute()
        )
        spend_rows = spend_res.data or []
    except Exception:
        spend_rows = []

    spend_by_ch: dict[str, float] = {}
    for r in spend_rows:
        ch = str(r.get("channel") or "")
        spend_by_ch[ch] = spend_by_ch.get(ch, 0.0) + float(r.get("spend") or 0)

    _ch_map = {"google": "google_ads", "meta": "meta_ads"}

    # ── Build budget pacing entries ───────────────────────────────────────────
    budget_list: list[PlatformBudgetPacing] = []
    cfg_platforms = {r["platform"] for r in cfg_rows}

    for platform in ("google", "meta"):
        channel    = _ch_map[platform]
        spend_mtd  = spend_by_ch.get(channel, 0.0)
        cfg        = next((r for r in cfg_rows if r["platform"] == platform), None)
        monthly_budget = float(cfg["monthly_budget"]) if cfg else None
        currency       = (cfg.get("currency") or "BRL") if cfg else "BRL"

        if monthly_budget and monthly_budget > 0 and days_elapsed >= 3:
            expected  = monthly_budget * elapsed_pct
            ratio     = spend_mtd / expected if expected > 0 else None
            remaining = monthly_budget - spend_mtd
            projected = (spend_mtd / days_elapsed * days_in_month) if days_elapsed > 0 else None
            if ratio is None:
                status = "UNKNOWN"
            elif ratio < 0.90:
                status = "UNDER_PACE"
            elif ratio > 1.10:
                status = "OVER_PACE"
            else:
                status = "ON_PACE"
        else:
            expected = projected = remaining = ratio = None
            status = "UNKNOWN"

        if platform in cfg_platforms or spend_mtd > 0:
            budget_list.append(PlatformBudgetPacing(
                platform=platform,
                monthly_budget=monthly_budget,
                currency=currency,
                spend_mtd=round(spend_mtd, 2),
                expected_spend_to_date=round(expected, 2) if expected else None,
                pacing_ratio=round(ratio, 4) if ratio else None,
                remaining_budget=round(remaining, 2) if remaining is not None else None,
                projected_month_end_spend=round(projected, 2) if projected else None,
                budget_status=status,
            ))

    # ── Target pacing entries ─────────────────────────────────────────────────
    try:
        tt_res = (
            sb.table("core_client_truth")
            .select("target_truth")
            .eq("client_id", slug)
            .order("valid_from", desc=True)
            .limit(1)
            .execute()
        )
        raw_tt = (tt_res.data[0].get("target_truth") or {}) if tt_res.data else {}
        target_truth: dict = raw_tt if isinstance(raw_tt, dict) else {}
    except Exception:
        target_truth = {}

    # MTD revenue from orders
    mtd_revenue: Optional[float] = None
    try:
        from ...database import paginate_query

        ord_rows = paginate_query(
            lambda: (
                sb.table("orders")
                .select("total_price")
                .eq("client_id", client_uuid)
                .in_("financial_status", ["paid", "partially_refunded"])
                .gte("created_at", first_day.isoformat())
                .lt("created_at", today.isoformat())
                .order("id")
            )
        )
        if ord_rows:
            mtd_revenue = sum(float(o.get("total_price") or 0) for o in ord_rows)
    except Exception:
        pass

    mtd_conv: dict[str, float] = {}
    for r in spend_rows:
        ch = str(r.get("channel") or "")
        mtd_conv[ch] = mtd_conv.get(ch, 0.0) + float(r.get("conversions") or 0)
    mtd_total_spend = sum(spend_by_ch.values())

    _vol_actuals: dict[str, Optional[float]] = {
        "revenue_business":  mtd_revenue,
        "google_conversions": mtd_conv.get("google_ads"),
        "meta_conversions":   mtd_conv.get("meta_ads"),
        "leads":              mtd_conv.get("google_ads"),
    }

    targets_list: list[TargetPacingEntry] = []
    for key, tt_entry in target_truth.items():
        if not isinstance(tt_entry, dict) or "target" not in tt_entry:
            continue
        target_val = float(tt_entry["target"])
        period_tag = (tt_entry.get("period") or "").lower()
        unit       = tt_entry.get("unit") or tt_entry.get("currency") or ""

        is_volume     = key in _vol_actuals
        is_efficiency = key in ("mer", "roas_google", "roas_meta", "google_roas_ecommerce",
                                "cpa_google", "cpa_meta", "google_cpa_ecommerce")

        if is_volume and period_tag == "monthly" and days_elapsed >= 5:
            actual = _vol_actuals.get(key)
            if actual is None:
                targets_list.append(TargetPacingEntry(
                    metric_key=key, target=target_val, unit=unit,
                    actual=None, target_status="UNKNOWN",
                ))
                continue
            expected_td = target_val * elapsed_pct
            attainment  = actual / expected_td if expected_td > 0 else None
            projected   = (actual / days_elapsed * days_in_month) if days_elapsed > 0 else None
            if attainment is None:
                status = "UNKNOWN"
            elif attainment >= 1.0:
                status = "EXCEEDED"
            elif attainment >= 0.90:
                status = "ON_PACE"
            elif attainment >= 0.85:
                status = "BELOW_PACE"
            else:
                status = "AT_RISK"
            targets_list.append(TargetPacingEntry(
                metric_key=key, target=target_val, unit=unit,
                actual=round(actual, 2),
                expected_target_to_date=round(expected_td, 2) if expected_td else None,
                attainment_pct=round(attainment, 4) if attainment else None,
                projected_target_value=round(projected, 2) if projected else None,
                target_status=status,
            ))
        elif is_volume:
            targets_list.append(TargetPacingEntry(
                metric_key=key, target=target_val, unit=unit,
                actual=_vol_actuals.get(key),
                target_status="UNKNOWN",
            ))
        elif is_efficiency and key == "mer" and mtd_total_spend > 0 and mtd_revenue is not None:
            actual_mer = mtd_revenue / mtd_total_spend
            status = "ON_PACE" if actual_mer >= target_val * 0.90 else "BELOW_PACE"
            targets_list.append(TargetPacingEntry(
                metric_key=key, target=target_val, unit=unit,
                actual=round(actual_mer, 4),
                target_status=status,
            ))
        elif is_efficiency:
            targets_list.append(TargetPacingEntry(
                metric_key=key, target=target_val, unit=unit,
                actual=None, target_status="UNKNOWN",
            ))

    # ── Balance summary ───────────────────────────────────────────────────────
    try:
        bal_res = (
            sb.table("core_balance_snapshots")
            .select("platform, balance, balance_status, estimated_days_remaining, currency")
            .eq("client_id", slug)
            .order("snapshot_at", desc=True)
            .limit(10)
            .execute()
        )
        bal_rows = bal_res.data or []
    except Exception:
        bal_rows = []

    seen_platforms: set[str] = set()
    balance_list: list[PlatformBalanceSummary] = []
    for r in bal_rows:
        p = r.get("platform", "")
        if p in seen_platforms:
            continue
        seen_platforms.add(p)
        balance_list.append(PlatformBalanceSummary(
            platform=p,
            balance=float(r["balance"]) if r.get("balance") is not None else None,
            balance_status=r.get("balance_status") or "UNKNOWN",
            estimated_days_remaining=float(r["estimated_days_remaining"]) if r.get("estimated_days_remaining") is not None else None,
            currency=r.get("currency"),
        ))

    return PacingContract(
        client_id=client_id,
        period_label=period_label,
        computed_at=now,
        budget=budget_list,
        targets=targets_list,
        balance=balance_list,
    )



# ══════════════════════════════════════════════════════════════════════════════
# PHASE 2 — Tasks
#
# Canonical task entity. Core is the source of truth.
# Notion is a sync adapter (Phase 3) — see sync_state / external_task_id.
#
# Scopes:
#   GET  — SCOPE_CLIENT_VIEWER (agencies + clients can read their tasks)
#   POST — SCOPE_PLATFORM_WRITE (human-authored)
#   PUT  — SCOPE_PLATFORM_WRITE
#
# Client-visibility: tasks with visibility_scope=AGENCY_ONLY are filtered out
# when the caller is a client_viewer.
# ══════════════════════════════════════════════════════════════════════════════

def _task_row_to_out(row: dict) -> TaskOut:
    return TaskOut(
        id=str(row["id"]),
        client_id=row["client_id"],
        title=row["title"],
        description=row.get("description"),
        status=TaskStatus(row.get("status", "OPEN")),
        priority=TaskPriority(row.get("priority", "MEDIUM")),
        owner=row.get("owner"),
        due_date=row.get("due_date"),
        source_type=row.get("source_type"),
        source_id=str(row["source_id"]) if row.get("source_id") else None,
        visibility_scope=VisibilityScope(row.get("visibility_scope", "AGENCY_ONLY")),
        external_task_id=row.get("external_task_id"),
        external_system=row.get("external_system"),
        sync_state=NotionSyncState(row.get("sync_state", "none")),
        last_synced_at=row.get("last_synced_at"),
        sync_error=row.get("sync_error"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        completed_at=row.get("completed_at"),
    )


@router.get(
    "/clients/{client_id}/tasks",
    response_model=list[TaskOut],
    summary="List tasks for a client",
)
def list_tasks(
    client_id: str,
    status: Optional[str] = Query(None, description="Filter by status (OPEN|IN_PROGRESS|DONE|ARCHIVED|BLOCKED)"),
    source_type: Optional[str] = Query(None, description="Filter by source_type"),
    _auth: Annotated[AuthContext, Depends(SCOPE_ANY_AUTH)] = None,
) -> list[TaskOut]:
    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")
    slug = meta["client_id"]

    is_client_viewer = (_auth and _auth.scope == "client_viewer")
    if is_client_viewer:
        allowed = _auth.client_ids or []
        if client_id not in allowed and slug not in allowed and meta.get("pixel_id") not in allowed:
            raise HTTPException(403, detail="not authorised for this client")

    db = _get_db()
    q = db.table("core_tasks").select("*").eq("client_id", slug)
    if is_client_viewer:
        q = q.eq("visibility_scope", "CLIENT_VISIBLE")
    if status:
        q = q.eq("status", status.upper())
    if source_type:
        q = q.eq("source_type", source_type.lower())
    rows = (q.order("created_at", desc=True).limit(200).execute().data or [])
    return [_task_row_to_out(r) for r in rows]


@router.post(
    "/clients/{client_id}/tasks",
    response_model=TaskOut,
    status_code=201,
    summary="Create a task for a client",
)
def create_task(
    client_id: str,
    body: TaskCreate,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    _auth: Annotated[AuthContext, Depends(SCOPE_HERMES_PROPOSAL_WRITE)] = None,
) -> TaskOut:
    vis_val = (
        body.visibility_scope.value
        if hasattr(body.visibility_scope, "value")
        else str(body.visibility_scope)
    )
    if _auth and _auth.scope == "hermes_service":
        raw_status = (body.status or "").strip().upper()
        if raw_status and raw_status not in ("OPEN", "PENDING", "PROPOSED"):
            raise HTTPException(
                422,
                detail="hermes_service can only create tasks in pending/proposal state",
            )
        if body.owner and str(body.owner).strip():
            raise HTTPException(403, detail="hermes_service cannot assign task owner")
        if body.due_date is not None:
            raise HTTPException(403, detail="hermes_service cannot set task due_date")
        if vis_val != "AGENCY_ONLY":
            raise HTTPException(
                403,
                detail="hermes_service cannot publish tasks to clients (AGENCY_ONLY required)",
            )

    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")
    slug = meta["client_id"]

    now = datetime.now(timezone.utc).isoformat()
    row = {
        "client_id":        slug,
        "title":            body.title,
        "description":      body.description,
        "status":           "OPEN",
        "priority":         body.priority.value if hasattr(body.priority, "value") else str(body.priority),
        "owner":            None if (_auth and _auth.scope == "hermes_service") else body.owner,
        "due_date":         None if (_auth and _auth.scope == "hermes_service") else (body.due_date.isoformat() if body.due_date else None),
        "source_type":      (body.source_type.value if hasattr(body.source_type, "value") else str(body.source_type)) if body.source_type else None,
        "source_id":        str(body.source_id) if body.source_id else None,
        "visibility_scope": "AGENCY_ONLY" if (_auth and _auth.scope == "hermes_service") else vis_val,
        "sync_state":       "none",
        "created_at":       now,
        "updated_at":       now,
    }
    try:
        res = _get_db().table("core_tasks").insert(row).execute()
        created = res.data[0]
    except Exception as exc:
        logger.error("create_task: insert failed for %s: %s", slug, exc)
        raise HTTPException(503, detail="task creation failed")
    return _task_row_to_out(created)


@router.get(
    "/tasks/{task_id}",
    response_model=TaskOut,
    summary="Get task detail",
)
def get_task(
    task_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_ANY_AUTH)] = None,
) -> TaskOut:
    db = _get_db()
    try:
        res = db.table("core_tasks").select("*").eq("id", task_id).limit(1).execute()
        rows = res.data or []
    except Exception as exc:
        raise HTTPException(503, detail=f"db error: {exc}")
    if not rows:
        raise HTTPException(404, detail=f"task not found: {task_id!r}")
    row = rows[0]
    if _auth and _auth.scope == "client_viewer":
        allowed = _auth.client_ids or []
        meta = _load_client_meta(row["client_id"])
        if (row["client_id"] not in allowed and
                (not meta or meta.get("pixel_id") not in allowed)):
            raise HTTPException(403, detail="not authorised for this task")
        if row.get("visibility_scope") != "CLIENT_VISIBLE":
            raise HTTPException(403, detail="task is agency-only")
    return _task_row_to_out(row)


@router.put(
    "/tasks/{task_id}",
    response_model=TaskOut,
    summary="Update a task",
)
def update_task(
    task_id: str,
    body: TaskUpdate,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> TaskOut:
    db = _get_db()
    res = db.table("core_tasks").select("id, status").eq("id", task_id).limit(1).execute()
    if not (res and res.data):
        raise HTTPException(404, detail=f"task not found: {task_id!r}")

    patch: dict = {"updated_at": datetime.now(timezone.utc).isoformat()}
    content_changed = False
    for field_name in ("title", "description", "owner"):
        val = getattr(body, field_name, None)
        if val is not None:
            patch[field_name] = val.strip() if isinstance(val, str) and field_name == "owner" else val
            if field_name == "owner" and patch[field_name] == "":
                patch[field_name] = None
            content_changed = True
    for field_name in ("sync_error", "external_task_id", "external_system"):
        val = getattr(body, field_name, None)
        if val is not None:
            patch[field_name] = val
    if body.status is not None:
        patch["status"] = body.status.value if hasattr(body.status, "value") else str(body.status)
        if body.status in (TaskStatus.DONE, TaskStatus.ARCHIVED):
            patch["completed_at"] = patch["updated_at"]
        content_changed = True
    if body.priority is not None:
        patch["priority"] = body.priority.value if hasattr(body.priority, "value") else str(body.priority)
        content_changed = True
    if body.visibility_scope is not None:
        patch["visibility_scope"] = body.visibility_scope.value if hasattr(body.visibility_scope, "value") else str(body.visibility_scope)
    if body.due_date is not None:
        patch["due_date"] = body.due_date.isoformat()
        content_changed = True
    if body.sync_state is not None:
        patch["sync_state"] = body.sync_state.value if hasattr(body.sync_state, "value") else str(body.sync_state)
        if body.sync_state == NotionSyncState.SYNCED:
            patch["last_synced_at"] = patch["updated_at"]
            patch["sync_error"] = None
    elif content_changed:
        # Mark pending so the 5-min `notion_sync_pending` job pushes Platform edits back to Notion
        patch["sync_state"] = "pending"

    try:
        updated = db.table("core_tasks").update(patch).eq("id", task_id).execute()
        return _task_row_to_out(updated.data[0])
    except Exception as exc:
        logger.error("update_task: patch failed for %s: %s", task_id, exc)
        raise HTTPException(503, detail="task update failed")


@router.post(
    "/clients/{client_id}/tasks/from-source",
    summary="Idempotently create a task from an alert or recommendation (no duplicates)",
)
def create_task_from_source(
    client_id: str,
    payload: dict,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> dict:
    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")
    slug = meta["client_id"]
    client_uuid = str(meta.get("id") or "")

    source_type = str(payload.get("source_type") or "").strip().lower()
    source_id = str(payload.get("source_id") or "").strip()
    if source_type not in ("alert", "recommendation"):
        raise HTTPException(422, detail="source_type must be 'alert' or 'recommendation'")
    if not source_id:
        raise HTTPException(422, detail="source_id is required")

    db = _get_db()
    # Deduplicate by (source_type, source_id) for this client (matching slug or legacy UUID)
    client_keys = [k for k in (slug, client_uuid) if k]
    existing_res = (
        db.table("core_tasks")
        .select("*")
        .in_("client_id", client_keys)
        .eq("source_type", source_type)
        .eq("source_id", source_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    if existing_res and existing_res.data:
        return {
            "created": False,
            "task": _task_row_to_out(existing_res.data[0]).model_dump(mode="json"),
        }

    title = str(payload.get("title") or "").strip()
    description = payload.get("description")
    if not title:
        # Resolve title/description from canonical source table if omitted
        src_table = "alerts" if source_type == "alert" else "core_recommendations"
        src_res = db.table(src_table).select("*").eq("id", source_id).limit(1).execute()
        src_row = (src_res.data or [None])[0]
        if not src_row:
            raise HTTPException(404, detail=f"{source_type} not found: {source_id!r}")
        title = str(src_row.get("title") or f"{source_type}:{source_id[:8]}")
        if description is None:
            description = src_row.get("message") or src_row.get("action") or src_row.get("rationale")

    raw_prio = str(payload.get("priority") or "MEDIUM").strip().upper()
    if raw_prio not in ("LOW", "MEDIUM", "HIGH", "URGENT"):
        raw_prio = "MEDIUM"
    owner = (str(payload.get("owner") or "").strip() or None)
    due_date = (str(payload.get("due_date") or "").strip() or None)
    now = datetime.now(timezone.utc).isoformat()

    row = {
        "client_id":        slug,
        "title":            title[:300],
        "description":      str(description)[:2000] if description else None,
        "status":           "OPEN",
        "priority":         raw_prio,
        "owner":            owner,
        "due_date":         due_date,
        "source_type":      source_type,
        "source_id":        source_id,
        "visibility_scope": "AGENCY_ONLY",
        "sync_state":       "pending",
        "created_at":       now,
        "updated_at":       now,
    }
    try:
        res = db.table("core_tasks").insert(row).execute()
        created = res.data[0]
    except Exception as exc:
        logger.error("create_task_from_source: insert failed for %s: %s", slug, exc)
        raise HTTPException(503, detail="task creation failed")
    return {
        "created": True,
        "task": _task_row_to_out(created).model_dump(mode="json"),
    }


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 5 — Meetings
#
# Provider-agnostic meeting pipeline.
# Entities: core_meetings → core_meeting_transcripts → core_meeting_summaries
# Tasks created from meetings use the canonical Task entity (Phase 2).
#
# Scopes:
#   GET  — SCOPE_READ_ANY  (agency-only for now)
#   POST — SCOPE_PLATFORM_WRITE
# ══════════════════════════════════════════════════════════════════════════════

def _claude_processor_status() -> str:
    import os
    if not os.getenv("ANTHROPIC_API_KEY"):
        return "UNAVAILABLE_NO_KEY"
    # Set ANTHROPIC_CREDITS_OK=true in Railway env when credits are restored.
    if os.getenv("ANTHROPIC_CREDITS_OK", "").lower() in ("1", "true", "yes"):
        return "LIVE"
    return "DEGRADED_BLOCKED_CREDITS"

def _meeting_row_to_out(
    row: dict,
    summary: Optional[dict] = None,
    *,
    client_safe_only: bool = False,
) -> MeetingOut:
    import json as _json
    parts = row.get("participants") or []
    if isinstance(parts, str):
        try:
            parts = _json.loads(parts)
        except Exception:
            parts = []
    return MeetingOut(
        id=str(row["id"]),
        client_id=row["client_id"],
        provider=MeetingProvider(row.get("provider", "manual")),
        external_id=row.get("external_id"),
        title=row["title"],
        started_at=row.get("started_at"),
        ended_at=row.get("ended_at"),
        participants=[MeetingParticipant(**p) if isinstance(p, dict) else p for p in parts],
        recording_url=row.get("recording_url"),
        transcript_status=TranscriptStatus(row.get("transcript_status", "none")),
        processing_status=MeetingProcessingStatus(row.get("processing_status", "pending")),
        summary=_summary_row_to_out(summary, client_safe_only=client_safe_only) if summary else None,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _summary_row_to_out(row: dict, *, client_safe_only: bool = False) -> MeetingSummaryOut:
    import json as _json

    def _parse_jsonb(v):
        """Supabase returns jsonb as already-parsed Python objects; strings need parsing."""
        if isinstance(v, str):
            try:
                return _json.loads(v)
            except Exception:
                return []
        return v or []

    client_summary = row.get("client_summary") or row.get("summary")
    raw_internal_risks = row.get("internal_risks")
    if raw_internal_risks is None:
        raw_internal_risks = row.get("risks")

    internal_risks = [] if client_safe_only else _parse_jsonb(raw_internal_risks)
    internal_notes_raw = [] if client_safe_only else _parse_jsonb(row.get("internal_agency_notes"))
    internal_notes = [str(n) for n in internal_notes_raw if n]

    return MeetingSummaryOut(
        id=str(row["id"]),
        meeting_id=str(row["meeting_id"]),
        summary=client_summary,
        client_summary=client_summary,
        decisions=_parse_jsonb(row.get("decisions")),
        open_questions=_parse_jsonb(row.get("open_questions")),
        commitments=_parse_jsonb(row.get("commitments")),
        follow_ups=_parse_jsonb(row.get("follow_ups")),
        risks=[] if client_safe_only else internal_risks,
        internal_risks=internal_risks,
        internal_agency_notes=internal_notes,
        tasks_created=[] if client_safe_only else _parse_jsonb(row.get("tasks_created")),
        minutes_status=str(row.get("minutes_status") or "DRAFT"),
        approved_by=None if client_safe_only else row.get("approved_by"),
        approved_at=None if client_safe_only else row.get("approved_at"),
        sent_at=row.get("sent_at"),
        sent_to=[] if client_safe_only else _parse_jsonb(row.get("sent_to")),
        processor=row.get("processor", "manual"),
        created_at=row["created_at"],
    )


@router.get(
    "/clients/{client_id}/meetings",
    response_model=list[MeetingOut],
    summary="List meetings for a client",
)
def list_meetings(
    client_id: str,
    limit: int = Query(50, le=200),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[MeetingOut]:
    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")
    slug = meta["client_id"]
    db = _get_db()
    rows = (
        db.table("core_meetings").select("*")
        .eq("client_id", slug)
        .order("started_at", desc=True)
        .limit(limit)
        .execute().data or []
    )
    summaries_by_mid: dict[str, dict] = {}
    meeting_ids = [str(r["id"]) for r in rows if r.get("id")]
    if meeting_ids:
        try:
            s_res = (
                db.table("core_meeting_summaries").select("*")
                .in_("meeting_id", meeting_ids)
                .order("created_at", desc=True)
                .execute()
            )
            for s in (s_res.data or []):
                mid = str(s.get("meeting_id") or "")
                if mid and mid not in summaries_by_mid:
                    summaries_by_mid[mid] = s
        except Exception as exc:
            logger.debug("list_meetings: batch summary load skipped: %s", exc)
    client_safe_only = bool(_auth and _auth.scope == "client_viewer")
    return [
        _meeting_row_to_out(r, summaries_by_mid.get(str(r.get("id") or "")), client_safe_only=client_safe_only)
        for r in rows
    ]


@router.get(
    "/clients/{client_id}/meeting-context",
    summary="Load meeting context for Hermes (recent decisions, action items, open questions)",
)
def get_meeting_context(
    client_id: str,
    limit: int = Query(5, ge=1, le=20),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> dict:
    from ...core.meeting_context import load_meeting_context
    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")
    return load_meeting_context(meta["client_id"], limit=limit)


@router.get(
    "/clients/{client_id}/knowledge-context",
    summary="Load approved knowledge context for Hermes (client + shared learnings)",
)
def get_knowledge_context(
    client_id: str,
    platform: Optional[str] = Query(None, description="Filter by platform (google, meta, …)"),
    limit: int = Query(10, ge=1, le=50),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> dict:
    from ...core.knowledge_retrieval import load_knowledge_context
    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")
    return load_knowledge_context(meta["client_id"], platform=platform, limit=limit)


@router.get(
    "/clients/{client_id}/context-bundle",
    summary="Deterministic consolidated context bundle for Hermes & operators (PRD §8.1 / R05)",
)
def get_client_context_bundle(
    client_id: str,
    period_start: Optional[str] = Query(None, description="ISO YYYY-MM-DD start of analysis window"),
    period_end: Optional[str] = Query(None, description="ISO YYYY-MM-DD end of analysis window"),
    platform: Optional[str] = Query(None, description="Optional channel filter (google, meta)"),
    meeting_limit: int = Query(3, ge=1, le=10, description="Last N meetings to include (default 3)"),
    change_limit: int = Query(15, ge=1, le=50, description="Top N relevant changes (default 15)"),
    outcome_limit: int = Query(10, ge=1, le=30, description="Recent non-superseded outcomes (default 10)"),
    knowledge_limit: int = Query(5, ge=1, le=20, description="Top N approved knowledge items (default 5)"),
    auth: Annotated[AuthContext, Depends(SCOPE_CONTEXT_READ)] = None,
) -> dict:
    from ...core.context_bundle import build_client_context_bundle

    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")

    if auth is not None and auth.client_ids is not None:
        allowed = set(auth.client_ids)
        client_refs = {str(meta.get("id") or ""), str(meta.get("client_id") or ""), str(meta.get("pixel_id") or "")}
        if not (client_refs & allowed):
            raise HTTPException(403, detail="Access denied for this client")

    try:
        return build_client_context_bundle(
            meta["client_id"],
            period_start=period_start,
            period_end=period_end,
            platform=platform,
            meeting_limit=meeting_limit,
            change_limit=change_limit,
            outcome_limit=outcome_limit,
            knowledge_limit=knowledge_limit,
            db=_get_db(),
        )
    except ValueError as exc:
        raise HTTPException(422, detail=f"invalid date parameter: {exc}")
    except LookupError:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")


@router.post(
    "/clients/{client_id}/meetings",
    response_model=MeetingOut,
    status_code=201,
    summary="Create a meeting record",
)
def create_meeting(
    client_id: str,
    body: MeetingCreate,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> MeetingOut:
    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")
    slug = meta["client_id"]
    import json as _json
    now = datetime.now(timezone.utc).isoformat()
    row = {
        "client_id":         slug,
        "provider":          body.provider.value if hasattr(body.provider, "value") else str(body.provider),
        "external_id":       body.external_id,
        "title":             body.title,
        "started_at":        body.started_at.isoformat() if body.started_at else None,
        "ended_at":          body.ended_at.isoformat() if body.ended_at else None,
        "participants":      _json.dumps([p.model_dump(exclude_none=True) for p in (body.participants or [])]),
        "recording_url":     body.recording_url,
        "transcript_status": "none",
        "processing_status": "pending",
        "created_at":        now,
        "updated_at":        now,
    }
    try:
        res = _get_db().table("core_meetings").insert(row).execute()
        created = res.data[0]
    except Exception as exc:
        logger.error("create_meeting: insert failed for %s: %s", slug, exc)
        raise HTTPException(503, detail="meeting creation failed")
    return _meeting_row_to_out(created)


@router.get(
    "/meetings/{meeting_id}",
    response_model=MeetingOut,
    summary="Get meeting detail with latest summary",
)
def get_meeting(
    meeting_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> MeetingOut:
    db = _get_db()
    res = db.table("core_meetings").select("*").eq("id", meeting_id).limit(1).execute()
    rows = res.data or []
    if not rows:
        raise HTTPException(404, detail=f"meeting not found: {meeting_id!r}")
    row = rows[0]
    sum_res = (
        db.table("core_meeting_summaries").select("*")
        .eq("meeting_id", meeting_id)
        .order("created_at", desc=True).limit(1).execute()
    )
    summary = (sum_res.data or [None])[0]
    client_safe_only = bool(_auth and _auth.scope == "client_viewer")
    return _meeting_row_to_out(row, summary, client_safe_only=client_safe_only)


@router.post(
    "/meetings/{meeting_id}/transcripts",
    status_code=201,
    summary="Ingest raw transcript for a meeting",
)
def ingest_transcript(
    meeting_id: str,
    body: TranscriptIngestCreate,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> dict:
    db = _get_db()
    res = db.table("core_meetings").select("id").eq("id", meeting_id).limit(1).execute()
    if not (res and res.data):
        raise HTTPException(404, detail=f"meeting not found: {meeting_id!r}")

    word_count = len(body.raw_text.split())
    now = datetime.now(timezone.utc).isoformat()
    tr_row = {
        "meeting_id": meeting_id,
        "raw_text":   body.raw_text,
        "language":   body.language,
        "word_count": word_count,
        "created_at": now,
    }
    try:
        tr_res = db.table("core_meeting_transcripts").insert(tr_row).execute()
        transcript_id = tr_res.data[0]["id"]
    except Exception as exc:
        logger.error("ingest_transcript: insert failed for meeting %s: %s", meeting_id, exc)
        raise HTTPException(503, detail="transcript ingest failed")

    db.table("core_meetings").update({
        "transcript_status": "pending",
        "updated_at":        now,
    }).eq("id", meeting_id).execute()

    return {
        "transcript_id": str(transcript_id),
        "meeting_id":    meeting_id,
        "word_count":    word_count,
        "status":        "pending",
    }


@router.post(
    "/meetings/{meeting_id}/process",
    response_model=MeetingSummaryOut,
    status_code=201,
    summary="Submit structured summary and decisions for a meeting",
)
def process_meeting(
    meeting_id: str,
    body: MeetingProcessCreate,
    response: Response,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> MeetingSummaryOut:
    """Accept structured processor output (summary, decisions, commitments).
    Idempotent: if a summary already exists, returns it unchanged (replayed=True).
    If create_tasks=True, creates canonical Task entries from commitments;
    each entry in tasks_created carries status=created|failed and reason on failure."""
    db = _get_db()
    import json as _json

    meet_res = db.table("core_meetings").select("id, client_id").eq("id", meeting_id).limit(1).execute()
    if not (meet_res and meet_res.data):
        raise HTTPException(404, detail=f"meeting not found: {meeting_id!r}")
    client_slug = meet_res.data[0]["client_id"]

    # Idempotency guard — return existing summary without touching tasks.
    existing_res = (
        db.table("core_meeting_summaries").select("*")
        .eq("meeting_id", meeting_id)
        .order("created_at", desc=True).limit(1).execute()
    )
    if existing_res.data:
        out = _summary_row_to_out(existing_res.data[0])
        out.replayed = True
        out.processor_manual_status = "AVAILABLE"
        out.processor_claude_status = _claude_processor_status()
        response.status_code = 200
        return out

    now = datetime.now(timezone.utc).isoformat()

    tasks_created_entries: list[dict] = []
    if body.create_tasks and body.commitments:
        for c in body.commitments:
            commitment = c if isinstance(c, dict) else c.model_dump(mode='json', exclude_none=True)
            task_title = (commitment.get("what") or "Compromisso de reuniao")[:200]
            task_row = {
                "client_id":        client_slug,
                "title":            task_title,
                "owner":            commitment.get("who"),
                "due_date":         commitment.get("due_date"),
                "source_type":      "meeting",
                "source_id":        meeting_id,
                "status":           "OPEN",
                "priority":         "MEDIUM",
                "visibility_scope": "AGENCY_ONLY",
                "sync_state":       "none",
                "created_at":       now,
                "updated_at":       now,
            }
            entry: dict = {"what": commitment.get("what"), "title": task_title}
            try:
                t_res = db.table("core_tasks").insert(task_row).execute()
                tid = t_res.data[0]["id"]
                entry["status"] = "created"
                entry["task_id"] = str(tid)
            except Exception as exc:
                err_msg = str(exc).lower()
                logger.warning("process_meeting: task creation failed for %r: %s", task_title, exc)
                entry["status"] = "failed"
                entry["reason"] = (
                    "UNIQUE_VIOLATION"
                    if any(k in err_msg for k in ("unique", "duplicate", "23505"))
                    else "DB_ERROR"
                )
            tasks_created_entries.append(entry)

    client_summary = body.client_summary or body.summary
    internal_risks_list = [
        r if isinstance(r, dict) else r.model_dump(mode='json', exclude_none=True)
        for r in (body.internal_risks or body.risks or [])
    ]
    sum_row = {
        "meeting_id":            meeting_id,
        "summary":               client_summary,
        "client_summary":        client_summary,
        "decisions":             _json.dumps([d if isinstance(d, dict) else d.model_dump(mode='json', exclude_none=True) for d in (body.decisions or [])]),
        "open_questions":        _json.dumps(body.open_questions or []),
        "commitments":           _json.dumps([c if isinstance(c, dict) else c.model_dump(mode='json', exclude_none=True) for c in (body.commitments or [])]),
        "follow_ups":            _json.dumps([f if isinstance(f, dict) else f.model_dump(mode='json', exclude_none=True) for f in (body.follow_ups or [])]),
        "risks":                 _json.dumps(internal_risks_list),
        "internal_risks":        _json.dumps(internal_risks_list),
        "internal_agency_notes": _json.dumps(body.internal_agency_notes or []),
        "tasks_created":         _json.dumps(tasks_created_entries),
        "processor":             body.processor or "manual",
        "created_at":            now,
    }
    try:
        sum_res = db.table("core_meeting_summaries").insert(sum_row).execute()
        created_sum = sum_res.data[0]
    except Exception as exc:
        err_str = str(exc).lower()
        # Migration 080 / 092 columns missing — retry without newer columns
        if ("column" in err_str or "42703" in err_str) and any(
            col in err_str for col in ("client_summary", "internal_risks", "internal_agency_notes", "risks")
        ):
            logger.warning("process_meeting: newer summary columns missing; retrying with base schema")
            for col in ("client_summary", "internal_risks", "internal_agency_notes"):
                sum_row.pop(col, None)
            if "risks" in err_str:
                sum_row.pop("risks", None)
            try:
                sum_res = db.table("core_meeting_summaries").insert(sum_row).execute()
                created_sum = sum_res.data[0]
            except Exception as exc2:
                logger.error("process_meeting: summary insert failed for %s: %s", meeting_id, exc2)
                raise HTTPException(503, detail="meeting process failed")
        else:
            logger.error("process_meeting: summary insert failed for %s: %s", meeting_id, exc)
            raise HTTPException(503, detail="meeting process failed")

    # Best-effort idempotent learnings extraction post-meeting
    if body.learnings or body.decisions:
        try:
            from ...core.client_learnings import extract_learnings_from_meeting
            extract_learnings_from_meeting(
                db,
                client_slug,
                meeting_id,
                {
                    "learnings": body.learnings or [],
                    "decisions": [d if isinstance(d, dict) else d.model_dump(mode="json", exclude_none=True) for d in (body.decisions or [])],
                },
                created_by=body.processor or "manual",
            )
        except Exception as exc:
            logger.debug("process_meeting: learnings extraction skipped for %s: %s", meeting_id, exc)

    db.table("core_meetings").update({
        "processing_status": "done",
        "updated_at":        now,
    }).eq("id", meeting_id).execute()

    out = _summary_row_to_out(created_sum)
    out.processor_manual_status = "AVAILABLE"
    out.processor_claude_status = _claude_processor_status()
    return out


@router.post(
    "/meetings/{meeting_id}/analyze",
    response_model=MeetingSummaryOut,
    status_code=201,
    summary="Auto-analyze meeting transcript via Claude",
)
def analyze_meeting(
    meeting_id: str,
    response: Response,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> MeetingSummaryOut:
    """Load meeting transcript, call Claude, persist structured summary.

    Idempotent: if summary already exists, returns it with replayed=True.
    Requires ANTHROPIC_CREDITS_OK=true env var; otherwise returns 503.
    """
    from ...core import meeting_analysis as _ma
    db = _get_db()
    import json as _json

    meet_res = db.table("core_meetings").select("id, client_id, title, started_at").eq("id", meeting_id).limit(1).execute()
    if not (meet_res and meet_res.data):
        raise HTTPException(404, detail=f"meeting not found: {meeting_id!r}")
    meeting = meet_res.data[0]

    existing_res = (
        db.table("core_meeting_summaries").select("*")
        .eq("meeting_id", meeting_id)
        .order("created_at", desc=True).limit(1).execute()
    )
    if existing_res.data:
        out = _summary_row_to_out(existing_res.data[0])
        out.replayed = True
        out.processor_manual_status = "AVAILABLE"
        out.processor_claude_status = _claude_processor_status()
        response.status_code = 200
        return out

    tr_res = (
        db.table("core_meeting_transcripts").select("raw_text")
        .eq("meeting_id", meeting_id)
        .order("created_at", desc=True).limit(1).execute()
    )
    if not (tr_res and tr_res.data):
        raise HTTPException(422, detail="no transcript found for this meeting; ingest transcript first")

    raw_text = tr_res.data[0]["raw_text"]
    if not raw_text or not raw_text.strip():
        raise HTTPException(422, detail="transcript is empty")

    meeting_date = str(meeting.get("started_at", ""))[:10] if meeting.get("started_at") else None
    try:
        analysis = _ma.analyze_transcript(
            transcript_text=raw_text,
            meeting_title=meeting.get("title", "Reunião"),
            meeting_date=meeting_date,
        )
    except _ma.MeetingAnalysisUnavailable as exc:
        raise HTTPException(503, detail=f"Claude unavailable: {exc.reason}")

    payload = _ma.to_process_payload(analysis)
    now = datetime.now(timezone.utc).isoformat()
    client_summary = payload.get("client_summary") or payload.get("summary")
    internal_risks = payload.get("internal_risks") if payload.get("internal_risks") is not None else (payload.get("risks") or [])
    sum_row = {
        "meeting_id":            meeting_id,
        "summary":               client_summary,
        "client_summary":        client_summary,
        "decisions":             _json.dumps(payload["decisions"]),
        "open_questions":        _json.dumps(payload["open_questions"]),
        "commitments":           _json.dumps(payload["commitments"]),
        "follow_ups":            _json.dumps(payload["follow_ups"]),
        "risks":                 _json.dumps(internal_risks),
        "internal_risks":        _json.dumps(internal_risks),
        "internal_agency_notes": _json.dumps(payload.get("internal_agency_notes") or []),
        "tasks_created":         _json.dumps([]),
        "processor":             payload["processor"],
        "created_at":            now,
    }
    try:
        sum_res = db.table("core_meeting_summaries").insert(sum_row).execute()
        created_sum = sum_res.data[0]
    except Exception as exc:
        err_str = str(exc).lower()
        if ("column" in err_str or "42703" in err_str) and any(
            col in err_str for col in ("client_summary", "internal_risks", "internal_agency_notes", "risks")
        ):
            logger.warning("analyze_meeting: newer summary columns missing; retrying with base schema")
            for col in ("client_summary", "internal_risks", "internal_agency_notes"):
                sum_row.pop(col, None)
            if "risks" in err_str:
                sum_row.pop("risks", None)
            try:
                sum_res = db.table("core_meeting_summaries").insert(sum_row).execute()
                created_sum = sum_res.data[0]
            except Exception as exc2:
                logger.error("analyze_meeting: summary insert failed for %s: %s", meeting_id, exc2)
                raise HTTPException(503, detail="meeting analysis persist failed")
        else:
            logger.error("analyze_meeting: summary insert failed for %s: %s", meeting_id, exc)
            raise HTTPException(503, detail="meeting analysis persist failed")

    # Best-effort idempotent learnings extraction post-meeting
    if meeting.get("client_id"):
        try:
            from ...core.client_learnings import extract_learnings_from_meeting
            extract_learnings_from_meeting(
                db,
                str(meeting["client_id"]),
                meeting_id,
                payload,
                created_by="claude",
            )
        except Exception as exc:
            logger.debug("analyze_meeting: learnings extraction skipped for %s: %s", meeting_id, exc)

    db.table("core_meetings").update({
        "processing_status": "done",
        "updated_at":        now,
    }).eq("id", meeting_id).execute()

    out = _summary_row_to_out(created_sum)
    out.processor_manual_status = "AVAILABLE"
    out.processor_claude_status = _claude_processor_status()
    return out


@router.get(
    "/meetings/{meeting_id}/minutes-preview",
    response_model=MeetingMinutesPreviewOut,
    summary="Render CLIENT_SAFE meeting minutes HTML preview (never exposes internal notes/risks)",
)
def preview_meeting_minutes(
    meeting_id: str,
    test_mode: bool = Query(False),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> MeetingMinutesPreviewOut:
    from ...core.meeting_analysis import build_client_safe_minutes
    from ...core.meeting_minutes_renderer import (
        build_meeting_minutes_subject,
        load_active_client_recipients,
        render_meeting_minutes_html,
        _mask_email,
    )

    db = _get_db()
    meet_res = db.table("core_meetings").select("*").eq("id", meeting_id).limit(1).execute()
    if not (meet_res and meet_res.data):
        raise HTTPException(404, detail=f"meeting not found: {meeting_id!r}")
    meeting = meet_res.data[0]
    slug = str(meeting.get("client_id") or "")

    sum_res = (
        db.table("core_meeting_summaries")
        .select("*")
        .eq("meeting_id", meeting_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    if not (sum_res and sum_res.data):
        raise HTTPException(422, detail="meeting has no structured summary yet")
    summary = sum_res.data[0]

    meta = _load_client_meta(slug)
    client_name = (meta.get("name") if meta else None) or slug
    safe = build_client_safe_minutes(summary)
    html_body = render_meeting_minutes_html(
        meeting,
        summary,
        client_name=client_name,
        test_mode=test_mode,
    )
    subject = build_meeting_minutes_subject(meeting, client_name=client_name, test_mode=test_mode)
    raw_recips = load_active_client_recipients(db, slug)
    active_recips = [
        {"name": r["name"], "masked_email": _mask_email(r["email"])}
        for r in raw_recips
    ]

    return MeetingMinutesPreviewOut(
        meeting_id=meeting_id,
        summary_id=str(summary["id"]),
        client_id=slug,
        client_name=client_name,
        subject=subject,
        html=html_body,
        client_safe=safe,
        minutes_status=str(summary.get("minutes_status") or "DRAFT"),
        approved_by=summary.get("approved_by"),
        approved_at=str(summary["approved_at"]) if summary.get("approved_at") else None,
        sent_at=str(summary["sent_at"]) if summary.get("sent_at") else None,
        active_recipients=active_recips,
    )


@router.post(
    "/meetings/{meeting_id}/approve-and-send",
    response_model=MeetingMinutesApproveSendOut,
    status_code=201,
    summary="Human-gated approval and idempotent CLIENT_SAFE minutes email delivery",
)
async def approve_and_send_minutes(
    meeting_id: str,
    body: MeetingMinutesApproveSendIn,
    response: Response,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> MeetingMinutesApproveSendOut:
    import asyncio
    from ...core.meeting_minutes_renderer import (
        MinutesApprovalError,
        approve_and_send_meeting_minutes,
    )

    db = _get_db()
    actor = (body.approved_by or body.actor or (_auth.subject if _auth else None) or "").strip()
    effective_key = body.idempotency_key or idempotency_key
    recipients_override = (
        [{"name": r.name or "", "email": r.email} for r in body.recipients]
        if body.recipients
        else None
    )

    try:
        receipt = await asyncio.to_thread(
            approve_and_send_meeting_minutes,
            db,
            meeting_id,
            approved_by=actor,
            recipients_override=recipients_override,
            test_mode=body.test_mode,
            idempotency_key=effective_key,
        )
    except MinutesApprovalError as exc:
        raise HTTPException(exc.status_code, detail=f"{exc.code}: {exc}")
    except Exception as exc:
        logger.error("approve_and_send_minutes: failed for %s: %s", meeting_id, exc)
        raise HTTPException(503, detail="meeting minutes delivery failed")

    if receipt.get("replayed"):
        response.status_code = 200
    return MeetingMinutesApproveSendOut(**receipt)


# ── Canonical Client Learnings & Obsidian Markdown Export (Delivery 3) ────────

@router.get(
    "/clients/{client_id}/learnings",
    response_model=list[ClientLearningOut],
    summary="List canonical institutional learnings for a client",
)
def get_client_learnings(
    client_id: str,
    category: Optional[str] = Query(None, description="Filter by category (meta, google, cro, criativos, ...)"),
    source_type: Optional[str] = Query(None, description="Filter by source_type (manual, meeting, weekly_report, monthly_report)"),
    limit: int = Query(50, ge=1, le=200),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> list[ClientLearningOut]:
    from ...core.client_learnings import list_client_learnings

    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")
    slug = meta["client_id"]
    try:
        rows = list_client_learnings(
            _get_db(),
            slug,
            category=category,
            source_type=source_type,
            limit=limit,
        )
    except Exception as exc:
        logger.error("get_client_learnings: DB error for %s: %s", slug, exc)
        raise HTTPException(503, detail="database error")

    return [
        ClientLearningOut(
            id=str(r["id"]),
            client_id=str(r["client_id"]),
            title=str(r["title"]),
            insight=str(r["insight"]),
            category=str(r.get("category") or "geral"),
            source_type=str(r.get("source_type") or "manual"),
            source_id=r.get("source_id"),
            evidence=r.get("evidence"),
            actionable_rule=r.get("actionable_rule"),
            confidence=str(r.get("confidence") or "MEDIUM"),
            status=str(r.get("status") or "ACTIVE"),
            created_by=str(r.get("created_by") or "agency_admin"),
            deduplicated=False,
            created_at=r["created_at"],
            updated_at=r.get("updated_at"),
        )
        for r in rows
    ]


@router.post(
    "/clients/{client_id}/learnings",
    response_model=ClientLearningOut,
    status_code=201,
    summary="Register a canonical learning for a client (idempotent)",
)
def post_client_learning(
    client_id: str,
    body: ClientLearningCreate,
    response: Response,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)] = None,
) -> ClientLearningOut:
    from ...core.client_learnings import create_client_learning

    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(404, detail=f"client not found: {client_id!r}")
    slug = meta["client_id"]
    creator = (
        (body.created_by or "").strip()
        or (body.actor or "").strip()
        or (_auth.subject if (_auth and _auth.subject) else None)
        or (_auth.scope if _auth else None)
        or "agency_admin"
    )

    try:
        row, deduplicated = create_client_learning(
            _get_db(),
            slug,
            title=body.title,
            insight=body.insight,
            category=body.category,
            source_type=body.source_type,
            source_id=body.source_id,
            evidence=body.evidence,
            actionable_rule=body.actionable_rule,
            confidence=body.confidence,
            created_by=creator,
        )
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc))
    except Exception as exc:
        logger.error("post_client_learning: insert failed for %s: %s", slug, exc)
        raise HTTPException(503, detail="database error")

    if deduplicated:
        response.status_code = 200

    return ClientLearningOut(
        id=str(row["id"]),
        client_id=str(row["client_id"]),
        title=str(row["title"]),
        insight=str(row["insight"]),
        category=str(row.get("category") or "geral"),
        source_type=str(row.get("source_type") or "manual"),
        source_id=row.get("source_id"),
        evidence=row.get("evidence"),
        actionable_rule=row.get("actionable_rule"),
        confidence=str(row.get("confidence") or "MEDIUM"),
        status=str(row.get("status") or "ACTIVE"),
        created_by=str(row.get("created_by") or creator),
        deduplicated=deduplicated,
        created_at=row["created_at"],
        updated_at=row.get("updated_at"),
    )


@router.get(
    "/obsidian/export",
    response_model=ObsidianExportOut,
    summary="Export canonical Markdown files organized for local Obsidian vault sync",
)
async def obsidian_export(
    client_id: Optional[str] = Query(None, description="Optional client slug or pixel_id to export a single client"),
    include_internal: bool = Query(True, description="Include INTERNAL_ONLY agency notes/risks for internal vault"),
    since: Optional[str] = Query(None, description="Optional ISO-8601 filter"),
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)] = None,
) -> ObsidianExportOut:
    import asyncio
    from ...core.obsidian_export import export_obsidian_vault

    resolved_slug: Optional[str] = None
    if client_id:
        meta = _load_client_meta(client_id)
        if not meta:
            raise HTTPException(404, detail=f"client not found: {client_id!r}")
        resolved_slug = meta["client_id"]

    # Never leak INTERNAL_ONLY content to client_viewer tokens
    allow_internal = include_internal and not (_auth and _auth.scope == "client_viewer")

    try:
        result = await asyncio.to_thread(
            export_obsidian_vault,
            _get_db(),
            client_id=resolved_slug,
            include_internal=allow_internal,
            since=since,
        )
    except Exception as exc:
        logger.error("obsidian_export: failed: %s", exc)
        raise HTTPException(503, detail="obsidian export failed")

    return ObsidianExportOut(
        generated_at=result["generated_at"],
        clients_exported=result["clients_exported"],
        file_count=result["file_count"],
        files=[ObsidianExportFileOut(**f) for f in result["files"]],
    )


# ── Fireflies Admin ───────────────────────────────────────────────────────────


@router.get(
    "/fireflies/status",
    response_model=FirefliesStatusOut,
    summary="Validate Fireflies API credentials",
)
def get_fireflies_status(
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)],
) -> FirefliesStatusOut:
    from ...core import fireflies_adapter as _ff
    try:
        info = _ff.validate_auth()
    except Exception as exc:
        logger.warning("fireflies: validate_auth failed: %s", exc)
        return FirefliesStatusOut(
            api_auth="FAIL",
            plan_access="UNKNOWN",
            transcript_read="UNKNOWN",
        )
    if not info.get("authenticated"):
        return FirefliesStatusOut(
            api_auth="FAIL",
            plan_access="UNAVAILABLE",
            transcript_read="UNAVAILABLE",
        )
    return FirefliesStatusOut(
        api_auth="PASS",
        plan_access=info.get("plan_access", "UNKNOWN"),
        transcript_read=info.get("transcript_read", "UNKNOWN"),
        user_id=info.get("user_id"),
        name=info.get("name"),
        num_transcripts=info.get("num_transcripts"),
    )


@router.get(
    "/fireflies/mappings",
    response_model=list[FireflyMappingOut],
    summary="List Fireflies client mappings",
)
def list_fireflies_mappings(
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)],
    client_id: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
) -> list[FireflyMappingOut]:
    db = _get_db()
    q = db.table("core_fireflies_client_mapping").select("*")
    if client_id:
        q = q.eq("client_id", client_id)
    rows = q.order("created_at", desc=True).limit(limit).execute().data or []
    return [
        FireflyMappingOut(
            id=str(r["id"]),
            fireflies_meeting_id=r["fireflies_meeting_id"],
            client_id=r["client_id"],
            created_by=r.get("created_by"),
            created_at=r["created_at"],
        )
        for r in rows
    ]


@router.post(
    "/fireflies/mappings",
    response_model=FireflyMappingOut,
    summary="Create explicit Fireflies → client mapping",
)
def create_fireflies_mapping(
    body: FireflyMappingCreate,
    response: Response,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)],
) -> FireflyMappingOut:
    db = _get_db()
    # Validate client exists — look up by slug (client_id column) not UUID
    cl = db.table("clients").select("id").eq("client_id", body.client_id).limit(1).execute()
    if not cl.data:
        raise HTTPException(404, detail=f"client not found: {body.client_id!r}")
    # Idempotent upsert
    existing = (
        db.table("core_fireflies_client_mapping")
        .select("*")
        .eq("fireflies_meeting_id", body.fireflies_meeting_id)
        .limit(1)
        .execute()
    )
    if existing.data:
        r = existing.data[0]
        response.status_code = 200
    else:
        res = db.table("core_fireflies_client_mapping").insert({
            "fireflies_meeting_id": body.fireflies_meeting_id,
            "client_id": body.client_id,
            "created_by": _auth.scope,
        }).execute()
        r = res.data[0]
        response.status_code = 201
    return FireflyMappingOut(
        id=str(r["id"]),
        fireflies_meeting_id=r["fireflies_meeting_id"],
        client_id=r["client_id"],
        created_by=r.get("created_by"),
        created_at=r["created_at"],
    )


@router.delete(
    "/fireflies/mappings/{fireflies_meeting_id}",
    status_code=204,
    summary="Remove explicit Fireflies → client mapping",
)
def delete_fireflies_mapping(
    fireflies_meeting_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)],
) -> None:
    db = _get_db()
    existing = (
        db.table("core_fireflies_client_mapping")
        .select("id")
        .eq("fireflies_meeting_id", fireflies_meeting_id)
        .limit(1)
        .execute()
    )
    if not existing.data:
        raise HTTPException(404, detail=f"mapping not found: {fireflies_meeting_id!r}")
    db.table("core_fireflies_client_mapping").delete().eq(
        "fireflies_meeting_id", fireflies_meeting_id
    ).execute()


@router.get(
    "/fireflies/events",
    response_model=list[FireflyEventOut],
    summary="List Fireflies webhook events",
)
def list_fireflies_events(
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)],
    status: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
) -> list[FireflyEventOut]:
    db = _get_db()
    q = db.table("core_fireflies_events").select("*")
    if status:
        q = q.eq("status", status)
    rows = q.order("received_at", desc=True).limit(limit).execute().data or []
    return [
        FireflyEventOut(
            id=str(r["id"]),
            fireflies_meeting_id=r["fireflies_meeting_id"],
            event_type=r["event_type"],
            client_id=r.get("client_id"),
            resolution_method=r.get("resolution_method"),
            meeting_id=str(r["meeting_id"]) if r.get("meeting_id") else None,
            status=r["status"],
            error=r.get("error"),
            organizer_email=r.get("organizer_email"),
            meeting_link=r.get("meeting_link"),
            received_at=r["received_at"],
            processed_at=r.get("processed_at"),
        )
        for r in rows
    ]


@router.post(
    "/fireflies/events/{event_id}/reprocess",
    summary="Re-run background processing for an unresolved or failed Fireflies event",
)
def reprocess_fireflies_event(
    event_id: str,
    background_tasks: BackgroundTasks,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)],
) -> dict:
    """
    Re-trigger processing for a Fireflies event that previously landed as
    'unresolved' or 'failed'.  Typical use: add a client mapping first, then
    call this endpoint — the background task will find the mapping and create
    core_meeting + transcript.

    Idempotent: if the event is already 'processed', returns current state
    without re-running.  Zero client sends, zero media writes.
    """
    db = _get_db()
    row = (
        db.table("core_fireflies_events")
        .select("id, fireflies_meeting_id, status")
        .eq("id", event_id)
        .limit(1)
        .execute()
    )
    if not row.data:
        raise HTTPException(404, detail=f"event not found: {event_id!r}")

    ev = row.data[0]
    if ev["status"] == "processed":
        return {"ok": True, "reprocessed": False, "reason": "already_processed", "event_id": event_id}

    # Reset status to received so _process_event can update it again
    db.table("core_fireflies_events").update({
        "status": "received",
        "error":  None,
    }).eq("id", event_id).execute()

    from ...routers.fireflies_webhook import _process_event
    background_tasks.add_task(_process_event, event_id, ev["fireflies_meeting_id"])

    return {"ok": True, "reprocessed": True, "event_id": event_id, "meeting_id": ev["fireflies_meeting_id"]}


@router.get(
    "/fireflies/mapping-rules",
    response_model=list[MappingRuleOut],
    summary="List Fireflies smart client mapping rules (title_pattern + participant_domain)",
)
def list_mapping_rules(
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)],
    client_id: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
) -> list[MappingRuleOut]:
    db = _get_db()
    try:
        q = db.table("core_fireflies_mapping_rules").select("*")
        if client_id:
            q = q.eq("client_id", client_id)
        rows = q.order("priority").order("created_at").limit(limit).execute().data or []
    except Exception as exc:
        if "42P01" in str(exc) or "does not exist" in str(exc).lower():
            return []  # migration 084 not yet applied
        raise
    return [
        MappingRuleOut(
            id=str(r["id"]),
            client_id=r["client_id"],
            match_type=r["match_type"],
            match_value=r["match_value"],
            priority=r["priority"],
            enabled=r["enabled"],
            notes=r.get("notes"),
            created_by=r.get("created_by"),
            created_at=r["created_at"],
        )
        for r in rows
    ]


@router.post(
    "/fireflies/mapping-rules",
    response_model=MappingRuleOut,
    summary="Create Fireflies smart mapping rule",
)
def create_mapping_rule(
    body: MappingRuleCreate,
    response: Response,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)],
) -> MappingRuleOut:
    if body.match_type not in ("title_pattern", "participant_domain"):
        raise HTTPException(422, detail="match_type must be 'title_pattern' or 'participant_domain'")
    db = _get_db()
    try:
        db.table("core_fireflies_mapping_rules").select("id").limit(1).execute()
    except Exception as exc:
        if "42P01" in str(exc) or "does not exist" in str(exc).lower():
            raise HTTPException(503, detail="MIGRATION_084_PENDING: apply migrations/084_fireflies_mapping_rules.sql in Supabase SQL Editor first")
        raise
    # Idempotent upsert on (client_id, match_type, match_value)
    existing = (
        db.table("core_fireflies_mapping_rules")
        .select("*")
        .eq("client_id", body.client_id)
        .eq("match_type", body.match_type)
        .eq("match_value", body.match_value)
        .limit(1)
        .execute()
    )
    if existing.data:
        r = existing.data[0]
        response.status_code = 200
    else:
        res = db.table("core_fireflies_mapping_rules").insert({
            "client_id":   body.client_id,
            "match_type":  body.match_type,
            "match_value": body.match_value,
            "priority":    body.priority,
            "enabled":     True,
            "notes":       body.notes,
            "created_by":  _auth.scope,
        }).execute()
        r = res.data[0]
        response.status_code = 201
    return MappingRuleOut(
        id=str(r["id"]),
        client_id=r["client_id"],
        match_type=r["match_type"],
        match_value=r["match_value"],
        priority=r["priority"],
        enabled=r["enabled"],
        notes=r.get("notes"),
        created_by=r.get("created_by"),
        created_at=r["created_at"],
    )


@router.delete(
    "/fireflies/mapping-rules/{rule_id}",
    status_code=204,
    summary="Delete Fireflies smart mapping rule",
)
def delete_mapping_rule(
    rule_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)],
) -> None:
    db = _get_db()
    existing = (
        db.table("core_fireflies_mapping_rules")
        .select("id")
        .eq("id", rule_id)
        .limit(1)
        .execute()
    )
    if not existing.data:
        raise HTTPException(404, detail=f"rule not found: {rule_id!r}")
    db.table("core_fireflies_mapping_rules").delete().eq("id", rule_id).execute()


# ── Phase 7 — Tracking Ingestion ─────────────────────────────────────────────


@router.post(
    "/clients/{client_id}/tracking/events",
    response_model=TrackingIngestOut,
    summary="Ingest browser/server tracking events (evidence only)",
    tags=["tracking"],
)
def ingest_tracking_events(
    client_id: str,
    body: TrackingEventBatchIn,
    request: Request,
    ctx: AuthContext = Depends(SCOPE_TRACKING_WRITE),
) -> TrackingIngestOut:
    """
    Ingest one or more tracking events for a client.

    Accepts:
    - service tokens (agency_admin, platform_web) for server-side sends
    - per-client tracking_ingest_token for browser snippet sends

    Stores raw evidence in tracking_events, tracking_sessions,
    tracking_identities, and tracking_attribution_inputs.

    Invariants:
    - ZERO Meta CAPI sends
    - ZERO Google Enhanced Conversion sends
    - ZERO Platform writes
    - Purchase events do NOT become Business Truth
    - No cross-client data access
    """
    from ...core.tracking_ingestion import ingest_events

    with ingest_stage("tracking", "processing"):
        client_uuid = ctx.tracking_client_uuid
        if client_uuid is None:
            with ingest_stage("tracking", "client_resolution"):
                client_uuid = _get_client_uuid_for_tracking(client_id)
        if not client_uuid:
            raise HTTPException(status_code=404, detail="Client not found")
        if ctx.scope == "tracking_ingest" and client_uuid not in (ctx.client_ids or []):
            raise HTTPException(status_code=403, detail="Token is not authorized for this client")
        result = ingest_events(_get_db(), client_uuid, body.events, _tracking_request_meta(request))
        if any(event.get("reason") == "insert_failed" for event in result["results"]):
            raise HTTPException(status_code=503, detail="Tracking persistence unavailable")
    return TrackingIngestOut(**result)


@router.get(
    "/clients/{client_id}/tracking/quality",
    summary="Tracking quality KPIs: coverage vs Shopify, match rate, shadow readiness",
    tags=["tracking"],
    response_model=dict,
)
def tracking_quality(
    client_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)],
    date_from: Optional[date] = Query(None, description="Inclusive, order created date (UTC). Default: 30 days ago."),
    date_to: Optional[date] = Query(None, description="Inclusive, order created date (UTC). Default: today."),
) -> dict:
    """
    Read-only. Compares tracking_order_matches with public.orders (paid) for the
    period and returns match rate by source, consent mix and how many paid orders
    would be sendable to GA4 / Google Ads (shadow mode — nothing is sent).
    """
    from ...core.tracking_reconciliation import compute_quality

    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Client '{client_id}' not found")
    client_uuid = str(meta["id"])

    d_to = date_to or datetime.now(timezone.utc).date()
    d_from = date_from or (d_to - timedelta(days=30))
    if d_from > d_to:
        raise HTTPException(status_code=422, detail="date_from must be <= date_to")
    start = datetime(d_from.year, d_from.month, d_from.day, tzinfo=timezone.utc).isoformat()
    end = (datetime(d_to.year, d_to.month, d_to.day, tzinfo=timezone.utc) + timedelta(days=1)).isoformat()

    db = _get_db()
    try:
        matches = (
            db.table("tracking_order_matches")
            .select("financial_status, excluded_reason, total_price, match_source, consent_advertising,"
                    " gclid, gbraid, wbraid, shadow_ga4, shadow_google_ads")
            .eq("client_id", client_uuid)
            .gte("order_created_at", start)
            .lt("order_created_at", end)
            .limit(10000)
            .execute()
        ).data or []
    except Exception as exc:
        logger.error("tracking_quality: matches read failed %s: %s", client_id, exc)
        raise HTTPException(503, detail="tracking_order_matches unavailable (migration 067 applied?)")

    shopify_orders: Optional[int] = None
    shopify_revenue: Optional[float] = None
    try:
        orders = (
            db.table("orders")
            .select("total_price")
            .eq("client_id", client_uuid)
            .eq("financial_status", "paid")
            .gte("created_at", start)
            .lt("created_at", end)
            .limit(10000)
            .execute()
        ).data or []
        shopify_orders = len(orders)
        shopify_revenue = round(sum(float(o.get("total_price") or 0) for o in orders), 2)
    except Exception as exc:
        logger.warning("tracking_quality: orders read failed %s: %s", client_id, exc)

    kpis = compute_quality(matches, shopify_orders, shopify_revenue)
    return {"client_id": client_id, "date_from": d_from.isoformat(), "date_to": d_to.isoformat(),
            "mode": "shadow", **kpis}


@router.get(
    "/clients/{client_id}/tracking/matches",
    summary="Recent orders with how each was linked to browsing (no identifiers exposed)",
    tags=["tracking"],
    response_model=dict,
)
def tracking_matches(
    client_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)],
    date_from: Optional[date] = Query(None),
    date_to: Optional[date] = Query(None),
    limit: int = Query(50, ge=1, le=200),
) -> dict:
    """
    Read-only list for the Tracking Quality screen. Click ids, cookies and
    email hashes are NOT returned — only whether they exist.
    """
    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Client '{client_id}' not found")
    client_uuid = str(meta["id"])

    d_to = date_to or datetime.now(timezone.utc).date()
    d_from = date_from or (d_to - timedelta(days=30))
    start = datetime(d_from.year, d_from.month, d_from.day, tzinfo=timezone.utc).isoformat()
    end = (datetime(d_to.year, d_to.month, d_to.day, tzinfo=timezone.utc) + timedelta(days=1)).isoformat()

    try:
        rows = (
            _get_db().table("tracking_order_matches")
            .select("order_id, order_number, order_created_at, paid_at, financial_status, total_price,"
                    " currency, excluded_reason, is_first_purchase, match_source, utm_source, utm_medium,"
                    " utm_campaign, click_source, gclid, gbraid, wbraid, consent_advertising,"
                    " shadow_ga4, shadow_google_ads")
            .eq("client_id", client_uuid)
            .gte("order_created_at", start)
            .lt("order_created_at", end)
            .order("order_created_at", desc=True)
            .limit(limit)
            .execute()
        ).data or []
    except Exception as exc:
        logger.error("tracking_matches: read failed %s: %s", client_id, exc)
        raise HTTPException(503, detail="tracking_order_matches unavailable")

    items = []
    for r in rows:
        ga4 = r.get("shadow_ga4") or {}
        ads = r.get("shadow_google_ads") or {}
        items.append({
            "order_id":           r.get("order_id"),
            "order_number":       r.get("order_number"),
            "order_created_at":   r.get("order_created_at"),
            "paid_at":            r.get("paid_at"),
            "financial_status":   r.get("financial_status"),
            "total_price":        r.get("total_price"),
            "currency":           r.get("currency"),
            "excluded_reason":    r.get("excluded_reason"),
            "is_first_purchase":  r.get("is_first_purchase"),
            "match_source":       r.get("match_source"),
            "utm_source":         r.get("utm_source"),
            "utm_medium":         r.get("utm_medium"),
            "utm_campaign":       r.get("utm_campaign"),
            "click_source":       r.get("click_source"),
            "has_google_click":   bool(r.get("gclid") or r.get("gbraid") or r.get("wbraid")),
            "consent_advertising": r.get("consent_advertising"),
            "ga4_ready":          bool(ga4.get("would_send")),
            "ga4_in_session":     bool(ga4.get("would_send") and ga4.get("session_id")),
            "google_ads_ready":   bool(ads.get("would_send")),
            "google_ads_mode":    ads.get("mode"),
            "blockers":           sorted(set((ga4.get("blockers") or []) + (ads.get("blockers") or []))),
        })
    return {"client_id": client_id, "date_from": d_from.isoformat(), "date_to": d_to.isoformat(),
            "mode": "shadow", "items": items}


@router.get(
    "/clients/{client_id}/tracking/visitors",
    summary="Visitors seen by the Noro tracker (v4.3 tables), with first touch and paid orders",
    tags=["tracking"],
    response_model=dict,
)
def tracking_visitors(
    client_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)],
    date_from: Optional[date] = Query(None),
    date_to: Optional[date] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    """Read-only. Never returns click ids, IP, User-Agent or email hashes."""
    from ...core.tracking_visitors import list_visitors

    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Client '{client_id}' not found")
    d_to = date_to or datetime.now(timezone.utc).date()
    d_from = date_from or (d_to - timedelta(days=30))
    start = datetime(d_from.year, d_from.month, d_from.day, tzinfo=timezone.utc).isoformat()
    end = (datetime(d_to.year, d_to.month, d_to.day, tzinfo=timezone.utc) + timedelta(days=1)).isoformat()
    try:
        result = list_visitors(_get_db(), str(meta["id"]), start, end, limit, offset)
    except Exception as exc:
        logger.error("tracking_visitors: read failed %s: %s", client_id, exc)
        raise HTTPException(503, detail="tracking visitors unavailable")
    return {"client_id": client_id, "date_from": d_from.isoformat(), "date_to": d_to.isoformat(),
            "limit": limit, "offset": offset, **result}


@router.get(
    "/clients/{client_id}/tracking/visitors/{visitor_id}/journey",
    summary="Chronological journey of one visitor: sessions, events and orders",
    tags=["tracking"],
    response_model=dict,
)
def tracking_visitor_journey(
    client_id: str,
    visitor_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)],
) -> dict:
    from ...core.tracking_visitors import visitor_journey

    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Client '{client_id}' not found")
    try:
        result = visitor_journey(_get_db(), str(meta["id"]), visitor_id)
    except Exception as exc:
        logger.error("tracking_visitor_journey: read failed %s: %s", client_id, exc)
        raise HTTPException(503, detail="tracking journey unavailable")
    if result is None:
        raise HTTPException(404, detail="visitor not found")
    return {"client_id": client_id, **result}


@router.post(
    "/clients/{client_id}/tracking/reconcile",
    summary="Rebuild order↔visit matches from stored Shopify webhook events (shadow mode)",
    tags=["tracking"],
    response_model=dict,
)
def tracking_reconcile(
    client_id: str,
    _auth: Annotated[AuthContext, Depends(SCOPE_ADMIN_ONLY)],
    days: int = Query(7, ge=1, le=90),
) -> dict:
    """Admin only. Writes tracking_order_matches; sends nothing to ad platforms."""
    from ...core.tracking_reconciliation import backfill_from_events

    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Client '{client_id}' not found")
    client_uuid = str(meta["id"])
    db = _get_db()
    try:
        pix = db.table("clients").select("pixel_id").eq("id", client_uuid).limit(1).execute()
        pixel_id = (pix.data or [{}])[0].get("pixel_id")
    except Exception as exc:
        logger.error("tracking_reconcile: pixel_id lookup failed %s: %s", client_id, exc)
        raise HTTPException(503, detail="client lookup failed")
    if not pixel_id:
        raise HTTPException(422, detail="client has no pixel_id (Shopify webhook not configured)")

    since = datetime.now(timezone.utc) - timedelta(days=days)
    result = backfill_from_events(db, client_uuid, pixel_id, since)
    return {"client_id": client_id, "days": days, "mode": "shadow", **result}


def _tracking_request_meta(request: Request) -> dict:
    """Client IP (first X-Forwarded-For hop behind Railway) and User-Agent."""
    forwarded = request.headers.get("x-forwarded-for", "")
    ip = forwarded.split(",")[0].strip() if forwarded else None
    if not ip and request.client:
        ip = request.client.host
    return {"ip": ip or None, "user_agent": request.headers.get("user-agent")}


# ── POST /admin/h4-fixture ────────────────────────────────────────────────────

@router.post(
    "/admin/h4-fixture",
    summary="Safe H4 integration fixture — full chain in DB with guaranteed rollback",
    response_model=dict,
    status_code=200,
)
def run_h4_fixture(
    _auth: Annotated[AuthContext, Depends(SCOPE_ADMIN_ONLY)],
) -> dict:
    """
    Executes the H4 persistence chain (diagnosis → recommendation → task →
    action_event → action → outcome → learning_candidate) inside a PL/pgSQL
    EXCEPTION block that always rolls back.

    Returns IDs, rows_during, rows_after_rollback, rollback_verified, and
    traceability map.  No external effects.  No persistent rows.

    Guarded by:
      - SCOPE_ADMIN_ONLY (agency_admin JWT only)
      - H4_FIXTURE_ENABLED env var must be "true"
    """
    import os
    if os.environ.get("H4_FIXTURE_ENABLED", "").lower() != "true":
        raise HTTPException(403, "H4 fixture is disabled (set H4_FIXTURE_ENABLED=true to enable)")

    db = _get_db()
    try:
        res = db.rpc("h4_fixture_execute", {}).execute()
    except Exception as exc:
        logger.error("h4_fixture: RPC error: %s", exc)
        raise HTTPException(503, f"fixture RPC failed: {exc}")

    data = res.data if res and res.data else None
    if not data:
        raise HTTPException(503, "fixture returned no data")

    # RPC returns the jsonb directly as a dict (single row, single column)
    if isinstance(data, list) and data:
        result = data[0]
        if isinstance(result, dict) and "h4_fixture_execute" in result:
            result = result["h4_fixture_execute"]
    else:
        result = data

    return result


@router.post(
    "/admin/h4-idempotency-test",
    summary="Safe H4 idempotency test — constraint enforcement with guaranteed rollback",
    response_model=dict,
    status_code=200,
)
def run_h4_idempotency_test(
    _auth: Annotated[AuthContext, Depends(SCOPE_ADMIN_ONLY)],
) -> dict:
    """
    Tests the outcome unique constraint (action_event_id, evaluation_window_days)
    inside a PL/pgSQL EXCEPTION block that always rolls back.

    Returns dup_blocked_by_constraint, distinct_window_allowed, rollback_verified.
    """
    import os
    if os.environ.get("H4_FIXTURE_ENABLED", "").lower() != "true":
        raise HTTPException(403, "H4 fixture is disabled (set H4_FIXTURE_ENABLED=true to enable)")

    db = _get_db()
    try:
        res = db.rpc("h4_idempotency_test", {}).execute()
    except Exception as exc:
        logger.error("h4_idempotency_test: RPC error: %s", exc)
        raise HTTPException(503, f"idempotency test RPC failed: {exc}")

    data = res.data if res and res.data else None
    if not data:
        raise HTTPException(503, "idempotency test returned no data")

    if isinstance(data, list) and data:
        result = data[0]
        if isinstance(result, dict) and "h4_idempotency_test" in result:
            result = result["h4_idempotency_test"]
    else:
        result = data

    return result

# Canonical read-only transcript access; no provider or storage writes.
from .meeting_transcript import register_transcript_read as _register_transcript_read
_register_transcript_read(
    router, load_db=lambda: _get_db(),
    load_client_meta=lambda client_id: _load_client_meta(client_id),
    auth_dependency=SCOPE_READ_ANY,
)

from .campaign_period import register_campaign_period_read as _register_campaign_period_read
_register_campaign_period_read(router,load_db=lambda:_get_db(),
    load_client_meta=lambda client_id:_load_client_meta(client_id),auth_dependency=SCOPE_READ_ANY)


# ── POST /clients/{client_id}/weekly-deep-review/replay ───────────────────────
#
# Trigger a fresh Weekly Deep Review (internal agency analysis) for a client.
# Defaults to the most recently completed Mon-Sun week.
# Optional period_end param forces a specific week (useful for pilots / testing).
#
# Scope: agency_admin or platform_web.
# Returns: QUEUED job record; execution runs in BackgroundTasks.
# Idempotency: contract write is delete+insert on (client_slug, "weekly_deep_review", period_end).
#
# IMPORTANT: Weekly Deep Review is NOT client-facing. Never triggers delivery.

@router.post(
    "/clients/{client_id}/weekly-deep-review/replay",
    summary="Trigger (or replay) a Weekly Deep Review for a client",
    response_model=JobOut,
    status_code=202,
)
def replay_weekly_deep_review(
    client_id:        str,
    background_tasks: BackgroundTasks,
    period_end_str:   Optional[str] = Query(
        None,
        alias="period_end",
        description="ISO date for period_end (Sunday). Defaults to last completed Sunday.",
    ),
    _auth: Annotated[AuthContext, Depends(require_scopes("agency_admin", "platform_web"))] = None,
) -> JobOut:
    from ...core.weekly_deep_review import (
        execute_weekly_deep_review_replay,
        queue_weekly_deep_review_replay,
    )
    from ...core.weekly_review import _last_completed_week

    if period_end_str:
        try:
            period_end = date.fromisoformat(period_end_str)
        except ValueError:
            raise HTTPException(400, detail=f"invalid period_end: {period_end_str!r} — expected YYYY-MM-DD")
        # Snap to Sunday
        if period_end.weekday() != 6:
            period_end = period_end - timedelta(days=(period_end.weekday() + 1) % 7)
    else:
        _, period_end = _last_completed_week()

    period_start = period_end - timedelta(days=6)

    slug = client_id
    try:
        res = _get_db().table("clients").select("client_id").eq("client_id", slug).eq("is_active", True).maybe_single().execute()
        if not (res and res.data):
            raise HTTPException(404, detail=f"client not found: {slug!r}")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, detail=f"client lookup failed: {exc}")

    # Find prior job for replay_of linkage
    replay_of: Optional[str] = None
    try:
        prior = (
            _get_db()
            .table("core_job_runs")
            .select("id")
            .eq("job_type", "weekly_deep_review")
            .like("run_key", f"weekly_deep_review:{slug}:{period_end.isoformat()}%")
            .order("started_at", desc=True)
            .limit(1)
            .execute()
        )
        if prior and prior.data:
            replay_of = prior.data[0]["id"]
    except Exception as exc:
        logger.warning("replay_weekly_deep_review: prior-job lookup failed for %s: %s", slug, exc)

    db = _get_db()
    try:
        new_job_id = queue_weekly_deep_review_replay(db, slug, period_end, replay_of)
    except Exception as exc:
        logger.error("replay_weekly_deep_review: job insert failed for %s: %s", slug, exc)
        raise HTTPException(503, detail=f"failed to queue weekly deep review job: {exc}")

    background_tasks.add_task(execute_weekly_deep_review_replay, new_job_id, slug, period_end)

    run_key = f"weekly_deep_review:{slug}:{period_end.isoformat()}:replay:{new_job_id[:8]}"
    logger.info(
        "replay_weekly_deep_review: queued %s for %s (%s→%s, replay_of=%s)",
        new_job_id, slug, period_start, period_end, replay_of,
    )
    return JobOut(
        id=new_job_id,
        job_type="weekly_deep_review",
        run_key=run_key,
        status=JobStatus.QUEUED,
        attempt=1,
        replay_of=replay_of,
    )


def _memory_client_uuid(client_id: str, auth: AuthContext) -> str:
    meta = _load_client_meta(client_id)
    if not meta:
        raise HTTPException(404, "Client not found")
    refs = {str(meta.get(key)) for key in ("id", "client_id", "pixel_id") if meta.get(key)}
    if auth.client_ids is not None and not refs.intersection(auth.client_ids):
        raise HTTPException(403, "Access denied for this client")
    return str(meta["id"])


@router.get("/clients/{client_id}/memory", tags=["client-memory"])
def get_client_memory(
    client_id: str,
    auth: Annotated[AuthContext, Depends(SCOPE_CONTEXT_READ)],
    include_expired: bool = False,
) -> list[dict]:
    cid = _memory_client_uuid(client_id, auth)
    return list_memory(_get_db(), cid, include_expired=include_expired)


@router.post("/clients/{client_id}/memory", tags=["client-memory"], status_code=201)
def create_client_memory(
    client_id: str,
    body: ClientMemoryInput,
    auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)],
) -> dict:
    cid = _memory_client_uuid(client_id, auth)
    return save_memory(_get_db(), cid, body, auth.subject)


@router.put("/clients/{client_id}/memory/{memory_id}", tags=["client-memory"])
def edit_client_memory(
    client_id: str,
    memory_id: UUID,
    body: ClientMemoryInput,
    auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)],
) -> dict:
    cid = _memory_client_uuid(client_id, auth)
    return save_memory(_get_db(), cid, body, auth.subject, memory_id)


@router.post("/clients/{client_id}/memory/{memory_id}/expire", tags=["client-memory"])
def expire_client_memory(
    client_id: str,
    memory_id: UUID,
    auth: Annotated[AuthContext, Depends(SCOPE_PLATFORM_WRITE)],
) -> dict:
    cid = _memory_client_uuid(client_id, auth)
    return expire_memory(_get_db(), cid, memory_id)


def require_client_access(auth: AuthContext, client_ref: str | dict) -> None:
    if auth.client_ids is None:
        return
    if isinstance(client_ref, dict):
        refs = {str(client_ref.get(k)) for k in ("id", "client_id", "pixel_id") if client_ref.get(k)}
    else:
        refs = {str(client_ref)}
    if not refs.intersection(auth.client_ids):
        raise HTTPException(403, "Access denied for this client")


@router.get("/clients/{client_id}/monthly-plan", tags=["monthly-planning"])
def get_client_monthly_plan(
    client_id: str,
    auth: Annotated[AuthContext, Depends(SCOPE_INTERNAL_OPERATOR)],
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
) -> dict:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from ...core.monthly_planning import get_monthly_planning_overview

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")
    require_client_access(auth, str(client_meta["id"]))
    month_ref = month or datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%Y-%m")
    slug = client_meta.get("client_id") or client_id
    return get_monthly_planning_overview(str(client_meta["id"]), slug, month_ref, sb=_get_db())


@router.put("/clients/{client_id}/monthly-plan", tags=["monthly-planning"])
def put_client_monthly_plan(
    client_id: str,
    body: dict,
    auth: Annotated[AuthContext, Depends(SCOPE_INTERNAL_OPERATOR)],
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
) -> dict:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from ...core.monthly_planning import upsert_monthly_plan

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")
    require_client_access(auth, str(client_meta["id"]))
    month_ref = month or str(body.get("month_ref") or datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%Y-%m"))
    if not re.fullmatch(r"\d{4}-\d{2}", month_ref):
        raise HTTPException(422, "month_ref must be YYYY-MM")
    slug = client_meta.get("client_id") or client_id
    return upsert_monthly_plan(
        str(client_meta["id"]),
        slug,
        month_ref,
        body,
        updated_by=getattr(auth, "subject", None),
        sb=_get_db(),
    )


@router.post("/clients/{client_id}/monthly-plan/simulate", tags=["monthly-planning"])
def post_client_monthly_plan_simulate(
    client_id: str,
    body: dict,
    auth: Annotated[AuthContext, Depends(SCOPE_INTERNAL_OPERATOR)],
) -> dict:
    from ...core.monthly_planning import simulate_monthly_plan

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")
    require_client_access(auth, str(client_meta["id"]))
    return simulate_monthly_plan(body)


@router.get("/clients/{client_id}/client-context", tags=["hermes-read"])
def get_hermes_client_context(
    client_id: str,
    auth: Annotated[AuthContext, Depends(SCOPE_CONTEXT_READ)],
) -> dict:
    from ...core.hermes_read_api import build_client_context

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")
    require_client_access(auth, str(client_meta["id"]))
    slug = client_meta.get("client_id") or client_id
    return build_client_context(_get_db(), str(client_meta["id"]), slug)


@router.get("/clients/{client_id}/pacing/forecast", tags=["hermes-read"])
def get_hermes_pacing_forecast(
    client_id: str,
    auth: Annotated[AuthContext, Depends(SCOPE_CONTEXT_READ)],
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
) -> dict:
    from ...core.hermes_read_api import build_pacing_forecast

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")
    require_client_access(auth, str(client_meta["id"]))
    slug = client_meta.get("client_id") or client_id
    return build_pacing_forecast(_get_db(), str(client_meta["id"]), slug, month_ref=month)


@router.get("/clients/{client_id}/meta/performance", tags=["hermes-read"])
def get_hermes_meta_performance(
    client_id: str,
    auth: Annotated[AuthContext, Depends(SCOPE_CONTEXT_READ)],
    window_days: int = Query(default=7, ge=7, le=30),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    from ...core.hermes_read_api import build_meta_creative_performance

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")
    require_client_access(auth, str(client_meta["id"]))
    slug = client_meta.get("client_id") or client_id
    return build_meta_creative_performance(_get_db(), str(client_meta["id"]), slug, window_days=window_days, limit=limit)


@router.get("/clients/{client_id}/revenue-v2-daily", tags=["hermes-read"])
def get_hermes_revenue_v2_daily(
    client_id: str,
    auth: Annotated[AuthContext, Depends(SCOPE_CONTEXT_READ)],
    date_from: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    channel_scope: str = Query(default="online", pattern=r"^(online|total)$"),
) -> dict:
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from ...core.hermes_read_api import build_revenue_v2_daily

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")
    require_client_access(auth, str(client_meta["id"]))
    today_brt = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    d_to = date_to or (today_brt - timedelta(days=1)).isoformat()
    d_from = date_from or (today_brt - timedelta(days=30)).isoformat()
    slug = client_meta.get("client_id") or client_id
    return build_revenue_v2_daily(_get_db(), str(client_meta["id"]), slug, date_from=d_from, date_to=d_to, channel_scope=channel_scope)


@router.get("/clients/{client_id}/ga4/sources", tags=["hermes-read"])
def get_hermes_ga4_sources(
    client_id: str,
    auth: Annotated[AuthContext, Depends(SCOPE_CONTEXT_READ)],
    days: int = Query(default=28, ge=1, le=90),
) -> dict:
    from ...core.hermes_read_api import build_ga4_sources

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")
    require_client_access(auth, str(client_meta["id"]))
    slug = client_meta.get("client_id") or client_id
    return build_ga4_sources(_get_db(), str(client_meta["id"]), slug, days=days)


@router.get("/clients/{client_id}/annotations/evaluations", tags=["hermes-read"])
def get_hermes_annotation_evaluations(
    client_id: str,
    auth: Annotated[AuthContext, Depends(SCOPE_CONTEXT_READ)],
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    from ...core.hermes_read_api import _envelope

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")
    require_client_access(auth, str(client_meta["id"]))
    slug = client_meta.get("client_id") or client_id
    rows = (
        _get_db().table("annotation_evaluations")
        .select("*")
        .eq("client_id", str(client_meta["id"]))
        .order("evaluated_at", desc=True)
        .limit(limit)
        .execute()
    ).data or []
    latest_ts = max((str(r["evaluated_at"]) for r in rows if r.get("evaluated_at")), default=None)
    return {
        **_envelope(
            source="annotation_evaluations",
            synced_at=latest_ts,
            currency=str(client_meta.get("currency") or "BRL"),
            attribution_model="ad_platform_reported_vs_control",
            conversion_date_basis="ad_campaigns_7d_snapshot",
        ),
        "client_id": slug,
        "evaluations": rows,
    }


@router.get("/clients/{client_id}/inventory/daily", tags=["hermes-read"])
def get_hermes_inventory_daily(
    client_id: str,
    auth: Annotated[AuthContext, Depends(SCOPE_CONTEXT_READ)],
    days: int = Query(default=30, ge=1, le=90),
) -> dict:
    from ...core.historical_series import build_inventory_daily

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")
    require_client_access(auth, str(client_meta["id"]))
    slug = client_meta.get("client_id") or client_id
    return build_inventory_daily(_get_db(), str(client_meta["id"]), slug, days=days)


@router.get("/clients/{client_id}/pixel/hourly-health", tags=["hermes-read"])
def get_hermes_pixel_hourly_health(
    client_id: str,
    auth: Annotated[AuthContext, Depends(SCOPE_CONTEXT_READ)],
    hours: int = Query(default=48, ge=1, le=168),
) -> dict:
    from ...core.historical_series import build_pixel_hourly_health

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")
    require_client_access(auth, str(client_meta["id"]))
    slug = client_meta.get("client_id") or client_id
    return build_pixel_hourly_health(_get_db(), str(client_meta["id"]), slug, hours=hours)


@router.get("/clients/{client_id}/conversions/daily-composition", tags=["hermes-read"])
def get_hermes_conversions_daily_composition(
    client_id: str,
    auth: Annotated[AuthContext, Depends(SCOPE_CONTEXT_READ)],
    days: int = Query(default=30, ge=1, le=90),
) -> dict:
    from ...core.historical_series import build_conversions_daily_composition

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")
    require_client_access(auth, str(client_meta["id"]))
    slug = client_meta.get("client_id") or client_id
    return build_conversions_daily_composition(_get_db(), str(client_meta["id"]), slug, days=days)


@router.get("/clients/{client_id}/consent/summary", tags=["hermes-read"])
def get_hermes_consent_summary(
    client_id: str,
    auth: Annotated[AuthContext, Depends(SCOPE_CONTEXT_READ)],
    days: int = Query(default=30, ge=1, le=90),
) -> dict:
    from ...core.historical_series import build_consent_summary

    client_meta = _load_client_meta(client_id)
    if not client_meta:
        raise HTTPException(404, f"client not found: {client_id!r}")
    require_client_access(auth, str(client_meta["id"]))
    slug = client_meta.get("client_id") or client_id
    return build_consent_summary(_get_db(), str(client_meta["id"]), slug, days=days)


@router.get("/analysis-requests", tags=["analysis-requests"])
def get_analysis_requests(
    auth: Annotated[AuthContext, Depends(SCOPE_ANALYSIS_QUEUE)],
    client_id: Optional[str] = Query(default=None),
    status: str = Query(default="pending", pattern=r"^(pending|claimed|done|failed)$"),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    from ...core.analysis_requests import list_analysis_requests

    client_uuid: Optional[str] = None
    if client_id:
        meta = _load_client_meta(client_id)
        if not meta:
            raise HTTPException(404, f"client not found: {client_id!r}")
        require_client_access(auth, str(meta["id"]))
        client_uuid = str(meta["id"])
    items = list_analysis_requests(client_uuid=client_uuid, status=status, limit=limit, sb=_get_db())
    return {"items": items, "count": len(items), "status": status}


@router.patch("/analysis-requests/{request_id}", tags=["analysis-requests"])
def patch_analysis_request_status(
    request_id: UUID,
    body: dict,
    auth: Annotated[AuthContext, Depends(SCOPE_ANALYSIS_QUEUE)],
) -> dict:
    from ...core.analysis_requests import (
        AnalysisRequestConflictError,
        transition_analysis_request,
    )

    new_status = str(body.get("status") or "").strip().lower()
    err_msg = body.get("error_message")
    actor = getattr(auth, "subject", None) or auth.scope
    try:
        return transition_analysis_request(
            str(request_id),
            new_status=new_status,
            actor=actor,
            error_message=str(err_msg) if err_msg else None,
            sb=_get_db(),
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except AnalysisRequestConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/analysis-requests/{request_id}/claim", tags=["analysis-requests"])
def post_claim_analysis_request(
    request_id: UUID,
    auth: Annotated[AuthContext, Depends(SCOPE_ANALYSIS_QUEUE)],
) -> dict:
    from ...core.analysis_requests import (
        AnalysisRequestConflictError,
        claim_analysis_request,
    )

    actor = getattr(auth, "subject", None) or auth.scope
    try:
        return claim_analysis_request(str(request_id), actor=actor, sb=_get_db())
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except AnalysisRequestConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/analysis-requests/{request_id}/result", tags=["analysis-requests"])
def post_analysis_request_result(
    request_id: UUID,
    body: dict,
    auth: Annotated[AuthContext, Depends(SCOPE_ANALYSIS_QUEUE)],
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
) -> dict:
    from ...core.analysis_requests import (
        AnalysisRequestConflictError,
        submit_analysis_request_result,
    )

    status = str(body.get("status") or "done").strip().lower()
    raw_result = body.get("result") if isinstance(body.get("result"), dict) else body
    err_msg = body.get("error_message")
    actor = getattr(auth, "subject", None) or auth.scope
    try:
        return submit_analysis_request_result(
            str(request_id),
            result_payload=raw_result,
            status=status,
            idempotency_key=idempotency_key or (str(body.get("idempotency_key")) if body.get("idempotency_key") else None),
            error_message=str(err_msg) if err_msg else None,
            actor=actor,
            sb=_get_db(),
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except AnalysisRequestConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc



@router.get("/clients/{client_id}/leads/summary", tags=["hermes-read"])
def get_client_leads_summary(
    client_id: str,
    auth: Annotated[AuthContext, Depends(SCOPE_READ_ANY)],
    days: int = Query(default=30, ge=1, le=365),
) -> dict:
    from ...core.hermes_read_api import build_leads_summary_by_platform

    meta = _load_client_meta(client_id)
    if not meta or not meta.get("id"):
        raise HTTPException(404, f"client not found: {client_id!r}")
    slug = str(meta.get("client_id") or client_id)
    require_client_access(auth, slug, client_uuid=str(meta["id"]), requested_id=client_id)
    return build_leads_summary_by_platform(_get_db(), str(meta["id"]), slug, days=days)
