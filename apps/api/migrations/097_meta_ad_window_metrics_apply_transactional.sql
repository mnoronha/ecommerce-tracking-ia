-- ============================================================================
-- Transactional Dry-Run Wrapper for Migration 097 (ROLLBACK-ONLY)
-- ============================================================================
-- Executes `097_meta_ad_window_metrics.sql` inside a transaction, inspects RLS,
-- policies, grants, and unique constraint, and unconditionally rolls back.
-- DO NOT replace ROLLBACK with COMMIT without explicit written authorization.
-- ============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS public.meta_ad_window_metrics (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  client_id     uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
  snapshot_date date NOT NULL,
  window_days   int NOT NULL CHECK (window_days IN (7, 30)),
  ad_id         text NOT NULL,
  ad_name       text,
  adset_id      text,
  adset_name    text,
  campaign_id   text,
  campaign_name text,
  impressions   bigint NOT NULL DEFAULT 0 CHECK (impressions >= 0),
  reach         bigint NOT NULL DEFAULT 0 CHECK (reach >= 0),
  frequency     numeric(10,4) CHECK (frequency IS NULL OR frequency >= 0),
  clicks        bigint NOT NULL DEFAULT 0 CHECK (clicks >= 0),
  ctr           numeric(10,4) CHECK (ctr IS NULL OR ctr >= 0),
  spend         numeric(14,2) NOT NULL DEFAULT 0 CHECK (spend >= 0),
  synced_at     timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT meta_ad_window_metrics_uniq
    UNIQUE (client_id, snapshot_date, window_days, ad_id)
);

CREATE INDEX IF NOT EXISTS idx_meta_ad_window_metrics_client_date_win
  ON public.meta_ad_window_metrics (client_id, snapshot_date DESC, window_days);

CREATE INDEX IF NOT EXISTS idx_meta_ad_window_metrics_snapshot_date
  ON public.meta_ad_window_metrics (snapshot_date);

ALTER TABLE public.meta_ad_window_metrics ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.meta_ad_window_metrics
  FROM PUBLIC, anon, authenticated;

GRANT SELECT ON TABLE public.meta_ad_window_metrics
  TO authenticated;

GRANT ALL ON TABLE public.meta_ad_window_metrics
  TO service_role;

DROP POLICY IF EXISTS meta_ad_window_metrics_tenant_select
  ON public.meta_ad_window_metrics;

CREATE POLICY meta_ad_window_metrics_tenant_select
  ON public.meta_ad_window_metrics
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
  WHERE n.nspname = 'public' AND c.relname = 'meta_ad_window_metrics';

  SELECT count(*) INTO v_pol
  FROM pg_policies
  WHERE schemaname = 'public' AND tablename = 'meta_ad_window_metrics';

  v_anon_sel := has_table_privilege('anon', 'public.meta_ad_window_metrics', 'SELECT');
  v_auth_sel := has_table_privilege('authenticated', 'public.meta_ad_window_metrics', 'SELECT');
  v_auth_ins := has_table_privilege('authenticated', 'public.meta_ad_window_metrics', 'INSERT');
  v_svc_ins  := has_table_privilege('service_role', 'public.meta_ad_window_metrics', 'INSERT');

  RAISE NOTICE '097_DRYRUN_CHECK rls=% policies=% anon_select=% auth_select=% auth_insert=% service_insert=%',
    v_rls, v_pol, v_anon_sel, v_auth_sel, v_auth_ins, v_svc_ins;

  IF NOT v_rls OR v_pol <> 1 OR v_anon_sel OR NOT v_auth_sel OR v_auth_ins OR NOT v_svc_ins THEN
    RAISE EXCEPTION '097_DRYRUN_ASSERTION_FAILED';
  END IF;
END $$;

ROLLBACK;
