# PRD — AI Presence: diagnóstico e posicionamento em IA, Google e SEO (Noro Platform)

Nov 30, 2026 · @Norolabs

## Resumo e decisão

O AI Presence passa a ser o serviço de diagnóstico e posicionamento da NoroLabs em IA, Google e SEO, e é construído como um módulo dentro da Noro Platform — não um sistema separado.

- **O que faz:** descobre por que a empresa não aparece (ou aparece mal) quando alguém procura o que ela vende no Google, no Shopping, no Maps e nas IAs; mostra a evidência; prioriza o que corrigir; acompanha a evolução mês a mês.
- **O que absorve:** o monitoramento de GEO (50 consultas em 4 IAs), que estava desenhado mas nunca rodou em produção, vira uma das cinco áreas do serviço, agora coletado pelo DataForSEO. O nome "Growth Audit" deixa de existir como marca.

| Camada | Papel no AI Presence |
| --- | --- |
| AI Presence (módulo) | Diagnóstico: detectar, medir, explicar, priorizar, recomendar |
| Agency OS / Hermes | Decisão e operação: recommendation → decision → approval → action → execution → outcome → learning |
| Noro Platform | Cockpit: o cliente e o operador veem score, findings, plano e evolução |
| Notion | Camada humana (Client Truth) |
| Obsidian | Só conhecimento aprovado; nunca recebe diagnóstico bruto |

O AI Presence não implementa aprovação, tarefas, execução, rollback, outcomes nem learning — tudo isso é do Agency OS.

## Problema e proposta de valor

A descoberta de produtos e serviços se espalhou entre busca do Google, Shopping, Performance Max, Perfil da Empresa no Google, resultados orgânicos e respostas de IA (ChatGPT, Gemini, AI Mode, Perplexity). Todos dependem dos mesmos ativos: catálogo, dados estruturados, identidade da empresa, conteúdo, reputação, acesso técnico e mensuração.

O cliente hoje não sabe onde estão os problemas, quais importam, que canal cada um afeta, o que corrigir primeiro e se a correção funcionou.

**O AI Presence entrega:**

1. Diagnóstico estruturado com evidência.
2. Score de prontidão (Presence Score, 0–100) e nota por área.
3. Cobertura e confiança do diagnóstico, sempre ao lado do score.
4. Plano priorizado, com responsável por item.
5. Acompanhamento mensal contra uma linha de base.

**O que não promete:** causalidade direta entre score e faturamento. O score mede a qualidade e a prontidão dos ativos; o impacto comercial é observado e acompanhado pelo Agency OS, sem atribuição automática.

## Posicionamento e diferenciais

O software de monitoramento de IA e de otimização de feed já é barato e abundante. O AI Presence só se justifica como serviço feito pela NoroLabs e ligado à receita, nunca como mais um painel.

| Alternativa no mercado | O que faz | Preço | Limite |
| --- | --- | --- | --- |
| HubSpot AEO | Presença da marca em ChatGPT, Gemini e Perplexity, share of voice, recomendações | US$ 50/mês (25 prompts) | Monitora e recomenda; o cliente executa |
| Semrush AI Visibility Toolkit | Acompanhamento de prompts, auditoria do site para IA | US$ 99/mês (25 prompts, 1 domínio) | Idem |
| Peec AI | Monitoramento multi-IA para agências | A partir de US$ 95/mês | Idem |
| Radar GEO da RD Station | Diagnóstico de presença nas IAs | Gratuito | Só diagnóstico |
| Apps de feed para Shopify (Criterion, FeedShine, DataFeedWatch e outros) | Reescrevem títulos e descrições com IA, auditam o feed | De gratuito a cerca de US$ 50/mês | Não ligam à PMax nem à receita; o cliente opera |
| Google Product Studio | Gera títulos e descrições de produtos | Gratuito | Ferramenta, sem estratégia |
| Agências de GEO (Conversion, GeoStack e outras) | Conteúdo e SEO para IA | Contrato de agência | Foco em marcas médias e grandes; não mexem em feed, PMax nem tracking |

**O que não é diferencial:** o score, o monitoramento, o diagnóstico e a otimização de títulos com IA. Qualquer cliente compra isso por menos de US$ 100/mês.

**O que é diferencial:**

1. **Presença ligada à receita:** visibilidade nas IAs → sessões vindas de IA → conversões → receita, com tracking server-side (Noro Track) e MER. As ferramentas param na visibilidade.
2. **Feito pela NoroLabs:** diagnóstico e implementação na mesma casa (feed, PMax, schema, Perfil da Empresa, conteúdo).
3. **Integrado ao tráfego pago:** as correções de feed melhoram a PMax que a NoroLabs já gere, com resultado medido em semanas.
4. **Local e regulado:** GEO para clínicas e e-commerces do interior, com consultas localizadas em Rio Preto e revisão das regras do CFM.

**Para quem:** PMEs de e-commerce e clínicas que já são clientes de tráfego da NoroLabs (venda de expansão) e prospects dessas verticais (diagnóstico externo gratuito como porta de entrada). Quem quer só uma ferramenta deve ser indicado ao HubSpot AEO ou a um app de feed.

## Avaliação: faz sentido desenvolver?

Sim, com escopo enxuto. O valor está no serviço e na ligação com a receita, não no software.

- **Valor para os clientes:** retorno rápido e mensurável no Google Shopping e na PMax (feed), presença local nas IAs para clínicas e prova em receita, não só em score.
- **Valor para a NoroLabs:** retenção e expansão da base de tráfego, diferenciação regional, reforço da tese "saber de onde vem cada real" e custo de ferramenta baixo (cerca de US$ 10 a 20 por cliente por mês).
- **O que não construir:** monitoramento sofisticado próprio, editor de feed próprio ou gerador de títulos próprio. Usar DataForSEO, a API do Google Product Studio (gratuita), Search Console, GA4 e o código técnico já existente. O software da NoroLabs é a camada fina que junta essas peças, prioriza e liga à receita.
- **Riscos:** o cliente comparar o preço com uma ferramenta de US$ 50 (mitigação: vender serviço e receita, não painel); tempo do operador (mitigação: limite de horas por plano e Fase 0 com só 3 pilotos); execução manual até existir o executor do Agency OS.
- **Veredito:** seguir para a Fase 0. A decisão de construir a Fase 1 depende dos critérios técnico, operacional e comercial dos pilotos.

