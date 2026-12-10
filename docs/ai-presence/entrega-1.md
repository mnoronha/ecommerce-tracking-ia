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

Coleta de 04/12/2026 pelo Railway com o serviço noro-agency-worker. Foram selecionadas dez perguntas distintas da vertical de sneakers. O runner conferiu saldo antes de cada superfície e usou um limite acumulado de US$ 0,80. A evidência detalhada está no arquivo local `lk-dataforseo-2026-12-04.local.json`.

| Superfície | Respostas úteis / 10 | Custo real confirmado | Projeção mensal |
| --- | ---: | ---: | ---: |
| ChatGPT · LLM Scraper | 10/10 | US$ 0,040000 | US$ 1,000000 |
| Gemini · LLM Scraper | 9/10 | US$ 0,036000 | US$ 1,000000 |
| Google AI Mode · SERP | 10/10 | US$ 0,040000 | US$ 1,000000 |
| Claude · LLM Responses | 10/10 | US$ 0,186101 | US$ 4,652525 |
| Perplexity · LLM Responses | 10/10 | US$ 0,060268 | US$ 1,506700 |

**Total confirmado** de US$ 0,362369 em 70 requisições, incluindo as rejeitadas sem cobrança. Estado final `PARTIAL`.

**Projeção combinada de US$ 9,159225 por cliente/mês**. A conta usa 250 chamadas por superfície (50 perguntas × 5 execuções) e o custo médio das respostas úteis com cobrança conhecida.

A diferença entre a queda do saldo e o custo confirmado, de US$ 0,004000, foi reservada no limite de gasto. Essa diferença não foi atribuída a uma chamada sem confirmação do fornecedor.

Gemini e AI Mode receberam uma primeira tentativa com o código pt que foi rejeitada sem cobrança. Na retomada, foi usado pt-BR para as mesmas perguntas. Chamadas com cobrança incerta não foram repetidas. O traço representa valor indisponível.

| Superfície | Saldo antes da superfície |
| --- | ---: |
| ChatGPT · LLM Scraper | US$ 1,000000 |
| Gemini · LLM Scraper | US$ 0,960000 |
| Google AI Mode · SERP | US$ 0,960000 |
| Claude · LLM Responses | US$ 0,960000 |
| Perplexity · LLM Responses | US$ 0,773899 |
| Gemini · LLM Scraper | US$ 0,713631 |
| Gemini · LLM Scraper | US$ 0,693631 |
| Google AI Mode · SERP | US$ 0,673631 |

