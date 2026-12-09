-- ============================================================================
-- Transactional Apply & Validation Script for Migration 094 (Supabase SQL Editor)
-- Revisão 2 (2026-12-04): corrige constraint de *_token_health da Colab55,
-- localiza o usuário de portal da LK pelo pixel_id real, compara clientes por id
-- e só conta contratos NÃO publicados da LK na validação (b).
-- ============================================================================
-- COMO RODAR NO SUPABASE SQL EDITOR:
--   Passo 1 (Ensaio): rode o arquivo como está. A última linha ativa é ROLLBACK;
--     Resultado esperado: "Success. No rows returned" SEM nenhum erro.
--     Qualquer falha de validação aparece como ERROR com o texto FAIL(...) ou
--     VALIDATION_SETUP_ERROR, e nada é gravado.
--   Passo 2 (Aplicar): comente a linha ROLLBACK; (coloque -- na frente),
--     descomente COMMIT; e rode o arquivo inteiro UMA única vez.
-- ============================================================================

BEGIN;

-- ----------------------------------------------------------------------------
-- 1. Remove anon qual=true policies & revoke anon privileges on 6 core tables
-- ----------------------------------------------------------------------------

DROP POLICY IF EXISTS dash_clients_read          ON public.clients;
DROP POLICY IF EXISTS dash_orders_read           ON public.orders;
DROP POLICY IF EXISTS dash_tracking_events_read  ON public.tracking_events;
DROP POLICY IF EXISTS dash_tracking_read         ON public.tracking_events;
DROP POLICY IF EXISTS dash_visitors_read         ON public.visitors;
DROP POLICY IF EXISTS dash_deliveries_read       ON public.webhook_deliveries;
DROP POLICY IF EXISTS dash_insights_read         ON public.ai_insights;

REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLE
  public.clients,
  public.orders,
  public.tracking_events,
  public.visitors,
  public.webhook_deliveries,
  public.ai_insights
FROM anon;

-- ----------------------------------------------------------------------------
-- 2. Harden client_users RLS + defense-in-depth grants on agency_members & client_members
-- ----------------------------------------------------------------------------

REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLE
  public.client_users,
  public.agency_members,
  public.client_members
FROM anon;

REVOKE INSERT, UPDATE, DELETE ON TABLE public.agency_members FROM authenticated;

DROP POLICY IF EXISTS agency_full_access                 ON public.client_users;
DROP POLICY IF EXISTS agency_members_manage_client_users ON public.client_users;
DROP POLICY IF EXISTS portal_user_read_own               ON public.client_users;

CREATE POLICY agency_members_manage_client_users
  ON public.client_users
  FOR ALL
  TO authenticated
  USING (
    EXISTS (
      SELECT 1
      FROM public.agency_members am
      WHERE am.user_id = (SELECT auth.uid())
    )
  )
  WITH CHECK (
    EXISTS (
      SELECT 1
      FROM public.agency_members am
      WHERE am.user_id = (SELECT auth.uid())
    )
  );

CREATE POLICY portal_user_read_own
  ON public.client_users
  FOR SELECT
  TO authenticated
  USING (lower(email) = lower((SELECT auth.email())));

-- ----------------------------------------------------------------------------
-- 3. Harden agency_report_contracts RLS (tenant isolation + published-only for portal)
-- ----------------------------------------------------------------------------

REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLE public.agency_report_contracts FROM anon;

DROP POLICY IF EXISTS arc_authenticated_read ON public.agency_report_contracts;

CREATE POLICY arc_authenticated_read
  ON public.agency_report_contracts
  FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1
      FROM public.clients c
      WHERE c.client_id = agency_report_contracts.client_slug
        AND c.id IN (SELECT public.get_user_client_ids())
        AND (
          c.agency_id IN (SELECT public.get_user_agency_ids())
          OR upper(COALESCE(contract->>'status', contract->'report'->>'status', '')) = 'PUBLISHED'
        )
    )
  );

-- ----------------------------------------------------------------------------
-- 4. Remove public_approval_read from content_approvals
-- ----------------------------------------------------------------------------

REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLE public.content_approvals FROM anon;

DROP POLICY IF EXISTS public_approval_read ON public.content_approvals;

