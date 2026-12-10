-- ============================================================================
-- Migration 095b — AI Presence Tables (`presence_*`), `v_presence_score`,
--                  and Retirement of Legacy `geo_*` Objects
-- ============================================================================
-- Scope:
--   1. Create physical tables `presence_audits`, `presence_checks`, and
--      `presence_findings` with strict CHECK constraints, minimal justified
--      indexes, and tenant RLS (zero `anon` grants; `authenticated` read-only
--      `SELECT`; writes restricted to Core / `service_role`).
--   2. Create `v_presence_score` with `security_invoker = true` (no SECURITY DEFINER).
--   3. Archive unused legacy `geo_*` tables into a private `archive` schema
--      (zero grants for PUBLIC/anon/authenticated) via `ALTER TABLE ... SET SCHEMA archive`,
--      and drop only the 2 legacy views (`geo_brand_overview`, `geo_top_sources`).
--
-- Estimated 12-month volume (10 clients, monthly + light weekly runs):
--   - presence_audits:   ~600 rows/yr   (< 1 MB)  | Retention: permanent
--   - presence_checks:   ~9,000 rows/yr (~ 15 MB) | Retention: 24 months
--   - presence_findings: ~150–300 rows  (< 1 MB)  | Retention: permanent
--
-- Transactional dry-run: 095b_presence_tables_and_retire_geo_apply_transactional.sql.
-- Rollback script:       095b_presence_tables_and_retire_geo_rollback.sql.
-- ============================================================================

-- 1. Create `presence_audits`
CREATE TABLE IF NOT EXISTS public.presence_audits (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  client_id              uuid REFERENCES public.clients(id) ON DELETE CASCADE,
  prospect_tenant        text,
  prospect_url           text,
  vertical               text NOT NULL CHECK (vertical IN ('ecommerce', 'clinica')),
  audit_type             text NOT NULL CHECK (audit_type IN ('external', 'connected')),
  status                 text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'error')),
  score_total            numeric(5,2),
  score_ai               numeric(5,2),
  score_google           numeric(5,2),
  score_seo              numeric(5,2),
  score_local            numeric(5,2),
  score_measurement      numeric(5,2),
  audit_coverage         numeric(5,4) CHECK (audit_coverage IS NULL OR (audit_coverage >= 0 AND audit_coverage <= 1)),
  confidence             text CHECK (confidence IS NULL OR confidence IN ('LOW', 'MEDIUM', 'HIGH')),
  score_is_provisional   boolean NOT NULL DEFAULT true,
  audit_version          text NOT NULL DEFAULT '1',
  scoring_version        text NOT NULL DEFAULT '1',
  checks_version         text NOT NULL DEFAULT '1',
  baseline_period_start  date,
  baseline_period_end    date,
  started_at             timestamptz NOT NULL DEFAULT now(),
  finished_at            timestamptz,
  created_at             timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT presence_audits_scope_check CHECK (
    (audit_type = 'connected' AND client_id IS NOT NULL)
    OR (audit_type = 'external' AND prospect_url IS NOT NULL)
  )
);

CREATE INDEX IF NOT EXISTS idx_presence_audits_client_started
  ON public.presence_audits (client_id, started_at DESC);

-- 2. Create `presence_checks`
CREATE TABLE IF NOT EXISTS public.presence_checks (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  audit_id             uuid NOT NULL REFERENCES public.presence_audits(id) ON DELETE CASCADE,
  client_id            uuid REFERENCES public.clients(id) ON DELETE CASCADE,
  check_id             text NOT NULL,
  check_version        text NOT NULL DEFAULT '1',
  methodology_version  text NOT NULL DEFAULT '1',
  status               text NOT NULL CHECK (status IN ('PASS', 'WARN', 'FAIL', 'UNKNOWN', 'NOT_APPLICABLE', 'NOT_TESTED', 'ERROR')),
  weight               int NOT NULL DEFAULT 1 CHECK (weight BETWEEN 1 AND 3),
  sample_coverage      numeric(5,4) CHECK (sample_coverage IS NULL OR (sample_coverage >= 0 AND sample_coverage <= 1)),
  confidence           text CHECK (confidence IS NULL OR confidence IN ('LOW', 'MEDIUM', 'HIGH')),
  evidence_snapshot    jsonb NOT NULL DEFAULT '{}'::jsonb,
  fetched_at           timestamptz NOT NULL DEFAULT now(),
  created_at           timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT presence_checks_audit_check_uniq UNIQUE (audit_id, check_id)
);

CREATE INDEX IF NOT EXISTS idx_presence_checks_audit_id
  ON public.presence_checks (audit_id);

CREATE INDEX IF NOT EXISTS idx_presence_checks_client_check
  ON public.presence_checks (client_id, check_id, fetched_at DESC);