## Escopo: as cinco áreas

O serviço analisa cinco áreas; o peso de cada uma muda conforme a vertical. Áreas que não se aplicam ficam como NOT\_APPLICABLE e não entram no score.

| Área | Pergunta que responde | E-commerce | Clínica |
| --- | --- | --- | --- |
| AI Visibility | A marca aparece quando alguém pergunta às IAs? Quem aparece no lugar? | Alta | Alta |
| Google Commerce | O catálogo está apto a vender no Shopping e na PMax? | Alta | Não se aplica |
| SEO Technical | Google e IAs conseguem rastrear, ler e entender o site? | Média | Média |
| Local & Reputation | Perfil da Empresa completo? Avaliações suficientes, recentes e respondidas? | Baixa | Alta |
| Measurement | Dá para medir de onde vêm os clientes, inclusive das IAs? | Média | Média |

Fora do escopo: Meta Ads, criativos, gestão de lances e orçamento, e implementação de protocolos de compra por agentes (UCP/ACP) — esta última fica com a plataforma da loja.

## O que a NoroLabs entrega

O sistema só analisa; quem implementa é a NoroLabs, com trabalho manual apoiado por IA. É isso que separa o AI Presence de uma ferramenta.

| Área | O sistema faz (automático) | A NoroLabs implementa | Fica com o cliente ou o desenvolvedor dele |
| --- | --- | --- | --- |
| Visibilidade nas IAs | Mede aparição, fontes citadas e concorrentes nas IAs | Cria conteúdo citável: perguntas frequentes, comparativos, páginas por categoria ou procedimento | Aprovar o conteúdo |
| Google Shopping e PMax | Encontra reprovações, atributos faltando, títulos fracos e termos irrelevantes | Otimiza títulos e descrições (sugestões da API do Product Studio, revisadas), aplica por feed complementar, cria rótulos por margem e mais vendidos, ajusta a PMax | Fornecer dados que só ele tem, como o GTIN no cadastro |
| SEO técnico e GEO | Encontra schema quebrado, robôs bloqueados, conteúdo só em JavaScript, ausência no Bing | Gera e aplica o código onde tem acesso (WordPress, tema Shopify): schema, robots.txt, `llms.txt`, Bing Webmaster | Aplicar em plataformas fechadas e otimizar velocidade, via desenvolvedor |
| Local e reputação | Mede o Perfil da Empresa no Google, avaliações e respostas | Otimiza o perfil, redige respostas às avaliações (com revisão do CFM), monta o fluxo de pedido de avaliação pelo WhatsApp | Autorizar respostas e pedidos de avaliação |
| Mensuração e receita | Detecta falhas de tracking e liga presença a sessões, conversões e receita | Corrige o tracking (Noro Track, GA4 server-side) | — |

O serviço em três partes: **diagnóstico automático**, **implementação pela NoroLabs** e **acompanhamento mensal** com efeito em tráfego e receita. A execução automática (com aprovação) fica para quando o executor do Agency OS existir.

## Planos comerciais

Os preços atuais do AI Presence (R$ 2.500 único, R$ 5.000 e R$ 9.000 mensais) foram pensados para marcas maiores. A proposta revisada abaixo separa diagnóstico, implementação e acompanhamento, e cria um complemento ao contrato de tráfego para PMEs. Os valores ficam a definir depois dos pilotos; como a implementação é trabalho da NoroLabs, todo plano mensal tem limite de horas.

| Oferta | Para quem | O que inclui | Cobrança |
| --- | --- | --- | --- |
| Diagnóstico externo | Prospects | Diagnóstico só com a URL e os 3 maiores problemas | Gratuito (ferramenta de venda) |
| Diagnóstico conectado | Clientes e prospects qualificados | Diagnóstico completo, score, plano priorizado e reunião de apresentação | Único, a definir (referência atual: R$ 2.500) |
| Implementação inicial | Depois do diagnóstico | Correção dos problemas priorizados: feed, schema, Perfil da Empresa, conteúdo, tracking | Projeto fechado, a definir pelo tamanho do catálogo ou do site |
| AI Presence Essencial | Clientes de tráfego PME (complemento ao contrato) | Reauditoria mensal, alertas, painel com presença → receita e um limite de horas de correções por mês | Mensal, a definir |
| AI Presence Completo | Clientes maiores | Tudo do Essencial + produção de conteúdo e otimização contínua do feed, com limite de horas maior | Mensal, a definir (referências atuais: R$ 5.000 e R$ 9.000) |

**Execução:** até existir o executor do Agency OS, toda implementação é feita manualmente pela NoroLabs, com IA apoiando a geração de títulos, schema e conteúdo. Nenhum plano promete execução automática.

**Regra comercial:** o AI Presence não é vendido como painel nem como "só relatório". O preço se justifica pela implementação e pela ligação com receita. Quem só quer uma ferramenta é indicado ao HubSpot AEO ou a um app de feed.

## Arquitetura

```text
Fontes de dados (leitura): Site (crawl) · Merchant · Google Ads · GA4 · Search Console · Perfil da Empresa · PageSpeed · DataForSEO (IAs)
        │
        ▼
Noro Platform — módulo AI Presence (NOVO):
  Motor de checks (noro_presence, somente leitura) → Presence Score (cobertura e confiança) → Findings (fingerprint e ciclo de vida) → Cockpit (score, plano, evolução; já existe)
        │ só findings OPEN ou REGRESSED
        ▼
Agency OS / Hermes (já existe): Recommendation canônica → Decisão e aprovação → Ação e execução → Outcome e learning
        │ outcomes voltam ao Cockpit            │ só learning aprovado
        ▼                                       ▼
     Cockpit                                Obsidian
```

