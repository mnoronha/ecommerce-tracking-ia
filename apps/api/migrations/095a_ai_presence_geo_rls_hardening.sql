-- ============================================================================
-- Migration 095a — AI Presence & GEO Security / RLS Hardening
-- ============================================================================
-- Scope (16 base tables + 2 views = 18 objects):
--   1. Revoke ALL privileges from PUBLIC and anon across all 16 tables + 2 views
--      so external requests using publishable/anon keys fail with 401 / 42501.
--   2. Drop obsolete broken `agency_access` policies (`auth.jwt()->>'role' = 'agency'`).
--   3. Seal Core-only tables (`dataforseo_configs`, `dataforseo_usage_log`,
--      `llm_responses_raw`) and legacy `geo_*` tables + views from `authenticated`
--      (Core accesses via `service_role` only; views enforce `security_invoker = true`).
--   4. Grant least-privilege read-only `SELECT` to `authenticated` on the 6
--      sanitized `ai_visibility_*` tables with strict tenant isolation via
--      `client_id IN (SELECT public.get_user_client_ids())`.
--   5. Restrict `ai_presence_prompt_templates` (global, no client_id) to
--      read-only `SELECT` for authenticated agency members (`agency_members`).
--
-- Idempotent & reversible (see 095a_ai_presence_geo_rls_hardening_rollback.sql).
-- Transactional dry-run: 095a_ai_presence_geo_rls_hardening_apply_transactional.sql.
-- ============================================================================

-- 1. Ensure RLS is enabled on all 16 base tables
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

-- 2. Drop obsolete broken `agency_access` policies (and prior 095a policies if re-run)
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

-- 3. Revoke ALL privileges from PUBLIC, anon, and authenticated across all 18 objects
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

-- 4. Enforce security_invoker on legacy GEO views (idempotent)
ALTER VIEW public.geo_brand_overview SET (security_invoker = true);
ALTER VIEW public.geo_top_sources    SET (security_invoker = true);

-- 5. Least-privilege read-only SELECT + tenant RLS on the 6 sanitized ai_visibility_* tables
--    (All writes remain restricted to Core / service_role)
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

-- 6. Agency-only read-only SELECT on global prompt templates (no client_id column)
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
