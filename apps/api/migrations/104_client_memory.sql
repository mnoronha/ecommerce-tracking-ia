CREATE TABLE public.client_memory (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    type text NOT NULL CHECK (type IN ('decision', 'restriction', 'seasonality', 'learning')),
    scope text NOT NULL CHECK (scope IN ('account', 'campaign', 'category', 'product', 'rule')),
    scope_key text,
    text text NOT NULL CHECK (length(trim(text)) > 0),
    reason text NOT NULL CHECK (length(trim(reason)) > 0),
    valid_from date NOT NULL,
    valid_until date CHECK (valid_until >= valid_from),
    source text NOT NULL DEFAULT 'team' CHECK (source IN ('team', 'dismissal', 'agency_os')),
    obsidian_link text,
    created_by uuid,
    expired_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((scope = 'account' AND scope_key IS NULL) OR (scope <> 'account' AND length(trim(scope_key)) > 0 AND scope_key IS NOT NULL))
);

CREATE INDEX client_memory_client_valid_until_idx ON public.client_memory (client_id, valid_until);

ALTER TABLE public.client_memory ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.client_memory FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON public.client_memory TO service_role;
GRANT SELECT ON public.client_memory TO authenticated;

CREATE POLICY client_memory_agency_read ON public.client_memory FOR SELECT TO authenticated
USING (
    EXISTS (
        SELECT 1 FROM public.clients AS c
        WHERE c.id = client_memory.client_id
          AND c.agency_id IN (SELECT public.get_user_agency_ids())
    )
);
