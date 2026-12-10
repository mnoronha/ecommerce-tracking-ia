# PRD V3 — §6.13 Growth Planning (extrato para o simulador)

> Extraído do PRD V3 (10/12/2026). Implementar agora SOMENTE a função pura de §6.13.2 (cenário direto/inverso) com os fixtures. §6.13.1, §6.13.3 e §6.13.4 são contexto: NÃO implementar persistência, partições ou metas diárias neste PR.

### 6.13 Growth Planning — metas, histórico e cenários (Fase 1A/2)

**Problema:** comparar resultados apenas com o mês anterior não informa se a operação está no caminho da meta. O planejamento manual se fragmenta entre planilhas, relatórios e decisões de mídia.

**Objetivo:** uma versão aprovada do plano anual/mensal por cliente, alimentada por fatos canônicos, com hipóteses explícitas, acompanhamento diário e ações vinculadas ao desvio. Não é um novo serviço nem um motor de atribuição. O Growth Planning usa Revenue, Customer, Inventory, Budget, Data Health e Growth Diagnostics.

#### 6.13.1 Histórico e criação do plano

- Histórico mensal e diário com receita captada (pedidos registrados elegíveis), receita paga, receita líquida de mercadoria, reversões, aprovação por valor e por quantidade, mídia, sessões totais e de mídia, participação de sessões pagas, CPS geral e de mídia, pedidos captados/pagos, ticket, conversão, CPA, MER, ROAS por plataforma, novos/recorrentes e cobertura. Comparação MoM, YoY e períodos personalizados; 7/30/90/365 dias quando disponíveis. Agregar razões a partir de somas dos numeradores/denominadores, não médias simples; separar totais e médias.
- Selecionar baseline por período, canal, loja e tipo de receita; mostrar data, cobertura, dias úteis, promoções e anomalias. Os históricos da planilha não são dados dos clientes Noro. Importação de metas por CSV é opcional; não importar fórmulas arbitrárias, macros ou credenciais.
- Criar meta anual, trimestral e mensal por escopo (online, físico, outros separados); aceitar meta mensal independente para o piloto. Definir ano, moeda, fuso, KPI alvo, definição de receita, limites de mídia, responsáveis e premissas. Quando houver plano anual, meses devem somar o anual; trimestres são rollup dos meses, não metas adicionais a somar.
- Estados `DRAFT`, `IN_REVIEW`, `APPROVED`, `SUPERSEDED`, `ARCHIVED`; aprovação congela versão e autor. Alteração de meta gera nova versão com motivo, diff e data efetiva; não reescrever retrospectivamente plano original. Manter comparação com meta original e vigente. Reforecast não modifica meta aprovada. Permitir plano sem histórico suficiente com premissas manuais identificadas, mas bloquear recomendação quantitativa baseada em histórico inexistente.

#### 6.13.2 Contrato do simulador matemático

Escolher explicitamente modo **blended** (toda receita online e todas as sessões online) ou **mídia** (sessões pagas e pedidos/receita sob modelo de associação compatível). Não aplicar conversão total às sessões pagas como se fosse previsão de venda atribuída. No modo blended, CPS geral = investimento / sessões totais é uma razão de eficiência, não custo causal de gerar sessões. O cenário de escala com CPS constante é apenas hipótese, não efeito marginal comprovado.

| Símbolo / métrica | Definição |
|---|---|
| `I` | Investimento de mídia definido no cenário |
| `c` | CPS = `I / S`, no escopo selecionado |
| `S` | Sessões elegíveis, mesma fonte e escopo |
| `q` | Pedidos captados / sessões elegíveis (não confundir com sessões que converteram) |
| `T` | Ticket captado = receita captada / pedidos captados |
| `a` | Receita paga / receita captada da mesma coorte de pedidos e janela madura, taxa de aprovação por valor |
| `r` | Reversões pós-pagamento / receita paga, se receita alvo líquida exigir e dados existirem |
| `P` | Pedidos captados esperados = `S × q` |
| `R_cap` | Receita captada esperada = `P × T` |
| `R_paid` | Receita paga esperada = `R_cap × a` |
| `R_net` | Receita líquida esperada = `R_paid × (1 − r)` em base de mercadoria consistente, sem descontar reversão duas vezes |
| CPA captado | `I / P`; CPA pago exige taxa de aprovação por pedidos, não por valor |
| MER projetado | `R_target / I` para receita total no escopo de mídia compatível; não chamar de ROAS atribuído |

Modo direto: dado `I` e `c > 0`, `S = I / c`; ou informar `S` diretamente (sem presumir que orçamento determina tráfego). Modo inverso para meta paga `M`: `S_req = M / (q × T × a)`; `I_req = S_req × c`; para meta líquida acrescentar `(1 − r)` ao denominador. Se o plano tem receita orgânica/direta projetada separadamente, somá-la somente se o grupo de canais for exclusivo e o modelo de associação for definido, nunca somar receita atribuída Meta+Google à receita real. Se houver meta de MER, `I_max = M / MER_alvo`; mostrar inviabilidade quando investimento requerido exceder limite, não ajustar inputs ocultamente. Calcular necessidade de conversão, ticket ou sessões isoladamente com as outras variáveis fixas. Zero/ausente, denominador zero e percentuais inválidos produzem estado de inviabilidade ou indisponível, não infinito nem zero fictício. Usar decimal, arredondamento financeiro ao final e pedidos esperados fracionários internamente; arredondar apenas apresentação.

