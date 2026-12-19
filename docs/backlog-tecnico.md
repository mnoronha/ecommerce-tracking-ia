# Backlog Técnico — Noro Platform

Itens registrados durante auditorias e validações em produção, mantidos fora do escopo imediato para não desviar a trilha ativa.

---

## Hermes / Runtime Externo (Hostinger)

- **[2026-12-18 · Prioridade Média] Unificação das duas filas de análise do Hermes (`analysis_requests` × `/canonical-reports/analysis-requests/pending`):**
  - Hoje existem a fila em tempo real `public.analysis_requests` (`GET`/`PATCH /agency/v1/analysis-requests`) e a fila de handoff de relatórios canônicos (`GET /agency/v1/canonical-reports/analysis-requests/pending`), ambas protegidas por `SCOPE_ANALYSIS_QUEUE`.
  - Elaborar proposta de unificação (sem aplicar ainda) quando o fluxo de relatórios canônicos estiver estável.

- **[2026-12-16 · Prioridade Média] Bloqueios `TRUSTED_SCOPE_REQUIRED` e `LK_READ_SCOPE_DENIED` no Hermes (sessões de 06/11):**
  - Os erros vêm do runtime do Hermes hospedado na Hostinger (sessões registradas em 06/11), sem chamadas correspondentes nos logs da API em produção.
  - A correção depende de auditoria do servidor/configuração na Hostinger; **não** ampliar permissões da credencial `hermes_service` no Core.

---

## Frontend (`apps/web`)

- **[2026-12-10 · Prioridade Média] Chamadas diretas legadas para `tracking.noroia.com.br` sem Bearer token (401 em paralelo ao BFF):**
  - Observado na verificação visual pós-migration `095a` em `/clients/lk-sneakers/ai-presence/pipeline`, `/clients/lk-sneakers/dashboard` e `/portal/lk-sneakers/dashboard`.
  - Componentes legados (header/sidebar/layout) ainda disparam requisições diretas do navegador para:
    - `GET https://tracking.noroia.com.br/integrations/{clientId}/status` → `HTTP 401`
    - `GET https://tracking.noroia.com.br/alerts/{clientId}?include_resolved=false&limit=50` → `HTTP 401`
    - `GET https://tracking.noroia.com.br/annotations/{clientId}` → `HTTP 401` (ex.: observado novamente em `2026-12-17`: `GET /annotations/enutri-4sph` → `401 Unauthorized` nos logs da API).
  - As chamadas equivalentes via BFF (`/api/integrations/...`, `/api/client-proxy/...`) já respondem `HTTP 200`. Migrar os chamadores restantes para rotas relativas do BFF.

- **[2026-12-10 · Prioridade Baixa] `Minified React error #418` (hydration mismatch) no dashboard:**
  - Observado no console do navegador em `/clients/lk-sneakers/dashboard` e `/portal/lk-sneakers/dashboard` (`_next/static/chunks/...`).
  - Investigar formatação dependente de locale/timezone ou render condicional no SSR vs. cliente e eliminar a divergência de hidratação.

---

## Banco de Dados / Migrations (`apps/api/migrations`)

- **[2026-12-10 · Prioridade Baixa · Agendado para ~2027-01-09] Dropar tabelas legadas `archive.geo_*` após 30 dias:**
  - A migration `095b` moveu as 6 tabelas legadas (`geo_brands`, `geo_queries`, `geo_runs`, `geo_responses`, `geo_scores`, `geo_citation_sources`) de `public` para o schema privado `archive` (sem grants para `PUBLIC`/`anon`/`authenticated`), mantendo janela de segurança de 30 dias.
  - Após 30 dias sem necessidade de restauração (~09/01/2027), remover definitivamente `archive.geo_*` (e o schema `archive` se estiver vazio) via migration dedicada com autorização escrita.

- **[2026-12-10 · Prioridade Baixa] Arquivar linhas legadas com `client_id IS NULL` em `meta_ad_attributions` e `ad_creatives`:**
  - Identificadas no levantamento de mídia em produção (`tucvziseomxiptkcremv`):
    - `meta_ad_attributions`: `581` linhas legadas (`14` anúncios, `2026-06-04` a `2026-07-31`, último sync em `2026-07-31`) com `client_id IS NULL`.
    - `ad_creatives`: `993` linhas legadas (`2026-07-10` a `2026-07-31`) com `client_id IS NULL`.
  - Ação futura (com ensaio em `ROLLBACK` e autorização escrita): confirmar ausência de referências por FK/relatórios, mover essas linhas para o schema privado `archive` (sem `DELETE` direto) e avaliar restrição `NOT NULL` em `client_id` após arquivamento.

---

## Integrações / OAuth