-- ----------------------------------------------------------------------------
-- 5. Hardening of the 13 SECURITY DEFINER functions (privileges + search_path)
-- ----------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION public.get_user_agency_ids()
 RETURNS SETOF uuid
 LANGUAGE sql
 STABLE
 SECURITY INVOKER
 SET search_path = public, pg_catalog
AS $function$
  SELECT agency_id
  FROM public.agency_members
  WHERE user_id = (SELECT auth.uid())
$function$;

REVOKE ALL ON FUNCTION public.get_user_agency_ids() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.get_user_agency_ids() TO authenticated, service_role;

CREATE OR REPLACE FUNCTION public.get_user_client_ids()
 RETURNS TABLE(id uuid)
 LANGUAGE sql
 STABLE
 SECURITY DEFINER
 SET search_path = public, pg_catalog
AS $function$
  SELECT c.id FROM public.clients c
  WHERE c.agency_id IN (SELECT public.get_user_agency_ids())
  UNION
  SELECT cm.client_id FROM public.client_members cm
  WHERE cm.user_id = (SELECT auth.uid())
  UNION
  SELECT c.id FROM public.clients c
  INNER JOIN public.client_users cu ON cu.pixel_id = c.pixel_id
  WHERE lower(cu.email) = lower((SELECT auth.email()))
$function$;

REVOKE ALL ON FUNCTION public.get_user_client_ids() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.get_user_client_ids() TO authenticated, service_role;

ALTER FUNCTION public.audit_log_capture() SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.audit_log_capture() FROM PUBLIC, anon, authenticated;

ALTER FUNCTION public.cleanup_expired_attribution() SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.cleanup_expired_attribution() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.cleanup_expired_attribution() TO service_role;

ALTER FUNCTION public.delete_ghost_orders(uuid, integer) SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.delete_ghost_orders(uuid, integer) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.delete_ghost_orders(uuid, integer) TO service_role;

