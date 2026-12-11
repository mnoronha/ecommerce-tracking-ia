-- ============================================================================
-- Rollback for Migration 097 — Meta Ads Rolling Window Metrics
-- ============================================================================
-- WARNING: Drops `public.meta_ad_window_metrics` and its policies/indexes.
-- Only execute if rolling back PR #114 before production dependency exists.
-- ============================================================================

DROP POLICY IF EXISTS meta_ad_window_metrics_tenant_select
  ON public.meta_ad_window_metrics;

DROP TABLE IF EXISTS public.meta_ad_window_metrics;