- **[2026-12-11 · Prioridade Baixa · Sem urgência] Renomear app da Meta usado no OAuth (`noro-whats` → `Noro Platform`):**
  - No teste do fluxo OAuth da Meta (`/api/meta/oauth/start`), a tela de consentimento da Meta exibe atualmente o nome **`noro-whats`**.
  - Ação futura (manual no painel **Meta for Developers** → App Settings → Basic → Display Name): renomear o aplicativo para **`Noro Platform`** (sem alterar App ID/Secret nem URLs de callback).

---

## Performance / Backend (`apps/api`)

- **[2026-12-15 · Prioridade Média] Avaliar agregação no banco (RPC) para `attribution_engine` e `sessionization`:**
  - Após a remoção dos tetos `.limit(5000..50000)` no PR #150, `attribution_engine` e `sessionization` passaram a paginar até dezenas de milhares de eventos/pedidos via `paginate_query`.
  - Ação futura: substituir a leitura paginada de até ~50k linhas por agregação/processamento direto em RPC no Postgres (reduzindo tráfego HTTP e uso de memória no worker).

---

## Documentação PRD v2 — Substituição de Tabelas (2026-12-16)

- **Substituição aplicada em produção (migrations `100`, `103`, `107`, `108`):**
  - `product_catalog` (especificada no PRD v2) foi implementada pelo par normalizado `catalog_variants` + `catalog_variant_offers` (`100_lk_catalog_variants.sql`).
  - `opportunities` e `opportunity_rules_config` foram substituídas pela fila operacional `internal_action_queue` (`103`), `shadow_opportunities` (`105`/`106`) e `grouped_task_executions` (`107`).
  - `opportunity_events` e `opportunity_results` (`108_opportunity_results_and_events.sql`) operam ligadas a `internal_action_queue` e `grouped_task_executions` sem refatorar a fila, alimentando o Command Center e o bloco `weekly_value` do relatório semanal canônico.

---

## Data Contract v1.1 — Identificador Canônico de Cliente

- **[2026-12-18 · Prioridade Média · Backlog (sem aplicar agora)] Mapear usos de `slug` (`enutri`), `pixel_id` (`enutri-4sph`) e `UUID` (`clients.id`) como `client_id`:**
  - Hoje a plataforma mistura os 3 identificadores entre tabelas e rotas (ex.: `core_data_sources.client_id` e `core_tasks.client_id` usam `slug`; `orders`, `ad_spend`, `core_daily_reconciliation`, `analysis_requests` usam `UUID`; rotas `/ga4/{pixel_id}` e `/annotations/{pixel_id}` usam `pixel_id`; Agency API v1 aceita os três em `_load_client_meta`).
  - Ação futura (Data Contract v1.1): levantar mapa completo de colunas/rotas e propor identificador canônico único (com plano de compatibilidade e migração gradual sem quebra).





---

## Banco de Dados Micro — Backlog Aprovado (2026-12-19)

- **[2026-12-19 · Após semana de 21/12] Merchant Center em delta (gravar só o que mudou):**
  - Substituir o snapshot completo diário em `merchant_products*` por `merchant_products_current` (com `content_hash`) + `merchant_product_changes` (gravação apenas em mudanças de preço/estoque/status/título), reduzindo ~97% das escritas diárias.
- **[2026-12-19 · Janeiro, após LK estável] Fase 2 — Parar gravação dupla em `events` e `visitors`:**
  - Plano detalhado prévio obrigatório (impacta atribuição, públicos de mídia e LGPD) antes de desligar os writers legados (`pixel.py`, `ecommerce_webhooks.py`, `writer.py`) e migrar leituras para `tracking_events` / `tracking_identities`.
- **[2026-12-19 · D-12 · Em execução] Desativação e remoção definitiva da tabela legada `public.events` (`1,9 GB`):**
  - Leitores (`tracking_reconciliation.py`, `profitability.py`) migrados para `webhook_deliveries` + `orders`; escritores (`pixel.py`, `ecommerce_webhooks.py`) desligados; 0 referências no código e 0 dependentes no banco.
  - Pós-deploy: revogação de privilégios (`INSERT/UPDATE/SELECT`) + 2h de observação sem erros nem acessos em `pg_stat_user_tables` → `DROP TABLE public.events` + `VACUUM` na madrugada de domingo `20/12` (nunca segunda de manhã).
  - Backup `events_older_90d_2026-04-16_to_2026-06-18.jsonl.gz` contém PII (`customer.email/phone/name/address`, `metadata.ip/user_agent/gclid/fbp/fbc`); criptografado localmente em AES-256 em pasta restrita, sem upload para nuvem, agendado para remoção definitiva em **`2027-01-18`**.
  - A tabela `public.visitors` (`506 MB`) permanece para **janeiro** (após LK estável, com plano detalhado de atribuição, públicos e LGPD antes).
