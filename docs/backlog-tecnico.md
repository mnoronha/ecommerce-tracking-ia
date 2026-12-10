# Backlog Técnico — Noro Platform

Itens registrados durante auditorias e validações em produção, mantidos fora do escopo imediato para não desviar a trilha ativa.

---

## Frontend (`apps/web`)

- **[2026-12-10 · Prioridade Média] Chamadas diretas legadas para `tracking.noroia.com.br` sem Bearer token (401 em paralelo ao BFF):**
  - Observado na verificação visual pós-migration `095a` em `/clients/lk-sneakers/ai-presence/pipeline`, `/clients/lk-sneakers/dashboard` e `/portal/lk-sneakers/dashboard`.
  - Componentes legados (header/sidebar/layout) ainda disparam requisições diretas do navegador para:
    - `GET https://tracking.noroia.com.br/integrations/{clientId}/status` → `HTTP 401`
    - `GET https://tracking.noroia.com.br/alerts/{clientId}?include_resolved=false&limit=50` → `HTTP 401`
    - `GET https://tracking.noroia.com.br/annotations/{clientId}` → `HTTP 401`
  - As chamadas equivalentes via BFF (`/api/integrations/...`, `/api/client-proxy/...`) já respondem `HTTP 200`. Migrar os chamadores restantes para rotas relativas do BFF.

- **[2026-12-10 · Prioridade Baixa] `Minified React error #418` (hydration mismatch) no dashboard:**
  - Observado no console do navegador em `/clients/lk-sneakers/dashboard` e `/portal/lk-sneakers/dashboard` (`_next/static/chunks/...`).
  - Investigar formatação dependente de locale/timezone ou render condicional no SSR vs. cliente e eliminar a divergência de hidratação.
