-- ============================================================================
-- Rollback Script for Migration 094 (P0 Security & RLS Hardening)
-- ============================================================================
-- Restores the exact pre-094 policies, grants, function attributes, and view
-- options. Use ONLY in an emergency rollback if an unexpected regression occurs.
-- NOTE: Does not restore Colab55's cleared inactive tokens (already expired/invalid).
-- ============================================================================

BEGIN;

-- 1. Restore anon privileges and legacy dash_*_read policies on the 6 tables
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
  public.clients,
  public.orders,
  public.tracking_events,
  public.visitors,
  public.webhook_deliveries,
  public.ai_insights
TO anon;

DROP POLICY IF EXISTS dash_clients_read         ON public.clients;
DROP POLICY IF EXISTS dash_orders_read          ON public.orders;
DROP POLICY IF EXISTS dash_tracking_events_read ON public.tracking_events;
DROP POLICY IF EXISTS dash_tracking_read        ON public.tracking_events;
DROP POLICY IF EXISTS dash_visitors_read        ON public.visitors;
DROP POLICY IF EXISTS dash_deliveries_read      ON public.webhook_deliveries;
DROP POLICY IF EXISTS dash_insights_read        ON public.ai_insights;

CREATE POLICY dash_clients_read         ON public.clients            FOR SELECT TO anon USING (true);
CREATE POLICY dash_orders_read          ON public.orders             FOR SELECT TO anon USING (true);
CREATE POLICY dash_tracking_events_read ON public.tracking_events    FOR SELECT TO anon USING (true);
CREATE POLICY dash_tracking_read        ON public.tracking_events    FOR SELECT TO anon USING (true);
CREATE POLICY dash_visitors_read        ON public.visitors           FOR SELECT TO anon USING (true);
CREATE POLICY dash_deliveries_read      ON public.webhook_deliveries FOR SELECT TO anon USING (true);
CREATE POLICY dash_insights_read        ON public.ai_insights        FOR SELECT TO anon USING (true);

-- 2. Restore client_users, agency_members, client_members grants and policies
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
  public.client_users,
  public.agency_members,
  public.client_members
TO anon;

GRANT INSERT, UPDATE, DELETE ON TABLE public.agency_members TO authenticated;

DROP POLICY IF EXISTS agency_members_manage_client_users ON public.client_users;
DROP POLICY IF EXISTS portal_user_read_own               ON public.client_users;
DROP POLICY IF EXISTS agency_full_access                 ON public.client_users;

CREATE POLICY agency_full_access
  ON public.client_users
  FOR ALL
  TO public
  USING (auth.role() = 'authenticated'::text);

CREATE POLICY portal_user_read_own
  ON public.client_users
  FOR SELECT
  TO public
  USING (email = auth.email());

-- 3. Restore agency_report_contracts grant and policy
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.agency_report_contracts TO anon;

DROP POLICY IF EXISTS arc_authenticated_read ON public.agency_report_contracts;

CREATE POLICY arc_authenticated_read
  ON public.agency_report_contracts
  FOR SELECT
  TO public
  USING (auth.uid() IS NOT NULL);

-- 4. Restore content_approvals grant and public_approval_read
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.content_approvals TO anon;

DROP POLICY IF EXISTS public_approval_read ON public.content_approvals;

CREATE POLICY public_approval_read
  ON public.content_approvals
  FOR SELECT
  TO public
  USING (approval_link_token IS NOT NULL);

-- 5. Restore original SECURITY DEFINER functions and EXECUTE grants
CREATE OR REPLACE FUNCTION public.get_user_agency_ids()
 RETURNS SETOF uuid
 LANGUAGE sql
 STABLE
 SECURITY DEFINER
AS $function$
  SELECT agency_id FROM public.agency_members WHERE user_id = auth.uid()
$function$;

CREATE OR REPLACE FUNCTION public.get_user_client_ids()
 RETURNS TABLE(id uuid)
 LANGUAGE sql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
  SELECT c.id FROM public.clients c
  WHERE c.agency_id IN (SELECT public.get_user_agency_ids())
  UNION
  SELECT cm.client_id FROM public.client_members cm WHERE cm.user_id = auth.uid()
  UNION
  SELECT c.id FROM public.clients c
  INNER JOIN public.client_users cu ON cu.pixel_id = c.pixel_id
  WHERE cu.email = auth.email()
$function$;

GRANT EXECUTE ON FUNCTION public.get_user_agency_ids()                                                        TO PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.get_user_client_ids()                                                        TO PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.audit_log_capture()                                                          TO PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.cleanup_expired_attribution()                                                TO PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.delete_ghost_orders(uuid, integer)                                           TO PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.find_attribution_for_order(uuid, text, text, text)                           TO PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.h4_fixture_execute()                                                         TO PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.h4_idempotency_test()                                                        TO PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.live_today_stats(uuid, timestamp with time zone, timestamp with time zone)   TO PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.mark_abandoned_carts()                                                       TO PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.new_returning_stats(uuid, timestamp with time zone, timestamp with time zone) TO PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.orders_revenue_sum(uuid, timestamp with time zone, timestamp with time zone, text, text) TO PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.rls_auto_enable()                                                            TO PUBLIC, anon, authenticated;

-- 6. Restore GEO views to default (security_invoker = false) and anon grant
ALTER VIEW public.geo_brand_overview SET (security_invoker = false);
ALTER VIEW public.geo_top_sources    SET (security_invoker = false);
GRANT SELECT ON public.geo_brand_overview, public.geo_top_sources TO anon;

COMMIT;
