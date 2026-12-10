-- ============================================================================
-- Rollback Script for Migration 095b — AI Presence Tables
-- ============================================================================
-- Drops the newly created `v_presence_score` view and `presence_*` tables.
-- NOTE: Legacy `geo_*` tables dropped in 095b only held the 2026-06-19 LK seed
-- (1 brand, 50 queries, 0 runs/responses/scores) and are not recreated here;
-- restore from Supabase backup if legacy `geo_*` data is ever required.
-- ============================================================================

BEGIN;

DROP VIEW IF EXISTS public.v_presence_score;

DROP TABLE IF EXISTS
  public.presence_findings,
  public.presence_checks,
  public.presence_audits;

COMMIT;
