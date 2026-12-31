# Dicionários e exportações — contrato implementado

Atualizado em 31/12/2026. Versão `odb-export/2.0.0`
([ADR-0068](../adr/0068-pacote-zip-das-exportacoes.md)); a primeira versão é de 26/11/2026.
Código em desenvolvimento local; esta documentação não anuncia implantação na beta.

## Consultar a documentação

`GET /api/v1/dictionaries` lista as 335 fichas e seus estados documentais.
Inclui os 44 apoios sem KPI e a preparação de 50 candidatas: 21 N3, 11 N4 e 18 N5.
O campo `publicavel=false` não é uma avaliação negativa de todos esses dados:
indica que a conferência estática não substitui reconciliação/aceite do release.
A reprovação anterior da N5 permanece explícita.

`GET /api/v1/dictionaries/{entry_id}` entrega a ficha integral preservada, ligações
por tabela/variável, campos, códigos, contexto complementar, referências e métodos.
O identificador dos apoios inclui `apoio--`. A versão documental é um SHA-256 dos
sete arquivos de entrada, também identificados individualmente. Não é o release
Gold nem uma data de publicação. O proxy do portal admite somente leitura desses
documentos em `/odb-api/dictionaries`.

Fontes: `fichas.json`, `metodos.json`, `ligacoes.json`, `campos.csv`, `codigos.csv`,
`contextos-complementares.json` e `candidatas.csv` no acervo de dicionários.
Nenhuma definição ausente foi substituída por um nome, nem síntese parcial recebeu
o estado de método integralmente homologado.

## Preparar a expansão

```bash
python -I infrastructure/scripts/preparar_indicadores.py --output preparacao.json
```

Executar no ambiente instalado do projeto. O script confere vínculo KPI/indicador,
fato, fonte configurada, ficha e identificação de variável oficial. Não consulta
o banco de produção, baixa dados, refaz N3/N4/N5 ou ativa releases. O arquivo de
saída deve ser novo. A [preparação versionada](../data_catalog/dicionarios-2026-11-26/preparacao-expansao.json)
conserva os impedimentos e próximos passos de cada candidata.

## Exportação

