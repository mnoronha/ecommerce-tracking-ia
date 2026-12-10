-- ============================================================================
-- Transactional Apply & Validation Script for Migration 096 (Supabase SQL Editor)
-- ============================================================================
-- COMO RODAR NO SUPABASE SQL EDITOR:
--   Passo 1 (Ensaio): rode o arquivo como está. A última linha ativa é ROLLBACK;
--     Resultado esperado: "Success. No rows returned" SEM nenhum erro.
--     Qualquer falha de validação aparece como ERROR com FAIL(...) ou
--     ABORT 096, e nada é gravado.
--   Passo 2 (Aplicar — SOMENTE após autorização escrita): comente ROLLBACK;
--     (-- ROLLBACK;), descomente COMMIT; e rode UMA única vez.
-- ============================================================================

BEGIN;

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

  INSERT INTO archive.lk_phantom_orders_096
  SELECT o.*, now()
  FROM public.orders o
  WHERE o.client_id = v_lk_id
    AND o.financial_status IS NULL
    AND COALESCE(o.total_price, 0) = 0
  ON CONFLICT (id) DO NOTHING;

  INSERT INTO archive.lk_phantom_order_items_096
  SELECT oi.*, now()
  FROM public.order_items oi
  WHERE oi.order_id IN (SELECT id FROM archive.lk_phantom_orders_096)
  ON CONFLICT (id) DO NOTHING;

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

  INSERT INTO archive.core_data_sources_orphans_096
  SELECT cds.*, now()
  FROM public.core_data_sources cds
  WHERE (cds.client_id = 'clinica-tarcio-caetano' AND cds.source_key = 'meta_ads:act_1595614879590864')
     OR (cds.client_id = 'spiti-auction'          AND cds.source_key = 'meta_ads:act_10200407851771734')
  ON CONFLICT (id) DO NOTHING;

  DELETE FROM public.core_data_sources
  WHERE id IN (SELECT id FROM archive.core_data_sources_orphans_096);

  INSERT INTO public.core_data_sources (client_id, source_key, source_system, semantic_domain, source_state)
  VALUES
    ('clinica-tarcio-caetano', 'meta_ads:act_595614879590864', 'meta_ads', 'ADS', 'MISSING'),
    ('spiti-auction',          'meta_ads:act_840850359949971', 'meta_ads', 'ADS', 'MISSING')
  ON CONFLICT (client_id, source_key) DO NOTHING;
END $$;

REVOKE ALL ON ALL TABLES IN SCHEMA archive FROM PUBLIC, anon, authenticated;

-- ============================================================================
-- VALIDATION BLOCKS — ANY FAILURE RAISES EXCEPTION & ABORTS THE TRANSACTION
-- ============================================================================

DO $$
DECLARE
  v_lk_uid         uuid;
  v_lk_email       text;
  v_ag_uid         uuid;
  v_ag_email       text;
  v_lk_id          uuid := '3e20e8b9-c1b5-449f-bc5c-eb0a00704387';
  v_dipua_id       uuid := '84585b15-acdf-4d07-91b8-e5ae51d22ff5';
  v_lk_pixel       text;
  v_cnt            bigint;
  v_denied         boolean;
  v_dup_blocked    boolean;
  v_arch_tbl       text;
  v_arch_tables    text[] := ARRAY[
    'lk_phantom_orders_096',
    'lk_phantom_order_items_096',
    'lk_phantom_webhook_links_096',
    'core_data_sources_orphans_096'
  ];
