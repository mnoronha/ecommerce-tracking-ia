# Auditoria de Estado — Noro Platform

**Data da auditoria:** 2026-12-04 (UTC-3 / dados observados até `2026-12-04T17:15Z`)  
**Modo:** Somente leitura (nenhuma alteração em código, banco, variáveis, deploys ou APIs externas)  
**Escopo:** Monólito FastAPI (`apps/api`, Railway), Frontend/BFF Next.js (`apps/web`, Vercel), Tracker (`pixel/noro-v4`) e Supabase Postgres (`tucvziseomxiptkcremv`). Agency OS (Hermes) fora do escopo, com registro apenas dos pontos de integração.

---

## 1. Resumo Executivo

1. **O que está de pé:** API (`ecommerce-tracking-ia`) e worker (`noro-agency-worker`) online no Railway (commit `5d8d35a`, `2026-12-04`), rodando coleta diária de Google Ads, Meta Ads (parcial), GA4, Shopify (`enutri` e `lk-sneakers`), Noro Track v4.3 com envio server-side de compras GA4 para a Enutri (`149` envios, último hoje `14:51 UTC`), relatórios canônicos, alertas/saldo, change history, Telegram e integração Hermes (`/agency/v1`).
2. **O que está quebrado ou parado:** Search Console **QUEBRADO** (`0` linhas; OAuth do Google não pede escopo `webmasters.readonly`); Merchant Center **PARADO** desde `2026-08-01`; pipeline GEO (4 LLMs/50 consultas), tabelas `prompts`/`prompt_runs`/`citations`/`competitors`/`ai_traffic` e view `v_visibility_score` **NÃO EXISTEM** (`geo_runs` e `ai_visibility_*` têm `0` linhas); DataForSEO é **SÓ CÓDIGO** (sem env vars no Railway); Meta Ads falha com HTTP 403 (`#200`) na conta `act_1595614879590864` e 4 tokens têm `meta_token_expires_at` vencido; WhatsApp/Evolution tracking+CAPI **NÃO EXISTE**.
3. **Risco #1 (P0 — Crítico, Exposição Total de Dados e Credenciais via `anon`):** 6 tabelas (`clients`, `orders`, `tracking_events`, `visitors`, `webhook_deliveries`, `ai_insights`) possuem policies `SELECT` com `qual = true` para o role `anon` e privilégios completos concedidos — qualquer pessoa com a `NEXT_PUBLIC_SUPABASE_ANON_KEY` pública consegue ler **todos os tokens OAuth/API de todos os clientes** em `clients` e todos os pedidos/visitantes via PostgREST.
4. **Risco #2 (P0 — Crítico, Quebra de Isolamento Multi-Tenant e RPCs Destrutivas):** A tabela `client_users` tem policy `agency_full_access` (`cmd = ALL`) para qualquer usuário `authenticated`, permitindo que um usuário do portal de um cliente se insira em outro `pixel_id` e herde acesso via `get_user_client_ids()`; somam-se `agency_report_contracts` legível por qualquer `authenticated`, `proxy.ts` sem barrar usuários de portal nas rotas `(app)/*`, e **13 funções `SECURITY DEFINER` executáveis por `anon` e `authenticated`** (incluindo `delete_ghost_orders` e `orders_revenue_sum`).
5. **Risco #3 (P1 — Alto, Chaves Legadas + Violação Arquitetural + Lacunas AI Presence):** Chaves legadas `anon`/`service_role` do Supabase ainda são usadas em 100% do backend e BFF antes da depreciação no fim de 2026; a regra de "não gravar performance no banco" é violada por 10+ tabelas sincronizadas; e o futuro módulo AI Presence precisará corrigir OAuth (`webmasters.readonly`), RLS/views `SECURITY DEFINER`, credenciais DataForSEO/LLM e rotas frontend que ainda chamam o Railway direto sem autenticação.

---

## 2. Matriz de Status dos Itens Verificados

Legenda: `FUNCIONANDO` | `PARCIAL` | `PARADO` | `QUEBRADO` | `SÓ CÓDIGO` | `NÃO EXISTE` | `DESCONHECIDO`

### 2.1 Checklist Principal

