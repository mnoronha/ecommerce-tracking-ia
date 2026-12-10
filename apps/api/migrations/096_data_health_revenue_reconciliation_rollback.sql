-- ============================================================================
-- Rollback Script for Migration 096 — Restore Archived Rows & Drop 096 Schema
-- ============================================================================
-- 1. Restores the 813 archived LK phantom orders, 1,042 order_items, and 823
--    webhook_deliveries.result_order_id links from `archive` back into `public`.
-- 2. Restores the 2 archived orphan `core_data_sources` rows and removes the
--    2 newly inserted active Meta rows (if present).
-- 3. Drops `public.core_daily_reconciliation`, added columns on
--    `public.core_data_sources` and `public.orders`, and the 4 `archive.*_096`
--    snapshot tables.
-- ============================================================================

BEGIN;

-- 1. Restore archived LK orders, order_items, and webhook_deliveries links
DO $$
BEGIN
  IF to_regclass('archive.lk_phantom_orders_096') IS NOT NULL THEN
    INSERT INTO public.orders
    SELECT (jsonb_populate_record(NULL::public.orders, to_jsonb(a) - 'archived_at')).*
    FROM archive.lk_phantom_orders_096 a
    ON CONFLICT (id) DO NOTHING;
  END IF;

  IF to_regclass('archive.lk_phantom_order_items_096') IS NOT NULL THEN
    INSERT INTO public.order_items
    SELECT (jsonb_populate_record(NULL::public.order_items, to_jsonb(a) - 'archived_at')).*
    FROM archive.lk_phantom_order_items_096 a
    ON CONFLICT (id) DO NOTHING;
  END IF;

  IF to_regclass('archive.lk_phantom_webhook_links_096') IS NOT NULL THEN
    UPDATE public.webhook_deliveries wd
    SET result_order_id = l.old_result_order_id
    FROM archive.lk_phantom_webhook_links_096 l
    WHERE wd.id = l.webhook_delivery_id
      AND wd.result_order_id IS NULL;
  END IF;

  -- 2. Restore archived orphan core_data_sources rows
  IF to_regclass('archive.core_data_sources_orphans_096') IS NOT NULL THEN
    DELETE FROM public.core_data_sources
    WHERE (client_id = 'clinica-tarcio-caetano' AND source_key = 'meta_ads:act_595614879590864')
       OR (client_id = 'spiti-auction'          AND source_key = 'meta_ads:act_840850359949971');

    INSERT INTO public.core_data_sources
    SELECT (jsonb_populate_record(NULL::public.core_data_sources, to_jsonb(a) - 'archived_at')).*
    FROM archive.core_data_sources_orphans_096 a
    ON CONFLICT (id) DO NOTHING;
  END IF;
END $$;

-- 3. Drop archive snapshot tables created by 096
DROP TABLE IF EXISTS
  archive.lk_phantom_webhook_links_096,
  archive.lk_phantom_order_items_096,
  archive.lk_phantom_orders_096,
  archive.core_data_sources_orphans_096;

-- 4. Drop `public.core_daily_reconciliation`
DROP TABLE IF EXISTS public.core_daily_reconciliation;

-- 5. Drop Data Health columns & constraints from `public.core_data_sources`
ALTER TABLE public.core_data_sources
  DROP CONSTRAINT IF EXISTS core_data_sources_health_state_check,
  DROP CONSTRAINT IF EXISTS core_data_sources_sla_hours_check,
  DROP CONSTRAINT IF EXISTS core_data_sources_completeness_30d_check,
  DROP CONSTRAINT IF EXISTS core_data_sources_missing_days_30d_check,
  DROP COLUMN IF EXISTS health_state,
  DROP COLUMN IF EXISTS sla_hours,
  DROP COLUMN IF EXISTS completeness_30d,
  DROP COLUMN IF EXISTS missing_days_30d;

-- 6. Drop revenue breakdown columns from `public.orders`
ALTER TABLE public.orders
  DROP COLUMN IF EXISTS subtotal_price,
  DROP COLUMN IF EXISTS total_discounts,
  DROP COLUMN IF EXISTS total_shipping,
  DROP COLUMN IF EXISTS total_tax,
  DROP COLUMN IF EXISTS current_subtotal_price,
  DROP COLUMN IF EXISTS current_total_price;

COMMIT;
