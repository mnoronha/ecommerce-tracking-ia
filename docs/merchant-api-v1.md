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

## Registro do projeto na conta principal da NoroLabs

O projeto **492262372066** deve ser registrado uma vez na conta Merchant Center da **NoroLabs (5828372839)**, com o site da agência verificado. Use a conta principal da agência para qualquer cliente atendido. Ative a Merchant API no projeto se ela ainda estiver desabilitada. [Registro oficial](https://developers.google.com/merchant/api/guides/quickstart/registration) · [Console do projeto](https://console.cloud.google.com/apis/library/merchantapi.googleapis.com?project=492262372066)

O argumento `--client` seleciona somente a credencial OAuth guardada. O alvo vem de `--merchant-account-id`. Primeiro execute a verificação somente leitura com uma credencial que tenha o escopo `content`. O script verifica a própria identidade na conta alvo via `users/me` e exige acesso direto `ADMIN` e estado `VERIFIED`. [Consulta da identidade](https://developers.google.com/merchant/api/reference/rest/accounts_v1/accounts.users/get)

~~~powershell
python scripts/register_merchant_developer.py --client lk-sneakers --merchant-account-id 5828372839
~~~

Com o acesso confirmado, execute uma vez com `--execute --project-number 492262372066`. Informe o e-mail Google de contato da agência no prompt oculto. O script consulta `getDeveloperRegistration` para verificar o número em `gcpIds`. Se a confirmação falhar após o Google aceitar o POST, aguarde até cinco minutos e consulte o vínculo novamente antes de considerar outro registro. [Verificação do vínculo](https://developers.google.com/merchant/api/guides/accounts/manage-transition-gcp-projects)

O Google pode bloquear a consulta de identidade com HTTP 401 enquanto o projeto estiver sem registro. Para o primeiro registro, confirme na interface do Merchant Center que a mesma identidade Google é administradora direta e verificada da conta principal da NoroLabs. Depois use a exceção explícita abaixo. O script envia um único POST, confirma o projeto com `getDeveloperRegistration` e só depois consulta `users/me`. Se o POST for aceito, consulte o vínculo novamente em caso de atraso e evite outro POST. [FAQ oficial](https://developers.google.com/merchant/api/guides/quickstart/faq)

~~~powershell
python scripts/register_merchant_developer.py --client lk-sneakers --merchant-account-id 5828372839 --execute --project-number 492262372066 --skip-admin-check
~~~

Após o registro, o projeto pode consultar as contas dos clientes conforme o acesso da identidade OAuth em cada conta. Para relatórios, a identidade precisa de `PERFORMANCE_REPORTING` ou `ADMIN`. [Acesso aos relatórios](https://developers.google.com/merchant/api/guides/reports/get-started)

A parada local registrada em 01/08/2026 antecede o sunset oficial em 18/08. O teste posterior confirmou `SERVICE_DISABLED` para a API antiga, mas essas datas não identificam sozinhas a causa da interrupção inicial. [Cronograma oficial](https://developers.google.com/shopping-content/guides/deprecation-and-sunset)

## Product Studio

Próximo passo separado. O endpoint de sugestões da Merchant API está em `productstudio/v1alpha`. Antes de integrar ao AI Presence, validar elegibilidade, limites e a gravação como sugestão para revisão humana, sem alterar o feed automaticamente. [Endpoint de sugestões](https://developers.google.com/merchant/api/reference/rpc/google.shopping.merchant.productstudio.v1alpha/TextSuggestionsService/GenerateProductTextSuggestions)

## Agregação e retenção proposta

O cálculo do snapshot lê status e problemas em intervalos de IDs de produto, usando os índices existentes de cliente e produto. Cada intervalo é paginado de forma independente. O agregado preserva as contagens por produto distinto e só é publicado depois que todas as leituras terminam. Um produto pode ter destinos aprovados e reprovados no mesmo dia.

Proposta: manter **30 dias de detalhe** em `merchant_product_statuses` e `merchant_product_issues`. Com o volume observado na LK, a janela equivale a aproximadamente 2,9 milhões de linhas por cliente. Após esse prazo, manter os agregados diários, incluindo contagens por aprovação, severidade e destino online/local. Preservar também a frequência por código se o histórico precisar explicar a evolução de um problema. O snapshot atual guarda os cinco códigos mais comuns. A granularidade adicional exige uma entrega separada antes da retenção.

O expurgo deve rodar em lotes pequenos por cliente e data, com um único worker e registro do progresso. Só expurgar datas cujo agregado foi validado. Fazer uma simulação com contagens, conferir o plano de consulta, validar backup e fazer o primeiro lote com supervisão. Manter uma exceção explícita para investigações que precisem do detalhe. Nenhum expurgo ou migration é executado por esta mudança.
