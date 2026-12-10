-- ============================================================================
-- Rollback Script for Migration 095b — AI Presence Tables & Archive Restore
-- ============================================================================
-- 1. Drops the newly created `v_presence_score` view and `presence_*` tables.
-- 2. Moves the 6 archived `geo_*` tables back from `archive` to `public`.
-- ============================================================================

BEGIN;

DROP VIEW IF EXISTS public.v_presence_score;

DROP TABLE IF EXISTS
  public.presence_findings,
  public.presence_checks,
  public.presence_audits;

ALTER TABLE IF EXISTS archive.geo_brands           SET SCHEMA public;
ALTER TABLE IF EXISTS archive.geo_queries          SET SCHEMA public;
ALTER TABLE IF EXISTS archive.geo_runs             SET SCHEMA public;
ALTER TABLE IF EXISTS archive.geo_scores           SET SCHEMA public;
ALTER TABLE IF EXISTS archive.geo_responses        SET SCHEMA public;
ALTER TABLE IF EXISTS archive.geo_citation_sources SET SCHEMA public;

COMMIT;
