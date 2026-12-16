# Plano do cliente no AI Presence

`AI_PRESENCE_CLIENT_PLAN_ENABLED=true` habilita a prévia interna para os três pilotos com conteúdo em `pilot_plans.json`. A flag fica desligada quando ausente. As abas e o rascunho do relatório usam as rotas de presença já autenticadas pelo BFF. O resumo do portal continua com a própria projeção e não inclui o plano interno.

O arquivo versionado registra o mês do plano, as perguntas prioritárias, as páginas candidatas, o material e o estado editorial: `draft`, `approved` ou `published`. Os pilotos começam em `draft`. Para alterar o estado, revisar o conteúdo e atualizar o arquivo em PR. `published` requer evidência de publicação feita pela equipe responsável. O estado da ação não altera `approved_for_delivery` nem autoriza envio do relatório.

As séries usam as respostas já gravadas para os IDs de cada cliente desde a linha de base. Cada data tem o mesmo peso na média. Menção ao cliente e link do site têm contagens distintas. Respostas vazias, recusas conhecidas e estado de menção ausente ficam fora da amostra. Os resultados por superfície preservam a localização registrada. A série inclui as rodadas seguintes quando forem gravadas pelo fluxo regular de coleta.

Os materiais passam pela memória vigente do cliente e pelas guardas da vertical antes de aparecer. A revisão humana continua obrigatória, inclusive para fatos que passam pelas guardas automatizadas.

A aprovação de envio é registrada por administrador no histórico `audit_log`, vinculada ao UUID do cliente e à impressão digital da versão exibida. Uma mudança no relatório exige nova decisão. A aprovação só remove o aviso da versão para o cliente. O anexo técnico continua identificado como interno e o fluxo não envia o PDF.
