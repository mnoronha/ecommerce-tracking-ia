-- ============================================================================
-- Transactional Apply & Validation Script for Migration 095a (Supabase SQL Editor)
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

-- ----------------------------------------------------------------------------
-- 1. Ensure RLS enabled on all 16 base tables
-- ----------------------------------------------------------------------------
ALTER TABLE public.ai_visibility_brands              ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_visibility_prompts             ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_visibility_imports             ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_visibility_metrics             ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_visibility_competitor_mentions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_visibility_monthly_summary     ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_presence_prompt_templates      ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.dataforseo_configs                ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.dataforseo_usage_log              ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.llm_responses_raw                 ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.geo_brands                        ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.geo_queries                       ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.geo_runs                          ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.geo_responses                     ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.geo_scores                        ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.geo_citation_sources              ENABLE ROW LEVEL SECURITY;

-- ----------------------------------------------------------------------------
-- 2. Drop obsolete broken `agency_access` policies (and prior 095a policies)
-- ----------------------------------------------------------------------------
DROP POLICY IF EXISTS agency_access ON public.ai_visibility_brands;
DROP POLICY IF EXISTS agency_access ON public.ai_visibility_prompts;
DROP POLICY IF EXISTS agency_access ON public.ai_visibility_imports;
DROP POLICY IF EXISTS agency_access ON public.ai_visibility_metrics;
DROP POLICY IF EXISTS agency_access ON public.ai_visibility_competitor_mentions;
DROP POLICY IF EXISTS agency_access ON public.ai_visibility_monthly_summary;
DROP POLICY IF EXISTS agency_access ON public.ai_presence_prompt_templates;
DROP POLICY IF EXISTS agency_access ON public.dataforseo_configs;
DROP POLICY IF EXISTS agency_access ON public.dataforseo_usage_log;
DROP POLICY IF EXISTS agency_access ON public.llm_responses_raw;

DROP POLICY IF EXISTS ai_visibility_brands_tenant_select              ON public.ai_visibility_brands;
DROP POLICY IF EXISTS ai_visibility_prompts_tenant_select             ON public.ai_visibility_prompts;
DROP POLICY IF EXISTS ai_visibility_imports_tenant_select             ON public.ai_visibility_imports;
DROP POLICY IF EXISTS ai_visibility_metrics_tenant_select             ON public.ai_visibility_metrics;
DROP POLICY IF EXISTS ai_visibility_competitor_mentions_tenant_select ON public.ai_visibility_competitor_mentions;
DROP POLICY IF EXISTS ai_visibility_monthly_summary_tenant_select     ON public.ai_visibility_monthly_summary;
DROP POLICY IF EXISTS ai_presence_prompt_templates_agency_select      ON public.ai_presence_prompt_templates;

-- ----------------------------------------------------------------------------
-- 3. Revoke ALL privileges from PUBLIC, anon, and authenticated on all 18 objects
-- ----------------------------------------------------------------------------
REVOKE ALL ON TABLE
  public.ai_visibility_brands,
  public.ai_visibility_prompts,
  public.ai_visibility_imports,
  public.ai_visibility_metrics,
  public.ai_visibility_competitor_mentions,
  public.ai_visibility_monthly_summary,
  public.ai_presence_prompt_templates,
  public.dataforseo_configs,
  public.dataforseo_usage_log,
  public.llm_responses_raw,
  public.geo_brands,
  public.geo_queries,
  public.geo_runs,
  public.geo_responses,
  public.geo_scores,
  public.geo_citation_sources,
  public.geo_brand_overview,
  public.geo_top_sources
FROM PUBLIC, anon, authenticated;

-- ----------------------------------------------------------------------------
-- 4. Enforce security_invoker on legacy GEO views (idempotent)
-- ----------------------------------------------------------------------------
ALTER VIEW public.geo_brand_overview SET (security_invoker = true);
ALTER VIEW public.geo_top_sources    SET (security_invoker = true);

