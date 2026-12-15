CREATE TABLE public.internal_action_queue (
    client_id uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    action_key text NOT NULL,
    subject_type text NOT NULL CHECK (subject_type IN ('shopify_product', 'presence_finding')),
    subject_id text NOT NULL,
    state text NOT NULL DEFAULT 'PENDING_REVIEW' CHECK (state IN ('PENDING_REVIEW', 'APPROVED', 'DISMISSED', 'DONE')),
    evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, action_key)
);

CREATE TABLE public.client_weekly_value_settings (
    client_id uuid PRIMARY KEY REFERENCES public.clients(id) ON DELETE CASCADE,
    enabled boolean NOT NULL DEFAULT false
);

CREATE TABLE public.weekly_value_inputs (
    client_id uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    period_start date NOT NULL,
    period_end date NOT NULL CHECK (period_end >= period_start),
    block jsonb NOT NULL CHECK (jsonb_typeof(block) = 'object'),
    PRIMARY KEY (client_id, period_start, period_end)
);

ALTER TABLE public.internal_action_queue ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.client_weekly_value_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.weekly_value_inputs ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.internal_action_queue, public.client_weekly_value_settings, public.weekly_value_inputs
    FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON public.internal_action_queue, public.client_weekly_value_settings, public.weekly_value_inputs
    TO service_role;
