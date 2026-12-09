-- Migration 094: P0 Security & RLS Hardening
-- Addresses all P0 findings from docs/auditoria-estado-2026-12-04.md:
--   1. Remove permissive anon (qual = true) policies and revoke anon table privileges on
--      clients, orders, tracking_events, visitors, webhook_deliveries, and ai_insights.
--   2. Restrict client_users management to agency_members and portal users to read-only own row;
--      defense-in-depth privilege revocations on agency_members and client_members.
--   3. Restrict agency_report_contracts reads to authorized clients (and PUBLISHED only for portal users).
--   4. Remove public_approval_read from content_approvals (exact-token flow runs via backend service_role).
--   5. Revoke PUBLIC/anon/authenticated EXECUTE on SECURITY DEFINER functions and pin search_path.
--   6. Convert views geo_brand_overview and geo_top_sources to SECURITY INVOKER.
--   7. Clear residual tokens on inactive legacy client Colab55.
--
-- Non-destructive, idempotent, zero rows deleted.

-- ============================================================================
-- 1. Remove anon qual=true policies & revoke anon privileges on 6 core tables
-- ============================================================================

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

-- ============================================================================
-- 2. Harden client_users RLS + defense-in-depth grants on agency_members & client_members
-- ============================================================================

REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLE
  public.client_users,
  public.agency_members,
  public.client_members
FROM anon;

-- agency_members has only a SELECT self-policy; revoke table-level DML from authenticated as defense-in-depth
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

-- ============================================================================
-- 3. Harden agency_report_contracts RLS (tenant isolation + published-only for portal)
-- ============================================================================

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

-- ============================================================================
-- 4. Remove public_approval_read from content_approvals
--    Public approval links (/approve/[token]) already execute via FastAPI
--    GET/POST /content/approve/{token} using service_role with exact token match.
-- ============================================================================

REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLE public.content_approvals FROM anon;

DROP POLICY IF EXISTS public_approval_read ON public.content_approvals;

-- ============================================================================
-- 5. Hardening of the 13 SECURITY DEFINER functions (privileges + search_path)
-- ============================================================================

-- 5a. Convert get_user_agency_ids() to SECURITY INVOKER (reads agency_members which
--     has non-recursive self-RLS: user_id = auth.uid()) and pin search_path.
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

-- 5b. Pin search_path and case-insensitive email match on get_user_client_ids().
--     Note: must stay SECURITY DEFINER + executable by authenticated because
--     clients.client_members_iso calls it (otherwise RLS on clients recurses).
--     Revoking PUBLIC & anon closes anonymous execution completely.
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

-- 5c. Pin search_path and revoke PUBLIC, anon, authenticated EXECUTE on all
--     remaining 11 SECURITY DEFINER functions (service_role only where needed).
ALTER FUNCTION public.audit_log_capture()
  SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.audit_log_capture() FROM PUBLIC, anon, authenticated;

ALTER FUNCTION public.cleanup_expired_attribution()
  SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.cleanup_expired_attribution() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.cleanup_expired_attribution() TO service_role;

ALTER FUNCTION public.delete_ghost_orders(uuid, integer)
  SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.delete_ghost_orders(uuid, integer) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.delete_ghost_orders(uuid, integer) TO service_role;

ALTER FUNCTION public.find_attribution_for_order(uuid, text, text, text)
  SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.find_attribution_for_order(uuid, text, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.find_attribution_for_order(uuid, text, text, text) TO service_role;

ALTER FUNCTION public.h4_fixture_execute()
  SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.h4_fixture_execute() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.h4_fixture_execute() TO service_role;

ALTER FUNCTION public.h4_idempotency_test()
  SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.h4_idempotency_test() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.h4_idempotency_test() TO service_role;

ALTER FUNCTION public.live_today_stats(uuid, timestamp with time zone, timestamp with time zone)
  SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.live_today_stats(uuid, timestamp with time zone, timestamp with time zone) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.live_today_stats(uuid, timestamp with time zone, timestamp with time zone) TO service_role;

ALTER FUNCTION public.mark_abandoned_carts()
  SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.mark_abandoned_carts() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.mark_abandoned_carts() TO service_role;

ALTER FUNCTION public.new_returning_stats(uuid, timestamp with time zone, timestamp with time zone)
  SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.new_returning_stats(uuid, timestamp with time zone, timestamp with time zone) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.new_returning_stats(uuid, timestamp with time zone, timestamp with time zone) TO service_role;

ALTER FUNCTION public.orders_revenue_sum(uuid, timestamp with time zone, timestamp with time zone, text, text)
  SET search_path = public, pg_catalog;
REVOKE ALL ON FUNCTION public.orders_revenue_sum(uuid, timestamp with time zone, timestamp with time zone, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.orders_revenue_sum(uuid, timestamp with time zone, timestamp with time zone, text, text) TO service_role;

ALTER FUNCTION public.rls_auto_enable()
  SET search_path = pg_catalog;
REVOKE ALL ON FUNCTION public.rls_auto_enable() FROM PUBLIC, anon, authenticated;

-- ============================================================================
-- 6. Convert GEO views from SECURITY DEFINER to SECURITY INVOKER
-- ============================================================================

ALTER VIEW public.geo_brand_overview SET (security_invoker = true);
ALTER VIEW public.geo_top_sources    SET (security_invoker = true);

REVOKE ALL ON public.geo_brand_overview, public.geo_top_sources FROM anon;

-- ============================================================================
-- 7. Clear expired/invalid residual tokens on inactive client Colab55
-- ============================================================================

UPDATE public.clients
SET meta_access_token = NULL,
    google_ads_refresh_token = NULL,
    meta_token_health = 'invalid',
    google_ads_token_health = 'invalid'
WHERE id = 'c9c57386-3bd1-477f-b9e3-eca8bf794293'
  AND is_active = false;
