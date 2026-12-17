SET LOCAL lock_timeout = '3s';

CREATE OR REPLACE FUNCTION public.ingest_tracking_event_v1(
    p_client_id uuid,
    p_event jsonb
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = ''
AS $$
DECLARE
    v_event_id text := NULLIF(btrim(p_event->>'event_id'), '');
    v_session_id text := NULLIF(btrim(p_event->>'session_id'), '');
    v_visitor_id text := NULLIF(btrim(p_event->>'visitor_cookie_id'), '');
    v_occurred_at timestamptz := COALESCE((p_event->>'created_at')::timestamptz, now());
    v_now timestamptz := now();
    v_dup boolean := false;
    v_session_created boolean := false;
    v_identity_action text := 'none';
    v_id_xmax xid;
    v_consent_adv boolean := (p_event->'identity'->>'consent_advertising')::boolean;
    v_consent_upd timestamptz := (p_event->'identity'->>'consent_updated_at')::timestamptz;
    v_ev_inserted integer := 0;
BEGIN
    -- 1. Fast dedup check
    IF v_event_id IS NOT NULL THEN
        SELECT EXISTS (
            SELECT 1 FROM public.tracking_events
            WHERE client_id = p_client_id AND event_id = v_event_id
        ) INTO v_dup;
        IF v_dup THEN
            RETURN jsonb_build_object(
                'duplicate', true,
                'session_created', false,
                'identity_action', 'none'
            );
        END IF;
    END IF;

    -- 2. Session resolution (ON CONFLICT prevents race errors)
    IF v_session_id IS NOT NULL THEN
        INSERT INTO public.tracking_sessions (
            client_id, session_id, visitor_cookie_id, started_at, event_count,
            utm_source, utm_medium, utm_campaign, landing_url
        ) VALUES (
            p_client_id,
            v_session_id,
            COALESCE(v_visitor_id, ''),
            v_occurred_at,
            1,
            p_event->>'utm_source',
            p_event->>'utm_medium',
            p_event->>'utm_campaign',
            p_event->>'url'
        )
        ON CONFLICT (client_id, session_id) DO NOTHING;
        v_session_created := FOUND;
    END IF;

    -- 3. Identity resolution (ON CONFLICT upsert + consent revocation cleanup)
    IF v_visitor_id IS NOT NULL THEN
        INSERT INTO public.tracking_identities (
            client_id, visitor_cookie_id, first_seen_at, last_seen_at,
            fbp, fbc, gclid, gbraid, wbraid, ga_client_id, ga_session_id,
            consent_advertising, consent_updated_at, last_ip_address, last_user_agent
        ) VALUES (
            p_client_id,
            v_visitor_id,
            v_now,
            v_now,
            CASE WHEN v_consent_adv IS FALSE THEN NULL ELSE p_event->'identity'->>'fbp' END,
            CASE WHEN v_consent_adv IS FALSE THEN NULL ELSE p_event->'identity'->>'fbc' END,
            CASE WHEN v_consent_adv IS FALSE THEN NULL ELSE p_event->'identity'->>'gclid' END,
            CASE WHEN v_consent_adv IS FALSE THEN NULL ELSE p_event->'identity'->>'gbraid' END,
            CASE WHEN v_consent_adv IS FALSE THEN NULL ELSE p_event->'identity'->>'wbraid' END,
            p_event->'identity'->>'ga_client_id',
            p_event->'identity'->>'ga_session_id',
            v_consent_adv,
            v_consent_upd,
            CASE WHEN v_consent_adv IS FALSE THEN NULL ELSE p_event->'identity'->>'last_ip_address' END,
            CASE WHEN v_consent_adv IS FALSE THEN NULL ELSE p_event->'identity'->>'last_user_agent' END
        )
        ON CONFLICT (client_id, visitor_cookie_id) DO UPDATE SET
            last_seen_at = v_now,
            fbp = CASE WHEN v_consent_adv IS FALSE THEN NULL ELSE COALESCE(EXCLUDED.fbp, public.tracking_identities.fbp) END,
            fbc = CASE WHEN v_consent_adv IS FALSE THEN NULL ELSE COALESCE(EXCLUDED.fbc, public.tracking_identities.fbc) END,
            gclid = CASE WHEN v_consent_adv IS FALSE THEN NULL ELSE COALESCE(EXCLUDED.gclid, public.tracking_identities.gclid) END,
            gbraid = CASE WHEN v_consent_adv IS FALSE THEN NULL ELSE COALESCE(EXCLUDED.gbraid, public.tracking_identities.gbraid) END,
            wbraid = CASE WHEN v_consent_adv IS FALSE THEN NULL ELSE COALESCE(EXCLUDED.wbraid, public.tracking_identities.wbraid) END,
            ga_client_id = COALESCE(EXCLUDED.ga_client_id, public.tracking_identities.ga_client_id),
            ga_session_id = COALESCE(EXCLUDED.ga_session_id, public.tracking_identities.ga_session_id),
            consent_advertising = COALESCE(EXCLUDED.consent_advertising, public.tracking_identities.consent_advertising),
            consent_updated_at = COALESCE(EXCLUDED.consent_updated_at, public.tracking_identities.consent_updated_at),
            last_ip_address = CASE WHEN v_consent_adv IS FALSE THEN NULL ELSE COALESCE(EXCLUDED.last_ip_address, public.tracking_identities.last_ip_address) END,
            last_user_agent = CASE WHEN v_consent_adv IS FALSE THEN NULL ELSE COALESCE(EXCLUDED.last_user_agent, public.tracking_identities.last_user_agent) END
        RETURNING xmax INTO v_id_xmax;

        IF v_id_xmax = 0 THEN
            v_identity_action := 'inserted';
        ELSE
            v_identity_action := 'updated';
        END IF;
    END IF;

    -- 4. Event insert (ON CONFLICT protects concurrent duplicate event_id)
    INSERT INTO public.tracking_events (
        client_id, event_id, event_type, session_id, visitor_cookie_id,
        url, referrer, utm_source, utm_medium, utm_campaign, utm_content, utm_term,
        fbp, fbc, gbraid, wbraid, order_id, product_id, product_name,
        product_price, product_quantity, product_category,
        checkout_token, variant_id, sku, gclid, ga_session_id,
        consent_analytics, consent_advertising, event_source,
        properties, created_at
    ) VALUES (
        p_client_id,
        v_event_id,
        p_event->>'event_type',
        v_session_id,
        v_visitor_id,
        p_event->>'url',
        p_event->>'referrer',
        p_event->>'utm_source',
        p_event->>'utm_medium',
        p_event->>'utm_campaign',
        p_event->>'utm_content',
        p_event->>'utm_term',
        p_event->>'fbp',
        p_event->>'fbc',
        p_event->>'gbraid',
        p_event->>'wbraid',
        p_event->>'order_id',
        p_event->>'product_id',
        p_event->>'product_name',
        (p_event->>'product_price')::numeric,
        (p_event->>'product_quantity')::integer,
        p_event->>'product_category',
        p_event->>'checkout_token',
        p_event->>'variant_id',
        p_event->>'sku',
        p_event->>'gclid',
        p_event->>'ga_session_id',
        (p_event->>'consent_analytics')::boolean,
        (p_event->>'consent_advertising')::boolean,
        p_event->>'event_source',
        COALESCE(p_event->'properties', '{}'::jsonb),
        v_occurred_at
    )
    ON CONFLICT (client_id, event_id) WHERE (event_id IS NOT NULL) DO NOTHING;

    GET DIAGNOSTICS v_ev_inserted = ROW_COUNT;
    IF v_ev_inserted = 0 AND v_event_id IS NOT NULL THEN
        RETURN jsonb_build_object(
            'duplicate', true,
            'session_created', false,
            'identity_action', 'none'
        );
    END IF;

    RETURN jsonb_build_object(
        'duplicate', false,
        'session_created', v_session_created,
        'identity_action', v_identity_action
    );
END;
$$;

REVOKE ALL ON FUNCTION public.ingest_tracking_event_v1(uuid, jsonb) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.ingest_tracking_event_v1(uuid, jsonb) TO service_role;
