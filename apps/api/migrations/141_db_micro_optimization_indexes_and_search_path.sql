-- 141_db_micro_optimization_indexes_and_search_path.sql
-- E-01 Micro DB optimization (rehearsed in ROLLBACK; zero PK/UNIQUE dropped):
--   1. Partial composite indexes on `visitors` to eliminate ~1.5s Seq Scans
--   2. Covering index on `webhook_deliveries(received_at DESC)` to eliminate temp spill
--   3. Fixed `search_path = public, pg_temp` on 6 public functions (Security Advisor)
--   4. Drop redundant/unused non-PK, non-UNIQUE indexes (~71 MB saved)

CREATE INDEX IF NOT EXISTS idx_visitors_client_ltv
  ON public.visitors (client_id, ltv)
  WHERE ltv > 0;

CREATE INDEX IF NOT EXISTS idx_visitors_client_orders_last_seen
  ON public.visitors (client_id, last_seen_at)
  WHERE total_orders > 0 AND email_hash IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_received_at
  ON public.webhook_deliveries (received_at DESC);

ALTER FUNCTION public._update_agency_report_contracts_ts() SET search_path = public, pg_temp;
ALTER FUNCTION public.funnel_counts(uuid, timestamp with time zone, timestamp with time zone) SET search_path = public, pg_temp;
ALTER FUNCTION public.get_agency_dashboard(uuid, integer) SET search_path = public, pg_temp;
ALTER FUNCTION public.increment_rag_retrieval(uuid) SET search_path = public, pg_temp;
ALTER FUNCTION public.match_rag_chunks(vector, uuid, double precision, integer, text[]) SET search_path = public, pg_temp;
ALTER FUNCTION public.set_updated_at() SET search_path = public, pg_temp;

DROP INDEX IF EXISTS public.idx_sessions_client;
DROP INDEX IF EXISTS public.idx_sessions_id;
DROP INDEX IF EXISTS public.tracking_sessions_client_visitor_idx;
DROP INDEX IF EXISTS public.idx_attr_expiry;
DROP INDEX IF EXISTS public.idx_webhooks_dedup;
