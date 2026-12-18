-- Migration 115: Real-time Analysis Requests queue for Hermes (Phase 1)
-- Additive only. RLS enabled; no anon/authenticated grants; SECURITY INVOKER + fixed search_path.

CREATE TABLE IF NOT EXISTS public.analysis_requests (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    request_type text NOT NULL CHECK (
        request_type IN ('high_opportunity', 'critical_alert', 'data_health_degraded', 'op09_efficiency_drop')
    ),
    reference_id text NOT NULL,
    priority smallint NOT NULL DEFAULT 2 CHECK (priority BETWEEN 1 AND 5),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'claimed', 'done', 'failed')),
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    claimed_by text,
    claimed_at timestamptz,
    completed_at timestamptz,
    error_message text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- Dedup: at most 1 open (pending/claimed) request per (client_id, request_type, reference_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_analysis_requests_open
    ON public.analysis_requests (client_id, request_type, reference_id)
    WHERE status IN ('pending', 'claimed');

-- Hourly rate-limit & queue polling indexes
CREATE INDEX IF NOT EXISTS idx_analysis_requests_client_created
    ON public.analysis_requests (client_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_analysis_requests_status_priority
    ON public.analysis_requests (status, priority ASC, created_at ASC);

ALTER TABLE public.analysis_requests ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.analysis_requests FROM anon, authenticated;
GRANT ALL ON public.analysis_requests TO service_role;

CREATE OR REPLACE FUNCTION public.claim_analysis_request_v1(
    p_request_id uuid,
    p_claimed_by text
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = ''
AS $$
DECLARE
    v_row public.analysis_requests%ROWTYPE;
BEGIN
    UPDATE public.analysis_requests
       SET status = 'claimed',
           claimed_by = p_claimed_by,
           claimed_at = now(),
           updated_at = now()
     WHERE id = p_request_id
       AND status = 'pending'
     RETURNING * INTO v_row;

    IF NOT FOUND THEN
        RETURN jsonb_build_object('claimed', false, 'reason', 'not_pending_or_not_found');
    END IF;

    RETURN jsonb_build_object(
        'claimed', true,
        'id', v_row.id,
        'status', v_row.status,
        'claimed_by', v_row.claimed_by,
        'claimed_at', v_row.claimed_at
    );
END;
$$;

REVOKE ALL ON FUNCTION public.claim_analysis_request_v1(uuid, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.claim_analysis_request_v1(uuid, text) TO service_role;
