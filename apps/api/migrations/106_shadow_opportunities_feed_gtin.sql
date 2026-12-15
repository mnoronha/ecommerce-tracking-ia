-- 106: Allow FEED-GTIN in shadow_opportunities alongside OP-05, OP-06, OP-09
ALTER TABLE public.shadow_opportunities
    DROP CONSTRAINT IF EXISTS shadow_opportunities_rule_code_check;

ALTER TABLE public.shadow_opportunities
    ADD CONSTRAINT shadow_opportunities_rule_code_check
    CHECK (rule_code IN ('OP-05', 'OP-06', 'OP-09', 'FEED-GTIN'));