O módulo lê as fontes, calcula score e findings e mostra tudo no cockpit; só findings novos ou que regrediram viram recommendation, e daí em diante decisão, execução e learning são do Agency OS.

## Ponto de partida: o que já existe (auditoria de 04/12)

A auditoria de 04/12/2026 mostrou que a coleta nas IAs nunca rodou, mas boa parte das peças já está no código. O caminho mais curto é ativar e unificar, não construir do zero.

| Componente | Onde está | Estado | O que falta | Esforço |
| --- | --- | --- | --- | --- |
| Tráfego vindo de IA no GA4 | `services/ga4_reporting.py` (`fetch_ai_traffic`) | Funciona em 5 de 6 clientes | Passar pelo BFF; ampliar a lista de domínios de IA | Baixo |
| SEO técnico (robots.txt, llms.txt, schema) | `routers/technical_seo.py`, `robots_validator`, `schema_auditor` | Funciona no backend | Página do AI Presence chama a API sem token; corrigir pelo BFF | Baixo |
| Modelos de consulta | `ai_presence_prompt_templates` (40) | Populado | Revisar por vertical | Baixo |
| Coleta nas IAs via DataForSEO | `dataforseo_client.py`, `ai_visibility_collector.py`, jobs semanais | Só código, sem credenciais | Configurar credenciais e configuração por cliente | Baixo |
| Search Console | `services/search_console.py` | Quebrado: falta o escopo `webmasters.readonly` | Adicionar escopo e reautenticar clientes | Baixo |
| Merchant Center | `services/merchant_center.py` | Parado desde 01/08/2026 | Diagnosticar a causa (provável migração para a Merchant API) | Médio |
| Esquema de dados de GEO | `geo_*` (sem código no repositório) e `ai_visibility_*` (com código) | Ambos vazios | Manter `ai_visibility_*`, aposentar `geo_*` | Médio |
| Pipeline próprio com 4 APIs de IA | — | Não existe | Não construir: o DataForSEO já consulta ChatGPT, Claude, Gemini e Perplexity | — |
| Worker, locks e observabilidade | `app/worker.py`, `core_job_runs` | Em produção | Registrar os jobs do AI Presence | Baixo |

**Decisões tomadas a partir da auditoria:**

- **Coleta nas IAs:** DataForSEO (LLM Responses) pelo coletor que já existe. Sem orquestrador próprio de 4 APIs.
- **Esquema de GEO:** família `ai_visibility_*`; a família `geo_*` é aposentada.
- **Regra de números:** painéis leem das APIs em tempo real; relatórios e diagnósticos usam snapshots imutáveis e datados, como o Core já faz.
- **Segurança antes de funcionalidade:** nenhuma fase começa antes da migration 095 (rodada 2 de segurança) estar aplicada em produção.

## Tipos de diagnóstico

| Tipo | Entrada | Fontes | Uso | Gera recommendation no Agency OS? |
| --- | --- | --- | --- | --- |
| External Presence Audit | URL, marca, cidade (clínicas) | Crawl do site, robots.txt, PageSpeed, pipeline GEO, dados públicos do Perfil da Empresa | Prospecção e primeira conversa | Não |
| Connected Presence Audit | Cliente com integrações autorizadas | Tudo do externo + Merchant Center, Google Ads, GA4, Search Console, Business Profile API, Noro Track | Diagnóstico pago e acompanhamento | Sim |

Audits de prospect ficam num tenant interno da NoroLabs (`tenant = norolabs_prospects`), visíveis só para o operador pelo RLS. Se o prospect vira cliente, o audit externo é vinculado ao `client_id` e serve como primeiro ponto de comparação.

## Status, score, cobertura e confiança

Todo diagnóstico mostra três números separados: Presence Score, cobertura e confiança. O score nunca aparece sozinho.

**Status de um check:**

| Status | Significado | Entra no score? |
| --- | --- | --- |
| PASS | Condição adequada | Sim (1,0) |
| WARN | Problema moderado ou oportunidade | Sim (0,5) |
| FAIL | Problema relevante | Sim (0,0) |
| UNKNOWN | Falta informação ou acesso | Não |
| NOT\_APPLICABLE | Não se aplica ao cliente | Não |
| NOT\_TESTED | Ainda não executado | Não |
| ERROR | Falha técnica ao executar | Não |

Regras: UNKNOWN ≠ FAIL; NOT\_APPLICABLE ≠ PASS; ERROR ≠ FAIL.

**Cálculo do score (scoring\_version 1):**

```latex
\text{score} = \frac{\sum (\text{peso} \times \text{valor do status})}{\sum \text{peso dos checks válidos}} \times 100
```

Severity e confidence aparecem ao lado, mas não entram na fórmula da v1.

**Dois tipos de cobertura (nomes distintos no código):**

- `audit_coverage`: peso dos checks executados ÷ peso dos checks aplicáveis. Ponderada pelo peso, não pela contagem.
- `sample_coverage`: parte do universo analisada dentro de um check (ex.: 2.450 de 2.600 produtos).

**Confiança do audit:** a menor confiança entre os checks de peso 3 executados, rebaixada um nível se `audit_coverage` ficar abaixo do limite de exibição.

**Regra de exibição:** abaixo de 60% de `audit_coverage` (valor a calibrar nos pilotos), o score aparece como "provisório". Uma área com menos de 50% de cobertura mostra "dados insuficientes" no lugar da nota. Isso impede que um prospect com quatro checks PASS receba 100/100.

**Versionamento:** cada audit registra `audit_version`, `scoring_version` e `checks_version`; cada check registra `check_version` e `methodology_version`. Mudança de limite ou de método exige nova versão, e a comparação no tempo só é feita entre versões compatíveis ou com aviso.

