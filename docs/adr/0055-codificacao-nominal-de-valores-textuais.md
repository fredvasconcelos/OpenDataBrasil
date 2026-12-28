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

## Aplicação de 11/12/2026 — situação oficial da variação

A autorização de codificação também permite guardar rótulos oficiais de suporte
estatístico. A política `sidra-significance-95/1` exige contrato explícito por variável:
A = 2 significa ausência de significância estatística a 95% de confiança; Z = 3
significa significância estatística a 95% de confiança. Os códigos 0/1 continuam
reservados a Não/Sim. Não se calcula teste, p-valor ou intervalo de confiança.

A referência é o descritor oficial da tabela 6468: variáveis 9130 e 9131, situações
das variações publicadas nas variáveis 9402 e 9405. A nota precisa declarar os dois
significados, e o contrato verifica nomes, tipo, unidade, proibição de soma, IDs e
hashes do descritor e da nota. A permissão não libera letras genéricas de precisão.
Outro rótulo ou número não contratado interrompe a transformação; X, ... e .. preservam somente
os estados oficiais de sigilo, indisponibilidade e não aplicável.

Um suplemento nominal usa dataset `ibge-onda-t6468-nominais` e fato
`fact_onda_t6468_nominais`, com seleção explícita das variáveis e dicionários.
As medidas numéricas existentes permanecem no fato anterior; não se preenchem colunas
de uma chave já integrada. A retomada recusa mudança do catálogo fixado, incluindo
namespace, dicionário e contrato. A ficha e os quatro formatos de exportação conservam
o vínculo com a variável de comparação, os significados e os hashes da fonte.

Testes cobrem o percurso Bronze → Silver → Gold e os quatro formatos. A captura real
e sua reconciliação continuam necessárias antes de incluir esses códigos num release.
O contrato não amplia por inferência calendários, geografia ou famílias de tabelas.

### Variável nominal sem vínculo quantitativo individual comprovado

Em outras tabelas trimestrais, a fonte publica uma situação A/Z e medidas separadas
de variação absoluta e percentual. O nome da situação não coincide com o de uma única
medida quantitativa. Isso não apaga o significado A/Z explicitamente declarado na nota.

A política adicional `sidra-significance-95-source/1` exige a mesma prova da nota,
variável básica sem unidade e sem permissão de soma, IDs, hashes e códigos A=2/Z=3.
Ela registra os três campos da comparação quantitativa como `null`: não escolhe uma
medida por semelhança, não afirma equivalência entre variações e não calcula um teste.
A situação mantém seu nome oficial, que identifica o contraste e a população.

A política anterior permanece inalterada para contratos com vínculo individual
comprovado. Nenhum contrato antigo é convertido ou recodificado. As duas políticas
preservam estados especiais, namespace separado, não aditividade, raw e metadados nos
quatro formatos. O calendário Trimestre Móvel continua fora deste contrato.

## Consulta nominal no portal

A ficha da API expõe `value_encoding` com dicionário, significados oficiais disponíveis
e as restrições de ordem/agregação. O portal consulta os códigos na tabela, com seu
dicionário; não representa esses códigos em escalas de mapa ou eixos quantitativos.
A tabela não aplica fatores de unidade nem oferece percentuais dos códigos. A unidade
original e os valores continuam na fonte, na Gold e nas exportações rastreáveis.

O marcador literal `-` conserva valor zero, estado `true_zero` e raw `-`, conforme
a legenda geral do SIDRA. Não entra no dicionário nominal nem equivale a Não, A ou Z.
Nos indicadores nominais a tabela mostra o símbolo original com essa explicação;
as exportações conservam valor e estado. A permissão exige simultaneamente raw `-`,
estado `true_zero` e valor zero: um número não contratado ou estado divergente continua
recusado. Não se atribui a esse zero um resultado do teste de significância.
