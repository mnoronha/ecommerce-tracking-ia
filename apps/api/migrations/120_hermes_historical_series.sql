-- Migration 120: Historical series for Hermes read-only API
-- 1. daily_inventory_snapshots (catalog + Merchant active/out-of-stock daily snapshot)
-- 2. pixel_hourly_health (hourly events + last_event_at + >24h stopped alert with active store orders)
-- 3. daily_conversion_composition (true single-day conversions by campaign & conversion action, marking fixed value & physical store)
-- Additive only. RLS enabled; zero anon/authenticated grants.

CREATE TABLE IF NOT EXISTS public.daily_inventory_snapshots (
    id                          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id                   uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    snapshot_date               date NOT NULL,
    catalog_active_products     integer,
    catalog_out_of_stock        integer,
    catalog_out_of_stock_pct    numeric(6, 2),
    merchant_total_offers       integer,
    merchant_out_of_stock       integer,
    merchant_out_of_stock_pct   numeric(6, 2),
    synced_at                   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_daily_inventory_snapshots UNIQUE (client_id, snapshot_date)
);

CREATE INDEX IF NOT EXISTS idx_daily_inventory_snapshots_client_date
    ON public.daily_inventory_snapshots (client_id, snapshot_date DESC);

CREATE TABLE IF NOT EXISTS public.pixel_hourly_health (
    id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id               uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    pixel_id                text,
    hour_utc                timestamptz NOT NULL,
    events_count            integer NOT NULL DEFAULT 0,
    last_event_at           timestamptz,
    hours_since_last_event  numeric(10, 2),
    store_orders_24h        integer NOT NULL DEFAULT 0,
    alert_pixel_stopped_24h boolean NOT NULL DEFAULT false,
    synced_at               timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_pixel_hourly_health UNIQUE (client_id, hour_utc)
);

CREATE INDEX IF NOT EXISTS idx_pixel_hourly_health_client_hour
    ON public.pixel_hourly_health (client_id, hour_utc DESC);

CREATE TABLE IF NOT EXISTS public.daily_conversion_composition (
    id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id               uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    date                    date NOT NULL,
    platform                text NOT NULL DEFAULT 'google_ads',
    campaign_id             text NOT NULL,
    campaign_name           text NOT NULL,
    conversion_action_name  text NOT NULL,
    conversions             numeric(14, 4) NOT NULL DEFAULT 0,
    conversion_value        numeric(14, 2) NOT NULL DEFAULT 0,
    is_fixed_value          boolean NOT NULL DEFAULT false,
    is_physical_store       boolean NOT NULL DEFAULT false,
    synced_at               timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_daily_conversion_composition UNIQUE (client_id, date, platform, campaign_id, conversion_action_name)
);

CREATE INDEX IF NOT EXISTS idx_daily_conversion_composition_client_date
    ON public.daily_conversion_composition (client_id, date DESC);

ALTER TABLE public.daily_inventory_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.pixel_hourly_health ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.daily_conversion_composition ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.daily_inventory_snapshots, public.pixel_hourly_health, public.daily_conversion_composition
    FROM anon, authenticated;
GRANT ALL ON TABLE public.daily_inventory_snapshots, public.pixel_hourly_health, public.daily_conversion_composition
    TO service_role;
