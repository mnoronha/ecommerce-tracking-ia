-- Migration 119: Annotation evaluation (D+7 / D+14 before x after vs control) + annotation_review queue type
-- Additive only. RLS enabled; no anon/authenticated access.

ALTER TABLE public.timeline_annotations
    ADD COLUMN IF NOT EXISTS annotation_type         text NOT NULL DEFAULT 'event',
    ADD COLUMN IF NOT EXISTS affected_campaign_ids   jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS affected_campaign_names jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS campaigns_confirmed     boolean NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS public.annotation_evaluations (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    annotation_id       uuid NOT NULL REFERENCES public.timeline_annotations(id) ON DELETE CASCADE,
    client_id           uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    window_days         integer NOT NULL CHECK (window_days IN (7, 14)),
    change_date         date NOT NULL,
    before_start        date NOT NULL,
    before_end          date NOT NULL,
    after_start         date NOT NULL,
    after_end           date NOT NULL,
    affected_campaigns  jsonb NOT NULL DEFAULT '[]'::jsonb,
    control_campaigns   jsonb NOT NULL DEFAULT '[]'::jsonb,
    affected_before     jsonb NOT NULL DEFAULT '{}'::jsonb,
    affected_after      jsonb NOT NULL DEFAULT '{}'::jsonb,
    control_before      jsonb NOT NULL DEFAULT '{}'::jsonb,
    control_after       jsonb NOT NULL DEFAULT '{}'::jsonb,
    delta_vs_control    jsonb NOT NULL DEFAULT '{}'::jsonb,
    verdict             text NOT NULL CHECK (verdict IN ('variação observada', 'inconclusivo')),
    verdict_note        text,
    seasonality_warning text,
    analysis_request_id uuid,
    evaluated_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_annotation_evaluations_window UNIQUE (annotation_id, window_days)
);

CREATE INDEX IF NOT EXISTS idx_annotation_evaluations_client
    ON public.annotation_evaluations (client_id, evaluated_at DESC);

ALTER TABLE public.annotation_evaluations ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.annotation_evaluations FROM anon, authenticated;
GRANT ALL ON TABLE public.annotation_evaluations TO service_role;

-- Widen analysis_requests.request_type CHECK constraint additively to include 'annotation_review'
DO $$
DECLARE
    v_conname text;
BEGIN
    SELECT conname INTO v_conname
    FROM pg_constraint
    WHERE conrelid = 'public.analysis_requests'::regclass
      AND contype = 'c'
      AND pg_get_constraintdef(oid) ILIKE '%request_type%';
    IF v_conname IS NOT NULL THEN
        EXECUTE format('ALTER TABLE public.analysis_requests DROP CONSTRAINT %I', v_conname);
    END IF;
    ALTER TABLE public.analysis_requests
        ADD CONSTRAINT analysis_requests_request_type_check CHECK (
            request_type IN (
                'high_opportunity',
                'critical_alert',
                'data_health_degraded',
                'op09_efficiency_drop',
                'annotation_review'
            )
        );
END $$;
