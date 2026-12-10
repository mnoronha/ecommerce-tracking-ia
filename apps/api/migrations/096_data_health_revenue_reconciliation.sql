-- ============================================================================
-- Migration 096 — Data Health, Net Merchandise Revenue (v2) & Daily
--                 Reconciliation + Safe Archival of LK Phantom Orders
-- ============================================================================
-- Scope:
--   1. Add 6 nullable revenue breakdown columns to `public.orders` (instant
--      metadata-only DDL, 100% backwards-compatible).
--   2. Add 4 nullable Data Health columns + CHECK constraints to
--      `public.core_data_sources`.
--   3. Create `public.core_daily_reconciliation` (versioned v1 vs v2 revenue,
--      MER by channel scope, and daily tracking reconciliation) with RLS
--      enabled, zero `anon` grants, and `authenticated` read-only `SELECT`.
--   4. Safely archive (NEVER permanently DELETE) the 813 LK Sneakers phantom
--      orders created historically by `fulfillments/create` (plus their 1,042
--      phantom `order_items` and 823 `webhook_deliveries.result_order_id`
--      links), and archive the 2 orphan `core_data_sources` rows for
--      `clinica-tarcio-caetano` and `spiti-auction` into private schema
--      `archive` (zero grants for PUBLIC/anon/authenticated), aligning the 2
--      active Meta Ads `source_key` rows.
--
-- Estimated 12-month volume (6–10 clients, 1–3 channel scopes/day):
--   - core_daily_reconciliation: ~4,000–7,000 rows/yr (< 3 MB) | Retention: 24 months
--
-- Transactional dry-run: 096_data_health_revenue_reconciliation_apply_transactional.sql.
-- Rollback script:       096_data_health_revenue_reconciliation_rollback.sql.
-- ============================================================================

-- 1. Add nullable revenue breakdown columns to `public.orders`
ALTER TABLE public.orders
  ADD COLUMN IF NOT EXISTS subtotal_price         numeric(12,2),
  ADD COLUMN IF NOT EXISTS total_discounts        numeric(12,2),
  ADD COLUMN IF NOT EXISTS total_shipping         numeric(12,2),
  ADD COLUMN IF NOT EXISTS total_tax              numeric(12,2),
  ADD COLUMN IF NOT EXISTS current_subtotal_price numeric(12,2),
  ADD COLUMN IF NOT EXISTS current_total_price    numeric(12,2);

-- 2. Add Data Health columns + CHECK constraints to `public.core_data_sources`
ALTER TABLE public.core_data_sources
  ADD COLUMN IF NOT EXISTS health_state     text,
  ADD COLUMN IF NOT EXISTS sla_hours        int,
  ADD COLUMN IF NOT EXISTS completeness_30d numeric(5,4),
  ADD COLUMN IF NOT EXISTS missing_days_30d int;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'core_data_sources_health_state_check'
  ) THEN
    ALTER TABLE public.core_data_sources
      ADD CONSTRAINT core_data_sources_health_state_check
      CHECK (
        health_state IS NULL
        OR health_state IN ('HEALTHY', 'DELAYED', 'PARTIAL', 'FAILED', 'UNCONFIGURED', 'NOT_APPLICABLE')
      );
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'core_data_sources_sla_hours_check'
  ) THEN
    ALTER TABLE public.core_data_sources
      ADD CONSTRAINT core_data_sources_sla_hours_check
      CHECK (sla_hours IS NULL OR sla_hours > 0);
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'core_data_sources_completeness_30d_check'
  ) THEN
    ALTER TABLE public.core_data_sources
      ADD CONSTRAINT core_data_sources_completeness_30d_check
      CHECK (completeness_30d IS NULL OR (completeness_30d >= 0 AND completeness_30d <= 1));
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'core_data_sources_missing_days_30d_check'
  ) THEN
    ALTER TABLE public.core_data_sources
      ADD CONSTRAINT core_data_sources_missing_days_30d_check
      CHECK (missing_days_30d IS NULL OR missing_days_30d >= 0);
  END IF;
END $$;

