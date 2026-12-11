-- ============================================================================
-- Migration 097 — Meta Ads Rolling Window Metrics (7d & 30d non-additive
--                 reach / frequency / CTR per ad)
-- ============================================================================
-- Scope:
--   Create `public.meta_ad_window_metrics` to persist exact rolling 7-day and
--   30-day reach, frequency, CTR, impressions, clicks, and spend per Meta ad
--   (since reach and frequency are non-additive across daily rows).
--
-- API Cost & Capacity:
--   - 2 account-level calls per Meta client per overnight run (~10 calls/day
--     across 5 active Meta clients; all clients currently <= 350 active ads,
--     fitting in 1 page with limit=500).
--   - Estimated volume (90-day retention): ~90,000 rows (~20 MB).
--
-- Security:
--   - RLS enabled; zero grants for PUBLIC/anon.
--   - `authenticated`: read-only SELECT scoped to agency members or client_id
--     in `get_user_client_ids()`.
--   - `service_role`: full access for backend worker upserts & retention purge.
--
-- Rollback script: 097_meta_ad_window_metrics_rollback.sql
-- ============================================================================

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