## Findings e integração com o Agency OS

Cada problema vira um finding com identidade estável entre audits, para que a reauditoria mensal atualize o mesmo item em vez de criar duplicatas.

**Identidade:** `finding_fingerprint = client_id + check_id + entidade` (ex.: `feed.attributes:gtin`, `schema.product:/produto/x`). Um check pode gerar vários findings.

**Ciclo de vida:**

| Estado | Quando |
| --- | --- |
| OPEN | Primeira detecção |
| RESOLVED | O check volta a PASS para aquele fingerprint |
| REGRESSED | Um finding resolvido volta a falhar |

**Regra de integração:** o audit só cria canonical recommendation no Agency OS para um fingerprint novo (OPEN) ou que regrediu (REGRESSED). Um finding que continua aberto só atualiza a evidência da recommendation existente. Audits externos (prospect) nunca criam recommendation.

```text
source = AI_PRESENCE
source_id = finding_id
fingerprint = feed.attributes:gtin
recommendation = Corrigir GTIN dos 842 produtos afetados
severity = HIGH · confidence = HIGH · owner = ECOMMERCE_PLATFORM
```

A partir daí o Agency OS controla o fluxo (decision → approval → action → execution → outcome → learning). O AI Presence não cria action.

**Responsável (owner):** NOROLABS\_MEDIA, NOROLABS\_SEO, NOROLABS\_TRACKING, CLIENT, DEVELOPER, ECOMMERCE\_PLATFORM, UNKNOWN. É o que transforma o relatório em plano de trabalho.

**Revisão regulatória:** findings de conteúdo, posts no Perfil da Empresa e respostas a avaliações na vertical clínica levam `regulatory_review = true`. Qualquer texto sugerido precisa respeitar as regras de publicidade do CFM/CRO (sem antes e depois, sem promessa de resultado, sem expor paciente) antes de seguir no Agency OS.

**Obsidian:** um resultado só chega lá pelo fluxo finding → recommendation → action → outcome → learning candidate → aprovação humana. Nunca diagnóstico bruto.

## Catálogo de checks v1

Os 9 checks marcados em **Fase 0** formam a lista mínima validada manualmente nos pilotos; os demais entram na Fase 1 se a Fase 0 mostrar que geram ação. Pesos de 1 a 3, a calibrar. Vertical: E = e-commerce, C = clínica. Camada: Ext = só URL, Con = conectado.

| ID | Área | O que verifica | Vertical | Camada | Fonte | Peso | Fase |
| --- | --- | --- | --- | --- | --- | --- | --- |
| geo.appearance | AI Visibility | Taxa de aparição nas consultas-chave | E, C | Ext | Pipeline GEO | 3 | **Fase 0** |
| geo.competitors | AI Visibility | Concorrentes CITED / RECOMMENDED / PREFERRED\_OVER\_CLIENT | E, C | Ext | Pipeline GEO | 2 | 1 |
| geo.price\_match | AI Visibility | Preço citado pela IA: MATCH / MISMATCH / NOT\_MENTIONED (não é falha) | E | Ext | GEO + crawl | 2 | 1 |
| feed.disapprovals | Google Commerce | Produtos reprovados ou com problema crítico | E | Con | Merchant API | 3 | **Fase 0** |
| feed.attributes | Google Commerce | GTIN, marca, cor, tamanho, material | E | Con | Merchant API | 3 | **Fase 0** |
| feed.titles | Google Commerce | Títulos com atributos | E | Con | Merchant API | 2 | 1 |
| feed.shipping\_returns | Google Commerce | Frete e devolução configurados | E | Con | Merchant API | 2 | 1 |
| pmax.listing\_groups | Google Commerce | Uso de grupos de listagem e custom labels | E | Con | Google Ads API | 2 | 1 |
| pmax.search\_terms | Google Commerce | Termos POTENTIALLY\_IRRELEVANT (nunca negativa automática) | E | Con | Google Ads API | 2 | 1 |
| schema.product | SEO Technical | Product + Offer válidos | E | Ext | Crawl do sitemap | 3 | **Fase 0** |
| schema.local | SEO Technical | LocalBusiness / MedicalBusiness consistente | C | Ext | Crawl | 3 | **Fase 0** |
| schema.reviews | SEO Technical | AggregateRating e Review quando aplicável | E, C | Ext | Crawl | 2 | 1 |
| schema.conflicts | SEO Technical | Schema duplicado ou conflitante | E, C | Ext | Crawl | 1 | 1 |
| access.robots | SEO Technical | Robôs do Google e das IAs liberados | E, C | Ext | robots.txt | 3 | **Fase 0** |
| access.no\_js | SEO Technical | Informação crítica no HTML sem JavaScript | E, C | Ext | Fetch sem render | 2 | 1 |
| perf.cwv | SEO Technical | Core Web Vitals mobile | E, C | Ext | PageSpeed API | 2 | 1 |
| content.faq | SEO Technical | Perguntas frequentes e conteúdo útil | E, C | Ext | Crawl + IA | 1 | 1 |
| local.gbp\_complete | Local & Reputation | Perfil da Empresa completo | C | Con | Business Profile API | 3 | **Fase 0** |
| local.nap | Local & Reputation | Nome, endereço, telefone consistentes | C | Ext | Crawl + perfil | 2 | 1 |
| rep.reviews | Local & Reputation | Quantidade, nota e recência | E, C | Con | Business Profile API / reviews | 3 | **Fase 0** |
| rep.reply\_rate | Local & Reputation | % de avaliações respondidas | C | Con | Business Profile API | 1 | 1 |
| track.ai\_sources | Measurement | GA4 identifica sessões vindas de IA | E, C | Con | GA4 Data API | 2 | **Fase 0** |
| ga4.health | Measurement | Implementação básica do GA4 | E, C | Con | GA4 Data API | 2 | 1 |
| search\_console.health | Measurement | Dados do Search Console disponíveis | E, C | Con | Search Console API | 1 | 1 |

