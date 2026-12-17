-- Migration 114: Monthly Planning (baseline, simulator inputs/outputs, fee/cost settings)
-- Additive only. RLS enabled; no anon/authenticated grants (service_role / Agency API BFF only).

CREATE TABLE IF NOT EXISTS public.monthly_plans (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    month_ref text NOT NULL CHECK (month_ref ~ '^\d{4}-\d{2}$'),
    scope_mode text NOT NULL DEFAULT 'blended' CHECK (scope_mode IN ('blended', 'media')),
    revenue_base text NOT NULL DEFAULT 'paid' CHECK (revenue_base IN ('captured', 'paid', 'net')),
    target_revenue_brl numeric(14,2),
    planned_spend_brl numeric(14,2),
    payment_fee_pct numeric(6,2) NOT NULL DEFAULT 0,
    avg_shipping_brl numeric(10,2) NOT NULL DEFAULT 0,
    margin_pct numeric(6,2),
    simulator_inputs jsonb NOT NULL DEFAULT '{}'::jsonb,
    simulator_output jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_by text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT monthly_plans_client_month_uniq UNIQUE (client_id, month_ref)
);

CREATE INDEX IF NOT EXISTS idx_monthly_plans_client_month
    ON public.monthly_plans (client_id, month_ref DESC);

ALTER TABLE public.monthly_plans ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.monthly_plans FROM anon, authenticated;
GRANT ALL ON public.monthly_plans TO service_role;
