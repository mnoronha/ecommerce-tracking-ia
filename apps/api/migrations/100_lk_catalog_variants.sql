SET LOCAL lock_timeout = '3s';

CREATE TABLE public.catalog_variants (
    client_id uuid NOT NULL REFERENCES public.clients(id),
    source_platform text NOT NULL CHECK (btrim(source_platform) <> ''),
    source_variant_id text NOT NULL CHECK (btrim(source_variant_id) <> ''),
    source_product_id text,
    sku text,
    gtin text,
    size_label text,
    title text,
    is_active boolean,
    source_updated_at timestamptz,
    PRIMARY KEY (client_id, source_platform, source_variant_id)
);

CREATE TABLE public.catalog_variant_offers (
    client_id uuid NOT NULL,
    merchant_product_id text NOT NULL CHECK (btrim(merchant_product_id) <> ''),
    source_platform text NOT NULL,
    source_variant_id text NOT NULL,
    match_method text NOT NULL CHECK (match_method IN ('platform_id', 'variant_link', 'unique_gtin', 'reviewed')),
    quality_flags text[] NOT NULL DEFAULT '{}',
    matched_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, merchant_product_id),
    FOREIGN KEY (client_id, source_platform, source_variant_id)
        REFERENCES public.catalog_variants (client_id, source_platform, source_variant_id)
);

CREATE INDEX catalog_variant_offers_variant_idx
    ON public.catalog_variant_offers (client_id, source_platform, source_variant_id);

ALTER TABLE public.catalog_variants ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.catalog_variant_offers ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.catalog_variants, public.catalog_variant_offers FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.catalog_variants, public.catalog_variant_offers TO service_role;

DO $$
DECLARE
    relation regclass;
    browser_role text;
BEGIN
    FOREACH relation IN ARRAY ARRAY['public.catalog_variants'::regclass, 'public.catalog_variant_offers'::regclass]
    LOOP
        ASSERT (SELECT relrowsecurity FROM pg_class WHERE oid = relation);
        FOREACH browser_role IN ARRAY ARRAY['anon', 'authenticated']
        LOOP
            ASSERT NOT has_table_privilege(browser_role, relation, 'SELECT, INSERT, UPDATE, DELETE');
        END LOOP;
        ASSERT has_table_privilege('service_role', relation, 'SELECT');
    END LOOP;
END
$$;