**Checks adicionados na revisão de 04/12** (oportunidades, GEO técnico e receita). Com eles, a área SEO Technical passa a se chamar **SEO técnico e GEO**, e a área Measurement passa a se chamar **Mensuração e receita**.

| ID | Área | O que verifica | Vertical | Camada | Fonte | Peso | Fase |
| --- | --- | --- | --- | --- | --- | --- | --- |
| feed.title\_optimization | Google Commerce | Títulos e descrições com potencial de melhora; gera sugestões para revisão | E | Con | Merchant API + API do Product Studio (gratuita) | 2 | 1 |
| feed.custom\_labels | Google Commerce | Rótulos por margem, mais vendidos e sazonalidade usados na PMax | E | Con | Merchant API + Shopify | 2 | 1 |
| feed.price\_competitiveness | Google Commerce | Preço contra o mercado e produtos populares que a loja não tem | E | Con | Relatórios do Merchant | 1 | 1 |
| geo.bing\_indexing | SEO técnico e GEO | Site indexado no Bing (base usada em parte pelo ChatGPT) | E, C | Ext | Bing Webmaster / IndexNow | 2 | 1 |
| geo.citable\_content | SEO técnico e GEO | Conteúdo citável: respostas diretas, perguntas como títulos, tabelas comparativas | E, C | Ext | Crawl + análise por IA | 2 | 1 |
| geo.offsite\_mentions | SEO técnico e GEO | Menções da marca em sites de terceiros e diretórios usados como fonte pelas IAs | E, C | Ext | DataForSEO (fontes citadas) | 2 | 1 |
| gsc.ai\_impressions | Mensuração e receita | Impressões e cliques em AI Overviews e AI Mode por página | E, C | Con | Search Console | 2 | 1 |
| revenue.ai\_attribution | Mensuração e receita | Sessões vindas de IA ligadas a conversões e receita, contra a linha de base | E, C | Con | GA4 + Shopify + Noro Track | 3 | 1 |

**Teste de resultado do feed:** produtos com títulos otimizados são comparados, no mesmo período, com produtos que não foram alterados (impressões, cliques e conversões). É a prova mais rápida de valor para o cliente.

**Contrato de um check:**

```text
run(context) -> {
  status, severity (LOW|MEDIUM|HIGH|CRITICAL), confidence (LOW|MEDIUM|HIGH),
  sample_coverage, findings[], evidence, recommendation, metadata
}
```

## Metodologia de visibilidade nas IAs

A visibilidade nas IAs é medida em três camadas, da presença ao resultado. As fontes são o DataForSEO (pago por uso) e o Search Console e o GA4 (gratuitos); nenhuma ferramenta com mensalidade.

| Camada | Pergunta que responde | Fonte | Custo |
| --- | --- | --- | --- |
| 1. Presença nas respostas | A marca é citada ou usada como fonte? Quem aparece no lugar? | DataForSEO: LLM Scraper (ChatGPT e Gemini — fila Standard), SERP API do AI Mode (Google — fila Standard) e LLM Responses (Perplexity — Live). *Superfície Claude desativada por padrão por configuração (flag `DATAFORSEO_CLAUDE_ENABLED=false` / `surface_flags.claude=false`), código preservado para opt-in.* | Por uso |
| 1b. Presença no Google (dados oficiais) | Quantas vezes as páginas aparecem em AI Overviews e AI Mode, e quantos cliques geram? | Search Console: relatório de desempenho de IA generativa (impressões por página, país e dispositivo; cliques e CTR a partir de dez/2026; sem dados de consulta) | Gratuito |
| 2. Demanda real | Em quais perguntas reais a marca ou os concorrentes aparecem? | DataForSEO LLM Mentions (base de perguntas reais feitas ao ChatGPT e ao AI Overviews) | Por uso |
| 3. Resultado | A presença virou visita, conversão e receita? | GA4 (sessões por origem de IA) + conversões e receita (Shopify, Noro Track) | Gratuito |

Em cada resposta da camada 1 são registrados: citação da marca, site como fonte (link), posição, concorrentes citados e precisão (preço e informações corretos). A camada 3 é o diferencial da NoroLabs: as ferramentas de mercado param na camada 1.

> **Decisão metodológica (10/12/2026 — superfície Claude desativada por padrão e localização efetiva por superfície):** a superfície Claude (DataForSEO `claude/llm_responses/live`, ~US$ 0,0186/chamada) foi desativada por configuração para todos os clientes (`DATAFORSEO_CLAUDE_ENABLED=false`, com suporte a opt-in por cliente em `surface_flags.claude=true`), **sem remover o código**. As coletas semanais (`ai_visibility_weekly_collect`) e mensais operam sobre as **4 superfícies ativas** (ChatGPT, Gemini, Google AI Mode e Perplexity), reduzindo a projeção mensal recomendada de US$ 3,34 para **US$ 2,41–2,43 por cliente/mês** (50 perguntas × 5 rodadas = 1.000 chamadas; economia de ~28%) ou **US$ 0,73/cliente/mês** no modo enxuto (25 perguntas × 3 rodadas = 300 chamadas; economia de ~41%). **Localização efetiva por superfície:** Gemini e Google AI Mode em **São Paulo cidade (`location_code 1001773`)**; ChatGPT e Perplexity em nível **Brasil (`location_code 2076`)**, com `"Jardins, São Paulo"` no texto da pergunta (consultas locais). Toda nota metodológica de relatório deve declarar explicitamente as 4 superfícies ativas, a localização efetiva por superfície e a exclusão padrão do Claude.

```latex
\text{appearance\_rate} = \frac{\text{aparições válidas}}{\text{execuções válidas}} \qquad \text{share\_of\_voice} = \frac{\text{aparições do cliente}}{\text{aparições do cliente} + \text{aparições dos concorrentes}}
```

