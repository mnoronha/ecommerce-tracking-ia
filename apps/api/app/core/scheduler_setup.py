"""
Shared APScheduler builder for Noro Platform (PRD §21.4).

Single source of truth for all background scheduled jobs so both:
  - Dedicated worker process (`python -m app.worker` with `pg_try_advisory_lock`)
  - Optional embedded mode (`ENABLE_EMBEDDED_SCHEDULER=true` in `app.main`)
register the exact same job set with explicit UTC timezone and `max_instances=1`.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Optional

from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED
from apscheduler.schedulers.background import BackgroundScheduler

from .alert_evaluator import evaluate_system_alerts as _evaluate_system_alerts
from .balance_monitor import run_balance_check_all_prepaid
from .canonical_monthly_scheduler import run_canonical_monthly_all_clients as _run_canonical_monthly
from .canonical_weekly_scheduler import run_canonical_weekly_all_clients as _run_canonical_weekly
from .change_history_scheduler import run_change_history_all_clients as _run_change_history
from .core_scheduler import run_core_pipeline_all_clients
from .monthly_review import run_monthly_review_all_clients
from .morning_briefing import run_morning_briefing as _run_morning_briefing
from .notion_adapter import NotionTaskAdapter as _NotionAdapter
from .outcome_evaluator import evaluate_pending_outcomes as _evaluate_pending_outcomes
from .scheduler_registry import register as _register_scheduler
from .weekly_deep_review import run_weekly_deep_review_all_clients as _run_weekly_deep_review
from .weekly_review import run_weekly_review_all_clients
from ..database import get_supabase as _get_supabase_for_notion
from ..services import (
    ai_analyst,
    ai_visibility_analyst,
    ai_visibility_collector,
    alert_engine,
    alerts,
    anomalies,
    content_approval,
    creative_intelligence,
    creative_sync,
    crypto,
    finance_alerts,
    health_monitor,
    integrations_health,
    ltv_predictor,
    merchant_center,
    meta_attribution_sync,
    meta_audiences,
    meta_token_health,
    metrics_cache,
    reports,
    retention,
    search_console_sync,
    shopify_sync,
    spend_sync,
)

logger = logging.getLogger(__name__)


def embedded_scheduler_enabled() -> bool:
    """
    Return whether the HTTP API process (`app.main`) should start APScheduler.

    Set `ENABLE_EMBEDDED_SCHEDULER=false` on the Railway web service when running
    the dedicated `python -m app.worker` service so HTTP API replicas stay isolated
    from background cron execution (PRD §21.4).
    Defaults to True for zero-downtime backwards compatibility during cutover.
    """
    raw = os.getenv("ENABLE_EMBEDDED_SCHEDULER", "true").strip().lower()
    return raw not in ("0", "false", "off", "no")


def _notion_sync_pending() -> None:
    _NotionAdapter(supabase=_get_supabase_for_notion()).sync_pending_tasks_to_notion()


def _notion_poll_updates() -> None:
    _NotionAdapter(supabase=_get_supabase_for_notion()).poll_notion_task_updates()


def _ga4_dispatch_pending() -> None:
    from .ga4_dispatch import run_pending
    run_pending()


def _run_search_console_daily_sync() -> dict:
    from .job_run_tracker import run_tracked_job
    return run_tracked_job("search_console_daily_sync", search_console_sync.run_daily_sync_all_clients)


def _run_merchant_center_daily_sync() -> dict:
    from .job_run_tracker import run_tracked_job
    return run_tracked_job("merchant_center_daily_sync", merchant_center.run_daily_sync_all_clients)


def _run_ai_visibility_weekly_collect() -> dict:
    from .job_run_tracker import run_tracked_job
    return run_tracked_job("ai_visibility_weekly_collect", ai_visibility_collector.run_weekly_for_all_clients)


def _run_ai_visibility_budget_reset() -> dict:
    from .job_run_tracker import run_tracked_job
    return run_tracked_job("ai_visibility_budget_reset", ai_visibility_collector.reset_monthly_budgets)


def _run_ai_visibility_monthly_reminder() -> dict:
    from .job_run_tracker import run_tracked_job
    return run_tracked_job("ai_visibility_monthly_reminder", ai_visibility_analyst.send_monthly_import_reminder)


def _run_presence_audit_weekly() -> dict:
    from .job_run_tracker import run_tracked_job
    from ..services.noro_presence import run_weekly_presence_audits
    return run_tracked_job("presence_audit_weekly", run_weekly_presence_audits)


def _run_presence_business_profile_retry() -> dict:
    from ..services.noro_presence.business_profile import retry_pending_connections
    return run_tracked_job("presence_business_profile_retry", retry_pending_connections)


def _run_spend_sync_daily() -> dict:
    from .job_run_tracker import run_tracked_job
    return run_tracked_job("spend_sync_daily", spend_sync.run_daily_spend_sync)


def _run_spend_gap_backfill_nightly() -> dict:
    from .job_run_tracker import run_tracked_job
    return run_tracked_job("spend_gap_backfill_nightly", spend_sync.run_overnight_spend_gap_backfill)


def _run_shopify_api_sync() -> dict:
    from .job_run_tracker import run_tracked_job
    return run_tracked_job("shopify_api_sync", shopify_sync.run_hourly_for_all_clients)


def _run_shopify_nightly_reconcile() -> dict:
    from .job_run_tracker import run_tracked_job
    return run_tracked_job("shopify_nightly_reconcile_30d", shopify_sync.run_nightly_reconciliation_all_clients)


def _run_integrations_health_hourly() -> dict:
    from .job_run_tracker import run_tracked_job
    return run_tracked_job("integrations_health_hourly", integrations_health.run_hourly_for_all_clients)


def _run_opportunity_results_measurement() -> dict:
    from . import opportunity_results
    from .job_run_tracker import run_tracked_job
    return run_tracked_job("opportunity_results_measurement", opportunity_results.run_pending_opportunity_measurements)


def _run_webhook_deliveries_retention_nightly() -> dict:
    from .job_run_tracker import run_tracked_job
    return run_tracked_job(
        "webhook_deliveries_retention_nightly",
        retention.run_nightly_webhook_deliveries_retention,
    )


def _run_meta_attribution_sync_night() -> dict:
    from .job_run_tracker import run_tracked_job
    return run_tracked_job(
        "meta_attribution_sync_night",
        meta_attribution_sync.run_nightly_sync_with_windows,
    )


def _run_meta_attribution_sync_daily() -> dict:
    from .job_run_tracker import run_tracked_job
    return run_tracked_job(
        "meta_attribution_sync",
        meta_attribution_sync.run_daily_sync_all_clients,
    )


def _run_meta_ad_window_metrics_retention() -> dict:
    from .job_run_tracker import run_tracked_job
    return run_tracked_job(
        "meta_ad_window_metrics_retention",
        meta_attribution_sync.purge_old_window_metrics,
    )


def _run_google_ads_search_terms_daily() -> dict:
    from .job_run_tracker import run_tracked_job
    from ..services import google_ads_search_terms
    return run_tracked_job(
        "google_ads_search_terms_daily",
        google_ads_search_terms.run_daily_search_terms_all_clients,
    )


def _run_google_ads_pmax_search_categories() -> dict:
    from .job_run_tracker import run_tracked_job
    from ..services import google_ads_search_terms
    return run_tracked_job(
        "google_ads_pmax_search_categories",
        google_ads_search_terms.run_pmax_categories_all_clients,
    )


def _run_google_ads_search_terms_retention() -> dict:
    from .job_run_tracker import run_tracked_job
    from ..services import google_ads_search_terms
    return run_tracked_job(
        "google_ads_search_terms_retention",
        google_ads_search_terms.purge_old_search_terms,
    )


def build_scheduler(job_runs: Optional[dict] = None) -> tuple[BackgroundScheduler, dict]:
    """
    Build and configure the APScheduler instance with all Noro Platform jobs.
    Does NOT start the scheduler — caller acquires any lock and calls `.start()`.
    """
    runs = job_runs if job_runs is not None else {}

    def _record_job_run(event) -> None:
        runs[event.job_id] = {
            "last_run":    datetime.now(timezone.utc).isoformat(),
            "last_status": "error" if event.exception else "ok",
        }

    scheduler = BackgroundScheduler(
        timezone=timezone.utc,
        job_defaults={"misfire_grace_time": 300, "coalesce": True},
    )
    _register_scheduler(scheduler, runs)
    scheduler.add_listener(_record_job_run, EVENT_JOB_EXECUTED | EVENT_JOB_ERROR)

    scheduler.add_job(alerts.run_conversion_check, "interval", hours=6, id="conversion_alerts")

    canonical_delivery_enabled = os.getenv("REPORT_DELIVERY_ENABLED", "").strip().lower() == "true"
    if canonical_delivery_enabled:
        from .canonical_delivery_scheduler import run_pending_deliveries as _run_canonical_delivery
        scheduler.add_job(
            _run_canonical_delivery,
            "interval",
            minutes=30,
            id="canonical_delivery",
            max_instances=1,
        )
    else:
        scheduler.add_job(
            reports.send_weekly_reports,
            "cron",
            day_of_week="mon",
            hour=11,
            minute=0,
            id="weekly_reports",
        )
        scheduler.add_job(
            reports.send_monthly_reports,
            "cron",
            day=1,
            hour=11,
            minute=0,
            id="monthly_reports",
        )

    scheduler.add_job(meta_audiences.run_audience_sync_all_clients, "interval", hours=6, id="audience_sync")
    scheduler.add_job(meta_token_health.run_token_health_check, "interval", hours=6, id="meta_token_health")
    scheduler.add_job(anomalies.run_daily_anomaly_check, "cron", hour=11, minute=0, id="anomalies_daily")
    scheduler.add_job(
        _run_integrations_health_hourly,
        "interval",
        hours=1,
        id="integrations_health_hourly",
        max_instances=1,
    )
    scheduler.add_job(
        _run_meta_attribution_sync_night,
        "cron",
        hour=9,
        minute=0,
        id="meta_attribution_sync_night",
        max_instances=1,
    )
    scheduler.add_job(
        _run_meta_attribution_sync_daily,
        "cron",
        hour=14,
        minute=0,
        id="meta_attribution_sync",
        max_instances=1,
    )
    scheduler.add_job(
        _run_meta_ad_window_metrics_retention,
        "cron",
        day_of_week="sat",
        hour=2,
        minute=20,
        id="meta_ad_window_metrics_retention",
        max_instances=1,
    )
    scheduler.add_job(ltv_predictor.run_daily_for_all_clients, "cron", hour=5, minute=0, id="ltv_stats_refresh")
    scheduler.add_job(creative_sync.run_daily_for_all_clients, "cron", hour=10, minute=0, id="creative_sync")
    scheduler.add_job(creative_intelligence.run_weekly_for_all_clients, "cron", day_of_week="tue", hour=11, minute=0, id="creative_intelligence")
    scheduler.add_job(alert_engine.run_alert_engine, "interval", minutes=30, id="alert_engine")
    scheduler.add_job(
        _run_spend_sync_daily,
        "cron",
        hour=6,
        minute=0,
        id="spend_sync_daily",
        max_instances=1,
    )
    # Overnight batched hygiene & backfill jobs — spaced away from Sunday 04:00 UTC
    # (`tracking_events_retention_weekly`), Monday 03:00/04:15 UTC (AI Presence),
    # and the 03:45–04:30 UTC (00:45–01:30 BRT) heavy window.
    scheduler.add_job(
        _run_webhook_deliveries_retention_nightly,
        "cron",
        hour=2,
        minute=0,
        id="webhook_deliveries_retention_nightly",
        max_instances=1,
    )
    scheduler.add_job(
        _run_spend_gap_backfill_nightly,
        "cron",
        hour=3,
        minute=30,
        id="spend_gap_backfill_nightly",
        max_instances=1,
    )
    scheduler.add_job(
        _run_shopify_nightly_reconcile,
        "cron",
        hour=4,
        minute=40,
        id="shopify_nightly_reconcile_30d",
        max_instances=1,
    )
    scheduler.add_job(_run_search_console_daily_sync, "cron", hour=5, minute=30, id="search_console_daily_sync")
    scheduler.add_job(
        _run_opportunity_results_measurement,
        "cron",
        hour=5,
        minute=15,
        id="opportunity_results_measurement",
        max_instances=1,
    )
    scheduler.add_job(metrics_cache.run_daily_metrics_cache, "cron", hour=6, minute=30, id="metrics_cache_daily")
    scheduler.add_job(ai_analyst.run_daily_insights_all_clients, "cron", hour=7, minute=30, id="daily_ai_insights")
    scheduler.add_job(health_monitor.run_daily_health_check_safe, "cron", hour=12, minute=30, id="daily_health_monitor")
    scheduler.add_job(finance_alerts.run_daily_finance_alerts, "cron", hour=12, minute=0, id="finance_alerts_daily")
    scheduler.add_job(retention.run_retention, "cron", hour=6, minute=0, id="event_retention")
    scheduler.add_job(
        retention.run_weekly_tracking_events_retention,
        "cron",
        day_of_week="sun",
        hour=4,
        minute=0,
        id="tracking_events_retention_weekly",
        max_instances=1,
    )
    scheduler.add_job(crypto.encrypt_existing_credentials, "cron", hour=7, minute=0, id="credentials_encrypt")
    scheduler.add_job(run_core_pipeline_all_clients, "cron", hour=7, minute=15, id="core_pipeline_daily")

    if os.getenv("CANONICAL_WEEKLY_REVIEW_ENABLED", "false").strip().lower() == "true":
        scheduler.add_job(
            _run_canonical_weekly,
            "interval",
            hours=1,
            id="canonical_weekly_review",
            max_instances=1,
        )
    else:
        scheduler.add_job(
            run_weekly_review_all_clients,
            "cron",
            day_of_week="mon",
            hour=8,
            minute=0,
            id="weekly_review",
        )

    scheduler.add_job(
        _run_weekly_deep_review,
        "cron",
        day_of_week="mon",
        hour=8,
        minute=15,
        id="weekly_deep_review",
    )

    if os.getenv("CANONICAL_MONTHLY_REVIEW_ENABLED", "false").strip().lower() == "true":
        scheduler.add_job(
            _run_canonical_monthly,
            "interval",
            hours=1,
            id="canonical_monthly_review",
            max_instances=1,
        )
    else:
        scheduler.add_job(
            run_monthly_review_all_clients,
            "cron",
            day=1,
            hour=8,
            minute=30,
            id="monthly_review",
        )

    scheduler.add_job(_evaluate_system_alerts, "interval", minutes=30, id="core_alert_system_check")
    scheduler.add_job(run_balance_check_all_prepaid, "interval", hours=1, id="balance_check_prepaid")
    scheduler.add_job(
        _run_shopify_api_sync,
        "interval",
        hours=1,
        id="shopify_api_sync",
        max_instances=1,
    )
    scheduler.add_job(_run_merchant_center_daily_sync, "cron", hour=5, minute=0, id="merchant_center_daily_sync")
    scheduler.add_job(content_approval.run_auto_approve_check, "interval", hours=2, id="content_auto_approve")
    scheduler.add_job(content_approval.send_deadline_reminders, "cron", hour=10, minute=0, id="content_deadline_reminders")
    scheduler.add_job(_run_ai_visibility_monthly_reminder, "cron", day=1, hour=11, minute=0, id="ai_visibility_monthly_reminder")
    scheduler.add_job(_run_ai_visibility_weekly_collect, "cron", day_of_week="mon", hour=3, minute=0, id="ai_visibility_weekly_collect")
    scheduler.add_job(_run_presence_audit_weekly, "cron", day_of_week="mon", hour=4, minute=15, id="presence_audit_weekly")
    scheduler.add_job(_run_presence_business_profile_retry, "cron", hour=12, minute=0, id="presence_business_profile_retry")
    scheduler.add_job(_run_ai_visibility_budget_reset, "cron", day=1, hour=0, minute=0, id="ai_visibility_budget_reset")

    # R04: hourly outcome evaluation (idempotent via core_job_runs + unique active outcome index)
    # so windows closing after 10:30 UTC are processed within 1h instead of waiting ~24h.
    scheduler.add_job(
        _evaluate_pending_outcomes,
        "interval",
        hours=1,
        id="outcome_evaluation",
        max_instances=1,
    )

    scheduler.add_job(
        _ga4_dispatch_pending,
        "interval",
        minutes=10,
        id="ga4_dispatch_pending",
        max_instances=1,
    )
    scheduler.add_job(
        _run_change_history,
        "interval",
        minutes=15,
        id="change_history_ingest",
        max_instances=1,
    )
    scheduler.add_job(
        _notion_sync_pending,
        "interval",
        minutes=5,
        id="notion_sync_pending",
        max_instances=1,
    )
    scheduler.add_job(
        _notion_poll_updates,
        "interval",
        minutes=5,
        id="notion_poll_updates",
        max_instances=1,
    )
    # Single daily Morning Briefing at 08:00 BRT (11:00 UTC), idempotent via core_telegram_outbox
    scheduler.add_job(
        _run_morning_briefing,
        "cron",
        hour=11,
        minute=0,
        id="morning_briefing_brt",
        max_instances=1,
    )

    # Read-only Google Ads Search Terms (Search/Shopping daily + PMax 2x/wk + 90d retention)
    scheduler.add_job(
        _run_google_ads_search_terms_daily,
        "cron",
        hour=7,
        minute=0,
        id="google_ads_search_terms_daily",
        max_instances=1,
    )
    # Daily evaluation of change annotations (D+7 / D+14 vs control group)
    def _run_annotation_evaluations() -> None:
        from .annotation_evaluation import run_pending_annotation_evaluations
        run_pending_annotation_evaluations()

    scheduler.add_job(
        _run_annotation_evaluations,
        "cron",
        hour=8,
        minute=15,
        id="annotation_evaluations_daily",
        max_instances=1,
    )
    # Historical series for Hermes read-only API (inventory, pixel hourly health, daily conversion composition)
    def _run_daily_inventory_snapshots() -> None:
        from .historical_series import collect_daily_inventory_snapshots
        collect_daily_inventory_snapshots()

    def _run_pixel_hourly_health() -> None:
        from .historical_series import collect_pixel_hourly_health
        collect_pixel_hourly_health()

    def _run_daily_conversion_composition() -> None:
        from .historical_series import collect_daily_conversion_composition
        collect_daily_conversion_composition(days=3)

    scheduler.add_job(
        _run_daily_inventory_snapshots,
        "cron",
        hour=7,
        minute=35,
        id="daily_inventory_snapshots",
        max_instances=1,
    )
    scheduler.add_job(
        _run_pixel_hourly_health,
        "cron",
        minute=5,
        id="pixel_hourly_health",
        max_instances=1,
    )
    scheduler.add_job(
        _run_daily_conversion_composition,
        "cron",
        hour=7,
        minute=45,
        id="daily_conversion_composition",
        max_instances=1,
    )
    scheduler.add_job(
        _run_google_ads_pmax_search_categories,
        "cron",
        day_of_week="mon,thu",
        hour=7,
        minute=10,
        id="google_ads_pmax_search_categories",
        max_instances=1,
    )
    scheduler.add_job(
        _run_google_ads_search_terms_retention,
        "cron",
        day_of_week="sat",
        hour=2,
        minute=30,
        id="google_ads_search_terms_retention",
        max_instances=1,
    )

    def _run_merchant_detail_retention_nightly() -> None:
        from datetime import date, timedelta
        from .db import get_supabase
        cutoff = (date.today() - timedelta(days=14)).isoformat()
        sb = get_supabase()
        for tbl in ("merchant_product_issues", "merchant_products", "merchant_product_statuses"):
            try:
                sb.table(tbl).delete().lt("snapshot_date", cutoff).execute()
            except Exception as exc:
                logger.warning("merchant_detail_retention_nightly failed on %s: %s", tbl, exc)

    scheduler.add_job(
        _run_merchant_detail_retention_nightly,
        "cron",
        hour=5,
        minute=15,
        id="merchant_detail_retention_nightly",
        max_instances=1,
    )

    return scheduler, runs
