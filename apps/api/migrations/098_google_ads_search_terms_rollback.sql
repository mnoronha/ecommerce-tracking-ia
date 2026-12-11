-- ============================================================================
-- Rollback for Migration 098 — Google Ads Search Terms & PMax Categories
-- ============================================================================
-- WARNING: Drops `public.google_ads_search_terms` and its policies/indexes.
-- Only execute if rolling back PR #115 before production dependency exists.
-- ============================================================================

DROP POLICY IF EXISTS google_ads_search_terms_tenant_select
  ON public.google_ads_search_terms;

DROP TABLE IF EXISTS public.google_ads_search_terms;
