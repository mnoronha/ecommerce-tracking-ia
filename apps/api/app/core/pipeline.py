"""
Core Pipeline — orchestrates a full Deterministic Core run for a client.

Flow per run:
  1. Load client config + truth versions from DB
  2. For each source_system: collect → DQG → compute metrics → update core_data_sources
  3. Compute derived metrics (total_spend, mer)
  4. Write snapshot to core_metric_snapshots
  5. Reconcile: compare collected aggregates vs written snapshot
  6. Update source reconciliation state
  7. Return PipelineResult

Security:
  - Credentials are decrypted in-memory only (Fernet)
  - No credential values are logged

Operational safety:
  - Does NOT modify legacy cron jobs
  - Does NOT send any ad platform events
  - Does NOT modify Media buy campaigns
  - Does NOT touch Hermes or Platform
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Optional

from ..database import get_supabase
from ..services import crypto
from .collectors.business import collect_business
from .collectors.ga4 import collect_ga4
from .collectors.google_ads import collect_google_ads
from .collectors.meta_ads import collect_meta_ads
from .dqg import CollectionResult, DQGReport, run_dqg
from .metric_registry import DERIVED_DEPS, METRIC_REGISTRY
from .reconciler import reconcile_snapshot, update_source_reconciliation
from .snapshot_writer import build_metric_value, write_snapshot

logger = logging.getLogger(__name__)


# ── Result types ──────────────────────────────────────────────────────────────

@dataclass
class SourceResult:
    source_system: str
    source_key: str
    collection: CollectionResult
    dqg: DQGReport
    reconciliation: Optional[dict[str, Any]] = None


@dataclass
class PipelineResult:
    client_id: str
    period_start: date
    period_end: date
    run_id: str
    snapshot_id: Optional[str]
    sources: list[SourceResult] = field(default_factory=list)
    metrics: list[dict[str, Any]] = field(default_factory=list)
    health: dict[str, str] = field(default_factory=dict)
    error: Optional[str] = None

    @property
    def success(self) -> bool:
        return self.snapshot_id is not None and self.error is None

    def summary(self) -> dict[str, Any]:
        return {
            "run_id":       self.run_id,
            "client_id":    self.client_id,
            "period":       f"{self.period_start}→{self.period_end}",
            "snapshot_id":  self.snapshot_id,
            "success":      self.success,
            "sources": {
                s.source_system: {
                    "source_state":  s.dqg.source_state,
                    "all_passed":    s.dqg.all_passed,
                    "reconciliation": s.reconciliation.get("status") if s.reconciliation else None,
                }
                for s in self.sources
            },
            "metrics_count": len(self.metrics),
            "error": self.error,
        }


# ── Source-key helpers ────────────────────────────────────────────────────────

def _source_key(source_system: str, account_id: str) -> str:
    clean = account_id.replace("-", "").replace(" ", "")
    return f"{source_system}:{clean}"


def _google_clean(cid: str) -> str:
    return cid.replace("-", "").replace(" ", "")


# ── ad_campaigns campaign-level persistence (P3) ─────────────────────────────

def _persist_campaign_rows(
    client_uuid: str,
    platform: str,
    period_end: date,
    rows: list[dict[str, Any]],
) -> None:
    """
    Persist campaign-level rows to ad_campaigns.
    Uses delete+insert for idempotency (partial unique index enforces no concurrent dupes).
    Meta rows use 'meta_purchases'/'meta_revenue' field names.
    Google rows (from Core collector summary_row) do not have campaign-level data — skip.
    """
    if not rows:
        return

    date_str = period_end.isoformat()
    insert_rows: list[dict[str, Any]] = []

    for r in rows:
        campaign_id = str(r.get("campaign_id") or "")
        if not campaign_id:
            continue

        spend   = float(r.get("spend") or 0)
        impr    = int(r.get("impressions") or 0)
        clicks  = int(r.get("clicks") or 0)

        # Meta: meta_purchases / meta_revenue; Google campaign rows (future): conversions / conversions_value
        convs   = int(float(r.get("meta_purchases") or r.get("conversions") or 0))
        revenue = float(r.get("meta_revenue") or r.get("conversions_value") or 0)

        roas = round(revenue / spend, 4) if spend > 0 else None
        cpa  = round(spend / convs, 2)   if convs  > 0 else None
        ctr  = round(clicks / impr * 100, 4) if impr > 0 else None
        cpc  = float(r["cpc"]) if r.get("cpc") is not None else (round(spend / clicks, 2) if clicks > 0 else None)
        cpm  = float(r["cpm"]) if r.get("cpm") is not None else (round(spend / impr * 1000, 2) if impr > 0 else None)

        insert_rows.append({
            "client_id":     client_uuid,
            "platform":      platform,
            "campaign_id":   campaign_id,
            "campaign_name": r.get("campaign_name") or None,
            "date":          date_str,
            "spend":         spend,
            "impressions":   impr,
            "clicks":        clicks,
            "conversions":   convs,
            "revenue":       revenue,
            "roas":          roas,
            "cpa":           cpa,
            "ctr":           ctr,
            "cpc":           cpc,
            "cpm":           cpm,
            # ad_id, adset_id intentionally omitted → NULL → campaign-level row
        })

    if not insert_rows:
        return

    campaign_ids = [r["campaign_id"] for r in insert_rows]
    try:
        sb = get_supabase()
        # Delete-then-insert for idempotency; partial index prevents concurrent dupes
        sb.table("ad_campaigns").delete() \
            .eq("client_id", client_uuid) \
            .eq("platform", platform) \
            .eq("date", date_str) \
            .is_("ad_id", "null") \
            .in_("campaign_id", campaign_ids) \
            .execute()
        sb.table("ad_campaigns").insert(insert_rows).execute()
        logger.info(
            "pipeline: persisted %d campaign rows platform=%s date=%s",
            len(insert_rows), platform, date_str,
        )
    except Exception as exc:
        logger.warning(
            "pipeline: ad_campaigns persistence failed %s/%s/%s: %s",
            client_uuid, platform, date_str, exc,
        )


# ── core_data_sources updater ─────────────────────────────────────────────────

def _is_source_not_contracted(sb, client_id: str, source_key: str) -> bool:
    """Return True when `core_data_sources` explicitly marks (client_id, source_key) as NOT_CONTRACTED."""
    try:
        res = (
            sb.table("core_data_sources")
            .select("source_state")
            .eq("client_id", client_id)
            .eq("source_key", source_key)
            .limit(1)
            .execute()
        )
        rows = res.data or []
        return bool(rows and str(rows[0].get("source_state") or "").upper() == "NOT_CONTRACTED")
    except Exception:
        return False


def _upsert_source_state(
    client_id: str,
    source_key: str,
    source_state: str,
    last_error: Optional[str],
    has_data: bool,
) -> None:
    sb  = get_supabase()
    now = datetime.now(timezone.utc).isoformat()
    row: dict[str, Any] = {
        "source_state":        source_state,
        "last_attempt_at":     now,
        "reconciliation_state": None,  # reset at start of each run; set by reconciler if run
        "updated_at":          now,
    }
    if last_error:
        row["last_error"] = last_error
    else:
        row["last_error"] = None
    if has_data:
        row["last_data_at"]       = now
        row["last_validated_at"]  = now
    try:
        sb.table("core_data_sources").update(row).eq(
            "client_id", client_id
        ).eq("source_key", source_key).execute()
    except Exception as exc:
        logger.warning("pipeline: source state update failed %s/%s: %s", client_id, source_key, exc)


# ── Main pipeline ─────────────────────────────────────────────────────────────

def run_pipeline(
    client_id: str,       # canonical slug e.g. "lk-sneakers"
    period_start: date,
    period_end: date,
    view: str = "live",
    persist_campaign_rows: bool = True,
    capture_campaign_period: bool = False,
) -> PipelineResult:
    run_id = f"core:{client_id}:{period_start.isoformat()}:{uuid.uuid4().hex[:8]}"
    logger.info("pipeline: starting run %s", run_id)

    # ── Load client ───────────────────────────────────────────────────────────
    sb = get_supabase()
    try:
        client_row = (
            sb.table("clients")
            .select(
                "id, client_id, name, timezone, currency, country, business_model, "
                "ecommerce_platform, shopify_health, "
                "meta_ad_account_id, meta_access_token, "
                "google_ads_customer_id, google_ads_refresh_token, google_ads_login_customer_id, "
                "ga4_property_id"
            )
            .eq("client_id", client_id)
            .single()
            .execute()
        )
    except Exception as exc:
        logger.error("pipeline: client load failed for %s: %s", client_id, exc)
        return PipelineResult(
            client_id=client_id, period_start=period_start, period_end=period_end,
            run_id=run_id, snapshot_id=None, error=f"client load failed: {exc}",
        )

    c = client_row.data
    if not c:
        return PipelineResult(
            client_id=client_id, period_start=period_start, period_end=period_end,
            run_id=run_id, snapshot_id=None, error=f"client not found: {client_id}",
        )

    crypto.decrypt_client_secrets(c)
    client_uuid = c["id"]
    currency    = c.get("currency") or "BRL"
    tz          = c.get("timezone") or "America/Sao_Paulo"

    # ── Load truth versions + target_truth ───────────────────────────────────
    try:
        truth_row = (
            sb.table("core_client_truth")
            .select("client_version, target_version, conversion_map_version, target_truth")
            .eq("client_id", client_id)
            .order("valid_from", desc=True)
            .limit(1)
            .execute()
        )
        tv = truth_row.data[0] if truth_row.data else {}
    except Exception:
        tv = {}

    ctv = int(tv.get("client_version", 1))
    ttv = int(tv.get("target_version", 1))
    cmv = int(tv.get("conversion_map_version", 1))
    raw_tt = tv.get("target_truth") or {}
    target_truth: dict = raw_tt if isinstance(raw_tt, dict) else {}

    # ── Collect + DQG per source ──────────────────────────────────────────────
    sources:     list[SourceResult] = []
    all_aggs:    dict[str, float]   = {}
    health:      dict[str, str]     = {}

    # — Meta Ads ───────────────────────────────────────────────────────────────
    if c.get("meta_ad_account_id") and c.get("meta_access_token"):
        acct_id  = c["meta_ad_account_id"]
        src_key  = _source_key("meta_ads", acct_id)
        coll     = collect_meta_ads(
            account_id=acct_id,
            access_token=c["meta_access_token"],
            period_start=period_start,
            period_end=period_end,
            client_currency=currency,
            client_timezone=tz,
        )
        dqg = run_dqg(coll)
        _upsert_source_state(
            client_id, src_key, dqg.source_state, coll.error, dqg.has_data,
        )
        health["meta_ads"] = dqg.source_state
        if dqg.source_state in ("READY", "PARTIAL"):
            all_aggs.update(coll.aggregates)
            if persist_campaign_rows:
                _persist_campaign_rows(client_uuid, "meta", period_end, coll.rows)
        sources.append(SourceResult("meta_ads", src_key, coll, dqg))
    else:
        health["meta_ads"] = "NOT_CONTRACTED"

    # — Google Ads ─────────────────────────────────────────────────────────────
    if c.get("google_ads_customer_id") and c.get("google_ads_refresh_token"):
        cid     = c["google_ads_customer_id"]
        manager = c.get("google_ads_login_customer_id") or None
        src_key = _source_key("google_ads", _google_clean(cid))
        coll    = collect_google_ads(
            customer_id=cid,
            refresh_token=c["google_ads_refresh_token"],
            period_start=period_start,
            period_end=period_end,
            manager_id=manager,
            client_currency=currency,
            client_timezone=tz,
        )
        dqg = run_dqg(coll)
        _upsert_source_state(
            client_id, src_key, dqg.source_state, coll.error, dqg.has_data,
        )
        health["google_ads"] = dqg.source_state
        if dqg.source_state in ("READY", "PARTIAL"):
            all_aggs.update(coll.aggregates)
            if persist_campaign_rows:
                _persist_campaign_rows(client_uuid, "google", period_end, coll.rows)
        sources.append(SourceResult("google_ads", src_key, coll, dqg))
    else:
        health["google_ads"] = "NOT_CONTRACTED"

    # — GA4 ────────────────────────────────────────────────────────────────────
    if c.get("ga4_property_id") and c.get("google_ads_refresh_token"):
        prop_id = c["ga4_property_id"]
        src_key = f"ga4:{prop_id}"
        coll    = collect_ga4(
            property_id=prop_id,
            refresh_token=c["google_ads_refresh_token"],
            period_start=period_start,
            period_end=period_end,
            client_currency=currency,
            client_timezone=tz,
        )
        dqg = run_dqg(coll)
        _upsert_source_state(
            client_id, src_key, dqg.source_state, coll.error, dqg.has_data,
        )
        health["ga4"] = dqg.source_state
        if dqg.source_state in ("READY", "PARTIAL"):
            all_aggs.update(coll.aggregates)
        sources.append(SourceResult("ga4", src_key, coll, dqg))
    elif not c.get("ga4_property_id"):
        src_key = f"ga4:{client_id}"
        if _is_source_not_contracted(sb, client_id, src_key):
            # Explicitly marked NOT_CONTRACTED in core_data_sources — preserve state so daily
            # runs do not revert it to MISSING and re-open chronic SOURCE_ERROR alerts.
            health["ga4"] = "NOT_CONTRACTED"
        else:
            # Property ID not configured — data pathway absent, not merely un-contracted
            _upsert_source_state(client_id, src_key, "MISSING", "ga4_property_id_missing", False)
            health["ga4"] = "MISSING"
    else:
        health["ga4"] = "NOT_CONTRACTED"

    # — Business ───────────────────────────────────────────────────────────────
    # Semantic state rules (in order of precedence):
    #   MISSING     → no adapter for this platform (data pathway absent)
    #   ACCESS_MISSING → adapter exists, credential invalid/rejected (cannot trust 0)
    #   NO_DATA     → adapter OK, credential valid, query ran, zero results returned
    #   READY/PARTIAL → data collected
    _PLATFORMS_WITH_ADAPTER = frozenset({"shopify"})
    platform       = (c.get("ecommerce_platform") or "").lower()
    shopify_health = (c.get("shopify_health") or "").lower()
    src_key        = f"shopify:{client_id}"

    if platform not in _PLATFORMS_WITH_ADAPTER:
        _upsert_source_state(
            client_id, src_key, "NOT_CONTRACTED", f"adapter_missing:{platform or 'unknown'}", False,
        )
        health["business"] = "NOT_CONTRACTED"
        # revenue_business absent from aggregates → NOT_APPLICABLE in snapshot, not 0
        # (Overview KPI cards fall back explicitly to Journey Truth / GA4).
    elif shopify_health == "invalid":
        # Token rejected by Shopify — webhook sync broken, local DB cannot be trusted as current
        _upsert_source_state(
            client_id, src_key, "ACCESS_MISSING", f"shopify_health:invalid", False,
        )
        health["business"] = "ACCESS_MISSING"
        # revenue_business absent from aggregates → ACCESS_MISSING in snapshot, not 0
    else:
        coll = collect_business(
            client_uuid=client_uuid,
            client_id=client_id,
            period_start=period_start,
            period_end=period_end,
            client_currency=currency,
            client_timezone=tz,
        )
        dqg = run_dqg(coll)
        _upsert_source_state(
            client_id, src_key, dqg.source_state, coll.error, dqg.has_data,
        )
        health["business"] = dqg.source_state
        # Business: 0 orders is valid data — include even with source_state=NO_DATA
        all_aggs.update(coll.aggregates)
        sources.append(SourceResult("shopify", src_key, coll, dqg))

    # ── Derived metrics ───────────────────────────────────────────────────────
    meta_spend   = all_aggs.get("meta_spend",   0.0) or 0.0
    google_spend = all_aggs.get("google_spend", 0.0) or 0.0
    total_spend  = round(meta_spend + google_spend, 2)
    all_aggs["total_spend"] = total_spend

    rev = all_aggs.get("revenue_business", 0.0) or 0.0
    all_aggs["mer"] = round(rev / total_spend, 4) if total_spend > 0 else None  # type: ignore[assignment]

    meta_cv    = all_aggs.get("meta_conversion_value", 0.0) or 0.0
    google_cv  = all_aggs.get("google_conversion_value", 0.0) or 0.0
    meta_convs = all_aggs.get("meta_conversions", 0.0) or 0.0
    google_convs = all_aggs.get("google_conversions", 0.0) or 0.0

    all_aggs["roas_meta"]   = round(meta_cv / meta_spend, 4) if meta_spend > 0 else None  # type: ignore[assignment]
    all_aggs["roas_google"] = round(google_cv / google_spend, 4) if google_spend > 0 else None  # type: ignore[assignment]
    all_aggs["cpa_meta"]    = round(meta_spend / meta_convs, 2) if meta_convs > 0 else None  # type: ignore[assignment]
    all_aggs["cpa_google"]  = round(google_spend / google_convs, 2) if google_convs > 0 else None  # type: ignore[assignment]

    # Only compute ecommerce derived metrics when purchase query succeeded (not None).
    # If _fetch_google_purchase_range failed, keys are absent from all_aggs — leave derived as None.
    google_purchase_convs = all_aggs.get("google_purchase_conversions")
    google_purchase_cv    = all_aggs.get("google_purchase_conversion_value")
    if google_purchase_convs is not None and google_purchase_cv is not None:
        all_aggs["google_roas_ecommerce"] = round(google_purchase_cv / google_spend, 4) if google_spend > 0 else None  # type: ignore[assignment]
        all_aggs["google_cpa_ecommerce"]  = round(google_spend / google_purchase_convs, 2) if google_purchase_convs > 0 else None  # type: ignore[assignment]

    # ── Build metric values ───────────────────────────────────────────────────
    metric_values: list[dict[str, Any]] = []
    # source_system → health domain key (health uses domain names, not source_system)
    _sys_to_domain = {
        "shopify":    "business",
        "meta_ads":   "meta_ads",
        "google_ads": "google_ads",
        "ga4":        "ga4",
    }

    for m_def in METRIC_REGISTRY.values():
        domain_key = _sys_to_domain.get(m_def.source_system, m_def.source_system)
        src_state = health.get(
            domain_key,
            "NOT_CONTRACTED" if m_def.aggregation != "derived" else "READY",
        )
        if m_def.aggregation == "derived":
            # Use worst state of deps regardless of whether they appear in all_aggs.
            # A dep absent from all_aggs means its source was not READY/PARTIAL,
            # so the derived metric is at least as degraded as that dep's source.
            dep_states = [
                health.get(_dep_source(k), "MISSING")
                for k in DERIVED_DEPS.get(m_def.key, [])
            ]
            src_state = _worst_state(dep_states) if dep_states else "READY"
            # Register this derived metric's state so downstream derived deps
            # (e.g. mer depends on total_spend) can find it in health.
            health[m_def.key] = src_state

        raw_value = all_aggs.get(m_def.key)
        v_status  = _source_state_to_value_status(src_state, raw_value)

        # Wire target from target_truth (P2). Deterministic: no threshold policy.
        tt_entry = target_truth.get(m_def.key)
        tgt: float | None = None
        tgt_ratio: float | None = None
        if isinstance(tt_entry, dict) and "target" in tt_entry:
            try:
                tgt = float(tt_entry["target"])
                visible_value = raw_value if v_status in ("OK", "PARTIAL") else None
                if visible_value is not None and tgt and tgt > 0:
                    tgt_ratio = round(visible_value / tgt, 4)
            except (TypeError, ValueError):
                tgt = None

        mv = build_metric_value(
            metric_key=m_def.key,
            value=raw_value if v_status in ("OK", "PARTIAL") else None,
            unit=m_def.unit,
            value_status=v_status,
            currency=m_def.currency,
            domain=m_def.domain.value,
            certification_status="PROVISIONAL",
            target=tgt,
            target_ratio=tgt_ratio,
        )
        metric_values.append(mv)

    # ── Write snapshot ────────────────────────────────────────────────────────
    try:
        snap_id = write_snapshot(
            client_id=client_id,
            period_start=period_start,
            period_end=period_end,
            view=view,
            metrics=metric_values,
            health=health,
            client_truth_version=ctv,
            target_truth_version=ttv,
            conversion_map_version=cmv,
            source_run_id=run_id,
        )
    except Exception as exc:
        logger.error("pipeline: snapshot write failed for %s: %s", client_id, exc)
        return PipelineResult(
            client_id=client_id, period_start=period_start, period_end=period_end,
            run_id=run_id, snapshot_id=None, sources=sources,
            metrics=metric_values, health=health,
            error=f"snapshot write failed: {exc}",
        )

    # Opt-in period evidence is linked to this exact snapshot, never ad_campaigns.
    if capture_campaign_period:
        from .campaign_period import capture
        capture(sb,client_id,period_start,period_end,snap_id,
                {m['metric_key']:m for m in metric_values},c,
                collected_at=datetime.now(timezone.utc).isoformat())

    # ── Reconcile per source ──────────────────────────────────────────────────
    for sr in sources:
        # Skip reconciliation when source had no data — nothing meaningful to compare
        if sr.dqg.source_state not in ("READY", "PARTIAL"):
            sr.dqg.add_reconciliation_result(
                passed=True,
                detail=f"skipped: source_state={sr.dqg.source_state}",
            )
            continue

        recon = reconcile_snapshot(
            snapshot_id=snap_id,
            source_system=sr.source_system,
            collected_aggregates=sr.collection.aggregates,
            written_metrics=metric_values,
        )
        sr.reconciliation = recon
        recon_ok = recon["status"] == "OK"
        sr.dqg.add_reconciliation_result(
            passed=recon_ok,
            detail=None if recon_ok else str(recon.get("metrics", {})),
        )
        update_source_reconciliation(
            client_id=client_id,
            source_key=sr.source_key,
            recon_status=recon["status"],
            recon_detail=str(recon.get("metrics", {})) if not recon_ok else None,
        )
        if not recon_ok:
            logger.warning(
                "pipeline: RECONCILIATION_MISMATCH %s/%s: %s",
                client_id, sr.source_system, recon.get("metrics"),
            )

    # PR 3: Best-effort daily reconciliation materialization for trailing 3 closed days
    try:
        from datetime import timedelta as _td
        from .daily_reconciliation import materialize_daily_reconciliation
        trailing_dates = [period_end - _td(days=offset) for offset in range(2, -1, -1)]
        materialize_daily_reconciliation(
            client_uuid=str(client_uuid),
            client_id=client_id,
            target_dates=trailing_dates,
            client_timezone=client_timezone,
        )
    except Exception as exc_recon:
        logger.debug("pipeline: daily_reconciliation skipped for %s: %s", client_id, exc_recon)

    logger.info("pipeline: run %s complete — snapshot %s", run_id, snap_id)
    return PipelineResult(
        client_id=client_id,
        period_start=period_start,
        period_end=period_end,
        run_id=run_id,
        snapshot_id=snap_id,
        sources=sources,
        metrics=metric_values,
        health=health,
    )


# ── Helpers ───────────────────────────────────────────────────────────────────

def _dep_source(metric_key: str) -> str:
    """Map a metric_key to its health-lookup key.

    For derived metrics (source_system="derived"), return the metric_key itself
    so the health dict can be populated as derived states are computed.
    For source metrics, map to the semantic domain key used in the health dict.
    """
    m = METRIC_REGISTRY.get(metric_key)
    if not m:
        return "MISSING"
    if m.source_system == "derived":
        # Derived metrics are registered in health under their own key,
        # not under "derived" (which is never in the health dict).
        return metric_key
    mapping = {
        "shopify":    "business",
        "meta_ads":   "meta_ads",
        "google_ads": "google_ads",
        "ga4":        "ga4",
    }
    return mapping.get(m.source_system, m.source_system)


_STATE_RANK = {
    "READY": 0, "NO_DATA": 1, "STALE": 2, "PARTIAL": 3,
    "ACCESS_MISSING": 4, "PERMISSION_DENIED": 4, "NOT_CONTRACTED": 5,
    "MISSING": 6, "ERROR": 7,
}


def _worst_state(states: list[str]) -> str:
    if not states:
        return "READY"
    return max(states, key=lambda s: _STATE_RANK.get(s, 6))


def _source_state_to_value_status(source_state: str, value: Any) -> str:
    mapping = {
        "READY":             "OK",
        "PARTIAL":           "PARTIAL",
        "STALE":             "STALE",
        "NO_DATA":           "NO_DATA",
        "MISSING":           "MISSING",
        "ACCESS_MISSING":    "MISSING",
        "PERMISSION_DENIED": "MISSING",
        "NOT_CONTRACTED":    "NOT_APPLICABLE",
        "NOT_APPLICABLE":    "NOT_APPLICABLE",
        "ERROR":             "MISSING",
    }
    vs = mapping.get(source_state, "UNKNOWN")
    # Never map None value to OK — absence check
    if vs == "OK" and value is None:
        return "NO_DATA"
    return vs
