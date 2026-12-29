# ADR-0064: Total sem valor na fonte e KPI vazio

- **Data:** 21/12/2026.
- **Estado:** aceita pelo mantenedor em 21/12/2026. Implementação no pacote do catálogo
  (E8), com o andamento no fim.
- **Relacionadas:** ADR-0007 (valores especiais), ADR-0053 (D-R2, classificações sem
  Total), ADR-0056 (% oficial unido à básica) e ADR-0063 (pacote por acréscimo).

## Contexto

O mantenedor viu a tabela 1734 (Cadastro Central de Empresas, 1996–2006) no portal com
"não se aplica" em tudo, embora o SIDRA tenha os dados.

A causa está na fonte, e não na captura:

- **Abertura sem valor na fonte:** para o pessoal ocupado e os salários, o SIDRA publica
  `..` ("não se aplica") na célula CNAE Total × Faixa Total, em todos os anos e níveis.
  Os arquivos da Bronze confirmam.
- **Valores no detalhe:** os números existem quando se escolhe uma atividade da CNAE.
- **Por que o portal mostra o vazio:** ele abre o KPI nessa célula de abertura.
- **Por que a regra atual não pega:** ela decide se a classificação tem "Total
  publicado" pela estrutura do descritor (existe uma categoria Total), e não pelos dados.

Uma auditoria na Gold do release `96e03e50`, só no nível Brasil, achou 159 indicadores de
77 tabelas com essa célula sempre em `..`. Dentre eles:

- 121 têm valor ao detalhar: 112 por uma classificação, 8 por duas e 1 por três;
- 38 não têm valor em célula nenhuma:
  - 25 da tabela 2610 já estão fora do portal;
  - 13 são do caso 2 da ADR-0053, como "Quantidade produzida na silvicultura - Total": a
    categoria "Total" de medida mistura unidades, e o SIDRA não a soma.

O registro está em `data/logs/orquestrador-o3-20261220/auditoria-total-nao-aplica/`.

## Decisões

### D-1. Detecção, por indicador

- **Célula de abertura:** a célula em que todas as classificações estão no Total
  (`non_total_count = 0` na `dim_breakdown`).
- **Abertura sem valor:** todas as células de abertura do indicador, em todos os níveis e
  períodos, são `not_applicable` (`..`).
  - Sigilo (`X`) e valor não disponível (`...`) não entram: neles o valor existe na fonte
    e só não é mostrado.
- **KPI sem valor:** nenhuma célula do indicador tem valor.
  - Contam como valor os estados `valid`, `true_zero` e `rounded_zero` (ADR-0007).
- A leitura é feita na Gold do release, nas versões do manifesto.

### D-2. Abertura sem valor: o KPI abre detalhado

- **Classificações escolhidas:** as do menor conjunto que, detalhado com as demais no
  Total, tem valor. Para desempatar:
  1. menos classificações;
  2. mais células com valor;
  3. a ordem das classificações no KPI.
- **No portal:** essas classificações passam a "Total não publicado", o caso 3 da D-R2
  da ADR-0053:
  - `total_published = false`;
  - sem soma de categorias (`sum_categories = false`);
  - sem participação nessa classificação (`share_basis = "none"`).
- **Participação do KPI:** se nenhuma classificação do KPI ficar com participação, o KPI
  deixa de oferecer partes (`category_shares = false`).
- **Na API:** nada muda. Sem detalhar nem escolher, vale a primeira categoria publicada,
  e a legenda diz qual.

### D-3. KPI sem valor sai do portal

- O KPI sai do portal e do panorama. Subtemas e temas que ficarem vazios também saem.
- O indicador continua na Gold, com o `..` da fonte.

### D-4. Nada muda na Gold

- Os dados da fonte continuam como vieram.
- O `..` não vira zero nem é reconstruído (§9.4 da especificação).
- A regra só muda o pacote do catálogo: o portal combinado e o panorama.

### D-5. Aplicação

- **Em cada remessa:** a E8 (etapa `portal`, ADR-0063) aplica a regra aos KPIs novos.
- **Uma vez, sobre a base:** a opção `--revisar-totais-base` aplica a regra a todo o
  portal da base, no primeiro release depois desta ADR.
- **Registro:** o resultado fica em `portal/totais-sem-valor.json`, com as decisões, os
  KPIs detalhados e os retirados.
- **Checagem:** `pacote.totais.kpis` confere que os KPIs restantes são os de antes menos
  os retirados.

## Consequências

- O KPI deixa de abrir num Total que a fonte não publica e passa a mostrar números.
- Nesses KPIs, a visão de Total e a participação pela classificação afetada deixam de ser
  oferecidas. As demais classificações seguem como antes.
- A primeira categoria publicada pode ter `..` em alguns anos ou territórios. É um limite
  conhecido; o usuário escolhe outra categoria.
- A detecção cobre só o `..` na abertura. Outros padrões ficam como estão, por exemplo um
  Total com `..` só em alguns anos.

## Alternativas consideradas

- **Mudar a visão padrão no componente do portal:** a regra ficaria no frontend, que não
  deve decidir sozinho a semântica (§19.7).
- **Tratar `..` como zero ou somar as categorias:** proibido (§9.4). Além disso, a CNAE da
  1734 mistura seções e divisões, e a soma contaria valores em dobro.
- **Retirar todos os 159 indicadores:** perderia os 121 que têm dados.

## Andamento

| Etapa | Estado |
|---|---|
| E1. Auditoria na Gold do `96e03e50` | feita em 21/12 (159 indicadores, 77 tabelas, só Brasil) |
| E2. Regra no pacote (`odb_orchestration/totais.py`, etapa `portal`) e testes | feita em 21/12, sem commit |
| E3. Prova no portal do `96e03e50`, todos os níveis, sem gravar | feita em 21/12: 103 indicadores dos KPIs expostos; 90 KPIs abrem detalhados (82 por uma classificação, 7 por duas, 1 por três); 13 KPIs vazios saem; portal validado pelo modelo da API; 31 s, pico de 5,4 GiB (`data/logs/orquestrador-o3-20261220/prova-adr0064/`) |
| E4. Aplicação num release (`--revisar-totais-base`) e QA na 3020 | pendente |