ALTER FUNCTION public.find_attribution_for_order(uuid, text, text, text) SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.find_attribution_for_order(uuid, text, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.find_attribution_for_order(uuid, text, text, text) TO service_role;

ALTER FUNCTION public.h4_fixture_execute() SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.h4_fixture_execute() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.h4_fixture_execute() TO service_role;

ALTER FUNCTION public.h4_idempotency_test() SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.h4_idempotency_test() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.h4_idempotency_test() TO service_role;

ALTER FUNCTION public.live_today_stats(uuid, timestamp with time zone, timestamp with time zone) SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.live_today_stats(uuid, timestamp with time zone, timestamp with time zone) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.live_today_stats(uuid, timestamp with time zone, timestamp with time zone) TO service_role;

ALTER FUNCTION public.mark_abandoned_carts() SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.mark_abandoned_carts() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.mark_abandoned_carts() TO service_role;

ALTER FUNCTION public.new_returning_stats(uuid, timestamp with time zone, timestamp with time zone) SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.new_returning_stats(uuid, timestamp with time zone, timestamp with time zone) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.new_returning_stats(uuid, timestamp with time zone, timestamp with time zone) TO service_role;

ALTER FUNCTION public.orders_revenue_sum(uuid, timestamp with time zone, timestamp with time zone, text, text) SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.orders_revenue_sum(uuid, timestamp with time zone, timestamp with time zone, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.orders_revenue_sum(uuid, timestamp with time zone, timestamp with time zone, text, text) TO service_role;

ALTER FUNCTION public.rls_auto_enable() SET search_path = pg_catalog;
REVOKE ALL ON FUNCTION public.rls_auto_enable() FROM PUBLIC, anon, authenticated;

-- ----------------------------------------------------------------------------
-- 6. Convert GEO views from SECURITY DEFINER to SECURITY INVOKER
-- ----------------------------------------------------------------------------

ALTER VIEW public.geo_brand_overview SET (security_invoker = true);
ALTER VIEW public.geo_top_sources    SET (security_invoker = true);
REVOKE ALL ON public.geo_brand_overview, public.geo_top_sources FROM anon;

-- ----------------------------------------------------------------------------
-- 7. Clear expired/invalid residual tokens on inactive client Colab55
--    (CORRIGIDO: 'revoked' não é aceito pelas constraints *_token_health;
--     valores permitidos: healthy, expiring_soon, expired, invalid, unknown)
-- ----------------------------------------------------------------------------

UPDATE public.clients
SET meta_access_token = NULL,
    google_ads_refresh_token = NULL,
    meta_token_health = 'invalid',
    google_ads_token_health = 'invalid'
WHERE id = 'c9c57386-3bd1-477f-b9e3-eca8bf794293'
  AND is_active = false;

-- ============================================================================
-- VALIDATION BLOCKS — ANY FAILURE RAISES EXCEPTION & ABORTS THE TRANSACTION
-- ============================================================================

DO $$
DECLARE
  v_lk_uid          uuid;
  v_lk_email        text;
  v_ag_uid          uuid;
  v_ag_email        text;
  v_agency_id       uuid;
  v_dipua_id        uuid := '84585b15-acdf-4d07-91b8-e5ae51d22ff5';
  v_lk_id           uuid := '3e20e8b9-c1b5-449f-bc5c-eb0a00704387';
  v_enutri_id       uuid := 'f7731f1b-d132-4a81-ab9d-1bd37c52b8e5';
  v_lk_pixel        text;
  v_dipua_pixel     text;
  v_cnt             bigint;
  v_denied          boolean;
  v_tbl             text;
BEGIN
  -- Resolve pixel_ids reais a partir dos ids dos clientes
  SELECT pixel_id INTO v_lk_pixel    FROM public.clients WHERE id = v_lk_id;
  SELECT pixel_id INTO v_dipua_pixel FROM public.clients WHERE id = v_dipua_id;

  IF v_lk_pixel IS NULL OR v_dipua_pixel IS NULL THEN
    RAISE EXCEPTION 'VALIDATION_SETUP_ERROR: pixel_id not found for LK (%) or Dipua (%)', v_lk_pixel, v_dipua_pixel;
  END IF;

  -- Resolve real test identities (non-agency LK portal user + agency owner)
  SELECT u.id, u.email INTO v_lk_uid, v_lk_email
  FROM public.client_users cu
  JOIN auth.users u ON lower(u.email) = lower(cu.email)
  WHERE cu.pixel_id = v_lk_pixel
    AND NOT EXISTS (SELECT 1 FROM public.agency_members am WHERE am.user_id = u.id)
  LIMIT 1;

  IF v_lk_uid IS NULL THEN
    RAISE EXCEPTION 'VALIDATION_SETUP_ERROR: No non-agency LK Sneakers portal user found (pixel_id=%)', v_lk_pixel;
  END IF;

  SELECT u.id, u.email, am.agency_id INTO v_ag_uid, v_ag_email, v_agency_id
  FROM public.agency_members am
  JOIN auth.users u ON u.id = am.user_id
  WHERE am.role = 'owner'
  LIMIT 1;

  IF v_ag_uid IS NULL THEN
    RAISE EXCEPTION 'VALIDATION_SETUP_ERROR: No agency owner found in agency_members + auth.users';
  END IF;

  -- --------------------------------------------------------------------------
  -- (a) Validate ROLE anon: zero reads & zero RPC execution
  -- --------------------------------------------------------------------------
  SET LOCAL ROLE anon;

  FOREACH v_tbl IN ARRAY ARRAY[
    'clients', 'orders', 'visitors', 'tracking_events', 'webhook_deliveries',
    'ai_insights', 'client_users', 'agency_report_contracts', 'content_approvals',
    'agency_members', 'client_members'
  ]
  LOOP
    v_denied := false;
    v_cnt := 0;
    BEGIN
      EXECUTE format('SELECT count(*) FROM public.%I', v_tbl) INTO v_cnt;
    EXCEPTION WHEN insufficient_privilege THEN
      v_denied := true;
    END;
    IF NOT v_denied AND v_cnt > 0 THEN
      RAISE EXCEPTION 'FAIL(a): anon read % rows from public.%', v_cnt, v_tbl;
    END IF;
  END LOOP;

  -- Verify anon cannot execute SECURITY DEFINER RPCs
  v_denied := false;
  BEGIN
    PERFORM public.delete_ghost_orders(v_lk_id, 1);
  EXCEPTION WHEN insufficient_privilege THEN
    v_denied := true;
  END;
  IF NOT v_denied THEN RAISE EXCEPTION 'FAIL(a): anon executed delete_ghost_orders'; END IF;

  v_denied := false;
  BEGIN
    PERFORM public.cleanup_expired_attribution();
  EXCEPTION WHEN insufficient_privilege THEN
    v_denied := true;
  END;
  IF NOT v_denied THEN RAISE EXCEPTION 'FAIL(a): anon executed cleanup_expired_attribution'; END IF;

  v_denied := false;
  BEGIN
    PERFORM public.mark_abandoned_carts();
  EXCEPTION WHEN insufficient_privilege THEN
    v_denied := true;
  END;
  IF NOT v_denied THEN RAISE EXCEPTION 'FAIL(a): anon executed mark_abandoned_carts'; END IF;

  v_denied := false;
  BEGIN
    PERFORM public.orders_revenue_sum(v_lk_id, NULL, NULL, NULL, NULL);
  EXCEPTION WHEN insufficient_privilege THEN
    v_denied := true;
  END;
  IF NOT v_denied THEN RAISE EXCEPTION 'FAIL(a): anon executed orders_revenue_sum'; END IF;

  v_denied := false;
  BEGIN
    PERFORM public.get_user_client_ids();
  EXCEPTION WHEN insufficient_privilege THEN
    v_denied := true;
  END;
  IF NOT v_denied THEN RAISE EXCEPTION 'FAIL(a): anon executed get_user_client_ids'; END IF;

  -- --------------------------------------------------------------------------
  -- (b) Validate ROLE authenticated as LK Sneakers portal user
  -- --------------------------------------------------------------------------
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_lk_uid::text, 'email', v_lk_email, 'role', 'authenticated')::text, true);
  PERFORM set_config('request.jwt.claim.sub', v_lk_uid::text, true);
  PERFORM set_config('request.jwt.claim.email', v_lk_email, true);
  PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
  SET LOCAL ROLE authenticated;

  -- LK sees own client & own orders
  SELECT count(*) INTO v_cnt FROM public.clients WHERE id = v_lk_id;
  IF v_cnt <> 1 THEN RAISE EXCEPTION 'FAIL(b): LK portal user saw % rows for own client (expected 1)', v_cnt; END IF;

  SELECT count(*) INTO v_cnt FROM public.orders WHERE client_id = v_lk_id;
  IF v_cnt <= 0 THEN RAISE EXCEPTION 'FAIL(b): LK portal user saw 0 own orders (expected > 0)'; END IF;

  -- LK CANNOT see Dipua client, Enutri orders, or Dipua contracts
  SELECT count(*) INTO v_cnt FROM public.clients WHERE id = v_dipua_id;
  IF v_cnt <> 0 THEN RAISE EXCEPTION 'FAIL(b): LK portal user leaked % Dipua client rows', v_cnt; END IF;

  SELECT count(*) INTO v_cnt FROM public.orders WHERE client_id = v_enutri_id;
  IF v_cnt <> 0 THEN RAISE EXCEPTION 'FAIL(b): LK portal user leaked % Enutri orders', v_cnt; END IF;

  SELECT count(*) INTO v_cnt FROM public.agency_report_contracts WHERE client_slug = 'dipua';
  IF v_cnt <> 0 THEN RAISE EXCEPTION 'FAIL(b): LK portal user leaked % Dipua contracts', v_cnt; END IF;

  -- LK may see its own PUBLISHED contracts, but never unpublished ones
  SELECT count(*) INTO v_cnt
  FROM public.agency_report_contracts
  WHERE client_slug = 'lk-sneakers'
    AND upper(COALESCE(contract->>'status', contract->'report'->>'status', '')) <> 'PUBLISHED';
  IF v_cnt <> 0 THEN RAISE EXCEPTION 'FAIL(b): LK portal user saw % unpublished LK contracts', v_cnt; END IF;

  -- LK sees ONLY own row in client_users
  SELECT count(*) INTO v_cnt FROM public.client_users;
  IF v_cnt <> 1 THEN RAISE EXCEPTION 'FAIL(b): LK portal user saw % client_users rows (expected 1 own row)', v_cnt; END IF;

  -- LK CANNOT insert into client_users (self-escalation blocked)
  v_denied := false;
  BEGIN
    INSERT INTO public.client_users(email, pixel_id, role) VALUES (v_lk_email, v_dipua_pixel, 'viewer');
  EXCEPTION WHEN insufficient_privilege THEN
    v_denied := true;
  END;
  IF NOT v_denied THEN RAISE EXCEPTION 'FAIL(b): LK portal user inserted into client_users!'; END IF;

  -- LK CANNOT insert into agency_members
  v_denied := false;
  BEGIN
    INSERT INTO public.agency_members(agency_id, user_id, role) VALUES (v_agency_id, v_lk_uid, 'owner');
  EXCEPTION WHEN insufficient_privilege THEN
    v_denied := true;
  END;
  IF NOT v_denied THEN RAISE EXCEPTION 'FAIL(b): LK portal user inserted into agency_members!'; END IF;

  -- LK CANNOT insert into client_members for Dipua
  v_denied := false;
  BEGIN
    INSERT INTO public.client_members(client_id, user_id, role) VALUES (v_dipua_id, v_lk_uid, 'viewer');
  EXCEPTION WHEN insufficient_privilege THEN
    v_denied := true;
  END;
  IF NOT v_denied THEN RAISE EXCEPTION 'FAIL(b): LK portal user inserted into client_members!'; END IF;

  -- LK CANNOT execute revoked SECURITY DEFINER RPCs
  v_denied := false;
  BEGIN
    PERFORM public.delete_ghost_orders(v_lk_id, 1);
  EXCEPTION WHEN insufficient_privilege THEN
    v_denied := true;
  END;
  IF NOT v_denied THEN RAISE EXCEPTION 'FAIL(b): LK portal user executed delete_ghost_orders!'; END IF;

  v_denied := false;
  BEGIN
    PERFORM public.orders_revenue_sum(v_lk_id, NULL, NULL, NULL, NULL);
  EXCEPTION WHEN insufficient_privilege THEN
    v_denied := true;
  END;
  IF NOT v_denied THEN RAISE EXCEPTION 'FAIL(b): LK portal user executed orders_revenue_sum!'; END IF;

  v_denied := false;
  BEGIN
    PERFORM public.new_returning_stats(v_lk_id, now() - interval '7 days', now());
  EXCEPTION WHEN insufficient_privilege THEN
    v_denied := true;
  END;
  IF NOT v_denied THEN RAISE EXCEPTION 'FAIL(b): LK portal user executed new_returning_stats!'; END IF;

  -- --------------------------------------------------------------------------
  -- (c) Validate ROLE authenticated as Agency member (owner)
  -- --------------------------------------------------------------------------
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_ag_uid::text, 'email', v_ag_email, 'role', 'authenticated')::text, true);
  PERFORM set_config('request.jwt.claim.sub', v_ag_uid::text, true);
  PERFORM set_config('request.jwt.claim.email', v_ag_email, true);
  PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
  SET LOCAL ROLE authenticated;

  SELECT count(*) INTO v_cnt FROM public.clients WHERE is_active = true;
  IF v_cnt < 6 THEN RAISE EXCEPTION 'FAIL(c): Agency member saw only % active clients (expected >= 6)', v_cnt; END IF;

  SELECT count(*) INTO v_cnt FROM public.client_users;
  IF v_cnt < 5 THEN RAISE EXCEPTION 'FAIL(c): Agency member saw only % client_users (expected >= 5)', v_cnt; END IF;

  SELECT count(*) INTO v_cnt FROM public.agency_report_contracts;
  IF v_cnt <= 0 THEN RAISE EXCEPTION 'FAIL(c): Agency member saw 0 agency_report_contracts (expected > 0)'; END IF;

  SELECT count(*) INTO v_cnt FROM public.orders;
  IF v_cnt <= 0 THEN RAISE EXCEPTION 'FAIL(c): Agency member saw 0 orders (expected > 0)'; END IF;

  RESET ROLE;

  -- (d) Confirm Colab55 tokens cleared
  SELECT count(*) INTO v_cnt
  FROM public.clients
  WHERE id = 'c9c57386-3bd1-477f-b9e3-eca8bf794293'
    AND (meta_access_token IS NOT NULL OR google_ads_refresh_token IS NOT NULL);
  IF v_cnt <> 0 THEN RAISE EXCEPTION 'FAIL(d): Colab55 tokens were not cleared'; END IF;

  RAISE NOTICE 'ALL P0 SECURITY VALIDATIONS PASSED (anon denied, LK isolated, agency intact, Colab55 cleared).';
END $$;

-- ============================================================================
-- PASSO 1 (ensaio): deixe como está. ROLLBACK desfaz tudo.
-- PASSO 2 (aplicar): coloque -- na frente de ROLLBACK; e tire o -- de COMMIT;
-- ============================================================================
ROLLBACK;
-- COMMIT;
