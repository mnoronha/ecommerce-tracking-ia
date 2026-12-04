-- Migration 092 — CLIENT_SAFE Meeting Minutes & Canonical Client Learnings (Entrega 3)
--
-- Additive and backwards-compatible:
--   1. Extends `core_meeting_summaries` with explicit CLIENT_SAFE vs INTERNAL_ONLY
--      fields (`client_summary`, `internal_risks`, `internal_agency_notes`) plus
--      human approval & idempotent email delivery audit columns.
--   2. Creates `core_client_learnings` for structured per-client institutional
--      learnings (manual, post-meeting, post-weekly/monthly report).
--
-- Safe to re-run (IF NOT EXISTS guards throughout).

BEGIN;

-- ── 1. Extend core_meeting_summaries ──────────────────────────────────────────

ALTER TABLE public.core_meeting_summaries
  ADD COLUMN IF NOT EXISTS client_summary            TEXT,
  ADD COLUMN IF NOT EXISTS internal_risks            JSONB NOT NULL DEFAULT '[]'::jsonb,
  ADD COLUMN IF NOT EXISTS internal_agency_notes     JSONB NOT NULL DEFAULT '[]'::jsonb,
  ADD COLUMN IF NOT EXISTS minutes_status            TEXT  NOT NULL DEFAULT 'DRAFT'
    CHECK (minutes_status IN ('DRAFT', 'APPROVED', 'SENT', 'SEND_FAILED')),
  ADD COLUMN IF NOT EXISTS approved_by               TEXT,
  ADD COLUMN IF NOT EXISTS approved_at               TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS sent_at                   TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS sent_to                   JSONB NOT NULL DEFAULT '[]'::jsonb,
  ADD COLUMN IF NOT EXISTS delivery_idempotency_key  TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS core_meeting_summaries_delivery_idem_idx
  ON public.core_meeting_summaries (delivery_idempotency_key)
  WHERE delivery_idempotency_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS core_meeting_summaries_minutes_status_idx
  ON public.core_meeting_summaries (meeting_id, minutes_status);

COMMENT ON COLUMN public.core_meeting_summaries.client_summary IS
  'CLIENT_SAFE consultative executive summary approved for client-facing minutes.';
COMMENT ON COLUMN public.core_meeting_summaries.internal_risks IS
  'INTERNAL_ONLY agency risks (objections, relationship signals, technical blockers). Never rendered externally.';
COMMENT ON COLUMN public.core_meeting_summaries.internal_agency_notes IS
  'INTERNAL_ONLY agency notes. Strictly blocked from client emails and client_viewer access.';
COMMENT ON COLUMN public.core_meeting_summaries.sent_to IS
  'Delivery audit metadata per recipient (masked email + sha256 hash + provider_message_id + status).';

-- ── 2. Canonical Client Learnings Repository ──────────────────────────────────

CREATE TABLE IF NOT EXISTS public.core_client_learnings (
  id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
  client_id       TEXT        NOT NULL REFERENCES public.clients(client_id) ON DELETE RESTRICT,
  title           TEXT        NOT NULL,
  insight         TEXT        NOT NULL,
  category        TEXT        NOT NULL DEFAULT 'geral'
    CHECK (category IN ('meta', 'google', 'cro', 'site', 'criativos', 'publico', 'oferta', 'operacao', 'geral')),
  source_type     TEXT        NOT NULL DEFAULT 'manual'
    CHECK (source_type IN ('manual', 'meeting', 'weekly_report', 'monthly_report', 'outcome', 'learning_candidate')),
  source_id       TEXT,
  evidence        TEXT,
  actionable_rule TEXT,
  confidence      TEXT        NOT NULL DEFAULT 'MEDIUM'
    CHECK (confidence IN ('HIGH', 'MEDIUM', 'LOW')),
  status          TEXT        NOT NULL DEFAULT 'ACTIVE'
    CHECK (status IN ('ACTIVE', 'ARCHIVED')),
  created_by      TEXT        NOT NULL DEFAULT 'agency_admin',
  fingerprint     TEXT,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS core_client_learnings_client_created_idx
  ON public.core_client_learnings (client_id, created_at DESC)
  WHERE status = 'ACTIVE';

CREATE INDEX IF NOT EXISTS core_client_learnings_client_category_idx
  ON public.core_client_learnings (client_id, category)
  WHERE status = 'ACTIVE';

CREATE UNIQUE INDEX IF NOT EXISTS core_client_learnings_fingerprint_dedup_idx
  ON public.core_client_learnings (client_id, fingerprint)
  WHERE fingerprint IS NOT NULL;

ALTER TABLE public.core_client_learnings ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.core_client_learnings FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.core_client_learnings TO service_role;

COMMENT ON TABLE public.core_client_learnings IS
  'Canonical per-client institutional learnings (manual, post-meeting, post-report). Exported to Obsidian.';

COMMIT;