- **Perguntas:** conjunto por intenção (marca, categoria, comparação e local, como "melhor clínica de X em Rio Preto"), montado a partir dos 40 modelos já existentes e das perguntas reais da camada 2.
- **Parâmetros fixos:** idioma pt-BR; localização São José do Rio Preto para clínicas e consultas locais; cada execução registra a IA, o modelo, o modo (tela ou API) e a localização.
- **Execuções:** mínimo por pergunta e por IA definido na Fase 0. Resultado sempre como faixa (ex.: 10–20%) e como participação contra os concorrentes.
- **Search Console:** depende do escopo `webmasters.readonly` (pré-requisito). Na Fase 0, confirmar se o relatório de IA generativa já está disponível pela API; se não, exportação mensal do painel.
- **Custo:** estimativa de US$ 10 a 20 por cliente por mês no DataForSEO, a confirmar. Recarga mínima de US$ 50, saldo não expira. O custo real de cada execução é registrado (critério de aceite da Fase 1) e reavaliado depois dos pilotos.
- **Fase 0:** teste do DataForSEO com a recarga inicial nos 3 pilotos, em paralelo a uma coleta manual em planilha (janela anônima) e ao Semrush da LK, para calibrar e comparar.
- **Calibração, não motor:** Peec AI, ZipTie e Semrush só servem como referência de comparação.

## Modelo de dados

Três tabelas novas no Supabase, só de diagnóstico e evidência (`presence_audits`, `presence_checks`, `presence_findings`). Os dados de visibilidade nas IAs ficam na família `ai_visibility_*` já existente, alimentada pelo coletor do DataForSEO; a família `geo_*` é aposentada.

**Regras de segurança desde a criação** (lição do incidente de 24/11): toda tabela nova nasce com RLS por `client_id IN (SELECT get_user_client_ids())`, sem nenhum grant para `anon`, sem view SECURITY DEFINER, e a migration é aplicada no mesmo formato transacional da 094 (ensaio com ROLLBACK e validações com RAISE EXCEPTION).

```sql
create table presence_audits (
  id uuid primary key default gen_random_uuid(),
  client_id uuid,                 -- ou tenant de prospects
  prospect_url text,
  vertical text,                  -- ecommerce | clinica
  audit_type text,                -- external | connected
  status text,                    -- queued | running | done | error
  score_total numeric, score_ai numeric, score_google numeric,
  score_seo numeric, score_local numeric, score_measurement numeric,
  audit_coverage numeric, confidence text, score_is_provisional boolean,
  audit_version text, scoring_version text, checks_version text,
  baseline_period_start date, baseline_period_end date,
  started_at timestamptz, finished_at timestamptz
);

create table presence_checks (
  id uuid primary key default gen_random_uuid(),
  audit_id uuid references presence_audits(id),
  client_id uuid,
  check_id text, check_version text, methodology_version text,
  status text,                    -- PASS | WARN | FAIL | UNKNOWN | NOT_APPLICABLE | NOT_TESTED | ERROR
  weight int, sample_coverage numeric, confidence text,
  evidence_snapshot jsonb,        -- agregados no momento do audit
  fetched_at timestamptz,
  created_at timestamptz default now()
);

create table presence_findings (
  id uuid primary key default gen_random_uuid(),
  check_run_id uuid references presence_checks(id),
  client_id uuid,
  fingerprint text,               -- client_id + check_id + entidade
  lifecycle text,                 -- OPEN | RESOLVED | REGRESSED
  severity text, confidence text, owner text,
  summary text, evidence jsonb, recommendation text,
  regulatory_review boolean default false,
  canonical_recommendation_id uuid, -- id no Agency OS
  first_seen_at timestamptz, last_seen_at timestamptz, resolved_at timestamptz
);
```

View `v_presence_score` (score por cliente e mês), ao lado da `v_visibility_score` existente.

**Exceção à regra de números:** a Platform lê números de performance sempre da API. O `evidence_snapshot` é a única exceção: é imutável, carrega `fetched_at` e fonte, guarda só agregados (nada de nomes de avaliadores ou dados pessoais) e nunca é lido pelo painel como número atual.

**Não existem aqui:** tabelas de actions, executions, rollback, outcomes ou learnings — pertencem ao Agency OS.

## Medição de resultado e critério de validação

Resultados são lidos em três níveis, sempre como "atual vs. linha de base", nunca só "melhorou". Cada piloto tem linha de base explícita (período, audit\_id e definição de cada métrica).

| Nível | Exemplos | Relação com as correções |
| --- | --- | --- |
| 1. Técnico | Produtos aprovados, atributos completos, schema válido, NAP corrigido, CWV | Direta |
| 2. Distribuição | Impressões elegíveis, cliques, aparições em IA, ações no Perfil da Empresa | Associação, sem causalidade garantida |
| 3. Negócio | Receita, MER, leads, agendamentos, vendas | Resultado observado; nunca atribuído automaticamente ao AI Presence |

**O piloto é validado em \~90 dias quando os três critérios forem atendidos:**

1. **Técnico:** pelo menos 2 dos 3 pilotos com melhora mensurável nos findings priorizados.
2. **Operacional:** a NoroLabs transforma findings em recommendations e corrige sem aumento excessivo de horas. No piloto as correções são manuais, porque o executor do Agency OS ainda não existe — isso entra na conta.
3. **Comercial:** o cliente vê valor suficiente para manter o plano mensal.

Resultados de negócio são evidência adicional, não critério único.

**Métricas comerciais do piloto** (entram no critério comercial):

- % de diagnósticos externos que viram reunião e % que viram contrato.
- % de clientes de tráfego que compram o AI Presence.
- Renovação depois de 3 meses.
- Horas de implementação por cliente por mês, contra o limite do plano.

## Fases e pilotos

**Pilotos:**