-- ----------------------------------------------------------------------------
-- 5. Least-privilege SELECT + tenant RLS on the 6 sanitized ai_visibility_* tables
-- ----------------------------------------------------------------------------
GRANT SELECT ON TABLE
  public.ai_visibility_brands,
  public.ai_visibility_prompts,
  public.ai_visibility_imports,
  public.ai_visibility_metrics,
  public.ai_visibility_competitor_mentions,
  public.ai_visibility_monthly_summary
TO authenticated;

CREATE POLICY ai_visibility_brands_tenant_select
  ON public.ai_visibility_brands
  FOR SELECT
  TO authenticated
  USING (client_id IN (SELECT public.get_user_client_ids()));

CREATE POLICY ai_visibility_prompts_tenant_select
  ON public.ai_visibility_prompts
  FOR SELECT
  TO authenticated
  USING (client_id IN (SELECT public.get_user_client_ids()));

CREATE POLICY ai_visibility_imports_tenant_select
  ON public.ai_visibility_imports
  FOR SELECT
  TO authenticated
  USING (client_id IN (SELECT public.get_user_client_ids()));

CREATE POLICY ai_visibility_metrics_tenant_select
  ON public.ai_visibility_metrics
  FOR SELECT
  TO authenticated
  USING (client_id IN (SELECT public.get_user_client_ids()));

CREATE POLICY ai_visibility_competitor_mentions_tenant_select
  ON public.ai_visibility_competitor_mentions
  FOR SELECT
  TO authenticated
  USING (client_id IN (SELECT public.get_user_client_ids()));

CREATE POLICY ai_visibility_monthly_summary_tenant_select
  ON public.ai_visibility_monthly_summary
  FOR SELECT
  TO authenticated
  USING (client_id IN (SELECT public.get_user_client_ids()));

-- ----------------------------------------------------------------------------
-- 6. Agency-only read-only SELECT on global prompt templates
-- ----------------------------------------------------------------------------
GRANT SELECT ON TABLE public.ai_presence_prompt_templates TO authenticated;

CREATE POLICY ai_presence_prompt_templates_agency_select
  ON public.ai_presence_prompt_templates
  FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1
      FROM public.agency_members am
      WHERE am.user_id = (SELECT auth.uid())
    )
  );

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
  v_all_18          text[] := ARRAY[
    'ai_visibility_brands', 'ai_visibility_prompts', 'ai_visibility_imports',
    'ai_visibility_metrics', 'ai_visibility_competitor_mentions',
    'ai_visibility_monthly_summary', 'ai_presence_prompt_templates',
    'dataforseo_configs', 'dataforseo_usage_log', 'llm_responses_raw',
    'geo_brands', 'geo_queries', 'geo_runs', 'geo_responses',
    'geo_scores', 'geo_citation_sources',
    'geo_brand_overview', 'geo_top_sources'
  ];
  v_core_and_geo    text[] := ARRAY[
    'dataforseo_configs', 'dataforseo_usage_log', 'llm_responses_raw',
    'geo_brands', 'geo_queries', 'geo_runs', 'geo_responses',
    'geo_scores', 'geo_citation_sources',
    'geo_brand_overview', 'geo_top_sources'
  ];
