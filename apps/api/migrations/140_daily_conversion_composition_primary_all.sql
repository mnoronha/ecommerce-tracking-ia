-- 140_daily_conversion_composition_primary_all.sql
-- Additive upgrade to daily_conversion_composition:
-- Store both primary (`conversions`, `conversion_value`) and all (`all_conversions`, `all_conversion_value`)
-- plus `conversion_role` ('primary' | 'secondary' | 'unknown') per conversion action so Hermes can
-- report primary metrics and detect secondary/fixed-value contamination.
-- RLS already enabled (no anon access) from migration 120.

ALTER TABLE public.daily_conversion_composition
  ADD COLUMN IF NOT EXISTS all_conversions numeric(14,4) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS all_conversion_value numeric(14,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS conversion_role text NOT NULL DEFAULT 'unknown';

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'daily_conversion_composition_role_chk'
  ) THEN
    ALTER TABLE public.daily_conversion_composition
      ADD CONSTRAINT daily_conversion_composition_role_chk
      CHECK (conversion_role IN ('primary', 'secondary', 'unknown'));
  END IF;
END $$;