| Piloto | Vertical | Áreas principais | Observação |
| --- | --- | --- | --- |
| LK Sneakers | E-commerce | Google Commerce, AI Visibility, SEO técnico, Measurement | Feed via Simprosys; gap de tracking no GA4 já conhecido |
| Dipua | E-commerce | AI Visibility, SEO, Google | Checks sem dado disponível retornam UNKNOWN, nunca FAIL |
| Clínica Dr. Tárcio Caetano | Clínica | AI Visibility local, Local & Reputation, SEO local, Measurement | Revisão regulatória CFM em todo conteúdo sugerido |

**Fases:**

**Pré-requisitos (antes da Fase 0):**

- [ ] Migration 095 (rodada 2 de segurança) aplicada em produção
- [ ] Credenciais do DataForSEO no Railway e uma coleta de teste para a LK
- [ ] Escopo `webmasters.readonly` no OAuth do Google e reautenticação dos 3 pilotos
- [ ] Merchant Center da LK sincronizando de novo
- [ ] Página do AI Presence passando pelo BFF autenticado
- [ ] `PAGESPEED_API_KEY` configurada no Railway
- [ ] Esquema de GEO unificado em `ai_visibility_*` (com RLS correto) e `geo_*` aposentado

1. **Fase 0 — Validação manual:** rodar os 9 checks mínimos com scripts e planilha nos 3 pilotos; registrar a linha de base; descartar checks sem informação útil, com falso positivo ou que não geram ação. Definir o mínimo de execuções do GEO.
2. **Fase 1 — Motor e score:** pacote `noro_presence` isolado, catálogo validado, score, cobertura, confiança, snapshots de evidência, fingerprint e ciclo de vida dos findings, tela na Platform. Sem execução.
3. **Fase 2 — Integração com o Agency OS:** findings OPEN/REGRESSED geram canonical recommendations; reaproveitar approval, tasks, actions, change log, outcomes e learning. Pré-requisito: o esquema de recommendation já existir no Agency OS.
4. **Fase 3 — Monitoramento:** reauditoria mensal, checks leves semanais, alertas de regressão para o Hermes, comparação mês a mês.
5. **Fase 4 — Execução assistida:** só depois da validação, e só pelo executor canônico do Agency OS (primeiros candidatos: Merchant, Business Profile, Google Ads). Nenhuma infraestrutura de execução dentro do AI Presence.

## Tela principal

Uma tela por cliente, em duas versões: a da agência (`/clients/[clientId]/ai-presence`) e a do cliente (`/portal/ai-presence`). As duas leem os dados sempre pelo BFF autenticado, nunca chamando a API do Railway direto do navegador.

**Blocos, de cima para baixo:**

1. **Cabeçalho:** Presence Score (ou "provisório", conforme a regra de exibição), cobertura, confiança, data do último diagnóstico e variação em relação à linha de base.
2. **Notas por área:** um cartão para cada uma das cinco áreas, com a nota ou "dados insuficientes" ou "não se aplica".
3. **Plano priorizado:** findings OPEN e REGRESSED, ordenados por severidade e peso. Colunas: problema, área, evidência resumida (ex.: "842 de 4.679 produtos"), severidade, confiança, responsável e estado.
4. **Visibilidade nas IAs:** taxa de aparição por IA, mostrada como faixa, e os concorrentes citados no lugar do cliente.
5. **Evolução:** score mês a mês e contagem de findings resolvidos, novos e que regrediram.

**Bloco principal, acima de todos os outros — Presença → receita:** funil do mês contra a linha de base: aparições nas IAs e impressões em AI Overviews e AI Mode → sessões vindas de IA → conversões → receita. É o primeiro bloco que o cliente vê, porque é o diferencial do serviço.

| Item | Agência | Cliente |
| --- | --- | --- |
| Diagnósticos visíveis | Todos, inclusive em andamento | Só os concluídos |
| Evidência | Completa, com amostras e links | Resumida |
| Botão "rodar diagnóstico" | Sim | Não |
| Diagnóstico externo de prospects | Sim, em área separada | Não |
| Link para a recommendation no Agency OS | Sim | Não |
| Findings com `regulatory_review` | Marcados para revisão | Só depois de revisados |

Estados obrigatórios: sem diagnóstico ainda, diagnóstico rodando, diagnóstico com erro, cobertura baixa (score provisório) e área sem acesso (integração não conectada, com o que falta para conectar).

## Critérios de aceite por fase

Uma fase só está pronta quando todos os critérios dela têm evidência (saída de teste, print ou consulta), e a seguinte só começa depois disso.

| Fase | Pronta quando |
| --- | --- |
| Pré-requisitos | Todos os itens da lista de pré-requisitos concluídos; uma coleta de teste do DataForSEO gravada para a LK; Search Console com dados para os 3 pilotos; teste externo com a chave pública devolvendo erro de permissão em todas as tabelas `ai_visibility_*`. |
| Fase 0 | Os 9 checks rodados por scripts somente leitura nos 3 pilotos; linha de base registrada por piloto; lista de checks mantidos e descartados, com motivo; número mínimo de execuções do GEO definido; comparação com o Semrush da LK feita. |
| Fase 1 | Pacote `noro_presence` com teste unitário por check (APIs simuladas); as 3 tabelas novas com RLS e testes de isolamento (anon bloqueado, LK não vê Dipua); diagnóstico conectado roda para os 3 pilotos e o score bate com o cálculo manual da Fase 0; regra de score provisório funcionando; duas execuções seguidas não duplicam findings (fingerprint estável); telas da agência e do portal no ar; snapshots sem dado pessoal; custo do DataForSEO registrado por execução. |
| Fase 2 | Findings OPEN e REGRESSED criam recommendation pelo `/agency/v1`; reexecutar o diagnóstico não cria recommendation duplicada; diagnósticos de prospect nunca criam recommendation. |
| Fase 3 | Job mensal e checks semanais registrados em `core_job_runs`; alerta de regressão chega ao Hermes e ao Telegram; comparação mês a mês na tela. |
| Fase 4 | Fora do escopo deste PRD; exige decisão e PRD próprios. |

