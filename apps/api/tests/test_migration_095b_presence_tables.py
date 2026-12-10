"""Isolated structural verification of migration 095b_presence_tables_and_retire_geo.sql."""

from pathlib import Path


MIG_DIR = Path(__file__).resolve().parents[1] / "migrations"
MIGRATION_PATH = MIG_DIR / "095b_presence_tables_and_retire_geo.sql"
TRANSACTIONAL_PATH = MIG_DIR / "095b_presence_tables_and_retire_geo_apply_transactional.sql"
ROLLBACK_PATH = MIG_DIR / "095b_presence_tables_and_retire_geo_rollback.sql"


def _sql() -> str:
    assert MIGRATION_PATH.is_file(), f"Missing migration file: {MIGRATION_PATH}"
    return MIGRATION_PATH.read_text(encoding="utf-8")


def test_creates_three_presence_tables_and_security_invoker_view():
    sql = _sql()
    for tbl in ("public.presence_audits", "public.presence_checks", "public.presence_findings"):
        assert f"CREATE TABLE IF NOT EXISTS {tbl}" in sql
        assert f"ALTER TABLE {tbl}" in sql and "ENABLE ROW LEVEL SECURITY;" in sql
    assert "CREATE OR REPLACE VIEW public.v_presence_score" in sql
    assert "WITH (security_invoker = true)" in sql
    assert "MATERIALIZED VIEW" not in sql.upper()


def test_enforces_fingerprint_uniqueness_and_status_constraints():
    sql = _sql()
    assert "idx_presence_findings_client_fingerprint_uniq" in sql
    assert "ON public.presence_findings (client_id, fingerprint)" in sql
    assert "'PASS', 'WARN', 'FAIL', 'UNKNOWN', 'NOT_APPLICABLE', 'NOT_TESTED', 'ERROR'" in sql
    assert "'OPEN', 'RESOLVED', 'REGRESSED'" in sql
    assert "regulatory_review" in sql
    assert "regulatory_reviewed_at" in sql


def test_enforces_rls_zero_anon_and_cfm_portal_guard():
    sql = _sql()
    assert "REVOKE ALL ON TABLE" in sql
    assert "FROM PUBLIC, anon, authenticated;" in sql
    assert "GRANT SELECT ON TABLE" in sql
    assert "TO authenticated;" in sql
    assert "client_id IN (SELECT public.get_user_client_ids())" in sql
    assert "regulatory_review = false OR regulatory_reviewed_at IS NOT NULL" in sql
    assert "audit_type = 'connected'" in sql and "status = 'done'" in sql


def test_archives_legacy_geo_tables_and_drops_only_two_views():
    sql = _sql()
    rb_sql = ROLLBACK_PATH.read_text(encoding="utf-8")

    assert "DROP VIEW IF EXISTS public.geo_brand_overview, public.geo_top_sources;" in sql
    assert "CREATE SCHEMA IF NOT EXISTS archive;" in sql
    assert "REVOKE ALL ON SCHEMA archive FROM PUBLIC, anon, authenticated;" in sql
    assert "REVOKE ALL ON ALL TABLES IN SCHEMA archive FROM PUBLIC, anon, authenticated;" in sql
    assert "DROP TABLE" not in sql.upper()

    for geo_tbl in (
        "geo_citation_sources",
        "geo_responses",
        "geo_scores",
        "geo_runs",
        "geo_queries",
        "geo_brands",
    ):
        assert f"ALTER TABLE IF EXISTS public.{geo_tbl}" in sql and "SET SCHEMA archive;" in sql
        assert f"ALTER TABLE IF EXISTS archive.{geo_tbl}" in rb_sql and "SET SCHEMA public;" in rb_sql


def test_transactional_dry_run_ends_with_rollback_and_validates_isolation():
    tx_sql = TRANSACTIONAL_PATH.read_text(encoding="utf-8")
    rb_sql = ROLLBACK_PATH.read_text(encoding="utf-8")

    assert "\nBEGIN;\n" in tx_sql
    assert "\nROLLBACK;\n" in tx_sql
    assert "-- COMMIT;" in tx_sql
    assert "SET LOCAL ROLE anon;" in tx_sql
    assert "SET LOCAL ROLE authenticated;" in tx_sql
    assert "unique_violation" in tx_sql
    assert "P0096" in tx_sql

    assert "\nBEGIN;\n" in rb_sql
    assert "\nCOMMIT;\n" in rb_sql