| Item | Status | Evidência | Dado mais recente | Observação |
| :--- | :--- | :--- | :--- | :--- |
| **Painel do cliente (login, usuários RLS, isolamento)** | **PARCIAL** | `5` registros em `client_users` (`3` Dipua, `2` LK Sneakers), `5` em `client_members`, `2` em `agency_members`. `apps/web/proxy.ts` + `lib/portal-auth-policy.ts` isolam `/portal/*` e `/api/v1/*` no BFF. **PORÉM** o isolamento no banco (RLS) está **QUEBRADO** (ver Seção 3): `anon` lê `clients`/`orders`/`tracking_events`/`visitors` (`qual=true`), `client_users` permite `ALL` a qualquer `authenticated` (escalação via `get_user_client_ids()`), e `proxy.ts` não bloqueia usuário de portal em rotas `(app)/*`. | `2026-12-02 14:08:37Z` (`client_users`) | Login/UI de produção não foi testado interativamente por falta de credencial de teste (Seção 6); falhas de isolamento provadas via `pg_policies`, `role_table_grants` e código de `proxy.ts`. |
| **Coleta: Google Ads API** | **FUNCIONANDO** | `core_data_sources`: todos os 6 clientes ativos em `source_state='READY'`; `ad_spend` (`channel='google_ads'`): `1.015` linhas; `ad_campaigns`: `13.104` linhas; `clients.google_ads_token_health='healthy'` nos 6 ativos. | `2026-12-04 07:16:47Z` (`core_data_sources`), dados até `2026-12-03` (`ad_spend`, `ad_campaigns`, `core_metric_snapshots`) | `Colab55` (inativo) tem token `invalid`. |
| **Coleta: Meta Ads** | **PARCIAL** | `core_data_sources`: `READY` em 3/5 contas (`dipua`, `lk-sneakers`, `zipper-galeria`), `NO_DATA` em `clinica-tarcio-caetano` e `spiti-auction`; `ad_spend` (`meta_ads`): `769` linhas; `meta_ad_attributions`: `37.626` linhas; `ad_creatives`: `3.913` linhas. Logs do worker mostram 9x `PERMISSION_DENIED (#200)` em `act_1595614879590864` (Dr. Tárcio) e 5x HTTP 403 no `balance_monitor`. | `2026-12-04 14:00:46Z` (`meta_ad_attributions`), `2026-12-04 10:02:10Z` (`ad_creatives`), spend até `2026-12-03` | 4 clientes ativos (`clinica-tarcio-caetano`, `dipua`, `spiti-auction`, `zipper-galeria`) estão com `meta_token_expires_at` no passado (`2026-10-30` / `2026-11-02`), mas `meta_token_health` permanece `'healthy'` (possível System User token que não retorna `expires_at` ou falha no refresh de data). |
| **Coleta: GA4 (Reporting)** | **FUNCIONANDO** | `core_data_sources`: `READY` em 5/5 clientes configurados (`clinica-tarcio-caetano`, `dipua`, `enutri`, `lk-sneakers`, `zipper-galeria`); `clients.ga4_health='healthy'` nos 5; `spiti-auction` em `NOT_CONTRACTED`. | `2026-12-04 07:16:48Z` (`core_data_sources`), `2026-12-04 16:21:42Z` (`clients.ga4_checked_at`) | Tabela `analytics_data` está vazia (`0` linhas) — leitura GA4 hoje ocorre live via `services/ga4_reporting.py` e no `core_pipeline` gravando em `core_metric_snapshots`. |
| **Coleta: Merchant Center** | **PARADO** | Único cliente configurado é `lk-sneakers`; job `merchant_center_daily_sync` está registrado no APScheduler, mas `clients.merchant_center_last_sync_at = 2026-08-01 05:06:51Z`, `merchant_feed_health_snapshots` (`42` linhas, max `2026-07-31`), `merchant_products` (`666.613`), `merchant_product_statuses` (`1.416.620`) e `merchant_product_issues` (`367.494`) congelados em `2026-08-01`. | `2026-08-01 05:06:51Z` | Parado há ~4 meses. `merchant_best_sellers`, `merchant_price_benchmarks`, `merchant_product_performance` e `merchant_optimization_suggestions` têm `0` linhas. |
| **Coleta: Search Console** | **QUEBRADO** | Apenas `lk-sneakers` tem `search_console_site_url` preenchido; job `search_console_daily_sync` existe no worker; porém **todas as 4 tabelas `search_console_*` têm `0` linhas**. Causa-raiz no código: `apps/web/app/api/google-ads/oauth/start/route.ts` **não inclui** o escopo `https://www.googleapis.com/auth/webmasters.readonly` exigido por `services/search_console.py`. | Nenhum registro (`0` linhas) | Sem o escopo no OAuth do Google, o token salvo nunca obtém permissão para Search Console (HTTP 403 `scope_missing`). |
| **Coleta: Shopify** | **FUNCIONANDO** | `enutri` e `lk-sneakers` com `shopify_sync_enabled=true` e `shopify_health='healthy'`; worker executa `shopify_api_sync` de hora em hora (`2026-12-04 16:36Z` Enutri `imported=338`, `16:59Z` LK `imported=481`, `errors=0`); `orders` = `10.488`, `order_items` = `14.400`, `webhook_deliveries` = `25.886`, `refunds` = `237`. | `2026-12-04 17:14:35Z` (`orders`, `order_items`, `webhook_deliveries`) | `dipua` usa VNDA (`adapter_missing:vnda`); clientes de leads (`clinica-tarcio-caetano`, `spiti-auction`, `zipper-galeria`) usam WordPress (`NOT_CONTRACTED`). |
| **Pipeline GEO (50 consultas/cliente, 4 APIs de IA, assíncrono)** | **NÃO EXISTE** | `git grep` no monorepo retorna `0` ocorrências de `geo_runs`, `geo_queries`, `geo_brands`, `geo_responses` ou pipeline assíncrono em 4 APIs de IA. Railway não tem `PERPLEXITY_API_KEY` nem `GEMINI_API_KEY`. No Supabase existem 6 tabelas `geo_*` (criadas fora das migrations deste repo) contendo apenas um seed antigo de `LK Sneakers` (`1` marca em `geo_brands`, `50` queries em `geo_queries` de `2026-06-19`) e **`0` linhas** em `geo_runs`, `geo_responses`, `geo_scores`, `geo_citation_sources` e `ai_usage_log`. | `2026-06-19 18:11:49Z` (apenas seed `geo_brands`/`geo_queries`; `0` execuções) | Taxa de erro e custo: **inexistentes** (nunca houve execução; `geo_runs=0`, `ai_usage_log=0`). |
| **GEO Score e tabelas `prompts`, `prompt_runs`, `citations`, `competitors`, `ai_traffic` + view `v_visibility_score`** | **NÃO EXISTE** | Consulta em `pg_class` (`public`) confirma que **nenhum** desses 6 objetos existe no banco. As únicas 2 views em `public` são `geo_brand_overview` e `geo_top_sources` (ambas retornam vazio pois `geo_runs=0` e `geo_citation_sources=0`). Em paralelo, existem 6 tabelas `ai_visibility_*` + `llm_responses_raw` (todas com `0` linhas) e endpoint live `GET /ga4/{pixel_id}/ai-traffic` (`ga4_reporting.py:fetch_ai_traffic`). | Nenhum registro (`0` linhas em `geo_scores` e `ai_visibility_*`) | Os dois esquemas parciais existentes (`geo_*` sem código no repo vs `ai_visibility_*` com código CSV/DataForSEO) não seguem o schema esperado (`prompts`/`prompt_runs`/`v_visibility_score`). |
| **DataForSEO (AI Optimization API)** | **SÓ CÓDIGO** | Client completo (`services/dataforseo_client.py`), collector (`services/ai_visibility_collector.py`), jobs APScheduler (`ai_visibility_weekly_collect`, `ai_visibility_budget_reset`), rotas `/ai-visibility/{pixel_id}/*` e UI (`ai-visibility/settings`) existem no repo. **Porém** `DATAFORSEO_LOGIN` e `DATAFORSEO_PASSWORD` **não estão configuradas no Railway** e as tabelas `dataforseo_configs` (`0`) e `dataforseo_usage_log` (`0`) estão vazias. | Nenhum registro (`0` linhas) | Pronto estruturalmente no backend, bloqueado por ausência de credenciais e configuração por cliente. |
| **Integração com Peec AI ou ZipTie** | **NÃO EXISTE** | `git grep -i "peec\|ziptie"` retorna `0` ocorrências em todo o repositório; `0` tabelas no Supabase; `0` variáveis no Railway. | N/A | Nenhuma integração ou stub encontrado. |
| **Noro Track / conversões Shopify (ex.: GA4 server-side Enutri)** | **FUNCIONANDO** (Enutri GA4) / **PARCIAL** (portfólio) | HTTP logs do Railway mostram tráfego contínuo `POST /agency/v1/clients/enutri-4sph/tracking/events -> 200` (`79.938` eventos nos últimos 7d). Em `tracking_order_matches`: Enutri tem `1.656` matches, **`149` compras enviadas ao GA4 (`ga4_send_result='sent'`)**, `1.278` puladas pelas guardas (thank-you nativo, sem consentimento, sem `client_id` ou >72h) e `0` erros. `GA4_DISPATCH_MODE`, `CONVERSION_SENDS_DISABLED` e `CONVERSION_SENDS_ALLOW` configuradas no Railway. | `2026-12-04 17:15:17Z` (`tracking_events`), **`2026-12-04 14:51:38Z`** (última compra enviada ao GA4 Enutri) | `lk-sneakers` está com `tracking_enabled=false`, `0` envios GA4 (bloqueado por `CONVERSION_SENDS_DISABLED` segundo log do worker: `send_guard: shopify_sync_ga4 send skipped`). Envios Meta CAPI (`491`) e Google Ads (`580`) em `orders` estão **PARADOS** desde `2026-06-18`. Latência de `POST /tracking/events` está alta (~2,1s–2,6s). |
| **Noro Track WhatsApp (Evolution API, qualificação, CAPI Meta)** | **NÃO EXISTE** | `EVOLUTION_API_URL`, `EVOLUTION_API_KEY`, `EVOLUTION_INSTANCE` e `EVOLUTION_MIN_SEVERITY` existem no Railway, mas `apps/api/app/services/whatsapp.py` implementa **apenas envio outbound de texto** (`/message/sendText`) para alertas da agência. Não há webhook inbound do Evolution, nem pipeline de qualificação de leads WhatsApp → Meta CAPI. Nenhum cliente tem `whatsapp_group_jid` preenchido. | N/A (`0` envios CAPI desde `2026-06-18`) | Funcionalidade de tracking/qualificação WhatsApp não está desenvolvida na Platform. |
| **OAuth do Google (escopos e validade dos tokens)** | **PARCIAL** | `apps/web/app/api/google-ads/oauth/start/route.ts` solicita 3 escopos: `adwords`, `analytics.readonly` e `content` (Merchant Center). **Falta** `webmasters.readonly` (Search Console). Tokens dos 6 clientes ativos marcados como `google_ads_token_health='healthy'` na última checagem horária. | `2026-12-04 16:21:42Z` (`clients.google_ads_token_checked_at`) | Reautenticação OAuth com `webmasters.readonly` será obrigatória para habilitar Search Console e AI Presence. |
| **Chaves legadas `anon` / `service_role` do Supabase** | **FUNCIONANDO** *(risco alto)* | Ainda 100% em uso: `SUPABASE_SERVICE_KEY` (Railway API + Worker: `database.py`, `agency_api/v1/auth.py`, `portal_users.py`, `reports.py`), `SUPABASE_SERVICE_ROLE_KEY` (Vercel BFF: `bff-auth.ts`, `invite-user`, `meta/oauth/callback`, `action-center`), `NEXT_PUBLIC_SUPABASE_ANON_KEY` (Vercel: `supabase-browser.ts`, `supabase-server.ts`, `supabase.ts`, `proxy.ts`, `portal/auth/callback`). Zero referências a `sb_publishable_*` / `sb_secret_*`. | Em uso ativo em `2026-12-04` | Plano de migração existe apenas em doc (`docs/etapa-2-key-migration-plan.md`), não executado. |
| **Regra de arquitetura: performance lida live, nunca gravada** | **QUEBRADO** | **Amplamente violada:** 10+ tabelas persistem métricas de performance via jobs agendados: `ad_spend` (`1.784`), `ad_campaigns` (`13.104`), `ad_creatives` (`3.913`), `meta_ad_attributions` (`37.626`), `core_metric_snapshots` (`630`), `client_metrics_cache` (`8`), `merchant_feed_health_snapshots` (`42`), `search_console_*`, `clients.monthly_*` e contratos (`agency_report_contracts` / `core_canonical_report_records`). | `2026-12-04 14:00:46Z` (gravação contínua em produção) | Apenas parte dos dashboards lê live (ex.: `/meta-ads/{id}/roas`, `/ga4/{id}/*`, `/search-console/{id}/*`). O Core da Platform depende de snapshots persistidos (`core_metric_snapshots`) para relatórios canônicos e auditoria histórica. |
| **Integração com Hermes / Agency OS** | **FUNCIONANDO** | 1) API versionada `/agency/v1/*` (`138` rotas) com Bearer `AGENCY_API_HERMES_KEY` (`scope=hermes_service` — leitura + escrita restrita a `diagnoses`, `changes`, `narratives`, `learning_candidates`, bloqueada em `admin`, aprovações e promoções). 2) Ingest legado `POST /agency/ingest/report-contract` e `/operations-contract` (`AGENCY_OS_INGEST_KEY`). 3) Adapter versionado em `integrations/hermes/agency_adapter/meeting_io.py`. | `2026-12-04` (API ativa); `agency_report_contracts` max `2026-11-30 08:15Z`; `agency_operations_contracts` max `2026-10-14` | Nenhuma leitura direta do banco encontrada neste repo; porém não houve acesso ao runtime externo do Hermes na Hostinger (ver Seção 6). |

### 2.2 Funcionalidades Extras Encontradas (fora da lista inicial)

