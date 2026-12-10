# Anexo Técnico AI Presence — LK Sneakers

> **[ANEXO TÉCNICO · RASCUNHO INTERNO — NÃO ENVIADO AO CLIENTE]**
> - **Versão para o cliente (2 páginas, linguagem simples):** [`docs/ai-presence/relatorio-lk-cliente-rascunho-2026-12.md`](relatorio-lk-cliente-rascunho-2026-12.md)
> - **Status:** `DRAFT_FOR_REVIEW` (`approved_for_delivery = false`) — aguarda revisão e aprovação do Maicon antes de qualquer compartilhamento externo.
> - **Cliente:** LK Sneakers (`lksneakers.com.br`) · Vertical: E-commerce (Shopify + Simprosys)
> - **Linha de base:** 12/11/2026 a 09/12/2026 · **Audit ID:** `1100e549-6af5-4ce2-987a-716de5f06365` (executado em 10/12/2026)

---

## 1. Resumo Executivo

| Indicador | Resultado | Observação |
| --- | --- | --- |
| **Presence Score** | **45,5 / 100** | Diagnóstico definitivo (`score_is_provisional = false`) |
| **Cobertura ponderada** | **88%** | Confiança **HIGH** (apenas `rep.reviews` sem integração autorizada) |
| **Findings abertos** | **9** | **4 HIGH · 4 MEDIUM · 1 LOW · 0 CRITICAL** |
| **Presença em IAs (sem marca)** | **59,4%** (19/32) | Faixa **WARN** (`PASS ≥ 70%`, `WARN 30–70%`, `FAIL < 30%`) · SoV **12,4%** |
| **Tráfego de IAs no GA4 (12/11–09/12/2026, 28d)** | **1.641 sessões · 5 compras · R\$ 9.097,45** | Exclusivamente sessões com `sessionSource` de IA por **atribuição de sessão no GA4** (`43` key events: `5 purchase`, `36 begin_checkout`, `2 carrinho`) — não representa receita causada pelas IAs |

### Notas por Área

| Área | Nota | Status | Resumo |
| --- | --- | --- | --- |
| **AI Visibility** | **50,0 / 100** | Atenção (`WARN`) | Forte em descoberta de categoria (`70,8%`), fraca em comparação (`25,0%`) e no Gemini (`12,5%`) |
| **Google Commerce** | **18,8 / 100** | Crítico | Online tem `99,74%` aprovado, mas `35,3%` sem GTIN e `0%` com `custom_label_0..2`; canal Local 100% travado por `store_code` |
| **SEO Técnico & GEO** | **50,0 / 100** | Atenção | `robots.txt` libera 6/6 bots (`PASS`), porém `schema.product` apresentou `2/3` PDPs inválidas (`1/3` válida) e LCP mobile está em `3,2 s` |
| **Local & Reputação** | **Dados insuficientes** | `UNKNOWN` | Sem integração autorizada de avaliações (`rep.reviews`) |
| **Rastreamento** | **Rastreamento funcionando** | `PASS` | GA4 rastreando tráfego/receita de IAs e Search Console conectado |

---

## 2. Presença nas IAs → Tráfego e Receita (Período de 28 dias: 12/11/2026 a 09/12/2026)

> **Esclarecimento sobre os números de GA4:** os números abaixo (**1.641 sessões**, **5 compras** e **R\$ 9.097,45**; `43` eventos de conversão no total: `5 purchase`, `36 begin_checkout` e `2 ads_conversion_Carrinho_de_compras_1`) correspondem **exclusivamente ao tráfego vindo de ferramentas de IA** no período de **12/11/2026 a 09/12/2026 (28 dias)**, filtrado na GA4 Data API por `sessionSource` nos domínios de IA monitorados (`chatgpt.com`, `chat.openai.com`, `perplexity.ai`, `gemini.google.com`, `claude.ai`, `copilot.microsoft.com`, `bard.google.com`, `you.com`, `phind.com`; propriedade `348553567`). Trata-se estritamente de **atribuição de sessão no GA4** (sessões iniciadas com referrer de IA), **não de receita causada pelas IAs** — associação observada, sem atribuição causal automática.

| Etapa | Métrica | Fonte |
| --- | --- | --- |
| **1. Presença nas IAs (sem marca)** | **59,4%** (19/32 respostas · SoV 12,4%) | DataForSEO Camada 1 (coleta 10/12/2026 · 4 superfícies) |
| **2. Sessões vindas de IAs (atribuição de sessão GA4)** | **1.641 sessões** (exclusivamente origens de IA) | GA4 (`348553567`, 12/11/2026–09/12/2026) |
| **3. Compras e Receita por atribuição de sessão de IA (GA4)** | **5 compras** · **R\$ 9.097,45** *(ticket médio R\$ 1.819 · 43 key events no total; atribuição de sessão, não causalidade)* | GA4 (`348553567`, 12/11/2026–09/12/2026) |

