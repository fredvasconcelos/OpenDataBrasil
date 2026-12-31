# ADR-0068: Pacote ZIP das exportações, com LEIA-ME em PDF e metadados em planilha

- **Data:** 30/12/2026.
- **Estado:** aceita pelo mantenedor em 30/12/2026, antes do commit da etapa 1b da ADR-0067.
  Em implementação local, sem commit.
- **Relacionadas:** ADR-0043 (exportação rastreável), ADR-0047 (exibição de valores),
  ADR-0052 (séries unificadas), ADR-0055 (codificação nominal), ADR-0065 (pacote BI),
  ADR-0067 (dados planos e modelo do Power BI), ADR-0002 (versões fixadas), §19.3 e §23 do
  prompt mestre.

## Contexto

Cada formato de exportação chegava com uma documentação diferente:

- o XLSX tinha capa, dicionário, fontes e métodos em abas;
- o CSV vinha num ZIP com um `metadados.json`, sem capa;
- o Parquet levava os metadados só no rodapé do arquivo;
- o JSON misturava metadados e linhas;
- o pacote BI e as contas tinham um `LEIAME.txt`;
- o modelo do Power BI (`.pbit`) não tinha documentação nenhuma.

Uma amostra de 30/12 (população por sexo, nível UF) mostrou também conteúdo que não ajuda:

- 161 KB de metadados para 28 KB de dados, dos quais 84 KB eram a ficha documental crua;
- um dicionário com 167 entradas, sendo 150 códigos de classificações que nem estavam no arquivo,
  com a definição "não localizada no campo Descricao";
- quatro colunas com o mesmo valor em todas as linhas.

Faltavam, por outro lado:

- a citação exigida pela licença do IBGE;
- a tabela de categorias exportadas;
- os hashes dos arquivos;
- o pedido que reproduz o arquivo.

## Decisão

1. **Todo download do portal sai num ZIP com a mesma estrutura** (contrato `odb-export/2.0.0`):
   `LEIA-ME.pdf`, os arquivos de dados, `metadados.xlsx`, `metadados.json` e `SHA256SUMS.txt`,
   nessa ordem. Vale para CSV, XLSX, Parquet, JSON, pacote BI, contas e o modelo do Power BI
   (rota nova `modelo.zip`).
2. **LEIA-ME em PDF** com a marca:
   - o que é o arquivo e o resumo do recorte;
   - como citar, com a citação pronta;
   - fonte e licença;
   - filtros, avisos e como usar;
   - o índice dos arquivos do pacote.
3. **Dicionário e demais metadados em planilha** (`metadados.xlsx`), formato aberto que as
   ferramentas livres leem. Abas: Leia-me, dicionario, categorias, fontes, metodos,
   proveniencia, arquivos e textos_longos. No formato XLSX, o próprio `dados.xlsx` traz essas
   abas, e o ZIP não repete a planilha.
4. **`metadados.json`** continua para leitura por máquina. É dele que a conferência dos releases
   lê release, unidade, tabela de origem e codificação.
5. **Revisão do conteúdo:**
   - Sai:
     - a ficha crua;
     - entradas do dicionário que não são colunas do arquivo;
     - códigos de classificações não exportadas;
     - textos de lacuna usados como definição (a capa avisa quantas categorias ficaram sem
       definição oficial);
     - a aba de metadados com JSON em células.
   - Entra:
     - a citação pronta;
     - a tabela de categorias exportadas;
     - a proveniência legível (release, tabelas e versões, filtros, pedido reproduzível);
     - os hashes;
     - tipos legíveis no dicionário.
6. **Colunas constantes fora do arquivo de dados do portal:** `kpi_id`, `indicator_id` e
   `release_id` saem, e `block_id` só fica com mais de um bloco. Elas passam para a capa e os
   metadados. O pacote BI mantém as chaves dele.
7. **Fora do ZIP:**
   - os dados planos da API externa (`dados.{csv,parquet}`, contrato de `flat_schema.py`),
     porque o Power BI lê o arquivo puro;
   - o `modelo.pbit` solto da API;
   - as imagens PNG/SVG do mapa, que já trazem fonte e legenda no rodapé.
8. **Dependência nova:** reportlab 5.1.3 (BSD), para gerar o PDF, com Pillow 13.0.0
   (transitiva). É a última versão com 14 dias ou mais (ADR-0002); a 5.2.0 tinha 8 dias. Usa a
   Helvetica embutida, com os acentos do pt-BR testados, e o logo do projeto.

## Consequências

- É uma mudança incompatível do contrato de exportação (`odb-export/1.1.0` → `2.0.0`): quem lia
  `dados.parquet` ou `dados.json` soltos passa a abrir um ZIP. O corpo do pedido não muda.
- A conferência dos releases (QA) passa a ler os ZIPs.
- O pacote não lê a Gold nem calcula valores: só embala bytes já gerados (§26.2).
- O arquivo fica um pouco maior por causa do PDF (cerca de 30 a 60 KB), e bem menor nos
  metadados.

## Andamento

- 30/12/2026: contrato em `apps/api/src/odb_api/export_package.py`; reportlab fixado e testado
  (PDF com acentos e logo).