| Funcionalidade Extra | Status | Evidência | Dado mais recente | Observação |
| :--- | :--- | :--- | :--- | :--- |
| **Core Pipeline, Relatórios Canônicos & Delivery** | **FUNCIONANDO** | `core_job_runs`: `core_pipeline` (`442` runs, último hoje `07:16Z` `SUCCEEDED`), `canonical_weekly_review` (`25`, `2026-12-02`), `canonical_monthly_review` (`10`, `2026-12-01`); `core_canonical_report_records` (`613`), `core_notification_deliveries` (`781`). | `2026-12-04 07:16:50Z` (pipeline), `2026-12-03 17:27:02Z` (relatórios) | Erro `500 ResponseValidationError` observado 1x em `2026-12-03 17:27Z` em `GET /agency/v1/canonical-reports/{id}/preview-html?version=6`. |
| **Monitor de Saldo Pré-pago & Alert Engine** | **FUNCIONANDO** | `core_balance_snapshots` (`3.841` linhas), `alerts` (`2.114`), `alert_rules` (`32`), job horário `balance_check_prepaid` ativo no worker. | `2026-12-04 16:21:42Z` (`core_balance_snapshots`), `2026-12-04 07:31:27Z` (`alerts`) | Meta balance check retorna HTTP 403 (`#200`) na conta `act_1595614879590864`. |
| **Change History Ingest + Otimizações Manuais + Telegram Bot** | **FUNCIONANDO** | `core_job_runs`: `change_history_ingest` (`3.898` runs, último hoje `17:06Z` `SUCCEEDED`); `core_change_log` (`10.976` linhas: `10.971` `PLATFORM_DETECTED`, `3` `MANUAL`, `2` `HUMAN`); `core_telegram_outbox` (`3`, último hoje `11:00Z`); webhook `/webhooks/telegram` + `TELEGRAM_OPTIMIZATIONS_CHAT_ID` configurados. | `2026-12-04 17:06:50Z` (`core_change_history_cursors`), `2026-12-04 15:06:47Z` (`core_change_log`) | Entrega 2 (otimizações via Platform + tópico Telegram) em produção desde `2026-12-04`. |
| **Creative Intelligence** | **FUNCIONANDO** | `ad_creatives` (`3.913` linhas), jobs `creative_sync` e `creative_intelligence` ativos. | `2026-12-04 10:02:10Z` | Dados frescos de criativos Meta/Google. |
| **Notion Task Sync** | **FUNCIONANDO** | Worker executa `notion_sync_pending` e `notion_poll_updates` a cada 5 min sem erros (`synced=0 errors=0`); `core_tasks` (`9` linhas). | `2026-12-04 14:56Z` (worker poll), `2026-11-24 21:30Z` (`core_tasks`) | Conectado ao Notion (`NOTION_API_KEY` + `NOTION_TASKS_DATABASE_ID`). |
| **Meeting Intelligence (Fireflies) + Atas CLIENT_SAFE + Obsidian Export** | **PARCIAL** | `core_meetings` (`12`), `core_meeting_transcripts` (`14`), `core_fireflies_events` (`9`), `core_meeting_summaries` (`2`). Entrega 3 (atas `CLIENT_SAFE`, `core_client_learnings`, `/agency/v1/obsidian/export`) deployada hoje (`5d8d35a`). | `2026-11-06 18:18:46Z` (`core_meetings`), `0` linhas em `core_client_learnings` | Sem novos webhooks do Fireflies há ~4 semanas; camada de aprendizados recém-criada. |
| **Technical SEO (robots.txt, llms.txt, Schema Audit, AI Presence Pipeline UI)** | **PARCIAL** | `technical_seo_checks` (`4` linhas), `schema_markup_audits` (`1`), `schema_markup_issues` (`1`), `ai_presence_prompt_templates` (`40`). Rotas `/technical/{pixel_id}/*` (`17` rotas) protegidas por `SCOPE_INTERNAL_OPERATOR`. | `2026-11-24 19:32:14Z` (`schema_markup_audits`) | **Bug encontrado:** `apps/web/app/(app)/clients/[clientId]/ai-presence/pipeline/page.tsx` faz `fetch("${API}/technical/${clientId}/pipeline")` direto do browser sem Bearer token — vai tomar `401` em produção. |
| **Content Production + RAG Knowledge Base** | **PARCIAL** | `rag_knowledge_bases` (`8`), `rag_documents` (`21`), `content_briefings` (`3`), `client_onboarding` (`3`). Porém `rag_chunks` = `0`, `content_pieces` = `0`, `content_pautas` = `0`, `content_approvals` = `0`, `content_factchecks` = `0`. | `2026-11-24 19:46:43Z` (`rag_knowledge_bases`) | `VOYAGE_API_KEY` não está configurada no Railway (impede embeddings vetoriais de `rag_chunks`). |
| **Outcome Evaluation & Knowledge Promotions** | **FUNCIONANDO** | `core_job_runs`: `outcome_evaluation` (`135` runs, último hoje `16:21Z`); `core_outcomes` (`4`), `core_learning_candidates` (`10`), `core_knowledge_promotions` (`11`), `core_agency_knowledge` (`2`). | `2026-12-04 16:21:37Z` (job), `2026-11-27 17:37:54Z` (`core_outcomes`/`learning_candidates`) | Motor ativo no worker; poucas ações aprovadas (`core_actions` = `2`). |
| **Public REST API (`/api/v1`)** | **PARADO** | `18` rotas em `/api/v1/*`, `api_keys` (`4`), `api_audit_log` (`51`). | `2026-09-16 16:34:06Z` (`api_audit_log`) | Sem chamadas registradas há ~2,5 meses. |
| **Audience Syncs (Meta Custom Audiences)** | **PARADO** | `audience_syncs` (`30` linhas), job `audience_sync` agendado no worker. | `2026-09-03 18:51:17Z` | Sem sincronizações gravadas há ~3 meses. |
| **Módulo Financeiro** | **SÓ CÓDIGO** | `16` rotas `/finance/*`, UI `/financeiro`, mas `contracts` (`0`), `payables` (`0`), `receivables` (`0`), `finance_notifications` (`0`). | Nenhum registro (`0` linhas) | Desenvolvido mas não utilizado em produção. |
| **COGS / Surveys / Annotations / Time Logs / AI Insights / Site Health / Klaviyo** | **SÓ CÓDIGO** | `product_costs` (`0`), `post_purchase_surveys` (`0`), `timeline_annotations` (`0`), `time_logs` (`0`), `ai_insights` (`0`), `site_health_checks` (`0`), `budgets` (`0`), `campaign_notes` (`0`), `identity_links` (`0`), `optimization_history` (`0`). | Nenhum registro (`0` linhas) | Tabelas e rotas existem sem uso ativo. |
| **TikTok Ads & Pinterest Ads** | **SÓ CÓDIGO** / **PARCIAL** | Rotas `/tiktok-ads/{id}` e `/pinterest-ads/{id}` existem. `0` clientes com TikTok; apenas `lk-sneakers` tem `pinterest_token_health='healthy'`, porém `ad_spend` não tem nenhuma linha de `pinterest` ou `tiktok`. | N/A | Orçamento de Pinterest cadastrado em `core_budget_config` para `zipper-galeria` (Dez/2026), ainda sem token/coleta. |

---

### 2.3 Inventário Técnico: Repositório, Railway e Supabase

#### A. Repositório (`mnoronha/ecommerce-tracking-ia`)
- **Estrutura do monorepo:**
  - `apps/api`: FastAPI (Python 3.12), `375` rotas registradas (`356` com `Depends` de autenticação, `14` públicas/webhooks/HMAC/custom-header, `5` docs/static), `33` routers legados + `agency_api/v1` (`138` rotas) + `api/v1` (`18` rotas) + worker dedicado (`app/worker.py`).
  - `apps/web`: Next.js `16.2.4`, React `19.2.4`, `@supabase/supabase-js ^2.103.3`, `@supabase/ssr ^0.10.2`, `recharts ^3.8.1`, `lucide-react ^1.8.0`, Tailwind CSS v4. Possui `53` páginas em `(app)/*`, `11` páginas em `(portal)/*` e `20` route handlers BFF em `app/api/*`.
  - `pixel/noro-v4`: Shopify Custom Web Pixel tracker (ativo na Enutri).
  - `integrations/hermes`: snapshot versionado do adapter de leitura de transcrições (`meeting_io.py`, `meeting-contract.json`).
  - `apps/api/migrations`: migrations SQL sequenciais (`017`–`093`, total `95` registradas no Supabase).
- **Dependências Python (`apps/api/requirements.txt`, 24 pacotes — majoritariamente sem pin exato `>=`):** `fastapi>=0.115.0`, `uvicorn[standard]>=0.32.0`, `pydantic>=2.9.0`, `pydantic-settings>=2.6.0`, `supabase>=2.9.0,<2.10.0`, `realtime==2.0.6`, `httpx>=0.27.2`, `apscheduler>=3.10.0`, `python-multipart>=0.0.12`, `python-dotenv>=1.0.1`, `cryptography>=42.0.0`, `anthropic>=0.40.0`, `slowapi>=0.1.9`, `PyJWT>=2.8.0`, `beautifulsoup4>=4.12.0`, `jsonschema>=4.23.0`, `weasyprint>=62.0`, `psycopg[binary]>=3.2.0`.
- **Jobs Agendados (APScheduler em `apps/api/app/core/scheduler_setup.py` — ~37 jobs no `noro-agency-worker`, protegidos por `PostgresAdvisoryLock`):**
  - Intervalos frequentes: `notion_sync_pending` (5m), `notion_poll_updates` (5m), `ga4_dispatch_pending` (10m), `conversion_alerts` (15m), `change_history_ingest` (15m), `canonical_delivery` (30m), `integrations_health_hourly` (1h), `shopify_api_sync` (1h), `balance_check_prepaid` (1h), `outcome_evaluation` (1h), `meta_token_health` (6h), `meta_attribution_sync` (4h).
  - Diários/semanais/mensais: `spend_sync_daily`, `search_console_daily_sync`, `merchant_center_daily_sync`, `metrics_cache_daily`, `core_pipeline_daily`, `daily_ai_insights`, `daily_health_monitor`, `alert_engine`, `anomalies_daily`, `creative_sync`, `creative_intelligence`, `ltv_stats_refresh`, `audience_sync`, `finance_alerts_daily`, `credentials_encrypt`, `morning_briefing_brt`, `canonical_weekly_review`, `weekly_deep_review`, `canonical_monthly_review`, `core_alert_system_check`, `content_auto_approve`, `content_deadline_reminders`, `ai_visibility_weekly_collect`, `ai_visibility_monthly_reminder`, `ai_visibility_budget_reset`, `event_retention`, `tracking_events_retention_weekly`.

#### B. Railway (`project: Noro Plataform`, env `production`, região `us-west2`)
- **Serviços ativos (2):**
  1. `ecommerce-tracking-ia` (`75870489-ee8c-4de5-8c17-808bbb5dcf8d`): Railpack V3, `rootDirectory=/apps/api`, `1` réplica, último deploy `2c668991` (commit `5d8d35a`, `SUCCESS`, `2026-12-04T14:21:02Z`). Domínios: `ecommerce-tracking-ia-production.up.railway.app`, `tracking.noroia.com.br`, `track.lksneakers.com.br`. `ENABLE_EMBEDDED_SCHEDULER` presente (desabilita scheduler no processo HTTP).
  2. `noro-agency-worker` (`2f8616cd-c736-4d9e-8931-ec0526f032b5`): Dockerfile, `startCommand="python -m app.worker"`, `1` réplica, último deploy `add8cd53` (commit `5d8d35a`, `SUCCESS`, `2026-12-04T14:21:02Z`).
