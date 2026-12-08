# Desempenho da ingestão de tracking

Referência de produção na auditoria de 08/12/2026. As respostas 200 tiveram p50 de 2,202 s e p95 de 3,443 s. A mudança ainda precisa ser medida com tráfego representativo em staging. Os testes locais verificam o comportamento e a quantidade de chamadas.

## Mudança

- Os logs usam um identificador aleatório interno e medem autorização, resolução, validação, operações PostgREST e tempo até o início da resposta. O trace completo sai para requisições acima de 1 s e para uma amostra das demais. A variável `INGEST_TIMING_SAMPLE_RATE` aceita uma fração entre `0` e `1` e tem padrão `0.05`. Diagnósticos de falha continuam independentes da amostra de timing. Os logs não incluem valores de payload, slug, token, IP, user-agent nem mensagens brutas de exceção.
- Cada instância tem seu próprio cache de UUID por slug ou pixel ID com TTL de cinco minutos. Criação e arquivamento invalidam o cache local. Outras instâncias e alterações externas de alias convergem pelo TTL. Em todas as requisições do navegador, a mesma consulta verifica `tracking_ingest_tokens.is_active` e `clients.is_active` por FK e inner join. Assim, token revogado e cliente desativado são bloqueados na próxima autenticação após o commit, mesmo com cache quente. Credenciais de serviço resolvem o cliente ativo em leitura fresca. A rotação dessas chaves de ambiente depende da atualização do runtime em cada instância.
- O ACK de eventos aceitos só vem após confirmação do insert. O índice parcial único existente `tracking_events_event_id_dedup` protege `(client_id, event_id)` para IDs não nulos, inclusive em concorrência. Se algum insert ficar sem confirmação, a rota devolve 503 para permitir retry. Eventos já gravados retornam como duplicados. Não é necessário criar outro índice.
- O envelope continua exigindo de 1 a 50 itens. Cada item tem validação de schema e depois de regras de negócio. Um item malformado recebe status `rejected` na posição original, com o ID recebido se disponível. Os demais são gravados normalmente.
- Apenas a telemetria `last_used_at` vai para background. O limite é um agendamento por cliente por minuto em cada processo. Se o processo cair ou essa atualização falhar, o insert confirmado continua gravado. Sessão, identidade, consentimento e atribuição mantêm a ordenação do fluxo atual e seus contadores continuam fazendo parte da resposta. Desacoplar essas etapas com garantia de replay exige outbox durável ou RPC transacional e um contrato de resposta para enriquecimento pendente.
- A instrumentação mede leitura, parse, resolução da configuração, verificação e processamento em background. Separa HMAC ausente de HMAC divergente e registra as categorias de tópico e shop após HMAC válido. Quando há domínio configurado, registra se o header coincide. Isso é diagnóstico e preserva a aceitação atual de tópicos e lojas. Nenhum valor de header é incluído nos logs novos.

## Chamadas síncronas ao banco

No navegador com token válido, fora dos caminhos de falha e sem retries. O cache não suprime a consulta de autenticação. A deduplicação em lote cobre IDs comuns de até 64 caracteres, limitando a URI; IDs fora desse formato usam a consulta individual existente.

| Cenário | Antes | Depois, cache quente | Depois, cache frio |
|---|---:|---:|---:|
| Antes de processar eventos | 4–6 | 1 | 2–3 |
| 1 evento novo sem sessão/identidade | 6–8 | 3 | 4–5 |
| 1 page view com sessão e identidade existentes | 9–11 | 6 | 7–8 |
| 10 eventos novos sem sessão/identidade | 24–26 | 3 | 4–5 |
| 10 page views com sessão e identidade existentes | 54–56 | 33 | 34–35 |

Para `N` eventos novos com IDs comuns e enriquecimento de custo `E`, eram `4–6 + 2N + E` chamadas. Agora são `3 + E` com cache quente. Com dedup não agrupável, acrescentar as consultas individuais correspondentes. O write de `last_used_at` pode ocorrer após a resposta e fica fora dessa tabela.

## Modelo de latência e regiões

As faixas são premissas de cenário para RTT efetivo de uma chamada reutilizando conexão, e não medidas entre estas implantações. Uso **150–220 ms** para Califórnia → São Paulo e **105–160 ms** para Virgínia → São Paulo. Basta multiplicar pela quantidade de chamadas sequenciais para obter a parcela de rede estimada. A latência do navegador inclui também edge, CPU, filas, SQL e conexões frias. [Regiões Railway](https://docs.railway.com/deployments/regions) · [Regiões Supabase](https://supabase.com/docs/guides/platform/regions)

| Cenário | Califórnia antes | Califórnia depois, quente | Virgínia depois, quente |
|---|---:|---:|---:|
| 1 evento novo sem sessão/identidade | 900–1.760 ms | 450–660 ms | 315–480 ms |
| 1 page view com sessão e identidade existentes | 1.350–2.420 ms | 900–1.320 ms | 630–960 ms |
| 10 eventos novos sem sessão/identidade | 3.600–5.720 ms | 450–660 ms | 315–480 ms |

**Meta p95 < 500 ms.** A redução de chamadas é verificável, mas o modelo indica que o caminho com enriquecimento ainda excede o orçamento. Para atingir a meta na região atual, avaliar uma única operação na rede para persistir o evento e o trabalho durável. Antes de decidir sobre região, medir chamadas com conexão quente e fria em staging em ambas as origens, conferir a distribuição por tipo de evento e tamanho de lote e comparar p50/p95/499/503. A Virgínia (`us-east4-eqdc4a` no Railway) tende a reduzir o RTT para São Paulo, porém o efeito no tráfego real e nos jobs do worker depende do volume e do caminho de rede. Nenhuma região foi alterada.
