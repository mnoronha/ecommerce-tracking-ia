-- 142_daily_inventory_snapshots_variants.sql
-- Additive upgrade to daily_inventory_snapshots:
-- Add active/out-of-stock variant counts & percentage alongside parent-product counts
-- so /inventory/daily exposes the variant denominator expected by Hermes (>40% OOS rule).
-- RLS already enabled (no anon access) from migration 120.

ALTER TABLE public.daily_inventory_snapshots
  ADD COLUMN IF NOT EXISTS catalog_active_variants integer,
  ADD COLUMN IF NOT EXISTS catalog_out_of_stock_variants integer,
  ADD COLUMN IF NOT EXISTS catalog_out_of_stock_variants_pct numeric(6,2);
