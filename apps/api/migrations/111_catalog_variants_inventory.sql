SET LOCAL lock_timeout = '3s';

ALTER TABLE public.catalog_variants
    ADD COLUMN IF NOT EXISTS inventory_quantity integer;