-- 3. Create `public.core_daily_reconciliation`
CREATE TABLE IF NOT EXISTS public.core_daily_reconciliation (
  id                         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  client_id                  uuid NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
  date                       date NOT NULL,
  channel_scope              text NOT NULL DEFAULT 'online'
                             CHECK (channel_scope IN ('online', 'pos', 'all')),
  revenue_metric_version     text NOT NULL DEFAULT 'v2'
                             CHECK (revenue_metric_version IN ('v1', 'v2')),
  orders_count               int NOT NULL DEFAULT 0 CHECK (orders_count >= 0),
  cancelled_orders_count     int NOT NULL DEFAULT 0 CHECK (cancelled_orders_count >= 0),
  gross_sales                numeric(14,2),
  discounts_total            numeric(14,2),
  refunds_total              numeric(14,2),
  shipping_total             numeric(14,2),
  tax_total                  numeric(14,2),
  net_merchandise_revenue_v2 numeric(14,2),
  legacy_revenue_v1          numeric(14,2),
  ad_spend_total             numeric(14,2),
  ad_spend_google            numeric(14,2),
  ad_spend_meta              numeric(14,2),
  mer_v2                     numeric(10,4),
  mer_v1                     numeric(10,4),
  ga4_purchases              int,
  ga4_revenue                numeric(14,2),
  google_ads_conversions     numeric(12,2),
  google_ads_conv_value      numeric(14,2),
  meta_purchases             numeric(12,2),
  meta_conv_value            numeric(14,2),
  pixel_purchase_events      int,
  ga4_dispatch_sent          int,
  ga4_dispatch_failed        int,
  webhooks_received          int,
  webhooks_rejected          int,
  tracking_capture_rate      numeric(6,4),
  reconciliation_status      text NOT NULL DEFAULT 'UNKNOWN'
                             CHECK (reconciliation_status IN ('OK', 'WARN', 'CRITICAL', 'UNKNOWN', 'NOT_APPLICABLE')),
  notes                      jsonb NOT NULL DEFAULT '{}'::jsonb,
  computed_at                timestamptz NOT NULL DEFAULT now(),
  created_at                 timestamptz NOT NULL DEFAULT now(),
  updated_at                 timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT core_daily_reconciliation_client_date_scope_uniq
    UNIQUE (client_id, date, channel_scope)
);

CREATE INDEX IF NOT EXISTS idx_core_daily_reconciliation_client_date_desc
  ON public.core_daily_reconciliation (client_id, date DESC);

ALTER TABLE public.core_daily_reconciliation ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.core_daily_reconciliation
  FROM PUBLIC, anon, authenticated;

GRANT SELECT ON TABLE public.core_daily_reconciliation
  TO authenticated;

DROP POLICY IF EXISTS core_daily_reconciliation_tenant_select
  ON public.core_daily_reconciliation;

CREATE POLICY core_daily_reconciliation_tenant_select
  ON public.core_daily_reconciliation
  FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1
      FROM public.agency_members am
      WHERE am.user_id = (SELECT auth.uid())
    )
    OR client_id IN (SELECT public.get_user_client_ids())
  );

-- 4. Archive LK Sneakers phantom orders + orphan core_data_sources rows
--    into private schema `archive` (zero grants for PUBLIC/anon/authenticated).
CREATE SCHEMA IF NOT EXISTS archive;
REVOKE ALL ON SCHEMA archive FROM PUBLIC, anon, authenticated;

CREATE TABLE IF NOT EXISTS archive.lk_phantom_orders_096 (
  LIKE public.orders INCLUDING DEFAULTS
);
ALTER TABLE archive.lk_phantom_orders_096
  ADD COLUMN IF NOT EXISTS archived_at timestamptz NOT NULL DEFAULT now();

CREATE TABLE IF NOT EXISTS archive.lk_phantom_order_items_096 (
  LIKE public.order_items INCLUDING DEFAULTS
);
ALTER TABLE archive.lk_phantom_order_items_096
  ADD COLUMN IF NOT EXISTS archived_at timestamptz NOT NULL DEFAULT now();

