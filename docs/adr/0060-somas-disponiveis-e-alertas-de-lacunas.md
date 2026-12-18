# ADR-0060 — Somas disponíveis e alertas de lacunas

Estado: decisão do mantenedor em18/12/2026; implementação em validação local.

## Decisão

Uma ausência pertence ao período e ao recorte em que ocorre. Em somas temporais
(`sum`), ela não apaga os valores dos outros períodos: somar as parcelas
numéricas disponíveis, identificar o resultado como `partial_sum` quando faltar
alguma parcela e acionar o indicador de alerta existente. Sem nenhuma parcela
numérica, conservar ausência; não produzir zero. Uma seleção sem acumular mantém
cada célula original. Acumulado no ano recomeça no ano seguinte.

O usuário corrigiu explicitamente a interpretação anterior: isso é correção do
comportamento, não uma exceção dependente de novo aceite. A decisão substitui a
propagação temporal de ausência das ADRs0013/0026 para somas. Composição de taxas,
médias, último valor, sigilo, nominal e demais regras não aditivas conservam seus
contratos próprios. Não estimar um mês ausente nem completar seus detalhes por
diferença de um Total positivo.

Na projeção compatível do Sinesp, uma linha de vítimas com Total zero explícito
não pode invalidar o sexo das demais vítimas. Quando todo sexo preenchido na
mesma linha também for zero, a contribuição dos campos vazios para essa soma é
zero. Isso não modifica as células da origem canônica ou os literais Bronze.
Campos incompatíveis continuam exigindo revisão; relações Total×detalhes são
conferidas no mesmo recorte, sem somar marginais ou misturar universos.

O portal recebe o status de soma parcial e o mostra nos valores e no indicador
amarelo de informação. O aviso A4 passa a descrever somas parciais em geral,
incluindo as temporais. Valores com lacunas não recebem apresentação de soma
completa. Percentuais continuam com a base contratada e valores disponíveis;
Não informado é categoria explícita, nunca resto calculado de Total positivo.

A tabela preserva os períodos separados mesmo quando Acumular está ativo no
mapa/gráfico. Seu indicador de informação também sinaliza a seleção com valores
e lacunas, incluindo observações não disponíveis e períodos sem linha. Sigilo
continua distinto de ausência; a tabela não é convertida em acumulado.

## Validação exigida

Testar meses com e sem valor, soma de zeros válidos, nenhuma parcela numérica,
acumulado corrente e reinício anual, período seguinte íntegro, preservação de
sigilo e operações não aditivas. No Sinesp, auditar todos os31eventos e todo o
histórico local, conferir Total×sexo, preservar a origem e recompor somente as
projeções afetadas em candidata isolada. Demonstrar os alertas na API e navegador.

A decisão não autoriza capturas novas, ativação, push ou implantação externa.
