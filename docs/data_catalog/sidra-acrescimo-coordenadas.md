# Acréscimo de coordenadas SIDRA em tabelas existentes

O acréscimo amplia a cobertura de um indicador existente com células oficiais
em chaves novas. Não calcula estatísticas, harmoniza territórios ou substitui
valores anteriores. A continuidade mantém os contratos de grão, precisão,
linhagem e precedência curada.

## Condições do primeiro contrato

- As duas origens precisam estar reconciliadas, com chaves únicas e versões
  Delta fixadas. A captura continua sujeita ao contrato e ao orçamento do lote.
- Identificador do indicador, dataset, unidade, método e demais campos semânticos
  devem coincidir. Só cobertura territorial, períodos, contagem de observações
  e notas geradas de escopo podem crescer.
- Toda chave da observação nova deve ser ausente na base. O fato nativo também
  precisa ter schema, versão de contrato e grão iguais, com chaves disjuntas.
  Uma coordenada já presente é recusada mesmo quando seu valor coincide.
- Notas metodológicas da fonte devem ser idênticas. A conciliação só altera os
  prefixos conhecidos das notas geradas de cobertura, substituindo a pendência
  antiga por uma descrição dos recortes efetivamente publicados.
- Os fatos nativos deste contrato são Delta com protocolo de leitura 1 e sem
  partições físicas. Os originais e suas versões não recebem escrita.

Esse contrato atende, por exemplo, ao acréscimo de Grande Região quando o fato
anterior contém somente Brasil. Acrescentar uma coluna de medida ou preencher
células de uma linha já existente exige outra conciliação e é recusado aqui.
Ausência, zero verdadeiro, sigilo, valor textual original e todas as demais
colunas acompanham as células de origem.

## Precisão de fatos legados

Uma referência fixada pode apontar para um fato anterior à adoção das 13 casas,
mesmo quando a observação compartilhada já usa o contrato atual. A opção
`--elevar-precisao-legada` aplica somente `Decimal(38,6)` → `Decimal(38,13)` da
ADR-0053, na nova cópia do fato; versões e arquivos anteriores são preservados.
A opção exige `--acrescentar-coordenadas` e não altera as outras exigências de schema.

Esse primeiro caso fica restrito a fatos sem classificações. Cada medida legada
deve coincidir integralmente com as observações da base, por indicador, dataset,
território e período, incluindo valores nulos. Divergência, coordenada ausente,
outra escala ou fato legado com classificações interrompe o acréscimo. A cópia
confere todas as colunas e registra as conversões físicas por arquivo.

Isso acrescenta casas a números preservados; não recupera precisão já perdida e
não homologa a candidata N5. Fatos legados com classificações continuam exigindo
reconciliação própria antes da elevação.

## Integração e conferência

Os scripts `combinar_releases_sidra.py` e `juntar_catalogos_sidra.py` exigem
`--acrescentar-coordenadas`. Sem a opção, conservam a recusa anterior de
identificadores sobrepostos. O combinador exige uma base já integrada
(`--curado-combinado`) e o catálogo semântico da remessa
(`--semantica-onda`) para fatos existentes.

O registro revalida o contrato e os campos obrigatórios das tabelas produzidas,
exige a prova de disjunção e conserva referências herdadas nas versões fixadas.
A verificação independente continua confrontando todas as colunas das duas
origens com o resultado e a leitura pelo DuckDB. Pares curados afetados por novos
recortes devem ser reconciliados novamente; a retenção de uma prova anterior só
vale quando as células dos pares permanecem inalteradas.

Famílias, universos, rótulos, índice e camadas devem ser regenerados no mesmo
release. Mais linhas não comprovam completude de períodos, medidas, territórios
ou cruzamentos. Nenhum release é ativado por esse procedimento.

Os testes passam por Bronze, Silver e Gold com células de precisão de 13 casas,
zero verdadeiro e sigilo; comparam todas as colunas, preservam a versão original
e recusam sobreposição, troca de dataset, unidade, medida e nota metodológica.
