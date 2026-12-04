# AI Presence · Entrega 1

Em 04/12/2026, o PRD foi arquivado integralmente e os três pilotos passaram pelo runner somente leitura. A migration 095 segue pendente. Esta entrega não executou deploy, DDL, mudanças de RLS, sincronizações nem escritas em contas externas.

## Fase 0

| Piloto | PASS | WARN | FAIL | UNKNOWN | NOT_APPLICABLE | Evidência |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| LK Sneakers | 1 | 0 | 1 | 6 | 1 | [CSV](phase0/lk-sneakers.csv) |
| Dipua | 2 | 0 | 0 | 5 | 2 | [CSV](phase0/dipua.csv) |
| Clínica Dr. Tárcio Caetano | 2 | 0 | 0 | 4 | 3 | [CSV](phase0/clinica-tarcio-caetano.csv) |

- A amostra técnica encontrou Product e Offer válidos em 3/3 páginas da Dipua e 0/3 na LK. A clínica tem JSON-LD local com nome e endereço na página inicial. O check de robots mede bloqueio total por agente. Referências dos domínios: [LK](https://lksneakers.com.br/), [Dipua](https://www.dipua.com.br/) e [Clínica](https://drtarciocaetano.com.br/).
- O snapshot do Merchant para LK é de 31/07/2026. O runner usa uma janela de sete dias antes de classificar atribuição de feed como válida. Dipua está sem conta Merchant configurada. Na clínica, os dois checks de feed não se aplicam.
- O GA4 não retornou evidência acessível nesta execução. Business Profile, avaliações e GEO também ficaram sem evidência conectada. `UNKNOWN` não entra na nota. A conclusão da calibração fica pendente. Os nove checks foram mantidos provisoriamente. A comparação com Semrush, amostragem repetida de GEO e validação operacional do piloto ainda precisam de dados.
- O domínio oficial da clínica indica São Paulo. Confirmar o mercado-alvo com a equipe antes de rodar perguntas GEO localizadas.

Para reproduzir com as credenciais já disponibilizadas ao processo:

```powershell
python scripts/presence_phase0/audit.py --date 2026-12-04 --domain lk-sneakers=lksneakers.com.br --domain dipua=www.dipua.com.br --domain clinica-tarcio-caetano=drtarciocaetano.com.br --output docs/ai-presence/phase0
```

Para habilitar checks do Perfil da Empresa, o runner aceita `PRESENCE_GBP_<PILOTO>_LOCATION` no formato `accounts/<id>/locations/<id>` e `PRESENCE_GBP_<PILOTO>_TOKEN` com acesso autorizado à localização. Use o slug em maiúsculas com sublinhados. Apenas campos do perfil e agregados de avaliações são lidos para o CSV.

## DataForSEO · teste da LK

As duas variáveis estavam indisponíveis no ambiente efetivo de `railway run` para os serviços API e worker. A tentativa real encerrou antes de chamar o fornecedor. A presença de variáveis seladas no processo remoto não pôde ser verificada, pois o Railway não tem chave SSH registrada para esta sessão. Foram confirmados 15 templates ativos na vertical `sneakers`. O runner seleciona dez perguntas distintas da tabela `ai_presence_prompt_templates`, registra a cobrança informada pelo fornecedor por chamada e grava somente evidência resumida no JSON local.

| Superfície | Chamadas executadas | Custo real | Projeção mensal |
| --- | ---: | --- | --- |
| ChatGPT · LLM Scraper | 0 | Sem cobrança nesta tentativa | Pendente |
| Gemini · LLM Scraper | 0 | Sem cobrança nesta tentativa | Pendente |
| Google AI Mode · SERP | 0 | Sem cobrança nesta tentativa | Pendente |
| Claude · LLM Responses | 0 | Sem cobrança nesta tentativa | Pendente |
| Perplexity · LLM Responses | 0 | Sem cobrança nesta tentativa | Pendente |

A projeção usa o custo médio observado das chamadas válidas por superfície multiplicado por 250. O total soma as cinco projeções, com 1.250 chamadas por cliente por mês. A configuração inicial usa Brasil, consultas em português e saída de até 512 tokens nos endpoints de respostas. As camadas de demanda e resultado continuam em LLM Mentions, Search Console e GA4, conforme o PRD. A amostra paga solicitada cobre as cinco superfícies da camada de respostas.

```powershell
python scripts/presence_phase0/dataforseo_lk.py --lk-domain lksneakers.com.br --output "$env:TEMP/lk-dataforseo.json"
python scripts/presence_phase0/audit.py --lk-geo "$env:TEMP/lk-dataforseo.json" --output "$env:TEMP/ai-presence-phase0"
```

## BFF

Pipeline, páginas técnicas, Search Console, GA4 da agência, operações e conteúdo usam rotas relativas na Platform. O proxy exige sessão de agência para os domínios internos, valida o pixel no tenant e usa lista fechada de método e caminho. As escritas por ID existentes nos domínios expostos passam por filtros de cliente no Core. A página de aprovação encaminha o token de capacidade ao Core. O gerenciador de chaves exige sessão de owner/admin e a autenticação de chave que o Core já exigia. As duas operações `apply` de Shopify ficam fora da lista do proxy. A UI legada de AI Visibility e outras telas que ainda usam `API_URL` têm rotas próprias e continuam pendentes.

## OAuth e Search Console

O início do OAuth passa a solicitar `https://www.googleapis.com/auth/webmasters.readonly`. As seis contas ativas têm conexão Google anterior com o fluxo sem esse escopo. Para habilitar Search Console, reconectar LK Sneakers, Dipua, Clínica Dr. Tárcio Caetano, Enutri, Spiti Auction e Zipper Galeria quando cada cliente for usar essa integração. A LK é a única com uma propriedade já configurada. A sondagem live não conseguiu renovar os tokens dos seis clientes nesse contexto local com Railway, portanto o escopo efetivo dos tokens existentes não pôde ser medido.

Após disponibilizar esta versão da Platform, abra **Configurações do cliente → Google Ads → Reconectar Google**, escolha uma conta com acesso à propriedade verificada no Search Console e conceda o escopo de leitura. Dipua e Clínica também precisam configurar a propriedade exata (por domínio ou prefixo de URL). Faça a mesma configuração para Enutri, Spiti e Zipper se entrarem no módulo. Valide a listagem de propriedades e uma consulta ao relatório padrão antes de executar sincronizações.

O Google lançou o relatório **dedicado** de IA generativa no painel, com dados também incluídos no agregado de Search. A referência pública de Search Analytics não documenta um tipo, dimensão ou endpoint equivalente ao relatório dedicado. A atualização de novembro acrescenta filtros e suporte a multimodal, sem publicar o recorte dedicado de IA generativa. Para a Fase 0, a fonte dedicada continua sendo a exportação do painel. A consulta legada a `AI_OVERVIEW` no código não comprova acesso a esse relatório. [Relatório no painel](https://developers.google.com/search/blog/2026/06/gen-ai-performance-reports) · [Referência da API](https://developers.google.com/webmaster-tools/v1/searchanalytics/query) · [Atualização da API](https://developers.google.com/search/blog/2026/11/search-analytics-api-update).

## Proposta de unificação GEO após a 095

| Objeto atual | Proposta |
| --- | --- |
| `ai_visibility_brands`, `ai_visibility_prompts` | Manter identidades e consultas canônicas com `clients.id` e proveniência do template. |
| `ai_visibility_imports` | Manter lotes existentes e registrar execuções do fornecedor com modo, janela, origem, versão e estado. |
| `ai_visibility_metrics` | Preservar histórico CSV. Adotar granularidade por execução, prompt, superfície, modelo, idioma e local, incluindo status de validade. A chave atual por dia colapsa repetições. Usar ID de tarefa externo ou chave idempotente para preservar as cinco execuções. |
| `ai_visibility_competitor_mentions` | Manter as menções por métrica e estender a tipagem de relação. Associar citações saneadas ao mesmo resultado canônico. |
| `ai_visibility_monthly_summary` | Manter como projeção derivada. Separar contagem válida, cobertura e modo. Tornar única a linha consolidada mesmo com plataforma nula. |
| `llm_responses_raw`, `dataforseo_configs`, `dataforseo_usage_log` | Manter no Core, com acesso de serviço. Vincular cobrança às execuções, controlar retenção e limitar o conteúdo bruto à inspeção interna. |
| `geo_brands`, `geo_queries` | Conferir o seed legado da LK, reconciliar com marca e prompts canônicos por UUID, registrar mapeamento e congelar os objetos legados antes da aposentadoria. |
| `geo_runs`, `geo_responses`, `geo_scores`, `geo_citation_sources` e views `geo_brand_overview`, `geo_top_sources` | Confirmar contagens e dependências atuais. Com consumidores migrados e backup validado, aposentar a família e as duas views legadas. |

As tabelas expostas devem ter RLS habilitado e nenhum grant a `anon` ou `PUBLIC`. Reservar escrita ao Core. Onde houver leitura direta de dados saneados por usuário autenticado, conceder somente SELECT para `authenticated` com `client_id IN (SELECT public.get_user_client_ids())` e índice em `client_id`. Usar FKs compostas por `(client_id, id)` para que filhos e pais pertençam ao mesmo cliente. Dados brutos, cobrança, configurações e objetos de operação ficam sem grant de leitura aos papéis do navegador. Views, se necessárias, devem ser `security_invoker` ou ficar em schema interno. Antes da migration seguinte, verificar a segurança do helper pós-095, os vínculos de agência e as referências do seed. Cobrir acesso anônimo, usuário autenticado sem vínculo, isolamento LK/Dipua e escrita negada ao portal em testes isolados. [Supabase RLS](https://supabase.com/docs/guides/database/postgres/row-level-security).


## Validação

- Backend: `import app.main` OK e três asserções isoladas do parser de robots passaram.
- Frontend: 21 testes passaram. `npm run build` compilou e concluiu a verificação TypeScript. O primeiro build no sandbox falhou ao iniciar um subprocesso do Turbopack.
- Smoke local: 401 para pipeline, documentos, GA4 de IA, início OAuth e gestão de chaves sem sessão. 403 para aplicação de llms.txt. 404 para token de aprovação inválido.
- Backend: a bateria inicial executou 1.795 testes, com 1.739 aprovados, 24 ignorados e 32 falhas. A falha de compatibilidade de `GET /content/costs` foi corrigida. A bateria de segurança passou com 53 testes após a correção. As demais 31 falhas foram reproduzidas em uma cópia de `origin/main`, com o guard de produção ativo.
- Resultado final do pytest isolado: 1.740 aprovados, 24 ignorados e 31 falhas. Os 31 casos são os mesmos reproduzidos em origin/main.
