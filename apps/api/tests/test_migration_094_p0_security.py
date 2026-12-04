"""Isolated structural verification of migration 094_p0_security_rls_hardening.sql."""

from pathlib import Path


MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "migrations"
    / "094_p0_security_rls_hardening.sql"
)


def _sql() -> str:
    assert MIGRATION_PATH.is_file(), f"Missing migration file: {MIGRATION_PATH}"
    return MIGRATION_PATH.read_text(encoding="utf-8")


def test_drops_all_seven_permissive_anon_policies_and_revokes_anon():
    sql = _sql()
    for policy in (
        "dash_clients_read",
        "dash_orders_read",
        "dash_tracking_events_read",
        "dash_tracking_read",
        "dash_visitors_read",
        "dash_deliveries_read",
        "dash_insights_read",
    ):
        assert f"DROP POLICY IF EXISTS {policy}" in sql

    assert "REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLE" in sql
    for tbl in (
        "public.clients",
        "public.orders",
        "public.tracking_events",
        "public.visitors",
        "public.webhook_deliveries",
        "public.ai_insights",
    ):
        assert tbl in sql


def test_hardens_client_users_agency_report_contracts_and_content_approvals():
    sql = _sql()
    assert "DROP POLICY IF EXISTS agency_full_access" in sql
    assert "CREATE POLICY agency_members_manage_client_users" in sql
    assert "FROM public.agency_members am" in sql
    assert "lower(email) = lower((SELECT auth.email()))" in sql

    assert "DROP POLICY IF EXISTS arc_authenticated_read ON public.agency_report_contracts" in sql
    assert "c.id IN (SELECT public.get_user_client_ids())" in sql
    assert "'PUBLISHED'" in sql

    assert "DROP POLICY IF EXISTS public_approval_read ON public.content_approvals" in sql


def test_revokes_and_pins_search_path_on_all_thirteen_secdef_functions():
    sql = _sql()
    revoked_both = (
        "public.audit_log_capture()",
        "public.cleanup_expired_attribution()",
        "public.delete_ghost_orders(uuid, integer)",
        "public.find_attribution_for_order(uuid, text, text, text)",
        "public.h4_fixture_execute()",
        "public.h4_idempotency_test()",
        "public.live_today_stats(uuid, timestamp with time zone, timestamp with time zone)",
        "public.mark_abandoned_carts()",
        "public.new_returning_stats(uuid, timestamp with time zone, timestamp with time zone)",
        "public.orders_revenue_sum(uuid, timestamp with time zone, timestamp with time zone, text, text)",
        "public.rls_auto_enable()",
    )
    for fn in revoked_both:
        assert f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC, anon, authenticated;" in sql
        assert f"ALTER FUNCTION {fn}" in sql

    assert "CREATE OR REPLACE FUNCTION public.get_user_agency_ids()" in sql
    assert "SECURITY INVOKER" in sql
    assert "REVOKE ALL ON FUNCTION public.get_user_agency_ids() FROM PUBLIC, anon;" in sql
    assert "REVOKE ALL ON FUNCTION public.get_user_client_ids() FROM PUBLIC, anon;" in sql


def test_converts_geo_views_to_security_invoker():
    sql = _sql()
    assert "ALTER VIEW public.geo_brand_overview SET (security_invoker = true);" in sql
    assert "ALTER VIEW public.geo_top_sources    SET (security_invoker = true);" in sql


def test_hardens_agency_and_client_members_and_clears_colab55_tokens():
    sql = _sql()
    assert "public.agency_members" in sql
    assert "public.client_members" in sql
    assert "REVOKE INSERT, UPDATE, DELETE ON TABLE public.agency_members FROM authenticated;" in sql
    assert "c9c57386-3bd1-477f-b9e3-eca8bf794293" in sql
    assert "AND is_active = false;" in sql


def test_transactional_apply_and_rollback_scripts_exist():
    mig_dir = MIGRATION_PATH.parent
    tx_sql = (mig_dir / "094_p0_security_rls_hardening_apply_transactional.sql").read_text(encoding="utf-8")
    rb_sql = (mig_dir / "094_p0_security_rls_hardening_rollback.sql").read_text(encoding="utf-8")

    assert tx_sql.lstrip().startswith("--")
    assert "\nBEGIN;\n" in tx_sql
    assert "-- COMMIT;" in tx_sql
    assert "SET LOCAL ROLE anon;" in tx_sql
    assert "SET LOCAL ROLE authenticated;" in tx_sql
    assert "RAISE EXCEPTION" in tx_sql

    assert "\nBEGIN;\n" in rb_sql
    assert "\nCOMMIT;\n" in rb_sql
    assert "CREATE POLICY dash_clients_read" in rb_sql
    assert "ALTER VIEW public.geo_brand_overview SET (security_invoker = false);" in rb_sql