BEGIN
  SELECT pixel_id INTO v_lk_pixel FROM public.clients WHERE id = v_lk_id;
  IF v_lk_pixel IS NULL THEN
    RAISE EXCEPTION 'VALIDATION_SETUP_ERROR: pixel_id not found for LK';
  END IF;

  SELECT u.id, u.email INTO v_lk_uid, v_lk_email
  FROM public.client_users cu
  JOIN auth.users u ON lower(u.email) = lower(cu.email)
  WHERE cu.pixel_id = v_lk_pixel
    AND NOT EXISTS (SELECT 1 FROM public.agency_members am WHERE am.user_id = u.id)
  LIMIT 1;
  IF v_lk_uid IS NULL THEN
    RAISE EXCEPTION 'VALIDATION_SETUP_ERROR: No non-agency LK portal user found';
  END IF;

  SELECT u.id, u.email INTO v_ag_uid, v_ag_email
  FROM public.agency_members am
  JOIN auth.users u ON u.id = am.user_id
  WHERE am.role = 'owner'
  LIMIT 1;
  IF v_ag_uid IS NULL THEN
    RAISE EXCEPTION 'VALIDATION_SETUP_ERROR: No agency owner found';
  END IF;

  -- (a) Verify new columns on orders (6) and core_data_sources (4)
  SELECT count(*) INTO v_cnt
  FROM information_schema.columns
  WHERE table_schema = 'public'
    AND table_name = 'orders'
    AND column_name IN (
      'subtotal_price', 'total_discounts', 'total_shipping',
      'total_tax', 'current_subtotal_price', 'current_total_price'
    );
  IF v_cnt <> 6 THEN
    RAISE EXCEPTION 'FAIL(a): expected 6 new columns on public.orders, found %', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt
  FROM information_schema.columns
  WHERE table_schema = 'public'
    AND table_name = 'core_data_sources'
    AND column_name IN ('health_state', 'sla_hours', 'completeness_30d', 'missing_days_30d');
  IF v_cnt <> 4 THEN
    RAISE EXCEPTION 'FAIL(a): expected 4 new columns on public.core_data_sources, found %', v_cnt;
  END IF;

  -- (b) Verify exact archival counts and clean production tables
  SELECT count(*) INTO v_cnt FROM archive.lk_phantom_orders_096;
  IF v_cnt <> 813 THEN
    RAISE EXCEPTION 'FAIL(b): expected 813 rows in archive.lk_phantom_orders_096, found %', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt FROM archive.lk_phantom_order_items_096;
  IF v_cnt <> 1042 THEN
    RAISE EXCEPTION 'FAIL(b): expected 1042 rows in archive.lk_phantom_order_items_096, found %', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt FROM archive.lk_phantom_webhook_links_096;
  IF v_cnt <> 823 THEN
    RAISE EXCEPTION 'FAIL(b): expected 823 rows in archive.lk_phantom_webhook_links_096, found %', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt FROM archive.core_data_sources_orphans_096;
  IF v_cnt <> 2 THEN
    RAISE EXCEPTION 'FAIL(b): expected 2 rows in archive.core_data_sources_orphans_096, found %', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt
  FROM public.orders
  WHERE client_id = v_lk_id
    AND financial_status IS NULL
    AND COALESCE(total_price, 0) = 0;
  IF v_cnt <> 0 THEN
    RAISE EXCEPTION 'FAIL(b): % LK phantom orders still remain in public.orders', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt
  FROM public.core_data_sources
  WHERE (client_id = 'clinica-tarcio-caetano' AND source_key = 'meta_ads:act_595614879590864')
     OR (client_id = 'spiti-auction'          AND source_key = 'meta_ads:act_840850359949971');
  IF v_cnt <> 2 THEN
    RAISE EXCEPTION 'FAIL(b): expected 2 active Meta core_data_sources rows, found %', v_cnt;
  END IF;

  -- (c) Verify zero grants for anon/authenticated on archive schema & tables, and
  --     zero anon grants + SELECT-only authenticated on public.core_daily_reconciliation
  IF has_schema_privilege('anon', 'archive', 'USAGE')
     OR has_schema_privilege('authenticated', 'archive', 'USAGE') THEN
    RAISE EXCEPTION 'FAIL(c): anon or authenticated has USAGE on archive schema';
  END IF;

  SELECT count(*) INTO v_cnt
  FROM information_schema.role_table_grants
  WHERE table_schema = 'archive'
    AND grantee IN ('anon', 'authenticated');
  IF v_cnt <> 0 THEN
    RAISE EXCEPTION 'FAIL(c): anon/authenticated holds % grants on archive tables', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt
  FROM information_schema.role_table_grants
  WHERE table_schema = 'public'
    AND table_name = 'core_daily_reconciliation'
    AND grantee = 'anon';
  IF v_cnt <> 0 THEN
    RAISE EXCEPTION 'FAIL(c): anon holds % grants on core_daily_reconciliation', v_cnt;
  END IF;

  SELECT count(*) INTO v_cnt
  FROM information_schema.role_table_grants
  WHERE table_schema = 'public'
    AND table_name = 'core_daily_reconciliation'
    AND grantee = 'authenticated'
    AND privilege_type <> 'SELECT';
  IF v_cnt <> 0 THEN
    RAISE EXCEPTION 'FAIL(c): authenticated holds % non-SELECT grants on core_daily_reconciliation', v_cnt;
  END IF;

  -- (d) ROLE anon: insufficient_privilege (42501) on core_daily_reconciliation and all archive.*_096
  SET LOCAL ROLE anon;
  v_denied := false;
  BEGIN
    SELECT count(*) INTO v_cnt FROM public.core_daily_reconciliation;
  EXCEPTION WHEN insufficient_privilege THEN
    v_denied := true;
  END;
  IF NOT v_denied THEN
    RAISE EXCEPTION 'FAIL(d): anon was NOT denied 42501 on public.core_daily_reconciliation';
  END IF;

  FOREACH v_arch_tbl IN ARRAY v_arch_tables
  LOOP
    v_denied := false;
    BEGIN
      EXECUTE format('SELECT count(*) FROM archive.%I', v_arch_tbl) INTO v_cnt;
    EXCEPTION WHEN insufficient_privilege THEN
      v_denied := true;
    END;
    IF NOT v_denied THEN
      RAISE EXCEPTION 'FAIL(d): anon was NOT denied 42501 on archive.%', v_arch_tbl;
    END IF;
  END LOOP;
  RESET ROLE;

  -- (e) Functional + RLS + UNIQUE check inside auto-rolled-back SAVEPOINT
  BEGIN
    INSERT INTO public.core_daily_reconciliation (
      client_id, date, channel_scope, revenue_metric_version,
      orders_count, net_merchandise_revenue_v2, legacy_revenue_v1,
      ad_spend_total, mer_v2, mer_v1, reconciliation_status
    )
    VALUES
      (v_lk_id,    DATE '2026-12-09', 'online', 'v2', 12, 5400.00, 5800.00, 1200.00, 4.5000, 4.8333, 'OK'),
      (v_dipua_id, DATE '2026-12-09', 'online', 'v2',  5, 2100.00, 2250.00,  500.00, 4.2000, 4.5000, 'OK');

    -- Duplicate (client_id, date, channel_scope) must raise unique_violation
    v_dup_blocked := false;
    BEGIN
      INSERT INTO public.core_daily_reconciliation (client_id, date, channel_scope)
      VALUES (v_lk_id, DATE '2026-12-09', 'online');
    EXCEPTION WHEN unique_violation THEN
      v_dup_blocked := true;
    END;
    IF NOT v_dup_blocked THEN
      RAISE EXCEPTION 'FAIL(e): duplicate (client_id, date, channel_scope) was NOT blocked';
    END IF;

    -- LK portal user: sees ONLY own row (1), cannot write
    PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_lk_uid::text, 'email', v_lk_email, 'role', 'authenticated')::text, true);
    PERFORM set_config('request.jwt.claim.sub', v_lk_uid::text, true);
    PERFORM set_config('request.jwt.claim.email', v_lk_email, true);
    PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
    SET LOCAL ROLE authenticated;

    SELECT count(*) INTO v_cnt FROM public.core_daily_reconciliation;
    IF v_cnt <> 1 THEN
      RAISE EXCEPTION 'FAIL(e): LK portal user saw % reconciliation rows (expected 1)', v_cnt;
    END IF;

    v_denied := false;
    BEGIN
      INSERT INTO public.core_daily_reconciliation (client_id, date, channel_scope)
      VALUES (v_lk_id, DATE '2026-12-08', 'online');
    EXCEPTION WHEN insufficient_privilege THEN
      v_denied := true;
    END;
    IF NOT v_denied THEN
      RAISE EXCEPTION 'FAIL(e): LK portal user inserted into core_daily_reconciliation';
    END IF;

    -- Agency owner: sees both rows (2)
    RESET ROLE;
    PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_ag_uid::text, 'email', v_ag_email, 'role', 'authenticated')::text, true);
    PERFORM set_config('request.jwt.claim.sub', v_ag_uid::text, true);
    PERFORM set_config('request.jwt.claim.email', v_ag_email, true);
    PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
    SET LOCAL ROLE authenticated;

    SELECT count(*) INTO v_cnt FROM public.core_daily_reconciliation;
    IF v_cnt <> 2 THEN
      RAISE EXCEPTION 'FAIL(e): Agency owner saw % reconciliation rows (expected 2)', v_cnt;
    END IF;

    RESET ROLE;

    RAISE EXCEPTION USING ERRCODE = 'P0096', MESSAGE = '__096_PROBE_CLEANUP__';
  EXCEPTION WHEN SQLSTATE 'P0096' THEN
    NULL;
  END;

  RAISE NOTICE 'ALL 096 VALIDATIONS PASSED (813 LK phantoms + 1042 items + 823 webhook links + 2 orphan sources archived; core_daily_reconciliation & RLS verified).';
END $$;

-- ============================================================================
-- PASSO 1 (ensaio): deixe como está. ROLLBACK desfaz tudo.
-- PASSO 2 (aplicar): coloque -- na frente de ROLLBACK; e tire o -- de COMMIT;
-- ============================================================================
ROLLBACK;
-- COMMIT;
