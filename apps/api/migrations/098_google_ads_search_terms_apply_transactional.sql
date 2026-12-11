-- ============================================================================
-- Transactional Dry-Run Wrapper for Migration 098 (ROLLBACK-ONLY)
-- ============================================================================
-- Executes `098_google_ads_search_terms.sql` inside a transaction, verifies
-- RLS, policies, grants, and constraints, and unconditionally rolls back.
-- DO NOT replace ROLLBACK with COMMIT without explicit written authorization.
-- ============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS public.google_ads_search_terms (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  client_id         uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
  source_type       text NOT NULL CHECK (source_type IN ('search_term_view', 'pmax_category')),
  campaign_id       text NOT NULL,
  campaign_name     text,
  ad_group_id       text NOT NULL DEFAULT '',
  channel_type      text,
  search_term       text NOT NULL,
  term_status       text,
  window_start      date NOT NULL,
  window_end        date NOT NULL,
  impressions       bigint NOT NULL DEFAULT 0 CHECK (impressions >= 0),
  clicks            bigint NOT NULL DEFAULT 0 CHECK (clicks >= 0),
  cost              numeric(14,2) CHECK (cost IS NULL OR cost >= 0),
  conversions       numeric(14,4) NOT NULL DEFAULT 0 CHECK (conversions >= 0),
  conversions_value numeric(14,2) NOT NULL DEFAULT 0 CHECK (conversions_value >= 0),
  synced_at         timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT google_ads_search_terms_window_chk
    CHECK (window_end >= window_start),
  CONSTRAINT google_ads_search_terms_uniq
    UNIQUE (client_id, source_type, campaign_id, ad_group_id, search_term, window_start, window_end)
);

CREATE INDEX IF NOT EXISTS idx_google_ads_search_terms_client_src_end
  ON public.google_ads_search_terms (client_id, source_type, window_end DESC);

CREATE INDEX IF NOT EXISTS idx_google_ads_search_terms_window_end
  ON public.google_ads_search_terms (window_end);

ALTER TABLE public.google_ads_search_terms ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.google_ads_search_terms
  FROM PUBLIC, anon, authenticated;

GRANT SELECT ON TABLE public.google_ads_search_terms
  TO authenticated;

GRANT ALL ON TABLE public.google_ads_search_terms
  TO service_role;

DROP POLICY IF EXISTS google_ads_search_terms_tenant_select
  ON public.google_ads_search_terms;

CREATE POLICY google_ads_search_terms_tenant_select
  ON public.google_ads_search_terms
  FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1
      FROM public.agency_members am
      WHERE am.user_id = (SELECT auth.uid())
    )
    OR client_id IN (SELECT public.get_user_client_ids())
  );

DO $$
DECLARE
  v_rls boolean;
  v_pol int;
  v_anon_sel boolean;
  v_auth_sel boolean;
  v_auth_ins boolean;
  v_svc_ins boolean;
BEGIN
  SELECT c.relrowsecurity INTO v_rls
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'public' AND c.relname = 'google_ads_search_terms';

  SELECT count(*) INTO v_pol
  FROM pg_policies
  WHERE schemaname = 'public' AND tablename = 'google_ads_search_terms';

  v_anon_sel := has_table_privilege('anon', 'public.google_ads_search_terms', 'SELECT');
  v_auth_sel := has_table_privilege('authenticated', 'public.google_ads_search_terms', 'SELECT');
  v_auth_ins := has_table_privilege('authenticated', 'public.google_ads_search_terms', 'INSERT');
  v_svc_ins  := has_table_privilege('service_role', 'public.google_ads_search_terms', 'INSERT');

  RAISE NOTICE '098_DRYRUN_CHECK rls=% policies=% anon_select=% auth_select=% auth_insert=% service_insert=%',
    v_rls, v_pol, v_anon_sel, v_auth_sel, v_auth_ins, v_svc_ins;

  IF NOT v_rls OR v_pol <> 1 OR v_anon_sel OR NOT v_auth_sel OR v_auth_ins OR NOT v_svc_ins THEN
    RAISE EXCEPTION '098_DRYRUN_ASSERTION_FAILED';
  END IF;
END $$;

ROLLBACK;