- **Crons nativos do Railway:** `0` (todo agendamento roda no APScheduler dentro de `noro-agency-worker`).
- **Logs de erro reais nos últimos 7 dias (`2026-11-27` a `2026-12-04`):**
  - *Nota técnica:* Python `logging` escreve `INFO` em `stderr`, então o Railway rotula logs `INFO` no stream `error`. Filtrando apenas `ERROR`/`WARNING`/`Traceback`/`500`:
  - **API (`ecommerce-tracking-ia`):**
    - `4x` `ERROR app.core.tracking_ingestion`: `tracking_insert failed client=f7731f1b` — violação de unicidade `23505` em `(client_id, event_id)` (duplicata de evento do pixel da Enutri não absorvida com `ON CONFLICT DO NOTHING`, em `2026-12-03 17:32Z`).
    - `1x` `500 Internal Server Error` (`fastapi.exceptions.ResponseValidationError: 2 validation errors`) em `GET /agency/v1/canonical-reports/f88d139d-bd30-5005-89e8-d58c30cce27a/preview-html?version=6` (`2026-12-03 17:27Z`).
  - **Worker (`noro-agency-worker`):**
    - `9x` `WARNING app.services.meta_ads_change_history`: `PERMISSION_DENIED` (`#200 Ad account owner has NOT grant ads_management or ads_read permission`) para `act_1595614879590864` (Clínica Dr. Tárcio).
    - `5x` `WARNING app.services.meta_ads`: `meta_ads balance HTTP 403` com o mesmo erro `#200`.
    - `1x` `WARNING app.core.tracking_reconciliation`: `<ConnectionTerminated error_code:0, last_stream_id:19999>` em HTTP/2 ao fazer upsert em `tracking_order_matches` durante `shopify_sync` (`2026-12-04 16:59Z`).