*Nota — Busca Orgânica (Google Search Console, fora do funil de IA): histórico disponível em `search_console_daily_snapshots` cobre 12 dias (`27/11/2026` a `08/12/2026`: `154.765` impressões e `2.916` cliques orgânicos no Google; API pública ainda retorna `0` linhas para `AI_OVERVIEW`, mantendo exportação manual do painel quando necessário).*

---

## 3. Quick Wins Priorizados (Plano de Ação Inicial)

| # | Prioridade | Problema (Evidência) | Responsável | Ação Recomendada |
| --- | --- | --- | --- | --- |
| 1 | **HIGH** | **Canal Online — 35,3% sem GTIN** (`3.417` de `9.685` SKUs online; `26,6%` do total geral sem GTIN) | Plataforma E-commerce | Preencher GTIN/EAN dos tênis no cadastro Shopify/Simprosys ou via feed complementar para elevar elegibilidade em Shopping, PMax, comparativo de preço e IAs. |
| 2 | **HIGH** | **Canal Online — 0% com `custom_label_0..2`** (`0` de `9.685` SKUs) | NoroLabs Mídia | Criar regras no feed complementar para rotular curva ABC / mais vendidos, faixa de preço e giro, destravando segmentação de lances na PMax. |
| 3 | **MEDIUM** | **Schema `Product + Offer` ausente/inválido (`2/3` PDPs inválidas, `1/3` válida)** — inválidas: `/products/kasina-x-nike-air-max-1-won-ang-grey` e `/products/nike-sb-dunk-low-court-purple` *(válida: `/products/air-jordan-1-high-chicago-lost-and-found`)* | Desenvolvimento | Corrigir o template JSON-LD das páginas de produto no tema Shopify para emitir `@type: Product` com `offers`, `price`, `priceCurrency`, `availability` e `sku`/`gtin`. |
| 4 | **HIGH** | **Canal Local 100% bloqueado/pendente (`9.435/9.435` SKUs)** por `local_requires_review` (ausência de `store_code`) | Plataforma E-commerce | Decidir se haverá operação de Local Inventory Ads: se sim, vincular `store_code` ao Google Business Profile e concluir verificação; se não, desativar o envio do canal local no Simprosys para limpar o ruído de `9.435` erros. |
| 5 | **MEDIUM** | **LCP Mobile em 3,2 s** (`3.151 ms`, meta CWV ≤ `2,5 s`; performance geral `93/100`, Desktop `100/100` e `0,5 s`) | Desenvolvimento | Otimizar imagem hero acima da dobra no mobile (`preload`, WebP/AVIF, reduzir bloqueio de renderização) para ficar abaixo de `2,5 s`. |
| 6 | **MEDIUM** | **Presença em IAs sem marca em 59,4%** (`categoria 70,8%`, mas `comparacao 25,0%` e Gemini `12,5%`) | NoroLabs SEO/GEO | Criar páginas citáveis comparativas (guias de autenticidade, tabelas de numeração/modelos, FAQ direto) e reforçar menções em fontes terceiras de streetwear. |
| 7 | **MEDIUM** | **25 erros pontuais no Feed Online (`0,26%`)** (`19` reprovados; `9.660/9.685` aprovados) | NoroLabs Mídia | Corrigir violações pontuais (`attribute_violating_content_quality_policy`: 14; `attribute_pending_review`: 6; `attribute_violated_discovery_ads_policy`: 4; `landing_page_error`: 1). |

---

## 4. Saúde do Feed por Canal (Online vs. Local — Snapshot 09/12/2026)

O catálogo total da LK no Merchant Center soma **19.120 SKUs** (9.685 no canal Online + 9.435 no canal Local). A separação por canal evita que problemas de inventário de loja física distorçam o diagnóstico das campanhas online:

| Métrica | Canal Online *(entra na nota)* | Canal Local *(Loja Física / LIA)* | Total Consolidado |
| --- | --- | --- | --- |
| **Total de produtos** | **9.685** | **9.435** | **19.120** |
| **Aprovados** | **9.660 (99,74%)** | **0 (0,0%)** | 9.660 |
| **Reprovados / Bloqueados** | **19 reprovados / 25 com erro (0,26%)** | **9.435 pendentes/bloqueados (100,0%)** | 9.460 |
| **Sem GTIN** | **3.417 (35,3%)** — *26,6% do total sem GTIN* | **9.435 (100,0%)** — *73,4% do total sem GTIN* | **12.852 (67,2%)** |
| **Com `custom_label_0..2`** | **0 (0,0%)** | **0 (0,0%)** | **0 (0,0%)** |
| **Causa raiz principal** | Erros pontuais de qualidade de atributo (25 SKUs) | **`store_code` ausente / inventário local não verificado (`local_requires_review`)** | — |

---

## 5. Visibilidade nas IAs — por Intenção e Superfície

