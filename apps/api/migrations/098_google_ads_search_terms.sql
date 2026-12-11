-- ============================================================================
-- Migration 098 — Google Ads Search Terms & PMax Search Categories (Read-Only)
-- ============================================================================
-- Scope:
--   Create unified `public.google_ads_search_terms` table storing:
--     1. Daily Search/Shopping search terms (`source_type = 'search_term_view'`)
--        filtered to `clicks >= 1 OR cost_micros > 0` (D-3..D-1 rolling sync).
--     2. Performance Max search categories (`source_type = 'pmax_category'`)
--        collected via `campaign_search_term_insight` (`LAST_30_DAYS`, 2x/wk);
--        `cost` is NULL because Google Ads does not expose cost per PMax category.
--
-- Read-only invariant:
--   Collection only. Zero negative-keyword mutations or Google Ads writes.
--
-- Capacity & Retention:
--   - 90-day retention purge (`window_end < CURRENT_DATE - 90`), Saturday 02:30 UTC.
--   - Estimated volume across 6 active Google Ads clients: ~25,000–60,000 rows (< 15 MB).
--
-- Security:
--   - RLS enabled; zero grants for PUBLIC/anon.
--   - `authenticated`: read-only SELECT scoped to agency members or client_id
--     in `get_user_client_ids()`.
--   - `service_role`: full access for backend worker upserts & retention purge.
--
-- Rollback script: 098_google_ads_search_terms_rollback.sql
-- ============================================================================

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