## Instruções para o Claude Code

Esta seção é dirigida ao agente que vai implementar o módulo. Ela vale mais do que qualquer outra parte do documento em caso de dúvida.

**Antes de começar:** leia este PRD inteiro e o `docs/auditoria-estado-2026-12-04.md`. Confirme que a migration 095 está aplicada; se não estiver, pare e avise.

**Escopo de cada entrega:**

1. Comece pelos pré-requisitos que não dependem de terceiros, depois a Fase 0: scripts somente leitura em `scripts/presence_phase0/` que rodam os 9 checks nos 3 pilotos e geram CSV com resultado e evidência.
2. Só comece a Fase 1 depois que o Maicon aprovar o resultado da Fase 0 por escrito.
3. Não implemente nada da Fase 2 em diante sem pedido explícito.

**Reaproveite, não reconstrua:** use `ai_visibility_collector`, `dataforseo_client`, `robots_validator`, `schema_auditor`, `llms_txt_generator`, `fetch_ai_traffic`, `ai_presence_prompt_templates`, o worker e `core_job_runs`. Não crie pipeline próprio com APIs de IA, editor de feed próprio nem gerador de títulos próprio: para títulos e descrições, use a API do Google Product Studio (gratuita) e aplique por feed complementar, com revisão humana. O software da NoroLabs é a camada que junta as peças, prioriza e liga à receita.

**Não crie:** tabelas de actions, executions, rollback, outcomes ou learnings (são do Agency OS); nenhuma escrita em contas de clientes (Google Ads, Merchant, Perfil da Empresa, sites).

**Segurança (obrigatório):**

- Toda tabela nova com RLS por `get_user_client_ids()`, sem grant para `anon`, sem view SECURITY DEFINER.
- Migrations versionadas no repositório, no formato transacional da 094 (ROLLBACK ativo, validações com RAISE EXCEPTION, conferindo ids, pixel\_ids e constraints reais antes). Nunca aplique em produção: entregue o SQL para o Maicon aplicar.
- O frontend fala só com o BFF; nunca `${API}/...` direto do navegador.
- Snapshots de evidência só com agregados, sem dado pessoal de consumidores.
- Nunca imprima segredos em logs, relatórios ou mensagens.

**Regras de dados:** UNKNOWN ≠ FAIL, NOT\_APPLICABLE ≠ PASS, ERROR ≠ FAIL; nunca inventar meta, margem ou ticket; números de performance para painéis são lidos da API na hora.

**Cada entrega:** branch nova, PR, testes rodando (pytest, testes do frontend, build) e um resumo em `docs/ai-presence/` com o que foi feito, quais critérios de aceite foram atendidos (com evidência) e o que ficou pendente.

## Riscos e questões em aberto

| Risco | Mitigação |
| --- | --- |
| Score alto com pouca cobertura engana cliente e prospect | Regra de exibição "provisório" e cobertura sempre ao lado |
| GEO via API difere do que o consumidor vê | Registrar modo, modelo, idioma e localização; exibir como faixa |
| Reauditoria mensal duplica recommendations | Fingerprint e ciclo de vida; só OPEN/REGRESSED criam recommendation |
| Correções manuais sobrecarregam o operador no piloto | Limitar a 3 pilotos e 9 checks; medir horas no critério operacional |
| Fase 2 depende de algo ainda não construído no Agency OS | Confirmar o esquema de recommendation antes de iniciar a Fase 2 |
| Conteúdo para clínica violar regras de publicidade médica | Flag `regulatory_review` e revisão humana obrigatória |
| Snapshot de evidência guardar dado pessoal | Só agregados; revisão de LGPD no `evidence_snapshot` |

**Risco adicional, aprendido no incidente de 24/11:** um módulo novo que exponha dados sem RLS correto repetiria o vazamento. Mitigação: as regras de segurança do Modelo de dados são critério de aceite de toda fase, e o teste externo com a chave pública (todas as tabelas novas devolvendo erro de permissão) roda antes de cada deploy.

- [ ] Número mínimo de execuções por consulta e por IA no GEO
- [ ] Limite final de cobertura para score provisório (proposta: 60%)
- [ ] Pesos finais dos checks após a Fase 0
- [ ] Quais dados do Search Console entram na v1
- [ ] Manter os preços atuais dos planos ou revisar após os pilotos
- [ ] Status do acesso de escrita na Google Ads API e da Business Profile API (relevante só na Fase 4)

## Fontes

Pesquisa de mercado e preços consultada em 04/12/2026.

- [HubSpot AEO](https://www.hubspot.com/products/aeo)
- [Semrush AI Visibility Toolkit](https://www.semrush.com/kb/1493-ai-visibility-toolkit)
- [Peec AI — planos para agências](https://resources.rework.com/tools/aeo-ai-visibility/best-peec-ai-alternatives)
- [RD Station — Radar GEO para agências](https://www.rdstation.com/ferramentas/analise-geo/agencias/)
- [Conversion — serviço de GEO](https://www.conversion.com.br/blog/servico-de-geo)
- [Criterion Product Feeds (Shopify)](https://apps.shopify.com/criterion-product-feeds)
- [FeedShine (Shopify)](https://apps.shopify.com/shopping-feeds)
- [Google Product Studio — sugestões de texto](https://developers.google.com/merchant/api/guides/product-studio/generate-text-suggestions)
- [Search Console — relatórios de IA generativa](https://developers.google.com/search/blog/2026/06/gen-ai-performance-reports)
- [Search Console — cliques de AI Overviews e AI Mode](https://seroundtable.com/google-search-console-generative-ai-data-42650.html)
- [DataForSEO — preços da AI Optimization API](https://dataforseo.com/llm-mention-visibility-api)
- [DataForSEO — LLM Scraper](https://dataforseo.com/pricing/ai-optimization/llm-scraper)