- **Variáveis configuradas no Railway (apenas nomes — 59 em cada serviço):**
  - **Comuns aos 2 serviços (58):** `AGENCY_API_ADMIN_KEY`, `AGENCY_API_HERMES_KEY`, `AGENCY_API_PLATFORM_KEY`, `AGENCY_NOTIFY_EMAIL`, `AGENCY_OS_INGEST_KEY`, `AGENCY_WHATSAPP`, `ANTHROPIC_API_KEY`, `ANTHROPIC_CREDITS_OK`, `API_HOST`, `API_PORT`, `APP_NAME`, `APP_VERSION`, `CANONICAL_ANALYSIS_ENABLED`, `CANONICAL_MONTHLY_REVIEW_ENABLED`, `CANONICAL_WEEKLY_REVIEW_ENABLED`, `CONVERSION_SENDS_ALLOW`, `CONVERSION_SENDS_DISABLED`, `CORS_ORIGINS`, `CREDENTIALS_KEY`, `DEBUG`, `DEFAULT_WEBHOOK_SECRET`, `EVOLUTION_API_KEY`, `EVOLUTION_API_URL`, `EVOLUTION_INSTANCE`, `EVOLUTION_MIN_SEVERITY`, `FIREFLIES_API_KEY`, `FIREFLIES_AUTO_ANALYZE`, `FIREFLIES_WEBHOOK_SECRET`, `GA4_DISPATCH_MODE`, `GOOGLE_ADS_DEVELOPER_TOKEN`, `GOOGLE_ADS_MANAGER_ID`, `GOOGLE_ADS_OAUTH_CLIENT_ID`, `GOOGLE_ADS_OAUTH_CLIENT_SECRET`, `GOOGLE_ADS_REFRESH_TOKEN`, `META_APP_ID`, `META_APP_SECRET`, `NOTION_API_KEY`, `NOTION_TASKS_DATABASE_ID`, `OBSIDIAN_GITHUB_TOKEN`, `OBSIDIAN_VAULT_BRANCH`, `OBSIDIAN_VAULT_REPO`, `OPENAI_API_KEY`, `REPORT_DELIVERY_ENABLED`, `REPORT_PUBLISH_ENABLED`, `RESEND_API_KEY`, `RESEND_FROM`, `SMTP_FROM`, `SMTP_HOST`, `SMTP_PASS`, `SMTP_PORT`, `SMTP_USER`, `SUPABASE_JWT_SECRET`, `SUPABASE_SERVICE_KEY`, `SUPABASE_URL`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_OPTIMIZATIONS_CHAT_ID`, `TELEGRAM_WEBHOOK_SECRET`.
  - **Exclusivas:** `ENABLE_EMBEDDED_SCHEDULER` (apenas `ecommerce-tracking-ia`); `DATABASE_URL` (apenas `noro-agency-worker`).
  - **Ausentes (relevantes para AI Presence / RAG / SEO):** `DATAFORSEO_LOGIN`, `DATAFORSEO_PASSWORD`, `PERPLEXITY_API_KEY`, `GEMINI_API_KEY`, `VOYAGE_API_KEY`, `PAGESPEED_API_KEY`, `SUPABASE_ANON_KEY`.

#### C. Supabase (`tucvziseomxiptkcremv`, Postgres 17.6, `sa-east-1`)
- **Resumo estrutural:** `134` tabelas base em `public`, `2` views (`geo_brand_overview`, `geo_top_sources`), `95` migrations aplicadas (`017_integrations_health` até `093_budget_config_pinterest_platform`).
- **Advisors de Segurança (resumo exato):**
  - `ERROR` (2): `security_definer_view` em `public.geo_brand_overview` e `public.geo_top_sources`.
  - `WARN` (41): `13` `function_search_path_mutable`, `1` `extension_in_public` (`vector`), `13` `anon_security_definer_function_executable`, `13` `authenticated_security_definer_function_executable`, `1` `auth_leaked_password_protection` desabilitado.
  - `INFO` (66): `rls_enabled_no_policy` (66 tabelas com RLS ativo e 0 policies — bloqueadas para `anon`/`authenticated`, acessíveis apenas via `service_role`).
- **Advisors de Performance (resumo exato):**
  - `WARN` (79): `44` `auth_rls_initplan` (policies reavaliando `auth.*()` por linha), `33` `multiple_permissive_policies`, `2` `duplicate_index` em `sessions`.
  - `INFO` (143): `57` `unindexed_foreign_keys`, `84` `unused_index`, `1` `no_primary_key` (`agency_report_contracts_backup_20261003`), `1` `auth_db_connections_absolute` (limite fixo de 10 conexões Auth).

<details>
<summary><strong>Inventário Completo das 134 Tabelas + 2 Views (Contagem Exata, Dado Mais Recente e RLS)</strong></summary>

| Tabela | Linhas | Coluna Data | Dado mais recente | RLS | Policies |
| :--- | ---: | :--- | :--- | :--- | ---: |
| `ad_campaigns` | 13.104 | `date` | `2026-12-03` | ON | 1 (`client_iso`) |
| `ad_creatives` | 3.913 | `last_synced_at` | `2026-12-04 10:02:10Z` | ON | 1 (`ad_creatives_read`) |
| `ad_spend` | 1.784 | `updated_at` | `2026-12-04 06:00:10Z` | ON | 0 |
| `agencies` | 2 | `created_at` | `2026-04-22 14:46:16Z` | ON | 0 |
| `agency_members` | 2 | *(sem col. data)* | `N/A` | ON | 1 (`members can read own membership`) |
| `agency_operations_contracts` | 102 | `generated_at` | `2026-10-14 11:25:10Z` | ON | 1 (`agency_operations_read`) |
| `agency_report_contract_versions` | 13 | `period_end` | `2026-10-04` | ON | 0 |
| `agency_report_contracts` | 57 | `updated_at` | `2026-11-30 08:15:40Z` | ON | 1 (**`arc_authenticated_read` — VAZA CROSS-TENANT**) |
| `agency_report_contracts_backup_20261003` | 12 | `updated_at` | `2026-10-03 14:44:10Z` | ON | 0 *(sem PK)* |
| `ai_insights` | 0 | `created_at` | `null` | ON | 2 (**inclui `dash_insights_read` para `anon` `qual=true`**) |
| `ai_model_configs` | 0 | `updated_at` | `null` | ON | 1 (`agency_ai_configs`) |
| `ai_presence_prompt_templates` | 40 | `created_at` | `2026-06-25 20:07:41Z` | ON | 1 (`agency_access`) |
| `ai_usage_log` | 0 | `created_at` | `null` | ON | 1 (`agency_ai_usage`) |
| `ai_visibility_brands` | 0 | `created_at` | `null` | ON | 1 (`agency_access`) |
| `ai_visibility_competitor_mentions` | 0 | `created_at` | `null` | ON | 1 (`agency_access`) |
| `ai_visibility_imports` | 0 | `created_at` | `null` | ON | 1 (`agency_access`) |
| `ai_visibility_metrics` | 0 | `created_at` | `null` | ON | 1 (`agency_access`) |
| `ai_visibility_monthly_summary` | 0 | `updated_at` | `null` | ON | 1 (`agency_access`) |
| `ai_visibility_prompts` | 0 | `created_at` | `null` | ON | 1 (`agency_access`) |
| `alert_rules` | 32 | `updated_at` | `2026-08-14 12:40:10Z` | ON | 1 (`alert_rules_iso`) |
| `alerts` | 2.114 | `created_at` | `2026-12-04 07:31:27Z` | ON | 1 (`client_iso`) |
| `analytics_data` | 0 | `collected_at` | `null` | ON | 0 |
| `api_audit_log` | 51 | `created_at` | `2026-09-16 16:34:06Z` | ON | 0 |
| `api_keys` | 4 | `created_at` | `2026-09-02 17:08:09Z` | ON | 0 |
| `attribution_cookies` | 405.976 | `created_at` | `2026-06-18 22:03:39Z` | ON | 1 (`attr_iso`) |
| `audience_syncs` | 30 | `created_at` | `2026-09-03 18:51:17Z` | ON | 0 |
| `audit_log` | 33.003 | `changed_at` | `2026-12-04 16:59:17Z` | ON | 0 |
| `budgets` | 0 | `updated_at` | `null` | ON | 1 (`budgets_iso`) |
| `campaign_notes` | 0 | `created_at` | `null` | ON | 1 (`campaign_notes_iso`) |
| `cart_events` | 3.290 | `created_at` | `2026-06-18 21:51:43Z` | ON | 1 (`cart_iso`) |
| `client_members` | 5 | `created_at` | `2026-07-22 17:42:48Z` | ON | 2 (`client_members_agency`, `client_members_self`) |
| `client_metrics_cache` | 8 | `refreshed_at` | `2026-12-04 06:30:23Z` | ON | 1 (`agency members can read metrics cache`) |
| `client_onboarding` | 3 | `updated_at` | `2026-11-24 07:14:49Z` | ON | 1 (`agency_access`) |
| `client_users` | 5 | `created_at` | `2026-12-02 14:08:37Z` | ON | 2 (**`agency_full_access` `cmd=ALL` `auth.role()='authenticated'` — CRÍTICO**) |
| `clients` | 8 | `created_at` | `2026-09-03 17:45:33Z` | ON | 3 (**`dash_clients_read` para `anon` `qual=true` — CRÍTICO**) |
| `content_approvals` | 0 | `created_at` | `null` | ON | 2 (**`public_approval_read` lista todos com token**) |
| `content_briefings` | 3 | `updated_at` | `2026-11-24 13:24:10Z` | ON | 1 (`agency_content_briefings`) |
| `content_factchecks` | 0 | `created_at` | `null` | ON | 1 (`agency_content_factchecks`) |
| `content_pautas` | 0 | `created_at` | `null` | ON | 1 (`agency_content_pautas`) |
| `content_piece_performance` | 0 | `created_at` | `null` | ON | 1 (`agency_content_performance`) |
| `content_piece_versions` | 0 | `created_at` | `null` | ON | 1 (`agency_content_versions`) |
| `content_pieces` | 0 | `updated_at` | `null` | ON | 1 (`agency_content_pieces`) |
| `contracts` | 0 | `updated_at` | `null` | ON | 0 |
| `core_action_events` | 4 | `created_at` | `2026-11-24 21:30:21Z` | ON | 0 |
| `core_actions` | 2 | `updated_at` | `2026-11-19 18:03:00Z` | ON | 0 |
| `core_agency_knowledge` | 2 | `updated_at` | `2026-11-24 13:59:38Z` | ON | 0 |
| `core_alert_feedback` | 0 | `created_at` | `null` | ON | 0 |
| `core_alert_rule_suggestions` | 0 | `created_at` | `null` | ON | 0 |
| `core_balance_snapshots` | 3.841 | `created_at` | `2026-12-04 16:21:42Z` | ON | 0 |
| `core_budget_config` | 19 | `updated_at` | `2026-12-04 16:44:41Z` | ON | 0 |
| `core_canonical_report_records` | 613 | `updated_at` | `2026-12-03 17:27:02Z` | ON | 0 |
| `core_canonical_report_test_deliveries` | 9 | `created_at` | `2026-12-02 12:00:41Z` | ON | 0 |
| `core_change_digests` | 68 | `updated_at` | `2026-12-03 17:19:37Z` | ON | 0 |
| `core_change_history_cursors` | 12 | `updated_at` | `2026-12-04 17:06:50Z` | ON | 0 |
| `core_change_log` | 10.976 | `created_at` | `2026-12-04 15:06:47Z` | ON | 0 |
| `core_client_learnings` | 0 | `updated_at` | `null` | ON | 0 |
| `core_client_truth` | 16 | `created_at` | `2026-12-04 16:44:41Z` | ON | 0 |
| `core_data_sources` | 23 | `updated_at` | `2026-12-04 07:16:50Z` | ON | 0 |
| `core_diagnoses` | 35 | `updated_at` | `2026-11-30 08:15:40Z` | ON | 0 |
| `core_fireflies_client_mapping` | 8 | `created_at` | `2026-11-06 18:18:39Z` | ON | 0 |
| `core_fireflies_events` | 9 | `received_at` | `2026-11-06 18:18:45Z` | ON | 0 |
| `core_fireflies_mapping_rules` | 3 | `created_at` | `2026-11-06 18:18:31Z` | ON | 0 |
| `core_job_runs` | 4.568 | `created_at` | `2026-12-04 17:06:36Z` | ON | 0 |
| `core_knowledge_promotions` | 11 | `created_at` | `2026-11-24 13:59:38Z` | ON | 0 |
| `core_learning_candidates` | 10 | `created_at` | `2026-11-27 17:37:54Z` | ON | 0 |
| `core_meeting_summaries` | 2 | `created_at` | `2026-11-06 14:45:02Z` | ON | 0 |
| `core_meeting_transcripts` | 14 | `created_at` | `2026-11-06 18:18:46Z` | ON | 0 |
| `core_meetings` | 12 | `updated_at` | `2026-11-06 18:18:46Z` | ON | 0 |
| `core_metric_snapshots` | 630 | `period_end` | `2026-12-03` (`computed_at` `2026-12-04 07:16Z`) | ON | 0 |
| `core_notification_deliveries` | 781 | `created_at` | `2026-12-02 07:09:02Z` | ON | 0 |
| `core_outcomes` | 4 | `updated_at` | `2026-11-27 17:37:53Z` | ON | 0 |
| `core_recommendation_approvals` | 3 | `approved_at` | `2026-11-24 21:30:21Z` | ON | 0 |
| `core_recommendations` | 35 | `updated_at` | `2026-11-30 08:15:40Z` | ON | 0 |
| `core_report_delivery_settings` | 6 | `updated_at` | `2026-12-04 16:44:41Z` | ON | 0 |
| `core_report_narratives` | 14 | `created_at` | `2026-11-10 14:01:55Z` | ON | 0 |
| `core_tasks` | 9 | `updated_at` | `2026-11-24 21:30:21Z` | ON | 0 |
| `core_telegram_outbox` | 3 | `updated_at` | `2026-12-04 11:00:05Z` | ON | 0 |
| `core_worker_leases` | 0 | `acquired_at` | `null` | ON | 0 |
| `dataforseo_configs` | 0 | `updated_at` | `null` | ON | 1 (`agency_access`) |
| `dataforseo_usage_log` | 0 | `created_at` | `null` | ON | 1 (`agency_access`) |
| `events` | 1.192.539 | `created_at` | `2026-12-04 17:14:30Z` | ON | 0 |
| `finance_notifications` | 0 | `created_at` | `null` | ON | 0 |
| `geo_brands` | 1 | `updated_at` | `2026-06-19 18:11:11Z` | ON | 0 |
| `geo_citation_sources` | 0 | `created_at` | `null` | ON | 0 |
| `geo_queries` | 50 | `created_at` | `2026-06-19 18:11:49Z` | ON | 0 |
| `geo_responses` | 0 | `created_at` | `null` | ON | 0 |
| `geo_runs` | 0 | `created_at` | `null` | ON | 0 |
| `geo_scores` | 0 | `created_at` | `null` | ON | 0 |
| `goals` | 5 | `updated_at` | `2026-11-24 13:13:42Z` | ON | 1 (`goals_iso`) |
| `identity_links` | 0 | `created_at` | `null` | ON | 1 (`identity_iso`) |
| `llm_responses_raw` | 0 | `created_at` | `null` | ON | 1 (`agency_access`) |
| `merchant_best_sellers` | 0 | `collected_at` | `null` | ON | 1 (`agency_access`) |
| `merchant_feed_health_snapshots` | 42 | `collected_at` | `2026-08-01 05:06:51Z` | ON | 1 (`agency_access`) |
| `merchant_optimization_suggestions` | 0 | `created_at` | `null` | ON | 1 (`agency_access`) |
| `merchant_price_benchmarks` | 0 | `collected_at` | `null` | ON | 1 (`agency_access`) |
| `merchant_product_issues` | 367.494 | `collected_at` | `2026-08-01 05:06:45Z` | ON | 1 (`agency_access`) |
| `merchant_product_performance` | 0 | `collected_at` | `null` | ON | 1 (`agency_access`) |
| `merchant_product_statuses` | 1.416.620 | `collected_at` | `2026-08-01 05:06:11Z` | ON | 1 (`agency_access`) |
| `merchant_products` | 666.613 | `collected_at` | `2026-08-01 05:02:54Z` | ON | 1 (`agency_access`) |
| `meta_ad_attributions` | 37.626 | `synced_at` | `2026-12-04 14:00:46Z` | ON | 1 (`meta_ad_attributions_read`) |
| `optimization_history` | 0 | `applied_at` | `null` | ON | 1 (`agency_access`) |
| `order_attributions` | 15.075 | `touchpoint_at` | `2026-12-04 17:01:39Z` | ON | 1 (`order_attributions_read`) |
| `order_items` | 14.400 | `created_at` | `2026-12-04 17:14:35Z` | ON | 1 (`order_items_read`) |
| `orders` | 10.488 | `created_at` | `2026-12-04 17:14:24Z` | ON | 2 (**`dash_orders_read` para `anon` `qual=true` — CRÍTICO**) |
| `payables` | 0 | `updated_at` | `null` | ON | 0 |
| `post_purchase_surveys` | 0 | `created_at` | `null` | ON | 1 (`pps_read`) |
| `product_costs` | 0 | `updated_at` | `null` | ON | 1 (`product_costs_read`) |
| `rag_chunks` | 0 | `created_at` | `null` | ON | 0 |
| `rag_documents` | 21 | `updated_at` | `2026-11-24 13:24:00Z` | ON | 0 |
| `rag_knowledge_bases` | 8 | `updated_at` | `2026-11-24 19:46:43Z` | ON | 0 |
| `receivables` | 0 | `updated_at` | `null` | ON | 0 |
| `refunds` | 237 | `created_at` | `2026-12-03 20:44:41Z` | ON | 1 (`refund_iso`) |
| `reports` | 71 | `created_at` | `2026-11-05 23:28:14Z` | ON | 0 |
| `schema_markup_audits` | 1 | `created_at` | `2026-11-24 19:32:12Z` | ON | 1 (`agency_access`) |
| `schema_markup_issues` | 1 | `created_at` | `2026-11-24 19:32:14Z` | ON | 1 (`agency_access`) |
| `search_console_daily_snapshots` | 0 | `date` | `null` | ON | 1 (`sc_snapshots_agency`) |
| `search_console_opportunity_queries` | 0 | `identified_at` | `null` | ON | 1 (`sc_opps_agency`) |
| `search_console_performance` | 0 | `collected_at` | `null` | ON | 1 (`sc_perf_agency`) |
| `search_console_piece_performance` | 0 | `date` | `null` | ON | 1 (`sc_piece_perf_agency`) |
| `sessions` | 14.041 | `started_at` | `2026-06-17 00:44:00Z` | ON | 1 (`session_iso`) |
| `site_health_checks` | 0 | `checked_at` | `null` | ON | 0 |
| `sync_runs` | 0 | `created_at` | `null` | ON | 1 (`sync_runs_iso`) |
| `technical_optimizations` | 0 | `created_at` | `null` | ON | 1 (`agency_access`) |
| `technical_seo_checks` | 4 | `checked_at` | `2026-11-24 13:27:18Z` | ON | 1 (`agency_access`) |
| `time_logs` | 0 | `logged_at` | `null` | ON | 1 (`agency_access`) |
| `timeline_annotations` | 0 | `created_at` | `null` | ON | 0 |
| `tracking_attribution_inputs` | 852 | `created_at` | `2026-12-04 15:50:16Z` | ON | 0 |
| `tracking_events` | 599.961 | `created_at` | `2026-12-04 17:15:17Z` | ON | 4 (**`dash_tracking_events_read` e `dash_tracking_read` para `anon` `qual=true` — CRÍTICO**) |
| `tracking_identities` | 433.519 | `first_seen_at` | `2026-12-04 17:14:52Z` | ON | 0 |
| `tracking_ingest_tokens` | 2 | `created_at` | `2026-10-19 18:20:58Z` | ON | 0 |
| `tracking_order_matches` | 2.785 | `updated_at` | `2026-12-04 17:14:36Z` | ON | 0 |
| `tracking_sessions` | 438.896 | `started_at` | `2026-12-04 17:14:50Z` | ON | 0 |
| `visitors` | 768.807 | `first_seen_at` | `2026-12-04 16:24:32Z` | ON | 2 (**`dash_visitors_read` para `anon` `qual=true` — CRÍTICO**) |
| `webhook_deliveries` | 25.886 | `created_at` | `2026-12-04 17:14:35Z` | ON | 3 (**`dash_deliveries_read` para `anon` `qual=true` — CRÍTICO**) |

**Views existentes em `public` (2):** `geo_brand_overview` (`SECURITY DEFINER`, retorna 1 linha de LK Sneakers sem score) e `geo_top_sources` (`SECURITY DEFINER`, retorna 0 linhas).

</details>

---

## 3. Auditoria de Segurança

### 3.1 Tabelas sem RLS e Policies Permissivas Críticas
- **Tabelas com `relrowsecurity = false`:** **`0`** (todas as 134 tabelas têm RLS habilitado).
- **Tabelas com RLS habilitado e 0 policies:** **`66`** tabelas (majoritariamente `core_*`, `geo_*`, `rag_*`, `ad_spend`, `events`, `tracking_sessions`, `tracking_order_matches`). Por padrão no Postgres, isso é *fail-closed* para `anon`/`authenticated` e acessível apenas ao backend via `service_role`.
- **FALHA CRÍTICA #1 — Exposição irrestrita para `anon` (`qual = true`) e incidente confirmado em logs (`2026-11-24`):**
  As 6 tabelas abaixo possuem policies `SELECT` com `roles = {anon}` e `qual = true`, somadas a `GRANT SELECT, INSERT, UPDATE, DELETE ... TO anon` no schema `public`:
  1. `clients` (`dash_clients_read`) — expõe colunas de credenciais (todas cifradas em repouso com prefixo `enc:v1:` via Fernet/`CREDENTIALS_KEY` no Railway; nenhum token em texto claro encontrado) e metadados/e-mails de todos os clientes.
  2. `orders` (`dash_orders_read`) — expõe todos os `10.488` pedidos de todos os clientes.
  3. `tracking_events` (`dash_tracking_events_read`, `dash_tracking_read`) — expõe `599.961` eventos de navegação.
  4. `visitors` (`dash_visitors_read`) — expõe `768.807` visitantes.
  5. `webhook_deliveries` (`dash_deliveries_read`) — expõe `25.886` payloads brutos de webhooks Shopify.
  6. `ai_insights` (`dash_insights_read`).
  - **Evidência forense nos logs (`edge_logs`, retenção verificada de 90 dias: `2026-09-06` a `2026-12-04`):** em **`2026-11-24` (`08:41Z`–`19:49Z`)**, houve extração paginada automatizada usando chave `sb_publishable` (role `anon`) via `curl/8.21.0`, `python-requests/2.32.5` e `Python-urllib/3.14` a partir de `Hostinger Operations UAB` + ~99 IPs residenciais brasileiros rotativos (74 operadoras), com `HTTP 200`/`206` em `clients` (`16` reqs), `orders` (`84` reqs paginando `offset=0..8500+`), `webhook_deliveries` (`134` reqs paginando `offset=0..18250+` + buscas por `additional_cpf_cnpj`, `name`, `email`, `phone` da Enutri) e `visitors` (`13` reqs), além de sondagens de SQLi (`400`) e tentativa `POST /rest/v1/clients` (`401`). Nos demais 13 dias analisados (`2026-11-21..23`, `2026-11-25..12-04`) e amostras (`2026-11-14..15`, `2026-11-19..20`), houve `0` requisições `GET/POST` de `anon` (apenas `OPTIONS` CORS preflight de `https://track.noroia.com.br/`).
  - **Decisão de rotação de credenciais (`2026-12-04`):** como 100% dos segredos em `clients` estavam cifrados (`enc:v1:`) e a `CREDENTIALS_KEY` (exclusiva do Railway) não vazou, optou-se por não rotacionar as credenciais dos 6 clientes ativos neste momento e **revogar/limpar apenas os tokens da cliente inativa `Colab55`** (`meta_access_token` e `google_ads_refresh_token`, já `expired`/`invalid`), incluído na migration `094`.
