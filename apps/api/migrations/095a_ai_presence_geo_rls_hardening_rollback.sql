-- ============================================================================
-- Rollback Script for Migration 095a — AI Presence & GEO Security / RLS Hardening
-- ============================================================================
-- Restores the pre-095a grants and policies on the 16 base tables and 2 views.
-- NOTE: Only run if an unexpected regression requires reverting 095a.
-- ============================================================================

BEGIN;

DROP POLICY IF EXISTS ai_visibility_brands_tenant_select              ON public.ai_visibility_brands;
DROP POLICY IF EXISTS ai_visibility_prompts_tenant_select             ON public.ai_visibility_prompts;
DROP POLICY IF EXISTS ai_visibility_imports_tenant_select             ON public.ai_visibility_imports;
DROP POLICY IF EXISTS ai_visibility_metrics_tenant_select             ON public.ai_visibility_metrics;
DROP POLICY IF EXISTS ai_visibility_competitor_mentions_tenant_select ON public.ai_visibility_competitor_mentions;
DROP POLICY IF EXISTS ai_visibility_monthly_summary_tenant_select     ON public.ai_visibility_monthly_summary;
DROP POLICY IF EXISTS ai_presence_prompt_templates_agency_select      ON public.ai_presence_prompt_templates;

GRANT ALL ON TABLE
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
  public.geo_citation_sources
TO anon, authenticated;

GRANT ALL ON TABLE
  public.geo_brand_overview,
  public.geo_top_sources
TO authenticated;

CREATE POLICY agency_access ON public.ai_visibility_brands              FOR ALL TO public USING ((auth.jwt() ->> 'role'::text) = 'agency'::text);
CREATE POLICY agency_access ON public.ai_visibility_prompts             FOR ALL TO public USING ((auth.jwt() ->> 'role'::text) = 'agency'::text);
CREATE POLICY agency_access ON public.ai_visibility_imports             FOR ALL TO public USING ((auth.jwt() ->> 'role'::text) = 'agency'::text);
CREATE POLICY agency_access ON public.ai_visibility_metrics             FOR ALL TO public USING ((auth.jwt() ->> 'role'::text) = 'agency'::text);
CREATE POLICY agency_access ON public.ai_visibility_competitor_mentions FOR ALL TO public USING ((auth.jwt() ->> 'role'::text) = 'agency'::text);
CREATE POLICY agency_access ON public.ai_visibility_monthly_summary     FOR ALL TO public USING ((auth.jwt() ->> 'role'::text) = 'agency'::text);
CREATE POLICY agency_access ON public.ai_presence_prompt_templates      FOR ALL TO public USING ((auth.jwt() ->> 'role'::text) = 'agency'::text);
CREATE POLICY agency_access ON public.dataforseo_configs                FOR ALL TO public USING ((auth.jwt() ->> 'role'::text) = 'agency'::text);
CREATE POLICY agency_access ON public.dataforseo_usage_log              FOR ALL TO public USING ((auth.jwt() ->> 'role'::text) = 'agency'::text);
CREATE POLICY agency_access ON public.llm_responses_raw                 FOR ALL TO public USING ((auth.jwt() ->> 'role'::text) = 'agency'::text);

COMMIT;