-- 3. Create `presence_findings`
CREATE TABLE IF NOT EXISTS public.presence_findings (
  id                          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  check_run_id                uuid NOT NULL REFERENCES public.presence_checks(id) ON DELETE CASCADE,
  client_id                   uuid REFERENCES public.clients(id) ON DELETE CASCADE,
  fingerprint                 text NOT NULL,
  lifecycle                   text NOT NULL DEFAULT 'OPEN' CHECK (lifecycle IN ('OPEN', 'RESOLVED', 'REGRESSED')),
  severity                    text NOT NULL CHECK (severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
  confidence                  text CHECK (confidence IS NULL OR confidence IN ('LOW', 'MEDIUM', 'HIGH')),
  owner                       text NOT NULL DEFAULT 'UNKNOWN' CHECK (owner IN (
                                'NOROLABS_MEDIA', 'NOROLABS_SEO', 'NOROLABS_TRACKING',
                                'CLIENT', 'DEVELOPER', 'ECOMMERCE_PLATFORM', 'UNKNOWN'
                              )),
  summary                     text NOT NULL,
  evidence                    jsonb NOT NULL DEFAULT '{}'::jsonb,
  recommendation              text,
  regulatory_review           boolean NOT NULL DEFAULT false,
  regulatory_reviewed_at      timestamptz,
  regulatory_reviewed_by      uuid,
  canonical_recommendation_id uuid,
  first_seen_at               timestamptz NOT NULL DEFAULT now(),
  last_seen_at                timestamptz NOT NULL DEFAULT now(),
  resolved_at                 timestamptz,
  created_at                  timestamptz NOT NULL DEFAULT now(),
  updated_at                  timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_presence_findings_client_fingerprint_uniq
  ON public.presence_findings (client_id, fingerprint)
  WHERE client_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_presence_findings_client_lifecycle
  ON public.presence_findings (client_id, lifecycle, severity);

CREATE INDEX IF NOT EXISTS idx_presence_findings_check_run_id
  ON public.presence_findings (check_run_id);

-- 4. Create `v_presence_score` view with `security_invoker = true`
CREATE OR REPLACE VIEW public.v_presence_score
WITH (security_invoker = true) AS
SELECT DISTINCT ON (pa.client_id, date_trunc('month', COALESCE(pa.finished_at, pa.started_at)))
  pa.client_id,
  date_trunc('month', COALESCE(pa.finished_at, pa.started_at))::date AS month,
  pa.id AS audit_id,
  pa.vertical,
  pa.audit_type,
  pa.score_total,
  pa.score_ai,
  pa.score_google,
  pa.score_seo,
  pa.score_local,
  pa.score_measurement,
  pa.audit_coverage,
  pa.confidence,
  pa.score_is_provisional,
  pa.scoring_version,
  pa.finished_at
FROM public.presence_audits pa
WHERE pa.client_id IS NOT NULL
  AND pa.audit_type = 'connected'
  AND pa.status = 'done'
ORDER BY
  pa.client_id,
  date_trunc('month', COALESCE(pa.finished_at, pa.started_at)),
  COALESCE(pa.finished_at, pa.started_at) DESC,
  pa.id DESC;

-- 5. Enable RLS and lock down privileges (zero anon access, read-only SELECT for authenticated)
ALTER TABLE public.presence_audits   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.presence_checks   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.presence_findings ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE
  public.presence_audits,
  public.presence_checks,
  public.presence_findings,
  public.v_presence_score
FROM PUBLIC, anon, authenticated;

GRANT SELECT ON TABLE
  public.presence_audits,
  public.presence_checks,
  public.presence_findings,
  public.v_presence_score
TO authenticated;

DROP POLICY IF EXISTS presence_audits_tenant_select   ON public.presence_audits;
DROP POLICY IF EXISTS presence_checks_tenant_select   ON public.presence_checks;
DROP POLICY IF EXISTS presence_findings_tenant_select ON public.presence_findings;

CREATE POLICY presence_audits_tenant_select
  ON public.presence_audits
  FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1
      FROM public.agency_members am
      WHERE am.user_id = (SELECT auth.uid())
    )
    OR (
      client_id IS NOT NULL
      AND client_id IN (SELECT public.get_user_client_ids())
      AND audit_type = 'connected'
      AND status = 'done'
    )
  );

CREATE POLICY presence_checks_tenant_select
  ON public.presence_checks
  FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1
      FROM public.agency_members am
      WHERE am.user_id = (SELECT auth.uid())
    )
    OR (
      client_id IS NOT NULL
      AND client_id IN (SELECT public.get_user_client_ids())
      AND EXISTS (
        SELECT 1
        FROM public.presence_audits pa
        WHERE pa.id = presence_checks.audit_id
          AND pa.audit_type = 'connected'
          AND pa.status = 'done'
      )
    )
  );

CREATE POLICY presence_findings_tenant_select
  ON public.presence_findings
  FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1
      FROM public.agency_members am
      WHERE am.user_id = (SELECT auth.uid())
    )
    OR (
      client_id IS NOT NULL
      AND client_id IN (SELECT public.get_user_client_ids())
      AND (regulatory_review = false OR regulatory_reviewed_at IS NOT NULL)
    )
  );

-- 6. Drop only the 2 legacy `geo_*` views and archive the 6 `geo_*` tables
--    into private schema `archive` (zero grants for PUBLIC/anon/authenticated;
--    backlog item to drop `archive.geo_*` after 30 days).
DROP VIEW IF EXISTS public.geo_brand_overview, public.geo_top_sources;

CREATE SCHEMA IF NOT EXISTS archive;
REVOKE ALL ON SCHEMA archive FROM PUBLIC, anon, authenticated;

ALTER TABLE IF EXISTS public.geo_citation_sources SET SCHEMA archive;
ALTER TABLE IF EXISTS public.geo_responses        SET SCHEMA archive;
ALTER TABLE IF EXISTS public.geo_scores           SET SCHEMA archive;
ALTER TABLE IF EXISTS public.geo_runs             SET SCHEMA archive;
ALTER TABLE IF EXISTS public.geo_queries          SET SCHEMA archive;
ALTER TABLE IF EXISTS public.geo_brands           SET SCHEMA archive;

REVOKE ALL ON ALL TABLES IN SCHEMA archive FROM PUBLIC, anon, authenticated;
