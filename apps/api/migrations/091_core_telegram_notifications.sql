-- Migration 091: Unified Telegram Outbox with 24h Deduplication, Fail-Fast 4xx & Morning Briefing
--
-- Purely additive and backwards-compatible with existing `core_notification_deliveries`.
-- Supports the 2 active Telegram notification categories:
--   - CRITICAL_IMMEDIATE: real critical alerts with 24h dedupe_key, quiet hours (22:00-07:59 BRT
--     except ACCOUNT_BALANCE_EXHAUSTED), and alerts.silenced_until enforcement.
--   - MORNING_BRIEFING: single daily 08:00 BRT (11:00 UTC) consolidated portfolio briefing
--     with dedupe_key = 'morning_briefing:YYYY-MM-DD'.
--
-- Retry & circuit-breaker invariants:
--   - Permanent HTTP 4xx errors (400/401/403, e.g. group_upgraded_to_supergroup,
--     chat_not_found, bot_blocked, invalid_token) fail fast as `failed_permanent` on attempt 1.
--   - Transient errors (429, 5xx, network_error) retry up to `max_attempts` (default 3)
--     before transitioning to `failed_permanent`.

CREATE TABLE IF NOT EXISTS public.core_telegram_outbox (
    id                  uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    dedupe_key          text        NOT NULL,
    category            text        NOT NULL
                                    CHECK (category IN ('CRITICAL_IMMEDIATE', 'MORNING_BRIEFING')),
    status              text        NOT NULL DEFAULT 'pending'
                                    CHECK (status IN ('pending', 'sent', 'failed_retryable', 'failed_permanent', 'suppressed')),
    client_id           text,
    alert_id            uuid,
    alert_type          text,
    severity            text,
    message_text        text,
    attempt_count       integer     NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    max_attempts        integer     NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
    last_http_status    integer,
    last_error          text,
    provider_message_id text,
    provider_response   jsonb,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    sent_at             timestamptz
);

-- At most one active/completed/permanently-failed outbox record per dedupe_key.
CREATE UNIQUE INDEX IF NOT EXISTS uq_core_telegram_outbox_dedupe_active
    ON public.core_telegram_outbox (dedupe_key)
    WHERE status IN ('pending', 'sent', 'failed_permanent');

-- Fast lookup for recent successful deliveries (24h window & morning briefing audit).
CREATE INDEX IF NOT EXISTS idx_core_telegram_outbox_category_sent
    ON public.core_telegram_outbox (category, sent_at DESC)
    WHERE status = 'sent';

-- Fast lookup for client-scoped delivery history and retryable rows.
CREATE INDEX IF NOT EXISTS idx_core_telegram_outbox_client_created
    ON public.core_telegram_outbox (client_id, created_at DESC)
    WHERE client_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_core_telegram_outbox_dedupe_created
    ON public.core_telegram_outbox (dedupe_key, created_at DESC);

ALTER TABLE public.core_telegram_outbox ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.core_telegram_outbox FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON public.core_telegram_outbox TO service_role;
