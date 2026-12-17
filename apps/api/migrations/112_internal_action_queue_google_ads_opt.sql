SET LOCAL lock_timeout = '3s';

ALTER TABLE public.internal_action_queue
    DROP CONSTRAINT IF EXISTS internal_action_queue_subject_type_check;

ALTER TABLE public.internal_action_queue
    ADD CONSTRAINT internal_action_queue_subject_type_check
    CHECK (subject_type IN ('shopify_product', 'presence_finding', 'google_ads_optimization'));