- **FALHA CRÍTICA #2 — Quebra de Isolamento Entre Clientes (Escalação Cross-Tenant via `client_users`):**
  - Em `client_users`, a policy `agency_full_access` concede **`cmd = ALL` para `roles = {public}` com `qual = (auth.role() = 'authenticated')`**.
  - Qualquer usuário autenticado (inclusive um usuário de portal de cliente!) pode listar todos os usuários de todos os clientes **e fazer `INSERT`/`UPDATE` em `client_users`** associando o próprio `auth.email()` ao `pixel_id` de outro cliente.
  - Como `public.get_user_client_ids()` faz `INNER JOIN client_users cu ON cu.pixel_id = c.pixel_id WHERE cu.email = auth.email()`, esse usuário de portal ganha acesso de leitura/escrita em **todas as tabelas multi-tenant** (`orders`, `ad_campaigns`, `tracking_events`, `visitors`, `alerts`, `refunds`, `sessions`, `cart_events`, `clients`) de qualquer outro cliente!
- **FALHA ALTA #3 — Vazamentos adicionais em RLS e Frontend:**
  - `agency_report_contracts`: policy `arc_authenticated_read` (`qual = (auth.uid() IS NOT NULL)`) libera contratos de relatório de **todos os clientes** a qualquer usuário autenticado (incluindo clientes do portal).
  - `content_approvals`: policy `public_approval_read` (`qual = (approval_link_token IS NOT NULL)`) permite a qualquer usuário anônimo listar todos os registros com token em vez de exigir match do token específico.
  - `apps/web/proxy.ts` (linhas 121–140) + `apps/web/app/(app)/layout.tsx`: rotas de agência (`/clients`, `/action-center`, `/alertas`, `/configuracoes`, `/system-health`) validam apenas `supabase.auth.getUser()`, sem redirecionar usuários de portal (não-membros de `agency_members`).
  - **2 views `SECURITY DEFINER`** (`geo_brand_overview`, `geo_top_sources`) contornam RLS do chamador.
  - **13 funções `SECURITY DEFINER` executáveis por `anon` e `authenticated`** via `/rest/v1/rpc/*`, incluindo `delete_ghost_orders(p_client_id, batch_size)` (destrutiva!), `orders_revenue_sum`, `live_today_stats`, `new_returning_stats`, `find_attribution_for_order`, `cleanup_expired_attribution` e `mark_abandoned_carts`.
  - **Policies `agency_access` com JWT claim obsoleto:** ~30 tabelas (`ai_visibility_*`, `merchant_*`, `search_console_*`, `content_*`, `dataforseo_*`, `technical_seo_checks`) usam `(auth.jwt() ->> 'role') = 'agency'`, que nunca casa com usuários Supabase padrão (`role='authenticated'`), funcionando hoje apenas porque o backend usa `service_role`.
  - **Proteção contra senhas vazadas (HaveIBeenPwned)** desativada no Supabase Auth.

### 3.2 Segredos Expostos no Código
- Varredura somente leitura em **721 arquivos versionados no Git** (`sk-*`, `sk-ant-*`, `ghp_*`, JWTs, `re_*`, `xox*`, `AIza*`, `AKIA*`, chaves privadas, tokens Telegram, strings de conexão Postgres, variáveis sensíveis hardcoded):
  - **0 segredos reais encontrados no código versionado.**
  - Os únicos 6 matches foram URIs sintéticas de teste (`postgresql://user:pass@localhost/db`) em `apps/api/tests/test_pr3_outcome_engine_worker.py` (linhas 435–573).