CREATE TABLE IF NOT EXISTS archive.lk_phantom_webhook_links_096 (
  webhook_delivery_id uuid PRIMARY KEY,
  old_result_order_id uuid NOT NULL,
  event_topic         text NOT NULL,
  archived_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS archive.core_data_sources_orphans_096 (
  LIKE public.core_data_sources INCLUDING DEFAULTS
);
ALTER TABLE archive.core_data_sources_orphans_096
  ADD COLUMN IF NOT EXISTS archived_at timestamptz NOT NULL DEFAULT now();

DO $$
DECLARE
  v_lk_id uuid := '3e20e8b9-c1b5-449f-bc5c-eb0a00704387';
  v_ref   bigint;
BEGIN
  -- Ensure primary keys on archive snapshot tables for idempotency
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'archive.lk_phantom_orders_096'::regclass AND contype = 'p'
  ) THEN
    ALTER TABLE archive.lk_phantom_orders_096 ADD PRIMARY KEY (id);
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'archive.lk_phantom_order_items_096'::regclass AND contype = 'p'
  ) THEN
    ALTER TABLE archive.lk_phantom_order_items_096 ADD PRIMARY KEY (id);
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'archive.core_data_sources_orphans_096'::regclass AND contype = 'p'
  ) THEN
    ALTER TABLE archive.core_data_sources_orphans_096 ADD PRIMARY KEY (id);
  END IF;

  -- Safety guard: refuse to archive if ANY downstream table references these phantom orders
  WITH phantoms AS (
    SELECT id, platform_order_id
    FROM public.orders
    WHERE client_id = v_lk_id
      AND financial_status IS NULL
      AND COALESCE(total_price, 0) = 0
  )
  SELECT
      (SELECT count(*) FROM public.order_attributions     WHERE order_id IN (SELECT id FROM phantoms))
    + (SELECT count(*) FROM public.refunds                WHERE order_id IN (SELECT id FROM phantoms))
    + (SELECT count(*) FROM public.tracking_order_matches
       WHERE order_uuid IN (SELECT id FROM phantoms)
          OR (client_id = v_lk_id AND order_id IN (SELECT platform_order_id FROM phantoms)))
    + (SELECT count(*) FROM public.attribution_cookies    WHERE used_in_order_id IN (SELECT id FROM phantoms))
    + (SELECT count(*) FROM public.cart_events            WHERE recovery_order_id IN (SELECT id FROM phantoms))
    + (SELECT count(*) FROM public.post_purchase_surveys  WHERE order_id IN (SELECT id FROM phantoms))
    + (SELECT count(*) FROM public.orders o
       WHERE o.id IN (SELECT id FROM phantoms)
         AND (COALESCE(o.capi_sent, false) OR COALESCE(o.google_sent, false)
              OR COALESCE(o.tiktok_sent, false) OR COALESCE(o.pinterest_sent, false)))
    + (SELECT count(*) FROM public.webhook_deliveries wd
       WHERE wd.result_order_id IN (SELECT id FROM phantoms)
         AND wd.event_topic <> 'fulfillments/create')
  INTO v_ref;

  IF v_ref <> 0 THEN
    RAISE EXCEPTION 'ABORT 096: found % non-fulfillment references or ad sends on LK phantom orders', v_ref;
  END IF;

  -- Archive phantom orders (idempotent)
  INSERT INTO archive.lk_phantom_orders_096
  SELECT o.*, now()
  FROM public.orders o
  WHERE o.client_id = v_lk_id
    AND o.financial_status IS NULL
    AND COALESCE(o.total_price, 0) = 0
  ON CONFLICT (id) DO NOTHING;

  -- Archive phantom order_items (idempotent)
  INSERT INTO archive.lk_phantom_order_items_096
  SELECT oi.*, now()
  FROM public.order_items oi
  WHERE oi.order_id IN (SELECT id FROM archive.lk_phantom_orders_096)
  ON CONFLICT (id) DO NOTHING;

  -- Save webhook_deliveries links & detach FK cleanly
  INSERT INTO archive.lk_phantom_webhook_links_096 (webhook_delivery_id, old_result_order_id, event_topic)
  SELECT wd.id, wd.result_order_id, wd.event_topic
  FROM public.webhook_deliveries wd
  WHERE wd.result_order_id IN (SELECT id FROM archive.lk_phantom_orders_096)
  ON CONFLICT (webhook_delivery_id) DO NOTHING;

  UPDATE public.webhook_deliveries
  SET result_order_id = NULL
  WHERE id IN (SELECT webhook_delivery_id FROM archive.lk_phantom_webhook_links_096);

  DELETE FROM public.order_items
  WHERE id IN (SELECT id FROM archive.lk_phantom_order_items_096);

  DELETE FROM public.orders
  WHERE id IN (SELECT id FROM archive.lk_phantom_orders_096);

  -- Archive the 2 orphan core_data_sources rows (old Meta Ad Account IDs)
  INSERT INTO archive.core_data_sources_orphans_096
  SELECT cds.*, now()
  FROM public.core_data_sources cds
  WHERE (cds.client_id = 'clinica-tarcio-caetano' AND cds.source_key = 'meta_ads:act_1595614879590864')
     OR (cds.client_id = 'spiti-auction'          AND cds.source_key = 'meta_ads:act_10200407851771734')
  ON CONFLICT (id) DO NOTHING;

  DELETE FROM public.core_data_sources
  WHERE id IN (SELECT id FROM archive.core_data_sources_orphans_096);

  -- Register the active Meta Ad Account source keys so core_pipeline updates them cleanly
  INSERT INTO public.core_data_sources (client_id, source_key, source_system, semantic_domain, source_state)
  VALUES
    ('clinica-tarcio-caetano', 'meta_ads:act_595614879590864', 'meta_ads', 'ADS', 'MISSING'),
    ('spiti-auction',          'meta_ads:act_840850359949971', 'meta_ads', 'ADS', 'MISSING')
  ON CONFLICT (client_id, source_key) DO NOTHING;
END $$;

REVOKE ALL ON ALL TABLES IN SCHEMA archive FROM PUBLIC, anon, authenticated;
