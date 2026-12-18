-- Migration 117: Daily GA4 traffic sources (sessionSource + sessionMedium) synced for dashboard & Hermes parity
-- Additive only; RLS enabled; no anon/authenticated access.

CREATE TABLE IF NOT EXISTS public.ga4_daily_sources (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id       uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    date            date NOT NULL,
    session_source  text NOT NULL,
    session_medium  text NOT NULL,
    sessions        integer NOT NULL DEFAULT 0,
    purchases       integer NOT NULL DEFAULT 0,
    revenue         numeric(14, 2) NOT NULL DEFAULT 0,
    synced_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ga4_daily_sources_unique_key UNIQUE (client_id, date, session_source, session_medium)
);

CREATE INDEX IF NOT EXISTS idx_ga4_daily_sources_client_date
    ON public.ga4_daily_sources (client_id, date DESC);

ALTER TABLE public.ga4_daily_sources ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.ga4_daily_sources FROM anon, authenticated;
GRANT ALL ON TABLE public.ga4_daily_sources TO service_role;
