# Migração para Merchant API v1

## Chamadas migradas

| Content API for Shopping v2.1 | Merchant API v1 | Tabelas existentes |
| --- | --- | --- |
| `GET products` | `GET /products/v1/accounts/{account}/products` | `merchant_products` |
| `GET productstatuses` | A mesma listagem de Products, via `productStatus.destinationStatuses` e `productStatus.itemLevelIssues` | `merchant_product_statuses`, `merchant_product_issues` |
| `POST reports/search` para performance | `POST /reports/v1/accounts/{account}/reports:search`, view `product_performance_view` | `merchant_product_performance` |
| `POST reports/search` para benchmark | A mesma rota de Reports, view `price_competitiveness_product_view` | `merchant_price_benchmarks` |

O painel continua lendo as mesmas colunas, chaves e snapshots. A migração recompõe o identificador persistido no padrão `canal:idioma:feedLabel:offerId`. A amostra histórica da LK confirmou `online:pt:BR:` e `local:pt:BR:`. Os benchmarks atuais são fotografados na data da coleta, pois a view v1 não fornece uma data histórica de referência. O coletor traduz preços em micros e preserva as listas de países e os destinos do catálogo usados anteriormente. [Migração de Products](https://developers.google.com/merchant/api/guides/compatibility/products) · [Migração de Reports](https://developers.google.com/merchant/api/guides/compatibility/reports)

A view de performance usa `offer_id` e `store_type`, sem ID completo. O coletor cruza esses campos com o catálogo. Registros ambíguos, em outra moeda ou sem métricas exigidas pelas colunas obrigatórias são contabilizados em `performance_rows_skipped` e não são persistidos. A documentação do Google limita as métricas de conversão desse relatório ao tráfego gratuito, portanto as linhas de Ads sem conversões e valor retornados não cabem no contrato atual. Persistir essas impressões e cliques com conversões indisponíveis exigirá uma mudança separada para aceitar valores nulos. [Campos do relatório v1](https://developers.google.com/merchant/api/reference/rest/reports_v1/accounts.reports#ProductPerformanceView)

A integração legada não chamava o serviço de renderização ou de ações de Issues. Os problemas usados pelo painel vêm diretamente de Products v1. A Issue Resolution API é opcional para renderizar orientações e iniciar ações e não é chamada pelo coletor. Também não havia uma chamada de best sellers a migrar. [Issues no Products](https://developers.google.com/merchant/api/guides/products/list-products-data-issues) · [Migração do suporte](https://developers.google.com/merchant/api/guides/compatibility/merchant-support)

## Ativação para LK Sneakers

1. No projeto Google Cloud **492262372066**, confira se **Merchant API** (`merchantapi.googleapis.com`) está habilitada em **APIs e serviços → Biblioteca**. Habilite-a se aparecer **Ativar**. O teste anterior com Merchant v1 respondeu 401, compatível com falta de registro do projeto, mas o estado no console IAM não foi verificado. [Habilitação oficial](https://developers.google.com/merchant/api/guides/quickstart/create-project) · [Console do projeto](https://console.cloud.google.com/apis/library/merchantapi.googleapis.com?project=492262372066)
2. A conta Merchant deve ser de produção, com homepage verificada. O usuário que concedeu OAuth precisa ter `ADMIN` diretamente na conta Merchant de destino e escopo `content`. A permissão de um administrador herdada via conta avançada não serve para registrar uma subconta. Se o número da LK for uma subconta, confira a topologia do Merchant e escolha a conta de registro apropriada antes de executar. Para os relatórios, o usuário de coleta precisa de `PERFORMANCE_REPORTING` ou `ADMIN`. [Registro oficial](https://developers.google.com/merchant/api/guides/quickstart/registration) · [Acesso aos relatórios](https://developers.google.com/merchant/api/guides/reports/get-started)
3. Um operador com acesso aos segredos do runtime executa o script local a partir da raiz. A conta Merchant informada deve corresponder à configuração ativa da LK. O script pergunta o e-mail da conta Google de contato sem eco, envia o registro uma vez e evita mostrar credenciais ou o corpo retornado. A operação vincula o projeto associado ao cliente OAuth em uso. Ela não roda no scheduler.

```powershell
python scripts/register_merchant_developer.py --client lk-sneakers --merchant-id <ID_MERCHANT_LK> --execute
```

O comando pressupõe que o ambiente disponibilize as credenciais do Supabase, a configuração OAuth do Google e a chave já usada para ler a credencial criptografada. Após o registro, o Google orienta aguardar até cinco minutos pela propagação. A validação em produção deve começar por uma leitura pontual do catálogo e dos Reports. Nenhum registro ou ativação foi executado por este PR.

A parada local registrada em 01/08/2026 antecede o sunset oficial em 18/08. O teste posterior confirmou `SERVICE_DISABLED` para a API antiga, mas essas datas não identificam sozinhas a causa da interrupção inicial. [Cronograma oficial](https://developers.google.com/shopping-content/guides/deprecation-and-sunset)

## Product Studio

Próximo passo separado. O endpoint de sugestões da Merchant API está em `productstudio/v1alpha`. Antes de integrar ao AI Presence, validar elegibilidade, limites e a gravação como sugestão para revisão humana, sem alterar o feed automaticamente. [Endpoint de sugestões](https://developers.google.com/merchant/api/reference/rpc/google.shopping.merchant.productstudio.v1alpha/TextSuggestionsService/GenerateProductTextSuggestions)

## Agregação e retenção proposta

O cálculo do snapshot lê status e problemas em intervalos de IDs de produto, usando os índices existentes de cliente e produto. Cada intervalo é paginado de forma independente. O agregado preserva as contagens por produto distinto e só é publicado depois que todas as leituras terminam. Um produto pode ter destinos aprovados e reprovados no mesmo dia.

Proposta: manter **30 dias de detalhe** em `merchant_product_statuses` e `merchant_product_issues`. Com o volume observado na LK, a janela equivale a aproximadamente 2,9 milhões de linhas por cliente. Após esse prazo, manter os agregados diários, incluindo contagens por aprovação, severidade e destino online/local. Preservar também a frequência por código se o histórico precisar explicar a evolução de um problema. O snapshot atual guarda os cinco códigos mais comuns. A granularidade adicional exige uma entrega separada antes da retenção.

O expurgo deve rodar em lotes pequenos por cliente e data, com um único worker e registro do progresso. Só expurgar datas cujo agregado foi validado. Fazer uma simulação com contagens, conferir o plano de consulta, validar backup e fazer o primeiro lote com supervisão. Manter uma exceção explícita para investigações que precisem do detalhe. Nenhum expurgo ou migration é executado por esta mudança.
