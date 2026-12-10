-- ============================================================================
-- Transactional Apply & Validation Script for Migration 095b (Supabase SQL Editor)
-- ============================================================================
-- COMO RODAR NO SUPABASE SQL EDITOR:
--   Passo 1 (Ensaio): rode o arquivo como está. A última linha ativa é ROLLBACK;
--     Resultado esperado: "Success. No rows returned" SEM nenhum erro.
--     Qualquer falha de validação aparece como ERROR com FAIL(...) ou
--     VALIDATION_SETUP_ERROR, e nada é gravado.
--   Passo 2 (Aplicar — SOMENTE após autorização escrita): comente ROLLBACK;
--     (-- ROLLBACK;), descomente COMMIT; e rode UMA única vez.
-- ============================================================================

BEGIN;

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

-- 4. Create `v_presence_score` with `security_invoker = true`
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

-- 5. Enable RLS and lock down privileges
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
--    into private schema `archive` (zero grants for PUBLIC/anon/authenticated)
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

-- ============================================================================
-- VALIDATION BLOCKS — ANY FAILURE RAISES EXCEPTION & ABORTS THE TRANSACTION
-- ============================================================================

DO $$
DECLARE
  v_lk_uid          uuid;
  v_lk_email        text;
  v_ag_uid          uuid;
  v_ag_email        text;
  v_lk_id           uuid := '3e20e8b9-c1b5-449f-bc5c-eb0a00704387';
  v_dipua_id        uuid := '84585b15-acdf-4d07-91b8-e5ae51d22ff5';
  v_lk_pixel        text;
  v_cnt             bigint;
  v_denied          boolean;
  v_obj             text;
  v_lk_audit_done   uuid;
  v_lk_audit_run    uuid;
  v_dipua_audit     uuid;
  v_prospect_audit  uuid;
  v_lk_check_done   uuid;
  v_dipua_check     uuid;
  v_dup_blocked     boolean;
  v_new_4           text[] := ARRAY['presence_audits', 'presence_checks', 'presence_findings', 'v_presence_score'];