| Pergunta | Superfície | Estado do fornecedor | Custo real |
| ---: | --- | --- | ---: |
| 1 | ChatGPT · LLM Scraper | 20000 | US$ 0,004000 |
| 2 | ChatGPT · LLM Scraper | 20000 | US$ 0,004000 |
| 3 | ChatGPT · LLM Scraper | 20000 | US$ 0,004000 |
| 4 | ChatGPT · LLM Scraper | 20000 | US$ 0,004000 |
| 5 | ChatGPT · LLM Scraper | 20000 | US$ 0,004000 |
| 6 | ChatGPT · LLM Scraper | 20000 | US$ 0,004000 |
| 7 | ChatGPT · LLM Scraper | 20000 | US$ 0,004000 |
| 8 | ChatGPT · LLM Scraper | 20000 | US$ 0,004000 |
| 9 | ChatGPT · LLM Scraper | 20000 | US$ 0,004000 |
| 10 | ChatGPT · LLM Scraper | 20000 | US$ 0,004000 |
| 1 | Gemini · LLM Scraper | 40501 | US$ 0,000000 |
| 2 | Gemini · LLM Scraper | 40501 | US$ 0,000000 |
| 3 | Gemini · LLM Scraper | 40501 | US$ 0,000000 |
| 4 | Gemini · LLM Scraper | 40501 | US$ 0,000000 |
| 5 | Gemini · LLM Scraper | 40501 | US$ 0,000000 |
| 6 | Gemini · LLM Scraper | 40501 | US$ 0,000000 |
| 7 | Gemini · LLM Scraper | 40501 | US$ 0,000000 |
| 8 | Gemini · LLM Scraper | 40501 | US$ 0,000000 |
| 9 | Gemini · LLM Scraper | 40501 | US$ 0,000000 |
| 10 | Gemini · LLM Scraper | 40501 | US$ 0,000000 |
| 1 | Google AI Mode · SERP | 40501 | US$ 0,000000 |
| 2 | Google AI Mode · SERP | 40501 | US$ 0,000000 |
| 3 | Google AI Mode · SERP | 40501 | US$ 0,000000 |
| 4 | Google AI Mode · SERP | 40501 | US$ 0,000000 |
| 5 | Google AI Mode · SERP | 40501 | US$ 0,000000 |
| 6 | Google AI Mode · SERP | 40501 | US$ 0,000000 |
| 7 | Google AI Mode · SERP | 40501 | US$ 0,000000 |
| 8 | Google AI Mode · SERP | 40501 | US$ 0,000000 |
| 9 | Google AI Mode · SERP | 40501 | US$ 0,000000 |
| 10 | Google AI Mode · SERP | 40501 | US$ 0,000000 |
| 1 | Claude · LLM Responses | 20000 | US$ 0,024413 |
| 2 | Claude · LLM Responses | 20000 | US$ 0,003959 |
| 3 | Claude · LLM Responses | 20000 | US$ 0,023723 |
| 4 | Claude · LLM Responses | 20000 | US$ 0,025866 |
| 5 | Claude · LLM Responses | 20000 | US$ 0,024578 |
| 6 | Claude · LLM Responses | 20000 | US$ 0,025922 |
| 7 | Claude · LLM Responses | 20000 | US$ 0,024499 |
| 8 | Claude · LLM Responses | 20000 | US$ 0,003623 |
| 9 | Claude · LLM Responses | 20000 | US$ 0,005092 |
| 10 | Claude · LLM Responses | 20000 | US$ 0,024426 |
| 1 | Perplexity · LLM Responses | 20000 | US$ 0,005946 |
| 2 | Perplexity · LLM Responses | 20000 | US$ 0,005891 |
| 3 | Perplexity · LLM Responses | 20000 | US$ 0,005892 |
| 4 | Perplexity · LLM Responses | 20000 | US$ 0,006178 |
| 5 | Perplexity · LLM Responses | 20000 | US$ 0,006101 |
| 6 | Perplexity · LLM Responses | 20000 | US$ 0,006035 |
| 7 | Perplexity · LLM Responses | 20000 | US$ 0,005957 |
| 8 | Perplexity · LLM Responses | 20000 | US$ 0,005975 |
| 9 | Perplexity · LLM Responses | 20000 | US$ 0,006151 |
| 10 | Perplexity · LLM Responses | 20000 | US$ 0,006142 |
| 1 | Gemini · LLM Scraper | 20000 | US$ 0,004000 |
| 2 | Gemini · LLM Scraper | 20000 | US$ 0,004000 |
| 3 | Gemini · LLM Scraper | 20000 | US$ 0,004000 |
| 4 | Gemini · LLM Scraper | 20000 | US$ 0,004000 |
| 5 | Gemini · LLM Scraper | Cobrança não confirmada | — |
| 6 | Gemini · LLM Scraper | 20000 | US$ 0,004000 |
| 7 | Gemini · LLM Scraper | 20000 | US$ 0,004000 |
| 8 | Gemini · LLM Scraper | 20000 | US$ 0,004000 |
| 9 | Gemini · LLM Scraper | 20000 | US$ 0,004000 |
| 10 | Gemini · LLM Scraper | 20000 | US$ 0,004000 |
| 1 | Google AI Mode · SERP | 20000 | US$ 0,004000 |
| 2 | Google AI Mode · SERP | 20000 | US$ 0,004000 |
| 3 | Google AI Mode · SERP | 20000 | US$ 0,004000 |
| 4 | Google AI Mode · SERP | 20000 | US$ 0,004000 |
| 5 | Google AI Mode · SERP | 20000 | US$ 0,004000 |
| 6 | Google AI Mode · SERP | 20000 | US$ 0,004000 |
| 7 | Google AI Mode · SERP | 20000 | US$ 0,004000 |
| 8 | Google AI Mode · SERP | 20000 | US$ 0,004000 |
| 9 | Google AI Mode · SERP | 20000 | US$ 0,004000 |
| 10 | Google AI Mode · SERP | 20000 | US$ 0,004000 |

