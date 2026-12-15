-- 105: Product daily facts (sparse, variant + parent) & shadow opportunities (OP-05, OP-06, OP-09)
-- Additive migration with RLS enabled and zero anon grants.

CREATE TABLE IF NOT EXISTS public.product_daily_facts (
    client_id UUID NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    fact_date DATE NOT NULL,
    source_variant_id TEXT NOT NULL,
    source_product_id TEXT,
    sku TEXT,
    merchant_offer_id TEXT,
    ads_impressions INTEGER NOT NULL DEFAULT 0,
    ads_clicks INTEGER NOT NULL DEFAULT 0,
    ads_cost NUMERIC(14,2) NOT NULL DEFAULT 0,
    ads_conversions NUMERIC(12,2) NOT NULL DEFAULT 0,
    ads_conversion_value NUMERIC(14,2) NOT NULL DEFAULT 0,
    merchant_status TEXT,
    merchant_availability TEXT,
    price NUMERIC(14,2),
    benchmark_price NUMERIC(14,2),
    price_diff_pct NUMERIC(8,2),
    ga4_views INTEGER NOT NULL DEFAULT 0,
    ga4_add_to_carts INTEGER NOT NULL DEFAULT 0,
    ga4_checkouts INTEGER NOT NULL DEFAULT 0,
    units_sold INTEGER NOT NULL DEFAULT 0,
    revenue_v2 NUMERIC(14,2) NOT NULL DEFAULT 0,
    status_changed BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (client_id, fact_date, source_variant_id)
);

CREATE INDEX IF NOT EXISTS idx_product_daily_facts_client_date
    ON public.product_daily_facts (client_id, fact_date DESC);

CREATE INDEX IF NOT EXISTS idx_product_daily_facts_parent
    ON public.product_daily_facts (client_id, source_product_id, fact_date DESC);

CREATE TABLE IF NOT EXISTS public.product_parent_daily_facts (
    client_id UUID NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    fact_date DATE NOT NULL,
    source_product_id TEXT NOT NULL,
    ads_impressions INTEGER NOT NULL DEFAULT 0,
    ads_clicks INTEGER NOT NULL DEFAULT 0,
    ads_cost NUMERIC(14,2) NOT NULL DEFAULT 0,
    ads_conversions NUMERIC(12,2) NOT NULL DEFAULT 0,
    ads_conversion_value NUMERIC(14,2) NOT NULL DEFAULT 0,
    ga4_views INTEGER NOT NULL DEFAULT 0,
    ga4_add_to_carts INTEGER NOT NULL DEFAULT 0,
    ga4_checkouts INTEGER NOT NULL DEFAULT 0,
    units_sold INTEGER NOT NULL DEFAULT 0,
    revenue_v2 NUMERIC(14,2) NOT NULL DEFAULT 0,
    price NUMERIC(14,2),
    benchmark_price NUMERIC(14,2),
    price_diff_pct NUMERIC(8,2),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (client_id, fact_date, source_product_id)
);

CREATE INDEX IF NOT EXISTS idx_product_parent_daily_facts_client_date
    ON public.product_parent_daily_facts (client_id, fact_date DESC);

CREATE TABLE IF NOT EXISTS public.shadow_opportunities (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id UUID NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    rule_code TEXT NOT NULL CHECK (rule_code IN ('OP-05', 'OP-06', 'OP-09')),
    fingerprint TEXT NOT NULL,
    subject_type TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    title TEXT,
    estimated_impact_brl NUMERIC(14,2),
    evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
    evaluation_window_days INTEGER NOT NULL DEFAULT 30,
    evaluated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (client_id, fingerprint)
);

CREATE INDEX IF NOT EXISTS idx_shadow_opportunities_client_rule
    ON public.shadow_opportunities (client_id, rule_code, evaluated_at DESC);

ALTER TABLE public.product_daily_facts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.product_parent_daily_facts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.shadow_opportunities ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.product_daily_facts FROM anon, public;
REVOKE ALL ON TABLE public.product_parent_daily_facts FROM anon, public;
REVOKE ALL ON TABLE public.shadow_opportunities FROM anon, public;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'product_daily_facts' AND policyname = 'service_role_all_product_daily_facts'
    ) THEN
        CREATE POLICY service_role_all_product_daily_facts
            ON public.product_daily_facts FOR ALL TO service_role USING (true) WITH CHECK (true);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'product_parent_daily_facts' AND policyname = 'service_role_all_product_parent_daily_facts'
    ) THEN
        CREATE POLICY service_role_all_product_parent_daily_facts
            ON public.product_parent_daily_facts FOR ALL TO service_role USING (true) WITH CHECK (true);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'shadow_opportunities' AND policyname = 'service_role_all_shadow_opportunities'
    ) THEN
        CREATE POLICY service_role_all_shadow_opportunities
            ON public.shadow_opportunities FOR ALL TO service_role USING (true) WITH CHECK (true);
    END IF;
END $$;
