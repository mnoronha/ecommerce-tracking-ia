-- Migration 118: Add result_payload and result_idempotency_key to public.analysis_requests
-- Additive only; RLS already enabled on public.analysis_requests (migration 115).

ALTER TABLE public.analysis_requests
    ADD COLUMN IF NOT EXISTS result_payload         jsonb,
    ADD COLUMN IF NOT EXISTS result_idempotency_key text;