A checagem usou o [endpoint oficial de saldo da conta](https://docs.dataforseo.com/v3/appendix/user_data/).

O piloto de 04/12 usou Live nas cinco superfícies. Para executar uma nova rodada com a configuração descrita abaixo, use o diretório vinculado ao Railway e informe caminhos absolutos para o runner e para um arquivo de saída novo.

```powershell
railway run --service noro-agency-worker --no-local python <runner-absoluto> --lk-domain lksneakers.com.br --monthly-round 1 --budget-usd 0.80 --output <arquivo-novo.local.json>
```

## O que a amostra local mostra sobre a LK

A análise usa apenas o JSON local de 04/12/2026. Cada pergunta foi contada uma vez por superfície, usando a resposta válida quando houve uma tentativa rejeitada antes. Das 50 combinações de pergunta e superfície, 49 tiveram evidência. A décima combinação do Gemini ficou sem resposta verificável.

| Superfície | Respostas válidas / 10 | Aparição por nome ou domínio | Domínio detectado | Menção exclusiva por nome, mínimo demonstrável |
| --- | ---: | ---: | ---: | ---: |
| ChatGPT | 10/10 | 5 | 5 | 0 |
| Gemini | 9/10 | 3 | 1 | 2 |
| Google AI Mode | 10/10 | 5 | 5 | 0 |
| Claude | 10/10 | 6 | 4 | 2 |
| Perplexity | 10/10 | 5 | 5 | 0 |
| **Total** | **49/50** | **24** | **20** | **4** |

O indicador `appearance` agrega a expressão “LK Sneakers” ou o domínio. Por isso, o mínimo da última coluna corresponde às respostas com aparição e sem domínio detectado. A contagem exata de citações pelo nome é indeterminada nos casos com domínio. O indicador `domain_cited` identifica a ocorrência textual de `lksneakers.com.br` na evidência processada, incluindo possível texto ou metadado. O JSON não permite verificar se cada ocorrência era um link de fonte nem a posição do link ou da marca.

- **Concorrentes e share of voice** ficam indeterminados porque os nomes e as listas de marcas não foram preservados. Os 24/49 medem aparição da LK entre as respostas válidas.
- **Domínios e categorias de fonte** ficam indeterminados porque o arquivo não guarda URLs, domínios de terceiros nem posições. A amostra não identifica quais marketplaces, blogs ou lojas valeria priorizar.
- **Preço, estoque e outras informações da LK** ficam indeterminados. O JSON não guarda as afirmações das respostas. Uma validação de precisão exigiria também evidência da loja no momento da consulta.

### Três achados para o cliente

1. **A LK apareceu em cerca de metade das respostas observadas.** Houve sinal da marca ou do domínio em 24 de 49 respostas válidas, nesta amostra de dez perguntas.
2. **O site da LK apareceu menos no Gemini.** O domínio foi detectado em 1 de 9 respostas válidas do Gemini, enquanto ChatGPT, AI Mode e Perplexity tiveram 5 de 10 cada. São sinais de presença do domínio, com os links ainda por confirmar.
3. **A próxima medição precisa guardar o contexto da aparição.** Esta amostra mostra onde houve sinal da LK. Para decidir em quais sites ganhar presença ou corrigir informações de produto, será preciso guardar as fontes, a posição e as afirmações das respostas.

## Próximas coletas e projeção mensal

**Decisão metodológica (10/12/2026):** a superfície **Claude** (`claude/llm_responses/live`) foi **desativada por padrão por configuração** para todos os clientes (`DATAFORSEO_CLAUDE_ENABLED=false`, opt-in por cliente em `surface_flags.claude=true`, sem remoção de código). ChatGPT e Gemini via LLM Scraper e Google AI Mode usam fila Standard com prioridade normal, e Perplexity usa Live (`sonar`). Os jobs `ai_visibility_weekly_collect`, rotinas mensais e o runner CLI (`--monthly-round 1..5`, salvo opt-in explícito `--include-claude`) não realizam chamadas ao Claude.

### Nota de metodologia do relatório (padrão vigente)
> *"A medição de presença nas IAs (Camada 1) cobre 4 superfícies ativas — ChatGPT, Gemini, Google AI Mode (fila Standard) e Perplexity (Live). A superfície Claude foi desativada por configuração padrão por critério de custo-benefício (representava ~28% a 41% do custo mensal com menor participação de tráfego local), mantendo-se o código preservado para reativação opt-in caso necessário."*

### Projeção mensal recalculada por cliente (sem Claude)

| Superfície | Chamadas/mês (50q × 5 rodadas) | Custo unitário (ref. 05/12 · média 10/12) | Custo mensal/cliente |
| --- | ---: | ---: | ---: |
| ChatGPT · Standard | 250 | US$ 0,001200 | US$ 0,300000 |
| Gemini · Standard | 250 | US$ 0,001200 | US$ 0,300000 |
| Google AI Mode · Standard | 250 | US$ 0,001200 | US$ 0,300000 |
| Perplexity · Live (`sonar`) | 250 | US$ 0,006027 – US$ 0,006106 | US$ 1,506700 – US$ 1,526617 |
| Claude · Live *(desativado por padrão)* | 0 | — | US$ 0,000000 |
| **Total recomendado (50q × 5)** | **1.000** | | **US$ 2,41 – US$ 2,43** *(antes: US$ 3,34 · -28%)* |

- **Modo enxuto de piloto (25q × 3 rodadas = 300 chamadas/mês, sem Claude):** **US$ 0,72 – US$ 0,73/cliente/mês** (**US$ 2,17 – US$ 2,18/mês** nos 3 pilotos; antes com Claude: US$ 1,24/cliente e US$ 3,72 nos 3 pilotos — economia de **41%**).
- **Cadência semanal atual dos pilotos (10q × 4 rodadas = 160 chamadas/mês, sem Claude):** **US$ 0,39/cliente/mês** (**US$ 1,17/mês** nos 3 pilotos).
- **Total 3 pilotos/mês no modo recomendado (50q × 5, sem Claude):** **US$ 7,22 – US$ 7,28/mês** (antes: US$ 10,01/mês).

[Preços do LLM Scraper](https://dataforseo.com/pricing/ai-optimization/llm-scraper) · [Preços do Google AI Mode](https://dataforseo.com/pricing/google-serp/google-ai-mode-serp-api)

O runner registra a cobrança no envio, salva o ID da tarefa e faz uma consulta de resultado. Se houver tarefas na fila, execute o runner com `--fetch-pending` usando o mesmo arquivo e domínio. Essa operação consulta apenas IDs existentes. Opcionalmente, use `--wait-seconds 2700` para aguardar a fila. Arquivos `*.local.json` e seus temporários são ignorados pelo Git.

## Rodada por intenção da LK · 05/12/2026

Foram concluídas 40 respostas, com duas perguntas de marca, seis de categoria sem citar a LK e duas de comparação. ChatGPT, Gemini e Google AI Mode usaram a fila Standard com prioridade normal. Perplexity usou Live, conforme autorizado, e Claude ficou fora da rodada. O custo confirmado foi **US$ 0,096509** do teto de US$ 0,40. Cada superfície Standard custou US$ 0,012000 e Perplexity custou US$ 0,060509. O DataForSEO oferece Perplexity apenas em Live. [Documentação do Perplexity](https://docs.dataforseo.com/v3/ai_optimization/perplexity/llm_responses/overview/)

O arquivo local `lk-dataforseo-2026-12-05.local.json` guarda a resposta estruturada completa retornada pelo fornecedor, com supressão de e-mails e telefones, a pergunta, sua intenção, superfície, modo, modelo quando divulgado, datas e o índice de links. O índice mantém o caminho do item, a ordem de links no Markdown e a posição ou o deslocamento informado pelo fornecedor quando disponível. A ordem na estrutura da resposta e a posição do fornecedor são medidas distintas.

### Aparição e share of voice

Uma aparição é uma menção da LK no texto da resposta ou um link do domínio da LK na resposta ou em sua lista de fontes. O share of voice é exploratório. Ele divide as respostas que citam a LK pelo total de menções de LK, lojas concorrentes e marketplaces do painel revisado, com no máximo uma menção por loja em cada resposta. Marcas fabricantes foram excluídas do painel para evitar contar o nome do produto como menção a uma loja. Menções em alertas e ressalvas entram no total. As perguntas de marca já citam a LK e devem ser interpretadas separadamente.

| Intenção | Aparição da LK | Links para a LK | Share of voice da LK | Concorrentes mais citados, em número de respostas |
| --- | ---: | ---: | ---: | --- |
| Marca | 8/8 · 100% | 7/8 | 8/10 · 80,0% | StockX (2) |
| Categoria | 18/24 · 75% | 17/24 | 18/129 · 14,0% | Artwalk (11), Juicy Sneakers (11), Droper (8), Palmtree 48 (8), Guadalupe Store (7), Mercado Livre (7) |
| Comparação | 4/8 · 50% | 3/8 | 4/57 · 7,0% | Artwalk (6), Guadalupe Store (6), Droper (5), Maze (5), Authentic Feet (3), Pineapple Co. (3), Sunika (3) |

Na categoria, a LK apareceu nas quatro superfícies para Mexico 66, Salomon XT-6 e Air Jordan 1 Low. A pergunta ampla sobre lojas de tênis importados teve menção em uma de quatro superfícies. Na comparação, houve menção em uma de quatro respostas sobre as melhores lojas online e em três de quatro na comparação por curadoria de raros e autenticidade.

### Fontes com maior presença

A frequência abaixo é o número de respostas com o mesmo domínio, após remover `www.` e contar cada domínio uma vez por resposta. Entram links no texto e citações estruturadas, com exclusão de listas de busca auxiliares, imagens hospedadas pelo provedor e links genéricos de navegação.

| Intenção | Domínios mais usados como fonte |
| --- | --- |
| Marca | **lksneakers.com.br (7)**, loja própria. **reclameaqui.com.br (3)**, reputação. |
| Categoria | **lksneakers.com.br (17)**, **artwalk.com.br (10)**, **juicysneakers.com.br (10)** e **palmtree48.com.br (9)**, lojas. **nike.com.br (7)** e **newbalance.com.br (5)**, fabricantes. **manualdohomemmoderno.com.br (3)**, editorial. **droper.app (2)**, marketplace de revenda. |
| Comparação | **lksneakers.com.br (3)**, **sunika.com.br (3)** e **maze.com.br (3)**, lojas. **droper.app (3)**, marketplace de revenda. **artwalk.com.br (2)** e **thehypestore.com.br (2)**, lojas. |

### Preço e estoque

- **Preço compatível na amostra verificada.** O Perplexity estimou o Mexico 66 em cerca de R$ 2.499 na LK. A coleção pública lista várias versões nesse valor e variantes com outros preços. Não foi identificado erro de preço nesse exemplo. [Coleção Mexico 66 da LK](https://lksneakers.com.br/collections/onitsuka-tiger-mexico-66)
- **Estoque generalizado indevidamente.** Uma resposta de comparação do AI Mode descreveu o estoque da LK como totalmente próprio e centralizado. A página pública do Mexico 66 Black and White informa que o item pode estar sujeito a encomenda. A resposta não sustenta uma promessa de pronta-entrega para todo o catálogo. A evidência pública não permite confirmar saldo histórico por SKU e tamanho. [Página do Mexico 66 Black and White](https://lksneakers.com.br/products/tenis-onitsuka-tiger-mexico-66-black-and-white-preto)

### Três achados para o cliente

1. A LK já aparece bem quando a pessoa procura modelos específicos. Ela foi citada nas quatro superfícies para Mexico 66, Salomon XT-6 e Air Jordan 1 Low, mas só uma vez quando a busca foi por lojas de tênis importados em geral.
2. As respostas de comparação dão mais espaço a outras lojas. Artwalk e Guadalupe Store apareceram seis vezes cada, contra quatro da LK. Nessa intenção, Droper, Sunika e Maze foram usados como fonte tão frequentemente quanto o site da LK.
3. Uma resposta tratou o estoque da LK como integralmente próprio. Deixar explícita a diferença entre pronta-entrega e encomenda por variante ajuda a evitar que o comprador espere um prazo que a loja não prometeu.

## BFF

Pipeline, páginas técnicas, Search Console, GA4 da agência, operações e conteúdo usam rotas relativas na Platform. O proxy exige sessão de agência para os domínios internos, valida o pixel no tenant e usa lista fechada de método e caminho. As escritas por ID existentes nos domínios expostos passam por filtros de cliente no Core. A página de aprovação encaminha o token de capacidade ao Core. O gerenciador de chaves exige sessão de owner/admin e a autenticação de chave que o Core já exigia. As duas operações `apply` de Shopify ficam fora da lista do proxy. O painel legado de AI Visibility, suas configurações e a importação de CSV foram retirados do roteamento e da navegação da Platform. O cartão de prompts continua exibindo o estado vindo do BFF. Outros módulos com chamadas diretas foram identificados no inventário e seguem com rotas próprias.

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
