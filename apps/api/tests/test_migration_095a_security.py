"""Isolated structural verification of migration 095a_ai_presence_geo_rls_hardening.sql."""

from pathlib import Path


MIG_DIR = Path(__file__).resolve().parents[1] / "migrations"
MIGRATION_PATH = MIG_DIR / "095a_ai_presence_geo_rls_hardening.sql"
TRANSACTIONAL_PATH = MIG_DIR / "095a_ai_presence_geo_rls_hardening_apply_transactional.sql"
ROLLBACK_PATH = MIG_DIR / "095a_ai_presence_geo_rls_hardening_rollback.sql"

ALL_16_TABLES = (
    "public.ai_visibility_brands",
    "public.ai_visibility_prompts",
    "public.ai_visibility_imports",
    "public.ai_visibility_metrics",
    "public.ai_visibility_competitor_mentions",
    "public.ai_visibility_monthly_summary",
    "public.ai_presence_prompt_templates",
    "public.dataforseo_configs",
    "public.dataforseo_usage_log",
    "public.llm_responses_raw",
    "public.geo_brands",
    "public.geo_queries",
    "public.geo_runs",
    "public.geo_responses",
    "public.geo_scores",
    "public.geo_citation_sources",
)

ALL_2_VIEWS = (
    "public.geo_brand_overview",
    "public.geo_top_sources",
)

SANITIZED_6_TABLES = (
    "public.ai_visibility_brands",
    "public.ai_visibility_prompts",
    "public.ai_visibility_imports",
    "public.ai_visibility_metrics",
    "public.ai_visibility_competitor_mentions",
    "public.ai_visibility_monthly_summary",
)

CORE_ONLY_AND_GEO = (
    "public.dataforseo_configs",
    "public.dataforseo_usage_log",
    "public.llm_responses_raw",
    "public.geo_brands",
    "public.geo_queries",
    "public.geo_runs",
    "public.geo_responses",
    "public.geo_scores",
    "public.geo_citation_sources",
    "public.geo_brand_overview",
    "public.geo_top_sources",
)


def _sql() -> str:
    assert MIGRATION_PATH.is_file(), f"Missing migration file: {MIGRATION_PATH}"
    return MIGRATION_PATH.read_text(encoding="utf-8")


def test_enables_rls_and_revokes_public_anon_authenticated_on_all_objects():
    sql = _sql()
    for tbl in ALL_16_TABLES:
        assert f"ALTER TABLE {tbl}" in sql and "ENABLE ROW LEVEL SECURITY;" in sql
    assert "REVOKE ALL ON TABLE" in sql
    assert "FROM PUBLIC, anon, authenticated;" in sql
    for obj in (*ALL_16_TABLES, *ALL_2_VIEWS):
        assert obj in sql


def test_drops_all_ten_obsolete_agency_access_policies():
    sql = _sql()
    for tbl in (
        *SANITIZED_6_TABLES,
        "public.ai_presence_prompt_templates",
        "public.dataforseo_configs",
        "public.dataforseo_usage_log",
        "public.llm_responses_raw",
    ):
        assert f"DROP POLICY IF EXISTS agency_access ON {tbl};" in sql


def test_grants_select_only_with_tenant_rls_on_sanitized_tables():
    sql = _sql()
    assert "GRANT SELECT ON TABLE" in sql
    for tbl in SANITIZED_6_TABLES:
        short = tbl.split(".")[1]
        assert f"CREATE POLICY {short}_tenant_select" in sql
        assert f"ON {tbl}" in sql
    assert "USING (client_id IN (SELECT public.get_user_client_ids()));" in sql
    # Core-only & legacy GEO objects must NOT receive any GRANT to authenticated
    grant_block = sql.split("GRANT SELECT ON TABLE", 1)[1]
    for sealed in CORE_ONLY_AND_GEO:
        assert sealed not in grant_block


def test_restricts_prompt_templates_to_agency_members_only():
    sql = _sql()
    assert "CREATE POLICY ai_presence_prompt_templates_agency_select" in sql
    assert "FROM public.agency_members am" in sql
    assert "WHERE am.user_id = (SELECT auth.uid())" in sql


def test_enforces_security_invoker_on_both_geo_views():
    sql = _sql()
    assert "ALTER VIEW public.geo_brand_overview SET (security_invoker = true);" in sql
    assert "ALTER VIEW public.geo_top_sources    SET (security_invoker = true);" in sql


def test_transactional_dry_run_ends_with_rollback_and_has_validations():
    tx_sql = TRANSACTIONAL_PATH.read_text(encoding="utf-8")
    rb_sql = ROLLBACK_PATH.read_text(encoding="utf-8")

    assert "\nBEGIN;\n" in tx_sql
    assert "\nROLLBACK;\n" in tx_sql
    assert "-- COMMIT;" in tx_sql
    assert "SET LOCAL ROLE anon;" in tx_sql
    assert "SET LOCAL ROLE authenticated;" in tx_sql
    assert "RAISE EXCEPTION" in tx_sql
    assert "P0095" in tx_sql

    assert "\nBEGIN;\n" in rb_sql
    assert "\nCOMMIT;\n" in rb_sql