- 30/12/2026 (noite): implementado e testado localmente, sem commit:
  - núcleo do pacote (`export_package.py`, `export_workbook.py`), exportação do KPI e conferência
    dos releases (`exports.py`, `routes/kpi.py`, `qa_http.py`, `profiles/qa.py`), pacote BI, contas
    e `GET /api/v1/kpis/{kpi_id}/modelo.zip` (`export_bi.py`, `contas.py`, `routes/powerbi.py`);
    portal com o aviso do conteúdo do ZIP e o botão do Power BI apontando para `modelo.zip`;
  - a citação tem o mesmo formato em todos os pacotes: produtor, tabela oficial e "Dados obtidos
    via Open Data Brasil (https://opendatabrasil.org), release <8 caracteres>, em <data>";
  - pilha local (release `0c475f08`), população por sexo no nível UF: os seis pacotes (CSV, XLSX,
    Parquet, JSON, BI e modelo do Power BI do homicídio doloso) saem com 200, os hashes conferem
    e nenhum leva `LEIAME.txt`. O `metadados.json` caiu de 161 KB para 18,5 KB, e o dicionário de
    167 entradas para as 13 colunas do arquivo. O ZIP inteiro tem de 83 a 109 KB;
  - testes: 1.788 passaram e 92 pulados na suíte Python; ruff e mypy limpos nos arquivos tocados;
    portal com tsc, eslint e vitest;
  - ressalvas:
    - os avisos do indicador valem para o indicador inteiro: um arquivo só por sexo ainda traz as
      notas de cor ou raça da tabela;
    - nenhuma das 5.325 categorias do acervo tem definição oficial localizada, e o aviso de
      categorias sem definição aparece em toda exportação com detalhamento;
    - cada exportação consulta também as fontes no catálogo, para citar a instituição;
    - o `modelo.zip` depende do PostgreSQL para fonte e licença (o `modelo.pbit` não);
    - as referências antigas da conferência dos releases (contrato 1.x) precisam ser geradas de
      novo;
    - erro antigo achado no caminho e corrigido em 30/12 a pedido do mantenedor: em
      `export_bi.py`, `WITH_VALUE` não incluía `derived_mean`, `derived_last`,
      `derived_compound` nem `partial_period`, e a `dim_status_valor` marcava esses estados com
      `tem_valor` falso. `incomplete_sum` (nenhum componente com valor) continua falso;
    - falta abrir os arquivos no Excel e no LibreOffice e testar a janela no navegador.

## Adendo de 31/12/2026: modelo estrela como opção, não como formato

O formato "BI" duplicava o CSV: o mesmo ZIP trazia cada tabela em CSV e em Parquet. A
pedido do mantenedor, fato e dimensões viram uma opção que vale para os formatos tabulares:

1. `POST /api/v1/exports` ganha `modelo`: `"plano"` (padrão, o arquivo de sempre) ou
   `"estrela"` (tabela fato e dimensões ligadas por chaves). O estrela vale para CSV, XLSX e
   Parquet; com JSON, a API recusa o pedido com 422 ("O modelo estrela não está disponível em
   JSON.").
2. `format="bi"` continua aceito como apelido obsoleto de `csv` + `estrela`, para não quebrar
   clientes nem consultas M antigas.
3. Cada tabela vai num formato só: `<tabela>.csv` ou `<tabela>.parquet`. No XLSX, `modelo.xlsx`
   traz uma aba por tabela (o fato primeiro) e, depois, as abas de metadados. Por isso o pacote
   XLSX não leva `metadados.xlsx`. Abas têm no máximo 31 caracteres: nomes maiores são
   encurtados de forma determinística e única, e `relacionamentos.json` e `power_query.m` usam
   o nome da aba.
4. `power_query.m` é escrito para o formato do pacote: `Csv.Document` com
   `Culture="en-US"` nos números, `Parquet.Document` ou `Excel.Workbook`.
5. Nomes: `<kpi>_<onde>_<fmt>_estrela.zip`; nas contas, `contas_<lente>_<fmt>.zip`. Cabeçalhos:
   `X-ODB-Format` com o formato efetivo (o apelido vira `csv`) e `X-ODB-Modelo` (`plano` ou
   `estrela`), repassado pelo proxy do portal.
6. As contas são sempre em estrela e aceitam `format=csv|xlsx|parquet` (padrão `csv`; `bi`
   continua como apelido de `csv`).
7. No portal, "BI" sai da lista de formatos e entra a caixa "Modelo para BI (fato e dimensões)",
   desativada (com o motivo visível) em JSON e no Power BI. A janela das contas ganha a escolha
   de formato.

Parquet fica: o §19.3 do prompt mestre o exige, ele guarda os tipos e é o formato mais
compacto para R, Python, DuckDB e o Power BI.

### Andamento do adendo

- 31/12/2026: implementado e testado localmente, sem commit. Pilha local (release `0c475f08`):
  população por sexo (UF) em CSV, XLSX e Parquet em estrela, apelido `bi` (sai como
  `..._csv_estrela.zip`), JSON em estrela (422) e CSV plano; contas de um município em um mês
  nos três formatos e no apelido. Hashes conferidos; o LEIA-ME do XLSX aponta para as abas de
  `modelo.xlsx`. Suíte Python: 1.810 passaram e 92 pulados; portal com tsc, eslint e vitest
  (462). Ressalvas:
  - **resolvida no código em 31/12/2026** — o Caddy registra `X-ODB-Modelo` junto de
    `X-ODB-Format` e o agregador separa os downloads por modelo (ADR-0027). Bancos existentes
    recebem a migração 001, aplicada pelo `deploy.sh` depois do backup das métricas;
  - as consultas M do CSV e do XLSX ainda não foram abertas no Power BI Desktop;
  - falta revisar a janela no navegador (a revisão de acessibilidade foi feita pelo código).