- **Segurança de rotas FastAPI:** `356` de `370` rotas funcionais exigem autenticação via `Depends` (`SCOPE_INTERNAL_OPERATOR`, `SCOPE_ADMIN_ONLY`, `SCOPE_READ_ANY`, `SCOPE_HERMES_WRITE`, etc.). CORS restrito a allowlist explícita (`track.noroia.com.br`, `ecommerce-tracking-ia.vercel.app`, localhost) com exceção isolada `POST/OPTIONS` sem credenciais para `/agency/v1/clients/{id}/tracking/events`.

### 3.3 Chaves Legadas do Supabase (`anon` / `service_role`)
- **Status:** Ainda em uso em **100%** dos serviços (depreciação prevista pelo Supabase no fim de 2026):
  - **Backend Railway (`SUPABASE_SERVICE_KEY`):** `apps/api/app/database.py`, `apps/api/app/agency_api/v1/auth.py`, `apps/api/app/routers/portal_users.py`, `apps/api/app/services/reports.py`, scripts e testes.
  - **Frontend/BFF Vercel (`SUPABASE_SERVICE_ROLE_KEY`):** `apps/web/lib/bff-auth.ts`, `apps/web/app/api/invite-user/route.ts`, `apps/web/app/api/meta/oauth/callback/route.ts`, `apps/web/app/api/v1/action-center/route.ts`.
  - **Frontend Browser/SSR (`NEXT_PUBLIC_SUPABASE_ANON_KEY`):** `apps/web/lib/supabase-browser.ts`, `apps/web/lib/supabase-server.ts`, `apps/web/lib/supabase.ts`, `apps/web/proxy.ts`, `apps/web/app/(portal)/portal/auth/callback/route.ts`.
- Plano `docs/etapa-2-key-migration-plan.md` ainda não iniciado; nenhuma chave no formato novo (`sb_publishable_*` / `sb_secret_*`) configurada no código.

---

## 4. Mapa de Reaproveitamento para o Módulo AI Presence

Avaliação de tudo o que já existe na Noro Platform e pode ser reaproveitado para construir o módulo **AI Presence (diagnóstico em IA, Google e SEO)**, com estimativa de esforço para deixar pronto em produção:

| Componente Existente | Localização / Tabelas | Estado Atual | Esforço | O que falta para deixar pronto |
| :--- | :--- | :--- | :--- | :--- |
| **GA4 AI Traffic (live)** | `services/ga4_reporting.py:fetch_ai_traffic` + `GET /ga4/{pixel_id}/ai-traffic` | Código pronto; GA4 OAuth funcionando em 5/6 clientes | **Baixo** | Expor via BFF autenticado (`/api/client-proxy` ou `/agency/v1`), ampliar lista de domínios de IA (`perplexity`, `chatgpt`, `gemini`, `claude`, `copilot`, `meta.ai`, `grok`) e integrar ao dashboard AI Presence. |
| **Technical SEO (robots.txt, llms.txt, Schema Audit)** | `routers/technical_seo.py` (`17` rotas), `services/robots_validator.py`, `llms_txt_generator.py`, `schema_auditor.py`, tabelas `technical_seo_checks` & `schema_markup_audits` | Funcional no backend (usado em `2026-11-24`); UI existe | **Baixo** | Corrigir páginas frontend (ex.: `ai-presence/pipeline/page.tsx`) que chamam `${API}/technical/...` direto sem Bearer para passar pelo BFF Next.js; adicionar job periódico de re-auditoria se desejado. |
| **Catálogo de Templates de Prompts** | `ai_presence_prompt_templates` (`40` templates ativos) + `services/prompt_templates.py` | Populado desde `2026-06-25` | **Baixo** | Revisar taxonomia por vertical/funil (TOFU/MOFU/BOFU) e conectar ao novo motor de prompts. |
| **DataForSEO Client + Collector + Controle de Budget** | `services/dataforseo_client.py`, `ai_visibility_collector.py`, `dataforseo_configs`, `dataforseo_usage_log`, jobs APScheduler | Código completo; `0` dados; sem env vars | **Baixo** | Configurar `DATAFORSEO_LOGIN`/`DATAFORSEO_PASSWORD` no Railway, validar endpoints atuais da AI Optimization API da DataForSEO e habilitar configs por cliente. |
| **Search Console (SEO + AI Overviews)** | `services/search_console.py`, `search_console_sync.py`, `routers/search_console.py`, `4` tabelas `search_console_*` | **QUEBRADO** (falta escopo `webmasters.readonly` no OAuth) | **Baixo** | Adicionar `https://www.googleapis.com/auth/webmasters.readonly` em `apps/web/app/api/google-ads/oauth/start/route.ts`, reautenticar clientes e validar sync diário (ou migrar para leitura live conforme regra arquitetural). |
| **Infraestrutura de Worker, Locks & Observabilidade** | `app/worker.py`, `PostgresAdvisoryLock`, `core_job_runs`, `agency_api/v1/auth.py` (escopos + `client_viewer`) | Em produção, estável | **Baixo** | Registrar jobs do AI Presence no `scheduler_setup.py` com idempotência e tracking em `core_job_runs`. |
| **Modelagem de Domínio GEO / AI Visibility** | Duas famílias paralelas: `geo_*` (`geo_brands`, `geo_queries`, `geo_runs`, `geo_responses`, `geo_scores`, `geo_citation_sources`, views `geo_brand_overview`/`geo_top_sources`) **VS** `ai_visibility_*` (`6` tabelas) + `llm_responses_raw` | Ambas vazias (exceto seed LK em `geo_*`); views com erro `SECURITY DEFINER`; policies `agency_access` quebradas | **Médio** | Unificar em um único schema canônico (alinhado ao desenho desejado de `prompts`/`prompt_runs`/`citations`/`competitors`/`v_visibility_score`), remover tabelas redundantes e aplicar RLS multi-tenant real (`SECURITY INVOKER` nas views). |
| **Merchant Center (Feed Health para Shopping/AI Commerce)** | `services/merchant_center.py`, `routers/merchant_center.py`, tabelas `merchant_*` | **PARADO** desde `2026-08-01` | **Médio** | Diagnosticar por que o sync parou após `2026-08-01` (API deprecation Content API vs Merchant API v1 ou token) e reativar apenas para clientes e-commerce. |
| **Content / RAG Knowledge Base (otimização de conteúdo para GEO)** | `routers/content.py`, `services/content_generator.py`, `rag_knowledge_bases` (`8`), `rag_documents` (`21`), `rag_chunks` (`0`) | Sem embeddings (`VOYAGE_API_KEY` ausente) | **Médio** | Configurar provedor de embeddings (`VOYAGE_API_KEY` ou OpenAI), reindexar `rag_documents` em `rag_chunks` e corrigir política `public_approval_read` em `content_approvals`. |
| **Pipeline Assíncrono Multi-LLM (50 consultas × 4 APIs de IA + Parser de Citações/Sentimento + Custo)** | **Não existe no repositório** (`OPENAI_API_KEY` e `ANTHROPIC_API_KEY` existem no Railway; faltam `PERPLEXITY_API_KEY` e `GEMINI_API_KEY`) | Não implementado | **Alto** | Construir orquestrador assíncrono (`asyncio`/rate limit/retries) para os 4 provedores (ou híbrido DataForSEO + APIs diretas), extração estruturada de menções/citações/concorrentes, cálculo do GEO Score, telemetria de custo em `ai_usage_log` e UI integrada no painel da agência e do cliente. |

---

## 5. Dívidas Técnicas e Correções Recomendadas (Ordem de Prioridade)

*(Somente recomendações — nenhuma ação executada.)*

### P0 — Emergência de Segurança (executar antes de qualquer nova feature)
1. **Remover imediatamente as 7 policies públicas de `anon` (`qual = true`):** dropar `dash_clients_read`, `dash_orders_read`, `dash_tracking_events_read`, `dash_tracking_read`, `dash_visitors_read`, `dash_deliveries_read` e `dash_insights_read`, e revogar `GRANT ALL` desnecessários de `anon` nas tabelas de `public`.
2. **Corrigir escalação cross-tenant em `client_users` e vazamentos em `authenticated`:**
   - Substituir `agency_full_access` em `client_users` por restrição estrita a membros de `agency_members` (`user_id = (select auth.uid())`), garantindo que usuários de portal só tenham `SELECT` na própria linha (`email = (select auth.email())`).
   - Restringir `agency_report_contracts` (`arc_authenticated_read`) para escopo por `client_id IN (SELECT get_user_client_ids())` e apenas `PUBLISHED` para clientes.
   - Corrigir `content_approvals.public_approval_read` para impedir listagem aberta (usar RPC segura por token ou BFF com `service_role`).
   - Bloquear usuários não-agência em `apps/web/proxy.ts` para todas as rotas fora de `/portal/*` e `/login`.
3. **Revogar `EXECUTE` de `anon` e `authenticated` nas 13 funções `SECURITY DEFINER`** (com urgência máxima em `delete_ghost_orders`, `cleanup_expired_attribution`, `mark_abandoned_carts`, `orders_revenue_sum`, `live_today_stats`, `new_returning_stats`, `find_attribution_for_order`) e fixar `SET search_path = public` nas 13 funções sinalizadas pelo advisor.
4. **Converter views `geo_brand_overview` e `geo_top_sources` para `SECURITY INVOKER`** (ou removê-las ao unificar o schema AI Presence).