**Cenários:** atual (baseline), desejado (resolver inversamente pela meta), ideal (melhorias explícitas), conservador/base/agressivo e personalizado como presets reutilizáveis, sem multiplicar tabelas. Mostrar alterações frente ao baseline, dependências, responsável, restrições de estoque e mídia, premissas manuais e fonte. Cenário não é forecast; salvar snapshot de inputs, versão do cálculo e resultados. Não gerar projeções numéricas por LLM. Não impor melhoria de aprovação se pedidos já são pagos ou se não há medida confiável de captado.

**Fixtures de aceite (extraídas da planilha, não de clientes):** aba `1. PROJEÇÃO RÁPIDA`, C13/L13/C29/L29 = 6.500 / 0,43 / 150 / 0,018. Esperar 15.116,279 sessões, 272,093 pedidos, R$ 40.813,95 captados e razão 6,2791x (sem reversões, aprovação 100%). Aba `3. PLANEJADOR`, B5:B9/H5:H9: R$ 68.700, CPS 0,57, ticket 225, conversão 1,8%, aprovação 85%/97%. Receita captada R$ 488.131,58; paga R$ 414.911,84 ou R$ 473.487,63; delta R$ 58.575,79. A aprovação é hipotética, não lucro nem benefício observado. Testar também orçamento zero, mês incompleto, fontes ausentes, fuso, reversões, conversão inválida e meta inversa (R$ 20 mil pagos com premissas atuais da planilha implica cerca de R$ 3.311,55 em investimento).

#### 6.13.3 Distribuição de metas (Fase 2; opcional no MVP)

Cada dimensão é uma partição independente da mesma meta: canal de aquisição associado por regra explícita (inclui direto/desconhecido), tipo de cliente (novo/recorrente/desconhecido), marca/categoria ou grupos mutuamente exclusivos de produto. Não somar as dimensões umas às outras. Distribuição de investimento é outra partição, só para canais que recebem investimento. Cada partição possui peso, meta, fonte, modo (percentual/valor), ticket ou receita por unidade quando pertinente, estoque e confiança. Peso soma 100% com residual explícito; valor soma meta em centavos; alocar arredondamento por maior resto com tie-break estável. Não aprovar partição incompleta sem categoria residual.

Pedidos por canal = meta daquele canal / ticket correspondente, se receita e ticket têm a mesma base. Em produtos, pedido pode conter várias categorias: preferir receita por linha e unidades; não somar contagens de pedidos por produto como se fossem pedidos exclusivos. Se usuário fixar mix de pedidos e tickets diferentes, calcular receita implícita e informar diferença para meta; exigir reconciliação explícita. Validar receita por canal, cliente e produto independentemente; impedir publicação com total incompatível. Para LK, checar quantidade vendável, grade e reposições previstas confirmadas, não tratar estoque corrente como capacidade mensal garantida. Não forçar curva ABC 80/20 nem pesos genéricos; derivar histórico por cliente.

**Aceite:** partição 75/5/16/2/2% da aba `4. PROJEÇÕES` soma 100%; partição de novos/recorrentes 60/40 idem. Caso de regressão: F33 = R$ 927.450 enquanto `3. PLANEJADOR` H16 = R$ 473.487,63, divergência R$ 453.962,37; o sistema deve impedir aprovação da combinação, sem corrigir percentuais silenciosamente. Exibir conflito entre meta, quantidade e ticket. Confirmar estoque, mix e classificação desconhecida com dados reais antes de publicar.

#### 6.13.4 Metas diárias e sazonalidade

MVP: distribuir igualmente pelos dias do calendário real do mês (28/29/30/31), respeitando fuso; admitir pesos manuais e dias sem operação. Evolução: pesos por histórico comparável de dia da semana e eventos comerciais, com fallback uniforme quando amostra insuficiente. Não copiar data histórica de promoção como se estivesse confirmada no calendário futuro. Normalizar pesos não negativos; soma diária = meta mensal, incluindo centavos. Calcular orçamento diário e receita separadamente. Metas de taxa não são aditivas; calcular agregação ponderada pela base correta, não dividir CVR, CPA ou MER por dias. Não transformar mudança de meta em melhoria aparente: manter original, vigente e realizado.

**Aceite:** ano bissexto e não bissexto, 30/31 dias, feriado, dia sem operação, mudança de fuso e campanha cruzando mês; soma exata, edição de peso com redistribuição revisável, confirmação de versão e trilha de auditoria. Na planilha, B21:B23 do planejador divide por 30 enquanto H21:H24 usa os 29 dias de acompanhamento; o V3 não aceita essa inconsistência. H24 usa receita captada H14, enquanto meta paga H16 é outra base: selecionar explicitamente a base no plano.