`POST /api/v1/exports` devolve um pacote ZIP (`application/zip`). Por padrão, usa
`format="csv"` e `modelo="plano"`. O arquivo se chama `<kpi>_<onde>_<formato>.zip` no modelo
plano e `<kpi>_<onde>_<formato>_estrela.zip` no [modelo estrela](#modelo-estrela-adr-0065).
`<onde>` indica o nível ou `niveis` quando há mais de um. Os cabeçalhos `X-ODB-Format` e
`X-ODB-Modelo` e o pedido gravado na proveniência informam o formato e o modelo efetivos.

### Arquivos do pacote plano

| Ordem | Arquivo | Conteúdo |
|---|---|---|
| 1 | `LEIA-ME.pdf` | Capa: resumo, como citar, fonte e licença, filtros, avisos, como usar e índice |
| 2 | `dados.csv`, `dados.parquet`, `dados.json` ou `dados.xlsx` | As linhas exportadas |
| 3 | `metadados.xlsx` | Dicionário, categorias, fontes, métodos, proveniência e arquivos |
| 4 | `metadados.json` | Os mesmos metadados, para programas |
| 5 | `SHA256SUMS.txt` | SHA-256 dos arquivos anteriores, no formato do `sha256sum` |

- CSV: UTF-8 com BOM, vírgula entre colunas e ponto decimal.
- JSON: uma lista com um objeto por linha, sem bloco de metadados.
- Parquet: a chave `odb_metadata` do rodapé repete o `metadados.json`. Só a lista `arquivos`
  fica vazia, porque um arquivo não pode conter o próprio SHA-256.
- XLSX: `dados.xlsx` já traz as abas de metadados, e o pacote não repete `metadados.xlsx`.

### Colunas dos dados

Além das colunas legíveis, o arquivo traz `row_id`, `value_exact`, `source_table_id` e, por
dimensão, `<classificacao>_code` e `<classificacao>_category_key`. Códigos são texto.
`value_exact` conserva a representação decimal recebida. Valor ausente fica vazio, nunca zero,
e `status` diz o motivo.

`kpi_id`, `indicator_id` e `release_id` são iguais em todas as linhas: ficam na capa e nos
metadados, fora dos dados. `block_id` só aparece quando o arquivo tem mais de um bloco.

O pacote BI e os dados planos da API externa (`dados.{csv,parquet}`, contrato de
`flat_schema.py`) mantêm todas as chaves. Os dados planos continuam fora do ZIP.

### `metadados.json`

| Campo | Significado |
|---|---|
| `contrato` | `odb-export/2.0.0` |
| `capa` | O conteúdo do `LEIA-ME.pdf`, com a citação pronta e os avisos |
| `dicionario` | Uma entrada por coluna do arquivo. Em `status`, `valores` descreve só os estados presentes |
| `categorias` | Só as categorias exportadas: código, rótulo, definição e fonte |
| `fontes`, `metodos` | Fontes das tabelas exportadas e métodos do produtor e do portal |
| `proveniencia` | Release, tabelas e versões, filtros, regra de exibição e o pedido que refaz o arquivo |
| `arquivos` | Nome, descrição, bytes e SHA-256 de cada arquivo de dados |
| `release`, `indicador`, `filtros`, `linhas`, `blocos` | Blocos estruturados que a conferência dos releases lê |
| `codificacao` | Só em indicador nominal (ADR-0055) |
| `serie_unificada`, `conferencia` | Só quando existem (ADR-0052 e ADR-0067) |
| `documentacao` | Só `entry_id`, `version` e `documentary_status`. A ficha inteira está em `/api/v1/dictionaries/{entry_id}` |

A citação usa apenas os campos existentes. Sem produtor ou título nos metadados, a parte some;
nada é suposto. Uma categoria sem definição localizada na fonte fica com `definicao` vazia, e a
capa informa quantas são.

A proveniência geral une as tabelas de todos os blocos. Os filtros gerais mantêm todas as
dimensões e categorias; as marginais separadas têm `block_id` distinto. O bloco registra a
correção escolhida com seu mapeamento e a regra de agregação temporal já configurada quando se
consulta um grão derivado. Não se cria uma nova autorização de soma.

No XLSX, um texto acima do limite da célula vira um trecho com aviso, e a íntegra fica em
`textos_longos`, em partes que se recompõem na ordem de `parte`. Dados de observações não são
divididos nem truncados: o excedente é recusado com 413. Textos não viram fórmulas.

### O que mudou da versão 1.1.0

- `dados.parquet`, `dados.json` e `dados.xlsx` deixaram de sair soltos: agora vêm no ZIP.
- Saíram a ficha documental crua, `aviso`, `artifact`, `operacoes_visuais`, `precisao` e
  `legenda_status`.
- Saíram do dicionário os campos `exibicao.*` e os códigos de classificações não exportadas.

### Conferência dos releases

`qa_http.py` grava cada formato em `exportacoes/<caso>/<formato>.zip`. O perfil `qa` lê os dados
e o `metadados.json` de dentro dos quatro pacotes e confere linhas, release, unidade, tabela,
codificação e cada coordenada com a Gold. Também confere se o rodapé do Parquet e a aba
`proveniencia` do XLSX concordam com o `metadados.json`. Uma QA de referência gravada antes do
contrato 2.0.0 não serve para a comparação: o perfil a recusa com essa mensagem.

## Detalhes nativos e piloto mensal

`categorias_nativas=["c240"]` no catálogo canônico habilita na 2609 o campo
`explorable_categories` dos metadados. São as 35 idades adicionais observadas no
indicador, com pai/profundidade. As dez faixas curadas continuam como padrão.
As rotas e exportações aceitam seleções dessas idades; pai e filho no mesmo filtro
são recusados antes de somar. A configuração global não garante completude em
todos os municípios/períodos/cruzamentos. O seletor visual da árvore ainda está
pendente; o suporte desta rodada é o contrato e a consulta pela API.

O gerador aceita `mes_detalhes` somente com o conjunto de captura correspondente
em `cruzar`. O piloto da 2654 preserva sexo na projeção mensal e prova 48 células
da resposta oficial de Brasil/2024. Não foi habilitado no catálogo corrente:
a carga conjunta e a reconciliação dos demais recortes precisam ocorrer em candidata.
Meses ignorados e totais continuam nos originais, sem redistribuição.

## Modelo estrela (ADR-0065)

Em `POST /api/v1/exports`, use `modelo="estrela"` com `format="csv"`, `"xlsx"` ou `"parquet"`.
O apelido obsoleto `format="bi"` equivale a CSV em estrela. Com JSON, o modelo estrela
retorna HTTP 422 com a mensagem “O modelo estrela não está disponível em JSON.”

O pacote separa as mesmas linhas do modelo plano em `fato_observacao` e dimensões de
indicador, território, período, desagregação e estado do valor. Quando há pai e filho
na classificação, inclui `dim_categoria_<classificação>` (floco de neve).
`desagregacao_key` une as chaves de categoria em ordem de classificação ou vale `total`.

Em CSV e Parquet, cada tabela vem em um arquivo no formato escolhido. Em XLSX,
`modelo.xlsx` reúne as tabelas e os metadados em abas, sem `metadados.xlsx` separado.
O ZIP inclui `relacionamentos.json`, `power_query.m` e o bloco `pacote_bi` em
`metadados.json` (`odb-export-bi/1.0.0` para KPIs).

`GET /api/v1/contas/export` sempre usa estrela. Aceita os mesmos três formatos e o
apelido `bi`. O padrão é CSV. O ZIP `contas_<lente>_<formato>.zip` traz `fato_pagamento`
e suas dimensões. O endereço gravado na proveniência usa o formato efetivo.
