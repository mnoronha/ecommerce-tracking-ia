-- 107: Support Notion read-only sync into client_memory (notion_page_id, claim_status)
-- and grouped_task_executions for Command Center "Marcar como feita" tracking.

ALTER TABLE public.client_memory
    DROP CONSTRAINT IF EXISTS client_memory_source_check;

ALTER TABLE public.client_memory
    ADD CONSTRAINT client_memory_source_check
    CHECK (source IN ('team', 'dismissal', 'agency_os', 'notion'));

ALTER TABLE public.client_memory
    ADD COLUMN IF NOT EXISTS notion_page_id text;

ALTER TABLE public.client_memory
    ADD COLUMN IF NOT EXISTS claim_status text
    CHECK (claim_status IS NULL OR claim_status IN ('approved', 'blocked'));

CREATE UNIQUE INDEX IF NOT EXISTS client_memory_client_notion_page_idx
    ON public.client_memory (client_id, notion_page_id)
    WHERE notion_page_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS public.grouped_task_executions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    group_key text NOT NULL,
    completed_date date NOT NULL,
    completed_by text,
    items_count integer NOT NULL DEFAULT 0,
    item_keys jsonb NOT NULL DEFAULT '[]'::jsonb,
    notes text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (client_id, group_key, completed_date)
);

CREATE INDEX IF NOT EXISTS idx_grouped_task_executions_client
    ON public.grouped_task_executions (client_id, completed_date DESC);

ALTER TABLE public.grouped_task_executions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.grouped_task_executions FROM anon, public;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'grouped_task_executions' AND policyname = 'service_role_all_grouped_task_executions'
    ) THEN
        CREATE POLICY service_role_all_grouped_task_executions
            ON public.grouped_task_executions FOR ALL TO service_role USING (true) WITH CHECK (true);
    END IF;
END $$;
