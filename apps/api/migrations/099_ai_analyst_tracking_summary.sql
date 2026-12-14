-- Apply only after the isolated HTTP permission smoke and operator approval.
CREATE FUNCTION public.ai_analyst_tracking_summary(p_client_id uuid, p_since timestamptz)
RETURNS jsonb
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = ''
AS $$
    WITH events AS MATERIALIZED (
        SELECT id, event_type, visitor_cookie_id, product_name
        FROM public.tracking_events
        WHERE client_id = p_client_id AND created_at >= p_since
    ), funnel AS (
        SELECT
            count(DISTINCT nullif(visitor_cookie_id, '')) FILTER (WHERE event_type = 'pageview') AS pageviews,
            count(DISTINCT nullif(visitor_cookie_id, '')) FILTER (WHERE event_type = 'view_product') AS product_views,
            count(DISTINCT nullif(visitor_cookie_id, '')) FILTER (WHERE event_type = 'add_to_cart') AS add_to_cart,
            count(DISTINCT nullif(visitor_cookie_id, '')) FILTER (WHERE event_type = 'begin_checkout') AS checkout,
            count(DISTINCT nullif(visitor_cookie_id, '')) FILTER (WHERE event_type = 'purchase') AS purchase_visitors
        FROM events
    ), products AS (
        SELECT product_name AS name,
            count(*) FILTER (WHERE event_type = 'view_product') AS views,
            count(*) FILTER (WHERE event_type = 'add_to_cart') AS cart,
            min(id::text) AS first_id
        FROM events
        WHERE nullif(product_name, '') IS NOT NULL
        GROUP BY product_name
        ORDER BY views DESC, first_id, name
        LIMIT 5
    )
    SELECT jsonb_build_object(
        'funnel', to_jsonb(funnel),
        'top_products', coalesce((
            SELECT jsonb_agg(
                jsonb_build_object('name', name, 'views', views, 'cart', cart)
                ORDER BY views DESC, first_id, name
            ) FROM products
        ), '[]'::jsonb)
    )
    FROM funnel
$$;

REVOKE ALL ON FUNCTION public.ai_analyst_tracking_summary(uuid, timestamptz) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.ai_analyst_tracking_summary(uuid, timestamptz) TO service_role;

