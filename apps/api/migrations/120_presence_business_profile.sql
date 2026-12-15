CREATE TABLE public.presence_business_profile_connections (
    client_id uuid PRIMARY KEY REFERENCES public.clients(id) ON DELETE CASCADE,
    refresh_token_encrypted text NOT NULL CHECK (refresh_token_encrypted LIKE 'enc:v1:%'),
    location_resource text NOT NULL CHECK (location_resource ~ '^accounts/[0-9]+/locations/[0-9]+$'),
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE public.presence_business_profile_connections ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.presence_business_profile_connections FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON public.presence_business_profile_connections TO service_role;
