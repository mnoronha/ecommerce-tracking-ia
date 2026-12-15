CREATE OR REPLACE FUNCTION public.funnel_stats(
    p_client_id uuid,
    p_start timestamptz,
    p_end timestamptz,
    p_device text DEFAULT NULL
)
RETURNS jsonb
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = ''
AS $$
    SELECT jsonb_build_object(
        'pageview', count(DISTINCT nullif(visitor_cookie_id, '')) FILTER (WHERE event_type = 'pageview'),
        'view_product', count(DISTINCT nullif(visitor_cookie_id, '')) FILTER (WHERE event_type = 'view_product'),
        'add_to_cart', count(DISTINCT nullif(visitor_cookie_id, '')) FILTER (WHERE event_type = 'add_to_cart'),
        'begin_checkout', count(DISTINCT nullif(visitor_cookie_id, '')) FILTER (WHERE event_type = 'begin_checkout'),
        'unique_visitors', count(DISTINCT nullif(visitor_cookie_id, ''))
    )
    FROM public.tracking_events
    WHERE client_id = p_client_id
      AND created_at >= p_start
      AND created_at < p_end
      AND device_type IS DISTINCT FROM 'bot'
      AND (p_device IS NULL OR device_type = p_device)
      AND event_type IN ('pageview', 'view_product', 'add_to_cart', 'begin_checkout')
$$;

REVOKE EXECUTE ON FUNCTION public.funnel_stats(uuid, timestamptz, timestamptz, text)
    FROM PUBLIC, anon;
-- Dashboard interno e portal ainda chamam a função diretamente com sessão.
GRANT EXECUTE ON FUNCTION public.funnel_stats(uuid, timestamptz, timestamptz, text)
    TO authenticated, service_role;

DO $$
BEGIN
    ASSERT NOT has_function_privilege('anon', 'public.funnel_stats(uuid,timestamptz,timestamptz,text)', 'EXECUTE');
    ASSERT has_function_privilege('authenticated', 'public.funnel_stats(uuid,timestamptz,timestamptz,text)', 'EXECUTE');
    ASSERT has_function_privilege('service_role', 'public.funnel_stats(uuid,timestamptz,timestamptz,text)', 'EXECUTE');
END
$$;
