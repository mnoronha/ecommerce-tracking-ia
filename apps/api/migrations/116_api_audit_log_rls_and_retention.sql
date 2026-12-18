-- Migration 116: Enforce RLS + 90-day retention helper on api_audit_log
-- Additive/hardening only. No anon/authenticated grants; SECURITY INVOKER + fixed search_path.

ALTER TABLE public.api_audit_log ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.api_audit_log FROM anon, authenticated;
GRANT ALL ON public.api_audit_log TO service_role;

CREATE INDEX IF NOT EXISTS idx_api_audit_log_key_created
    ON public.api_audit_log (api_key_name, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_api_audit_log_created_at
    ON public.api_audit_log (created_at DESC);

CREATE OR REPLACE FUNCTION public.cleanup_api_audit_log_90d()
RETURNS integer
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = ''
AS $$
DECLARE
    v_deleted integer;
BEGIN
    DELETE FROM public.api_audit_log
     WHERE created_at < now() - INTERVAL '90 days';
    GET DIAGNOSTICS v_deleted = ROW_COUNT;
    RETURN v_deleted;
END;
$$;

REVOKE ALL ON FUNCTION public.cleanup_api_audit_log_90d() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.cleanup_api_audit_log_90d() TO service_role;
