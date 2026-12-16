-- 108: Opportunity Results (14d/30d before x after measurement) and
-- lightweight Opportunity Events lifecycle tied to internal_action_queue / grouped_task_executions.
-- Note: Replaces the PRD v2 standalone `opportunities` / `opportunity_rules_config` tables
-- while keeping the exact `opportunity_events` and `opportunity_results` contracts.

CREATE TABLE IF NOT EXISTS public.opportunity_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    action_key text NOT NULL,
    group_key text,
    from_state text,
    to_state text NOT NULL CHECK (
        to_state IN (
            'OPEN',
            'APPROVED',
            'DISMISSED',
            'SUPPRESSED',
            'IN_PROGRESS',
            'DONE',
            'MEASURED',
            'RESOLVED',
            'REGRESSED'
        )
    ),
    actor text,
    reason text,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_opportunity_events_client_action
    ON public.opportunity_events (client_id, action_key, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_opportunity_events_client_created
    ON public.opportunity_events (client_id, created_at DESC);

ALTER TABLE public.opportunity_events ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.opportunity_events FROM anon, public;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public'
          AND tablename = 'opportunity_events'
          AND policyname = 'service_role_all_opportunity_events'
    ) THEN
        CREATE POLICY service_role_all_opportunity_events
            ON public.opportunity_events FOR ALL TO service_role USING (true) WITH CHECK (true);
    END IF;
END $$;


CREATE TABLE IF NOT EXISTS public.opportunity_results (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    execution_id uuid REFERENCES public.grouped_task_executions(id) ON DELETE CASCADE,
    group_key text NOT NULL,
    action_key text,
    window_days integer NOT NULL CHECK (window_days IN (14, 30)),
    baseline_start date NOT NULL,
    baseline_end date NOT NULL,
    after_start date NOT NULL,
    after_end date NOT NULL,
    status text NOT NULL DEFAULT 'PENDING' CHECK (
        status IN ('PENDING', 'MEASURED', 'INSUFFICIENT_DATA')
    ),
    metric_type text NOT NULL,
    before_metrics jsonb NOT NULL DEFAULT '{}'::jsonb,
    after_metrics jsonb NOT NULL DEFAULT '{}'::jsonb,
    delta_value_brl numeric(14,2),
    method text NOT NULL,
    commercial_calendar_overlap boolean NOT NULL DEFAULT false,
    commercial_events jsonb NOT NULL DEFAULT '[]'::jsonb,
    measured_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (client_id, group_key, after_start, window_days)
);

CREATE INDEX IF NOT EXISTS idx_opportunity_results_client_measured
    ON public.opportunity_results (client_id, measured_at DESC);

CREATE INDEX IF NOT EXISTS idx_opportunity_results_pending
    ON public.opportunity_results (status, after_end)
    WHERE status = 'PENDING';

ALTER TABLE public.opportunity_results ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.opportunity_results FROM anon, public;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public'
          AND tablename = 'opportunity_results'
          AND policyname = 'service_role_all_opportunity_results'
    ) THEN
        CREATE POLICY service_role_all_opportunity_results
            ON public.opportunity_results FOR ALL TO service_role USING (true) WITH CHECK (true);
    END IF;
END $$;