BEGIN
  SELECT pixel_id INTO v_lk_pixel FROM public.clients WHERE id = v_lk_id;
  IF v_lk_pixel IS NULL THEN
    RAISE EXCEPTION 'VALIDATION_SETUP_ERROR: pixel_id not found for LK';
  END IF;

  SELECT u.id, u.email INTO v_lk_uid, v_lk_email
  FROM public.client_users cu
  JOIN auth.users u ON lower(u.email) = lower(cu.email)
  WHERE cu.pixel_id = v_lk_pixel
    AND NOT EXISTS (SELECT 1 FROM public.agency_members am WHERE am.user_id = u.id)
  LIMIT 1;
  IF v_lk_uid IS NULL THEN
    RAISE EXCEPTION 'VALIDATION_SETUP_ERROR: No non-agency LK portal user found';
  END IF;

  SELECT u.id, u.email INTO v_ag_uid, v_ag_email
  FROM public.agency_members am
  JOIN auth.users u ON u.id = am.user_id
  WHERE am.role = 'owner'
  LIMIT 1;
  IF v_ag_uid IS NULL THEN
    RAISE EXCEPTION 'VALIDATION_SETUP_ERROR: No agency owner found';
  END IF;

  -- (a) Confirm 0 legacy geo_* tables/views remain in public AND all 6 tables live in archive
  SELECT count(*) INTO v_cnt
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'public'
    AND c.relkind IN ('r', 'v')
    AND c.relname IN (
      'geo_brands', 'geo_queries', 'geo_runs', 'geo_responses',
      'geo_scores', 'geo_citation_sources', 'geo_brand_overview', 'geo_top_sources'
    );
  IF v_cnt <> 0 THEN
    RAISE EXCEPTION 'FAIL(a): % legacy geo_* objects still exist in public', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt
  FROM pg_tables
  WHERE schemaname = 'archive'
    AND tablename IN (
      'geo_brands', 'geo_queries', 'geo_runs', 'geo_responses',
      'geo_scores', 'geo_citation_sources'
    );
  IF v_cnt <> 6 THEN
    RAISE EXCEPTION 'FAIL(a): expected 6 geo_* tables in archive schema, found %', v_cnt;
  END IF;

  IF has_schema_privilege('anon', 'archive', 'USAGE')
     OR has_schema_privilege('authenticated', 'archive', 'USAGE') THEN
    RAISE EXCEPTION 'FAIL(a): anon or authenticated has USAGE on archive schema';
  END IF;

  SELECT count(*) INTO v_cnt
  FROM information_schema.role_table_grants
  WHERE table_schema = 'archive'
    AND grantee IN ('anon', 'authenticated');
  IF v_cnt <> 0 THEN
    RAISE EXCEPTION 'FAIL(a): anon/authenticated holds % grants on archive tables', v_cnt;
  END IF;

  -- (b) Confirm 0 anon grants, 0 auth write grants, and security_invoker=true on v_presence_score
  SELECT count(*) INTO v_cnt
  FROM information_schema.role_table_grants
  WHERE table_schema = 'public'
    AND grantee = 'anon'
    AND table_name = ANY(v_new_4);
  IF v_cnt <> 0 THEN
    RAISE EXCEPTION 'FAIL(b): anon holds % grants on new presence objects', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt
  FROM information_schema.role_table_grants
  WHERE table_schema = 'public'
    AND grantee = 'authenticated'
    AND table_name = ANY(v_new_4)
    AND privilege_type <> 'SELECT';
  IF v_cnt <> 0 THEN
    RAISE EXCEPTION 'FAIL(b): authenticated holds % non-SELECT grants on new presence objects', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'public'
    AND c.relname = 'v_presence_score'
    AND 'security_invoker=true' = ANY(COALESCE(c.reloptions, ARRAY[]::text[]));
  IF v_cnt <> 1 THEN
    RAISE EXCEPTION 'FAIL(b): v_presence_score missing security_invoker=true';
  END IF;

  -- (c) ROLE anon: insufficient_privilege (42501) on all 4 new objects + archive.geo_brands
  SET LOCAL ROLE anon;
  FOREACH v_obj IN ARRAY v_new_4
  LOOP
    v_denied := false;
    BEGIN
      EXECUTE format('SELECT count(*) FROM public.%I', v_obj) INTO v_cnt;
    EXCEPTION WHEN insufficient_privilege THEN
      v_denied := true;
    END;
    IF NOT v_denied THEN
      RAISE EXCEPTION 'FAIL(c): anon was NOT denied 42501 on public.%', v_obj;
    END IF;
  END LOOP;
  v_denied := false;
  BEGIN
    SELECT count(*) INTO v_cnt FROM archive.geo_brands;
  EXCEPTION WHEN insufficient_privilege THEN
    v_denied := true;
  END;
  IF NOT v_denied THEN
    RAISE EXCEPTION 'FAIL(c): anon was NOT denied 42501 on archive.geo_brands';
  END IF;
  RESET ROLE;

  -- (d) Functional + RLS + CFM + unique fingerprint check inside auto-rolled-back SAVEPOINT
  BEGIN
    INSERT INTO public.presence_audits (client_id, vertical, audit_type, status, score_total, audit_coverage, confidence, score_is_provisional, finished_at)
    VALUES (v_lk_id, 'ecommerce', 'connected', 'done', 62.50, 0.8000, 'HIGH', false, now())
    RETURNING id INTO v_lk_audit_done;

    INSERT INTO public.presence_audits (client_id, vertical, audit_type, status, score_total, audit_coverage, score_is_provisional)
    VALUES (v_lk_id, 'ecommerce', 'connected', 'running', NULL, 0.2000, true)
    RETURNING id INTO v_lk_audit_run;

    INSERT INTO public.presence_audits (client_id, vertical, audit_type, status, score_total, audit_coverage, confidence, score_is_provisional, finished_at)
    VALUES (v_dipua_id, 'ecommerce', 'connected', 'done', 75.00, 0.7000, 'MEDIUM', false, now())
    RETURNING id INTO v_dipua_audit;

    INSERT INTO public.presence_audits (client_id, prospect_tenant, prospect_url, vertical, audit_type, status, score_total, audit_coverage, score_is_provisional, finished_at)
    VALUES (NULL, 'norolabs_prospects', 'https://prospect.example.com', 'clinica', 'external', 'done', 40.00, 0.5000, true, now())
    RETURNING id INTO v_prospect_audit;

    INSERT INTO public.presence_checks (audit_id, client_id, check_id, status, weight, evidence_snapshot)
    VALUES (v_lk_audit_done, v_lk_id, 'feed.attributes', 'FAIL', 3, '{"missing_gtin_pct": 67.2}'::jsonb)
    RETURNING id INTO v_lk_check_done;

    INSERT INTO public.presence_checks (audit_id, client_id, check_id, status, weight, evidence_snapshot)
    VALUES (v_dipua_audit, v_dipua_id, 'schema.product', 'PASS', 3, '{"valid_pages": 3}'::jsonb)
    RETURNING id INTO v_dipua_check;

    INSERT INTO public.presence_findings (check_run_id, client_id, fingerprint, lifecycle, severity, owner, summary, regulatory_review)
    VALUES
      (v_lk_check_done, v_lk_id,    'lk-sneakers:feed.attributes:gtin',      'OPEN', 'HIGH',   'ECOMMERCE_PLATFORM', '67.2% sem GTIN', false),
      (v_lk_check_done, v_lk_id,    'lk-sneakers:content.cfm:unreviewed',    'OPEN', 'MEDIUM', 'NOROLABS_SEO',       'Unreviewed CFM probe', true),
      (v_dipua_check,   v_dipua_id, 'dipua:schema.product:home',             'OPEN', 'LOW',    'DEVELOPER',          'Dipua finding probe', false);

    -- Verify unique (client_id, fingerprint) rejects duplicate finding
    v_dup_blocked := false;
    BEGIN
      INSERT INTO public.presence_findings (check_run_id, client_id, fingerprint, lifecycle, severity, owner, summary)
      VALUES (v_lk_check_done, v_lk_id, 'lk-sneakers:feed.attributes:gtin', 'OPEN', 'HIGH', 'ECOMMERCE_PLATFORM', 'Duplicate');
    EXCEPTION WHEN unique_violation THEN
      v_dup_blocked := true;
    END;
    IF NOT v_dup_blocked THEN
      RAISE EXCEPTION 'FAIL(d): duplicate (client_id, fingerprint) was NOT blocked';
    END IF;

    -- LK portal user: sees ONLY own done audit (1), 0 running, 0 Dipua, 0 prospect, 1 non-CFM finding, 1 v_presence_score row
    PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_lk_uid::text, 'email', v_lk_email, 'role', 'authenticated')::text, true);
    PERFORM set_config('request.jwt.claim.sub', v_lk_uid::text, true);
    PERFORM set_config('request.jwt.claim.email', v_lk_email, true);
    PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
    SET LOCAL ROLE authenticated;

    SELECT count(*) INTO v_cnt FROM public.presence_audits;
    IF v_cnt <> 1 THEN
      RAISE EXCEPTION 'FAIL(d): LK portal user saw % audits (expected 1 done connected own audit)', v_cnt;
    END IF;

    SELECT count(*) INTO v_cnt FROM public.v_presence_score;
    IF v_cnt <> 1 THEN
      RAISE EXCEPTION 'FAIL(d): LK portal user saw % v_presence_score rows (expected 1)', v_cnt;
    END IF;

    SELECT count(*) INTO v_cnt FROM public.presence_findings;
    IF v_cnt <> 1 THEN
      RAISE EXCEPTION 'FAIL(d): LK portal user saw % findings (expected 1 — Dipua + unreviewed CFM must be hidden)', v_cnt;
    END IF;

    -- Portal write denied
    v_denied := false;
    BEGIN
      INSERT INTO public.presence_audits (client_id, vertical, audit_type, status)
      VALUES (v_lk_id, 'ecommerce', 'connected', 'queued');
    EXCEPTION WHEN insufficient_privilege THEN
      v_denied := true;
    END;
    IF NOT v_denied THEN
      RAISE EXCEPTION 'FAIL(d): LK portal user inserted into presence_audits';
    END IF;

    -- Agency owner: sees all 4 audits (including running + Dipua + prospect) and all 3 findings (including unreviewed CFM)
    RESET ROLE;
    PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_ag_uid::text, 'email', v_ag_email, 'role', 'authenticated')::text, true);
    PERFORM set_config('request.jwt.claim.sub', v_ag_uid::text, true);
    PERFORM set_config('request.jwt.claim.email', v_ag_email, true);
    PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
    SET LOCAL ROLE authenticated;

    SELECT count(*) INTO v_cnt FROM public.presence_audits;
    IF v_cnt <> 4 THEN
      RAISE EXCEPTION 'FAIL(d): Agency owner saw % audits (expected 4)', v_cnt;
    END IF;

    SELECT count(*) INTO v_cnt FROM public.presence_findings;
    IF v_cnt <> 3 THEN
      RAISE EXCEPTION 'FAIL(d): Agency owner saw % findings (expected 3)', v_cnt;
    END IF;

    SELECT count(*) INTO v_cnt FROM public.v_presence_score;
    IF v_cnt <> 2 THEN
      RAISE EXCEPTION 'FAIL(d): Agency owner saw % v_presence_score rows (expected 2 done connected)', v_cnt;
    END IF;

    RESET ROLE;

    RAISE EXCEPTION USING ERRCODE = 'P0096', MESSAGE = '__095B_PROBE_CLEANUP__';
  EXCEPTION WHEN SQLSTATE 'P0096' THEN
    NULL;
  END;

  RAISE NOTICE 'ALL 095b VALIDATIONS PASSED (presence_* created, RLS/CFM/fingerprint verified, 6 geo_* archived to archive schema & 2 views dropped).';
END $$;

-- ============================================================================
-- PASSO 1 (ensaio): deixe como está. ROLLBACK desfaz tudo.
-- PASSO 2 (aplicar): coloque -- na frente de ROLLBACK; e tire o -- de COMMIT;
-- ============================================================================
ROLLBACK;
-- COMMIT;
