# ADR-0055 — Codificação nominal de valores textuais

- Data: 10/12/2026.
- Estado: aceita pelo mantenedor nesta data, para Sim/Não e para múltiplas categorias textuais.

## Decisão

Os valores textuais publicados pela fonte podem receber códigos inteiros por variável.
Sim = 1 e Não = 0. Outros rótulos têm dicionário explícito, persistido antes da
transformação e acrescentado sem reajustar códigos anteriores. Os códigos não indicam
ordem, magnitude ou quantidade. A transformação não muda Bronze nem `value_raw`.

Cada contrato identifica tabela, variável, hashes do descritor/notas e o dicionário.
Os rótulos são literais: não há normalização automática de grafia ou equivalência.
Categorias novas exigem acrescentar o rótulo ao dicionário e nova candidata; nenhuma
categoria ausente na remessa é apagada. O utilitário reserva os códigos 0/1 para Não/Sim.

A Silver e a Gold conservam Decimal(38,13), o original textual, o estado, a origem e o
dicionário associado. Um código zero de Não é `valid`, sem ser confundido com zero
arredondado. Sigilo, indisponibilidade, não aplicável e faixas mantêm seus estados.
`NA` e `N/A` exigem significado documentado pela fonte e não recebem código por inferência.

Os indicadores nominais são não aditivos, sem soma territorial, temporal ou entre
categorias. O empacotamento preserva essa restrição ao revisar a aditividade do descritor,
inclusive quando a fonte permite somar a medida antes da codificação.
Igualdade de códigos não comprova uma família de tabelas irmãs: permanecem
independentes até prova semântica dos dicionários e universos. A unidade da fonte continua
registrada; notas e metadados distinguem o código nominal do valor quantitativo.

O contrato e `categorical-values.json` guardam o dicionário. A ficha Gold guarda a
codificação nas ressalvas. As exportações incluem o dicionário reversível e declaram
expressamente a transformação, substituindo a declaração de valor não convertido.

## Limites e verificação

A autorização não homologa qualquer texto como categoria nem qualquer tabela completa.
Notas, calendários, geografia, cobertura e reconciliação continuam obrigatórios.
Rótulos desconhecidos interrompem a transformação da tabela. Não se aplica um encoder
ajustado de novo a cada lote. Não se reprocessam tabelas numéricas já preservadas.

Testes cobrem estabilidade incremental, Sim/Não, manutenção de estados especiais,
recusa de colisões/ausências, Bronze → Silver → Gold e os quatro formatos de exportação.
A preparação e os testes não significam ativação ou publicação na beta.
