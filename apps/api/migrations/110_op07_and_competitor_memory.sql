-- 110: Enable OP-07 in shadow_opportunities and 'concorrente' type (context-only) in client_memory
ALTER TABLE public.shadow_opportunities
    DROP CONSTRAINT IF EXISTS shadow_opportunities_rule_code_check;

ALTER TABLE public.shadow_opportunities
    ADD CONSTRAINT shadow_opportunities_rule_code_check
    CHECK (rule_code IN ('OP-03', 'OP-04', 'OP-05', 'OP-06', 'OP-07', 'OP-08', 'OP-09', 'FEED-GTIN'));

ALTER TABLE public.client_memory
    DROP CONSTRAINT IF EXISTS client_memory_type_check;

ALTER TABLE public.client_memory
    ADD CONSTRAINT client_memory_type_check
    CHECK (type IN ('decision', 'restriction', 'seasonality', 'learning', 'concorrente'));