### P1 — Correções Operacionais & Pré-requisitos de Prazo
5. **Migrar chaves legadas `anon`/`service_role` do Supabase** (prazo fim de 2026) seguindo `docs/etapa-2-key-migration-plan.md`, removendo também `SUPABASE_SERVICE_ROLE_KEY` desnecessária do frontend onde o Core já expõe endpoint autenticado.
6. **Adicionar escopo `https://www.googleapis.com/auth/webmasters.readonly` ao Google OAuth** (`apps/web/app/api/google-ads/oauth/start/route.ts`) e reautenticar os clientes para destravar Search Console.
7. **Corrigir Meta Ads (Dr. Tárcio + validade de tokens):** conceder `ads_read`/`ads_management` na conta `act_1595614879590864` e auditar por que `meta_token_expires_at` vencidos (`2026-10-30` / `2026-11-02`) ainda exibem `meta_token_health='healthy'`.
8. **Corrigir bug de autenticação no frontend AI Presence:** atualizar `apps/web/app/(app)/clients/[clientId]/ai-presence/pipeline/page.tsx` (e verificar demais páginas `ai-visibility`/`technical`/`content`) para chamar rotas BFF Next.js em vez de `${API}/...` direto sem header de autenticação.
9. **Resolver `ResponseValidationError` (HTTP 500) em `GET /agency/v1/canonical-reports/{id}/preview-html`** e tornar o insert de `tracking_events` idempotente (`ON CONFLICT DO NOTHING` para eliminar os erros `23505` e investigar latência de ~2,3s no `POST /tracking/events`).

### P2 — Alinhamento Arquitetural & Estabilidade
10. **Decidir formalmente a regra "live vs. persistido":** alinhar o PRD/arquitetura entre métricas operacionais de dashboard (leitura live via API com cache efêmero) vs. snapshots auditáveis para relatórios canônicos (`core_metric_snapshots`). Deprecar tabelas legadas redundantes (`ad_spend`, `ad_campaigns`, `client_metrics_cache`, `clients.monthly_*`) se a decisão for 100% live nos painéis.
11. **Consolidar os dois schemas GEO/AI Visibility** (`geo_*` sem migration no repo vs. `ai_visibility_*` vazio) e corrigir as ~30 policies que usam `(auth.jwt() ->> 'role') = 'agency'` (nunca avaliam `true` para usuários autenticados padrão).
12. **Investigar e reativar ou aposentar integrações paradas:** Merchant Center (parado desde `2026-08-01`), Audience Syncs (`2026-09-03`), Public API `/api/v1` (`2026-09-16`) e tabelas legadas de alto volume sem retenção (`merchant_product_statuses` 1,41M linhas, `events` 1,19M, `visitors` 768k, `attribution_cookies` 405k congelada desde `2026-06-18`).

### P3 — Performance e Higiene de Banco/Dependências
13. **Otimizar Advisors de Performance do Supabase:** envolver `auth.*()` em `(select auth.*())` nas 44 policies (`auth_rls_initplan`), consolidar 33 policies permissivas duplicadas, remover 2 índices duplicados em `sessions`, auditar 84 índices sem uso e adicionar índices nas 57 FKs críticas.
14. **Higiene geral:** ativar *Leaked Password Protection* no Supabase Auth, remover tabela de backup sem PK (`agency_report_contracts_backup_20261003`), mover extensão `vector` do schema `public`, pinar versões exatas em `apps/api/requirements.txt` e direcionar logs `INFO` do Python para `stdout` (para não poluir o filtro `error` do Railway).

---

## 6. O que Não Foi Possível Verificar e Qual Acesso Faltou

1. **Vercel (Dashboard, Deployments e Env Vars de Produção do `apps/web`):** não há MCP/CLI da Vercel conectado nesta sessão. Não foi possível inspecionar diretamente as env vars configuradas em produção na Vercel (ex.: `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `NEXT_PUBLIC_API_URL`, `AGENCY_API_PLATFORM_KEY`) nem logs de erro SSR/Edge das últimas semanas.
2. **Teste End-to-End Autenticado no Painel do Cliente (Browser/Login Real):** sem credencial de usuário de teste de portal (`client_users` / `client_members`), o fluxo visual de login (`/portal/login`) e renderização das telas em `https://track.noroia.com.br/portal/*` não foi exercitado interativamente; a análise de isolamento foi feita de forma estática e conclusiva sobre `pg_policies`, `role_table_grants`, `pg_proc`, `proxy.ts` e `portal-auth-policy.ts`.
3. **Runtime Externo do Hermes / Agency OS (Hostinger):** sem acesso ao servidor da Hostinger onde o Hermes roda, não foi possível confirmar se algum script do Hermes acessa diretamente o Postgres/Supabase fora dos endpoints `/agency/v1/*` e `/agency/ingest/*`.
4. **Status Live da Instância Evolution API (WhatsApp):** embora `EVOLUTION_API_URL`/`KEY`/`INSTANCE` existam no Railway, não fizemos chamada externa à instância Evolution (regra de auditoria read-only + ausência de acesso direto de rede no sandbox); portanto, se a instância WhatsApp está conectada hoje é **DESCONHECIDO**.
5. **Permissões e Status Reais dentro dos Painéis Externos (Meta Business Manager, Google Cloud Console / OAuth Consent Screen, Google Search Console, Shopify Admin, Fireflies Webhook Logs):** verificamos apenas o reflexo observado nos logs do Railway e nos registros de saúde no Supabase (`clients.*_health`, `core_data_sources`, `core_fireflies_events`).
6. **Valores das Flags Não-Secretas no Railway (`GA4_DISPATCH_MODE`, `CONVERSION_SENDS_DISABLED`, `CONVERSION_SENDS_ALLOW`, `ENABLE_EMBEDDED_SCHEDULER`):** respeitando a regra de nunca exibir valores de variáveis de ambiente, seu estado operacional foi inferido exclusivamente pelos logs do worker e pelos registros reais de `tracking_order_matches` (`ga4_send_result='sent'` para Enutri e `send_guard` bloqueando LK Sneakers).


---

## 7. Registro de Remediação P0 (Migration `094`) e Validação Pós-COMMIT

- **PR de Código/BFF mergeado na `main`:** PR #83 (`21372ac`) — BFF autenticado `GET /api/orders/stats`, migração de `dashboard/page.tsx` e `pedidos/page.tsx`, e guard de `agency_members` em `apps/web/proxy.ts`.
- **Deploy Produção Vercel (`ecommerce-tracking-ia`):** `dpl_DxduJ3id61Fya8sxjNSaczNS1EZ2` → **`READY`** (`target: production`, commit `21372ac`).
- **Data e hora do `COMMIT` da Migration `094` em Produção (`tucvziseomxiptkcremv`):** **`2026-12-04 18:59:08.265564+00`** (`2026-12-04 15:59:08 BRT`, evidenciado via `public.audit_log` no `UPDATE` de limpeza da `Colab55`).
- **Versão aplicada:** `094_p0_security_rls_hardening` (versão revisada com `meta_token_health = 'invalid'` e `google_ads_token_health = 'invalid'` para `Colab55`, `has_meta_tok = false`, `has_gads_tok = false`).

### 7.1 Testes Externos Somente Leitura Pós-`094` (`legacy anon` + `sb_publishable`)
Todos os **18 testes externos** contra `https://tucvziseomxiptkcremv.supabase.co/rest/v1/*` (9 endpoints × 2 chaves públicas) retornaram **`HTTP 401`** com código Postgres **`42501` (`permission denied`)**:

| Método | Endpoint | `NEXT_PUBLIC_SUPABASE_ANON_KEY` (legacy `anon`) | `sb_publishable` (usada em 24/11) |
| :--- | :--- | :--- | :--- |
| `GET` | `/rest/v1/clients` | `HTTP 401` (`184 bytes`, `42501`) | `HTTP 401` (`184 bytes`, `42501`) |
| `GET` | `/rest/v1/orders` | `HTTP 401` (`182 bytes`, `42501`) | `HTTP 401` (`182 bytes`, `42501`) |
| `GET` | `/rest/v1/visitors` | `HTTP 401` (`186 bytes`, `42501`) | `HTTP 401` (`186 bytes`, `42501`) |
| `GET` | `/rest/v1/tracking_events` | `HTTP 401` (`200 bytes`, `42501`) | `HTTP 401` (`200 bytes`, `42501`) |
| `GET` | `/rest/v1/webhook_deliveries` | `HTTP 401` (`206 bytes`, `42501`) | `HTTP 401` (`206 bytes`, `42501`) |
| `GET` | `/rest/v1/client_users` | `HTTP 401` (`194 bytes`, `42501`) | `HTTP 401` (`194 bytes`, `42501`) |
| `GET` | `/rest/v1/agency_members` | `HTTP 401` (`198 bytes`, `42501`) | `HTTP 401` (`198 bytes`, `42501`) |
| `POST` | `/rest/v1/rpc/delete_ghost_orders` | `HTTP 401` (`106 bytes`, `42501`) | `HTTP 401` (`106 bytes`, `42501`) |
| `POST` | `/rest/v1/rpc/orders_revenue_sum` | `HTTP 401` (`105 bytes`, `42501`) | `HTTP 401` (`105 bytes`, `42501`) |

### 7.2 Supabase Security Advisors — Antes vs. Depois da `094`
- **`ERROR security_definer_view`:** `2` → **`0`** (`geo_brand_overview` e `geo_top_sources` com `security_invoker=true`).
- **`WARN anon_security_definer_function_executable`:** `13` → **`0`** (100% eliminados).
- **`WARN authenticated_security_definer_function_executable`:** `13` → **`1`** (apenas `public.get_user_client_ids()`, mantida intencionalmente como helper RLS para evitar recursão em `clients`; `get_user_agency_ids()` convertida para `SECURITY INVOKER`).
- **`WARN function_search_path_mutable`:** `13` → **`7`** (todas as 6 funções `SECURITY DEFINER` corrigidas; 7 remanescentes são funções `SECURITY INVOKER` fora do escopo P0).

### 7.3 Validação do BFF `GET /api/orders/stats` em Produção
- **Sem sessão (produção `dpl_DxduJ3id61Fya8sxjNSaczNS1EZ2`):** `GET /api/orders/stats?mode=revenue_sum&clientId=3e20e8b9-...` → **`HTTP 401`** `{"error":"Unauthorized"}`.
- **Com sessão autenticada (evidência em `edge_logs` do Supabase):** `2026-12-04T18:46:50.950Z` — chamada real originada da Vercel (`Amazon Data Services Northern Virginia` / `iad1`) executando `POST /rest/v1/rpc/new_returning_stats` com `role = service_role` → **`HTTP 200`**.
