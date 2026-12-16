CREATE TABLE public.presence_business_profile_retries (
    client_id uuid PRIMARY KEY REFERENCES public.clients(id) ON DELETE CASCADE,
    cause text NOT NULL,
    refresh_token_encrypted text CHECK (refresh_token_encrypted LIKE 'enc:v1:%'),
    next_retry_at timestamptz,
    CHECK ((refresh_token_encrypted IS NULL) = (next_retry_at IS NULL))
);

ALTER TABLE public.presence_business_profile_retries ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.presence_business_profile_retries FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.presence_business_profile_retries TO service_role;

CREATE FUNCTION public.complete_presence_business_profile_retry(
    p_client_id uuid, p_claim timestamptz, p_location text
) RETURNS boolean LANGUAGE plpgsql SECURITY INVOKER SET search_path = ''
AS $$
DECLARE
    saved_token text;
BEGIN
    DELETE FROM public.presence_business_profile_retries
    WHERE client_id = p_client_id AND next_retry_at = p_claim
    RETURNING refresh_token_encrypted INTO saved_token;
    IF saved_token IS NULL THEN
        RETURN false;
    END IF;

    INSERT INTO public.presence_business_profile_connections
        (client_id, refresh_token_encrypted, location_resource, updated_at)
    VALUES (p_client_id, saved_token, p_location, now())
    ON CONFLICT (client_id) DO UPDATE SET
        refresh_token_encrypted = excluded.refresh_token_encrypted,
        location_resource = excluded.location_resource,
        updated_at = excluded.updated_at;
    RETURN true;
END;
$$;

REVOKE ALL ON FUNCTION public.complete_presence_business_profile_retry(uuid, timestamptz, text)
FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.complete_presence_business_profile_retry(uuid, timestamptz, text) TO service_role;