### 5.1. Por Intenção (40 respostas válidas · 10 perguntas × 4 superfícies)

| Intenção | Entra na nota? | Presença | Respostas | Share of Voice | Leitura |
| --- | --- | --- | --- | --- | --- |
| **Categoria** *(descoberta sem marca)* | **Sim** | **70,8%** | 17 / 24 | **16,0%** | Boa presença em buscas de categoria (ex.: sneakers exclusivos/originais no Brasil) |
| **Comparação** *(escolha sem marca)* | **Sim** | **25,0%** | 2 / 8 | **4,3%** | Principal lacuna de GEO — perde espaço em comparativos de lojas/preços |
| **Consolidado Sem Marca (nota)** | **Sim** | **59,4%** | **19 / 32** | **12,4%** | Status **WARN** (meta `PASS ≥ 70%`) |
| **Marca** *(consultas diretas)* | **Não (informativo)** | **100,0%** | 8 / 8 | **47,1%** | Marca reconhecida quando perguntada pelo nome; exibida fora da nota |

### 5.2. Por Superfície Ativa

| Superfície | Sem Marca (nota) | Respostas (sem marca) | Share of Voice (sem marca) | Total c/ Marca |
| --- | --- | --- | --- | --- |
| **ChatGPT** (Standard) | **87,5%** | 7 / 8 | 10,0% | 90,0% (9/10) |
| **Perplexity** (Live) | **87,5%** | 7 / 8 | **19,4%** | 90,0% (9/10) |
| **Google AI Mode** (Standard) | **50,0%** | 4 / 8 | 10,0% | 60,0% (6/10) |
| **Gemini** (Standard) | **12,5%** | 1 / 8 | 14,3% | 30,0% (3/10) |

### 5.3. Domínios Mais Citados nas Consultas Sem Marca (Classificação Unificada)

1. `nike.com.br` — **Marcas** (7 menções)
2. `palmtree48.com.br` — **Lojas concorrentes** (7 menções)
3. `juicysneakers.com.br` — **Lojas concorrentes** (6 menções)
4. `90sneakers.com` — **Mídia & Blogs** *(guia editorial, não é loja)* (5 menções)
5. `artwalk.com.br` — **Lojas concorrentes** (5 menções)
6. `maze.com.br` — **Lojas concorrentes** (5 menções)
7. `newbalance.com.br` — **Marcas** (4 menções)
8. `sneakersnew.com.br` — **Lojas concorrentes** (4 menções)

### 5.4. Mapa de Fontes Citadas Onde a LK Não Apareceu (Amostra: 6/12 respostas sem marca com URL)

Das **12 respostas válidas sem marca** em que a LK não apareceu (`+1` recusa de segurança no Gemini excluída), **6 respostas** trouxeram URLs citadas (`AI Mode: 4`, `Perplexity: 1`, `ChatGPT: 1`) e **6 respostas** não retornaram URLs (`Gemini`). Ao todo foram **44 domínios únicos** (`65` citações de URL), usando a mesma classificação do relatório acima (`18` Lojas concorrentes — incluindo `thegamecollective.com.br`, `15` Mídia & Blogs — incluindo `90sneakers.com` e `cupomonline.com.br`, `6` Marketplaces, `4` Marcas e `1` Fórum `reddit.com`).

---

## 6. Lacunas de Acesso (`UNKNOWN`)

- **`rep.reviews` (Local & Reputação):** sem integração autorizada de avaliações (Google Business Profile / reviews). Enquanto não conectado, permanece explicitamente como `UNKNOWN` (nunca `PASS` nem `0`).

---

## 7. Nota de Metodologia

Coleta de visibilidade em IA (Camada 1) realizada em **4 superfícies ativas**: **ChatGPT** (Standard), **Gemini** (Standard), **Google AI Mode** (Standard) e **Perplexity** (Live), em português (`pt-BR`), ritmo de piloto de **10 perguntas por superfície** (8 consultas sem marca — 6 de categoria + 2 de comparação — e 2 consultas de marca informativas).

**Localização efetiva por superfície:** **Gemini** e **Google AI Mode** executados com localização municipal em **São Paulo cidade (`location_code 1001773`)**; **ChatGPT** e **Perplexity** executados em nível **Brasil (`location_code 2076`)**.

A superfície **Claude** permanece **desativada por padrão por configuração** (`DATAFORSEO_CLAUDE_ENABLED=false`), devido ao custo-benefício por chamada, mantendo o código preservado para eventual reativação opt-in por cliente. O check `geo.appearance` pontua exclusivamente consultas sem marca com faixas **PASS ≥ 70%**, **WARN 30–70%** e **FAIL < 30%**.

---

*Documento gerado como rascunho interno pela Noro Platform (AI Presence Piloto · 10/12/2026). Requer aprovação expressa do Maicon antes do envio ao cliente.*