BEGIN
  -- Resolve real test identities (non-agency LK portal user + agency owner)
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

  -- --------------------------------------------------------------------------
  -- (a) Catalog metadata assertions (0 anon grants, 0 auth write grants,
  --     0 legacy agency_access policies, security_invoker=true on GEO views)
  -- --------------------------------------------------------------------------
  SELECT count(*) INTO v_cnt
  FROM information_schema.role_table_grants
  WHERE table_schema = 'public'
    AND grantee = 'anon'
    AND table_name = ANY(v_all_18);
  IF v_cnt <> 0 THEN
    RAISE EXCEPTION 'FAIL(a): anon still holds % grants across target 18 objects', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt
  FROM information_schema.role_table_grants
  WHERE table_schema = 'public'
    AND grantee = 'authenticated'
    AND table_name = ANY(v_all_18)
    AND privilege_type <> 'SELECT';
  IF v_cnt <> 0 THEN
    RAISE EXCEPTION 'FAIL(a): authenticated still holds % non-SELECT grants across target 18 objects', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt
  FROM information_schema.role_table_grants
  WHERE table_schema = 'public'
    AND grantee = 'authenticated'
    AND table_name = ANY(v_core_and_geo);
  IF v_cnt <> 0 THEN
    RAISE EXCEPTION 'FAIL(a): authenticated still holds % grants on Core-only/legacy GEO objects', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt
  FROM pg_policies
  WHERE schemaname = 'public'
    AND policyname = 'agency_access'
    AND tablename = ANY(v_all_18);
  IF v_cnt <> 0 THEN
    RAISE EXCEPTION 'FAIL(a): % obsolete agency_access policies remain', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'public'
    AND c.relname IN ('geo_brand_overview', 'geo_top_sources')
    AND 'security_invoker=true' = ANY(COALESCE(c.reloptions, ARRAY[]::text[]));
  IF v_cnt <> 2 THEN
    RAISE EXCEPTION 'FAIL(a): expected 2 GEO views with security_invoker=true, found %', v_cnt;
  END IF;

  -- --------------------------------------------------------------------------
  -- (b) ROLE anon: insufficient_privilege (42501) on ALL 18 objects
  -- --------------------------------------------------------------------------
  SET LOCAL ROLE anon;

  FOREACH v_obj IN ARRAY v_all_18
  LOOP
    v_denied := false;
    BEGIN
      EXECUTE format('SELECT count(*) FROM public.%I', v_obj) INTO v_cnt;
    EXCEPTION WHEN insufficient_privilege THEN
      v_denied := true;
    END;
    IF NOT v_denied THEN
      RAISE EXCEPTION 'FAIL(b): anon was NOT denied with 42501 on public.% (returned %)', v_obj, v_cnt;
    END IF;
  END LOOP;

  RESET ROLE;

  -- --------------------------------------------------------------------------
  -- (c) ROLE authenticated (LK portal user):
  --     - denied 42501 on all 11 Core-only & legacy GEO objects
  --     - 0 rows on ai_presence_prompt_templates (agency-only)
  --     - denied 42501 on INSERT into ai_visibility_brands (read-only)
  -- --------------------------------------------------------------------------
  PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_lk_uid::text, 'email', v_lk_email, 'role', 'authenticated')::text, true);
  PERFORM set_config('request.jwt.claim.sub', v_lk_uid::text, true);
  PERFORM set_config('request.jwt.claim.email', v_lk_email, true);
  PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
  SET LOCAL ROLE authenticated;

  FOREACH v_obj IN ARRAY v_core_and_geo
  LOOP
    v_denied := false;
    BEGIN
      EXECUTE format('SELECT count(*) FROM public.%I', v_obj) INTO v_cnt;
    EXCEPTION WHEN insufficient_privilege THEN
      v_denied := true;
    END;
    IF NOT v_denied THEN
      RAISE EXCEPTION 'FAIL(c): authenticated portal user was NOT denied on public.%', v_obj;
    END IF;
  END LOOP;

  SELECT count(*) INTO v_cnt FROM public.ai_presence_prompt_templates;
  IF v_cnt <> 0 THEN
    RAISE EXCEPTION 'FAIL(c): LK portal user saw % rows in agency-only ai_presence_prompt_templates', v_cnt;
  END IF;

  v_denied := false;
  BEGIN
    INSERT INTO public.ai_visibility_brands(client_id, brand_name, is_own_brand)
    VALUES (v_lk_id, '__095a_forbidden_write__', true);
  EXCEPTION WHEN insufficient_privilege THEN
    v_denied := true;
  END;
  IF NOT v_denied THEN
    RAISE EXCEPTION 'FAIL(c): LK portal user inserted into read-only ai_visibility_brands';
  END IF;

  RESET ROLE;

  -- --------------------------------------------------------------------------
  -- (d) Cross-tenant isolation check (LK vs Dipua + agency owner) inside
  --     an auto-rolled-back SAVEPOINT so zero test rows persist even on COMMIT
  -- --------------------------------------------------------------------------
  BEGIN
    INSERT INTO public.ai_visibility_brands(client_id, brand_name, is_own_brand)
    VALUES
      (v_lk_id,    '__095a_probe_lk__',    true),
      (v_dipua_id, '__095a_probe_dipua__', true);

    -- LK portal user sees ONLY LK brand (1), NEVER Dipua (0)
    PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_lk_uid::text, 'email', v_lk_email, 'role', 'authenticated')::text, true);
    PERFORM set_config('request.jwt.claim.sub', v_lk_uid::text, true);
    PERFORM set_config('request.jwt.claim.email', v_lk_email, true);
    PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
    SET LOCAL ROLE authenticated;

    SELECT count(*) INTO v_cnt FROM public.ai_visibility_brands WHERE brand_name = '__095a_probe_lk__';
    IF v_cnt <> 1 THEN
      RAISE EXCEPTION 'FAIL(d): LK portal user saw % own ai_visibility_brands rows (expected 1)', v_cnt;
    END IF;

    SELECT count(*) INTO v_cnt FROM public.ai_visibility_brands WHERE brand_name = '__095a_probe_dipua__';
    IF v_cnt <> 0 THEN
      RAISE EXCEPTION 'FAIL(d): LK portal user leaked % Dipua ai_visibility_brands rows', v_cnt;
    END IF;

    -- Agency owner sees BOTH LK + Dipua AND sees all prompt templates (40)
    RESET ROLE;
    PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_ag_uid::text, 'email', v_ag_email, 'role', 'authenticated')::text, true);
    PERFORM set_config('request.jwt.claim.sub', v_ag_uid::text, true);
    PERFORM set_config('request.jwt.claim.email', v_ag_email, true);
    PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
    SET LOCAL ROLE authenticated;

    SELECT count(*) INTO v_cnt FROM public.ai_visibility_brands WHERE brand_name IN ('__095a_probe_lk__', '__095a_probe_dipua__');
    IF v_cnt <> 2 THEN
      RAISE EXCEPTION 'FAIL(d): Agency owner saw % probe ai_visibility_brands rows (expected 2)', v_cnt;
    END IF;

    SELECT count(*) INTO v_cnt FROM public.ai_presence_prompt_templates;
    IF v_cnt < 40 THEN
      RAISE EXCEPTION 'FAIL(d): Agency owner saw only % ai_presence_prompt_templates rows (expected >= 40)', v_cnt;
    END IF;

    -- Agency owner is ALSO blocked from direct writes (writes go through Core)
    v_denied := false;
    BEGIN
      INSERT INTO public.ai_visibility_brands(client_id, brand_name, is_own_brand)
      VALUES (v_lk_id, '__095a_agency_write__', false);
    EXCEPTION WHEN insufficient_privilege THEN
      v_denied := true;
    END;
    IF NOT v_denied THEN
      RAISE EXCEPTION 'FAIL(d): Agency browser role wrote directly to ai_visibility_brands';
    END IF;

    RESET ROLE;

    -- Trigger intentional subtransaction rollback to discard synthetic probe rows
    RAISE EXCEPTION USING ERRCODE = 'P0095', MESSAGE = '__095A_PROBE_CLEANUP__';
  EXCEPTION WHEN SQLSTATE 'P0095' THEN
    NULL;
  END;

  RAISE NOTICE 'ALL 095a SECURITY VALIDATIONS PASSED (18/18 anon 42501, Core/GEO sealed, LK/Dipua isolated, agency intact).';
END $$;

-- ============================================================================
-- PASSO 1 (ensaio): deixe como está. ROLLBACK desfaz tudo.
-- PASSO 2 (aplicar): coloque -- na frente de ROLLBACK; e tire o -- de COMMIT;
-- ============================================================================
ROLLBACK;
-- COMMIT;
