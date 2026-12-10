# ADR-0047 — Escala da unidade e abreviação dos valores na exibição

- **Data:** 05/12/2026.
- **Estado:** aceito. O mantenedor discutiu e aprovou em 05/12/2026 a estratégia de
  formatação condicional para economizar espaço nos tooltips, no mapa, no gráfico e na
  tabela. Pediu que a mudança fique visível nas notas e nos metadados e detalhada nos
  arquivos exportados. A etapa 1 da implementação foi feita em 06/12/2026 (ver
  "Implementação").
- **Evidências:** [`docs/data_catalog/unidades-exibicao-2026-12-05/`](../data_catalog/unidades-exibicao-2026-12-05/)
  - `unidades.csv`: as 92 unidades revisadas;
  - `prototipo-eixo.py` e a saída dele: a regra do eixo verificada em 8 casos.
- **Usa:** a ADR-0043 (metadados comuns das exportações, `odb-export/1.0.0`) e a ADR-0046
  (catálogo em camadas, L3).
- **Contexto normativo:** CLAUDE.md §9.4 (valores especiais), §19.3 (exportações com
  metadados), §19.4 (metadados visíveis), §19.5 (textos sem fixar em componentes) e
  §19.6 (acessibilidade).

## Implementação

**Etapa 1 (06/12/2026, revisão local no localhost:3013, sem commit).** Pedida pelo mantenedor
depois da crítica de UX (A2-F4: "Até 2 mil" num indicador em mil pessoas se lia como 2 mil,
quando são 2 milhões).
- **D2:**
  - `configs/catalog/unidades.toml` é gerado de `unidades.csv` por
    `infrastructure/scripts/gerar_unidades_exibicao.py`: 92 unidades, das quais 53
    abreviam;
  - o mesmo script grava a cópia do portal, `apps/portal/src/lib/unidades.json`, e um
    teste a confere contra o TOML.
- **D3 e D4:** `apps/portal/src/lib/displayUnits.ts`, implementação própria, sem
  `notation: "compact"`. Os testes cobrem:
  - os limites 9.999, 10.000 e 999.950;
  - a concordância;
  - o fator e a precisão da fonte;
  - a moeda e o valor ausente;
  - os 7 casos da D4.
- **Legenda do mapa (D4):** escala única calculada sobre os limites exibidos, com o título
  "Pessoas (milhões)" e os limites "Até 18 · 18 – 20 …".
- **Tooltip (D7):** forma longa ("89 milhões"), o substantivo uma vez ("de pessoas") e a nota
  única no rodapé.

**Etapa 2, primeira parte (06/12/2026, sem commit):**
- **D4, eixo do gráfico:**
  - escala única, com o título "Pessoas (milhões)" no alto do eixo e as mesmas casas em
    todas as marcas;
  - `.nice(5)` com `ticks(5)`, para a última marca cobrir o maior valor (crítica de UX
    A2-F9);
  - o tooltip da série usa a forma longa.
- **D2:** `gerar_catalogo_camadas.py --unidades configs/catalog/unidades.toml` faz a geração
  **falhar** se o release tiver uma unidade sem entrada, e lista quantos KPIs e um exemplo
  de cada. Conferido no release `a422cd33`: nenhuma unidade faltando.
- **D7:** a nota "Valores abreviados para leitura. Unidade na fonte: …" aparece uma vez,
  junto da fonte do painel, quando a unidade tem fator.
- **D8.1:** a ficha ("Sobre este indicador") ganhou a seção "Exibição dos valores", com a
  unidade publicada, o fator, a unidade base, a regra e a garantia de que a API e as
  exportações trazem o valor integral. Nos indicadores que nunca abreviam, ela diz isso.

**Etapa 2, segunda parte (06/12/2026, sem commit):**
- **D8.4, imagens do mapa:** o PNG e o SVG ganham um rodapé visível (antes, o SVG levava a
  legenda só num `<desc>` invisível, e as duas imagens saíam sem legenda). O rodapé traz:
  - a linha da fonte, com o release;
  - a legenda com a escala ("Legenda: Pessoas (milhões): Até 18 · 18 – 20 · …"), lida do
    painel;
  - a nota da D7, quando algum valor do mapa foi convertido ou abreviado.

  O código fica em `lib/download.ts` (`svgBlob`, `pngBlob`, `legendLine`), com testes.
  Conferido baixando os dois arquivos de um indicador em "Mil pessoas".

**Etapa 2, terceira parte (06/12/2026, sem commit):**
- **D5, a tabela:** usa uma escala única no cabeçalho ("Valores em pessoas (milhões)"),
  escolhida pela mediana dos valores visíveis. Todas as células têm as mesmas casas
  decimais, e um valor que arredonda para zero aparece como "< 0,1".
- **"Valores completos":** um botão volta à unidade da fonte ("Valores em mil pessoas ·
  88.970"). A escolha fica na URL (`?valores=completos`), num campo opcional do estado do
  painel (`fullValues`).
- **D6 e D9:** cada célula leva o valor completo na unidade da fonte em `title` e
  `aria-label` ("88.970 mil pessoas").

O código fica em `tableScale` (`lib/displayUnits.ts`), `PivotTable.tsx` e `lib/state.ts`.
O mantenedor autorizou editar por cima das alterações não commitadas de outra sessão, que
foram preservadas. Conferido no navegador.

**Etapa 2, quarta parte (06/12/2026, sem commit):**
- **D8.2:**
  - a API ganhou o bloco `display = {unit_published, unit_base, factor, kind,
    abbreviate, rule_version}` em `KpiOut`. O campo é novo e compatível, e o `unit` não
    muda;
  - o bloco vem de `odb_api/display_units.py`, que lê `configs/catalog/unidades.toml`
    (`ODB_API_DISPLAY_UNITS_PATH`);
  - o L2 do catálogo leva o mesmo bloco quando o gerador recebe `--unidades`: 12.234
    indicadores no release `a422cd33`.
- **D8.3:**
  - as exportações passam ao esquema `odb-export/1.1.0`, com uma mudança só aditiva;
  - o bloco `exibicao` traz `unidade_publicada`, `fator_unidade`, `unidade_base`,
    `tipo_unidade`, `abreviacao_na_exibicao`, `regra_exibicao` e a declaração "Os valores
    deste arquivo não foram convertidos nem abreviados";
  - o bloco vale nos 4 formatos (no CSV, dentro do `metadados.json`);
  - o Excel registra a regra nas abas `metadados` e `metodos`, e o dicionário de campos
    explica cada campo `exibicao.*`.
- **Testes:** `tests/unit/api/test_display_units.py` cobre o bloco, a declaração e os 4
  formatos.
  - A suíte da API passa inteira (180 no público, 170 no ops) quando aponta para o código do
    repositório.
  - A imagem de teste traz um `odb_api` antigo instalado como pacote, então a suíte precisa
    de `PYTHONPATH=apps/api/src:packages/*/src`.
- **Ainda não está no ar:** a API em execução (8011) é a da pilha do ensaio e não foi
  trocada. O bloco `display` só aparece numa API reconstruída a partir deste código.

**Pendente:** a exceção por indicador (`display.abbreviate = false`). Nenhum indicador a pediu
até agora.

### Extensão do cadastro em 10/12/2026

O cadastro acrescenta `Sim/Não` como categoria codificada (ADR-0055) e `Não se aplica`
para Totais de quantidades físicas sem unidade. Ambas ficam sem fator ou abreviação.
As 96 entradas anteriores e a regra `exibicao-valores/1` permanecem iguais.

A revisão seguinte acrescenta `Mil frutos` (quantidade, fator visual 1.000, base
fruto/frutos), unidade literal da categoria Abacaxi (4844), classificação 226,
nas medidas 10085/10086 da [tabela 8835](https://sidra.ibge.gov.br/tabela/8835).
Acrescenta também `Óbitos por 100.000 habitantes`, unidade literal da medida
14195 da [tabela 10755](https://sidra.ibge.gov.br/tabela/10755): taxa sem fator
ou abreviação; 100.000 é seu denominador. As 98 entradas anteriores permanecem
iguais. A extensão prepara o próximo empacotamento; não declara essas tabelas
integradas nem modifica os valores publicados.
A codificação nominal acontece antes da exibição e segue a autorização da ADR-0055;
o bloco de exportação identifica essa transformação e conserva o texto original.

## Contexto

Cada indicador tem a unidade publicada pela fonte. No release de 05/12/2026
(`062868ba-5742-4dc9-b21f-0450489de24e`), os 12.107 KPIs usam 92 unidades. Em 22 delas o
nome indica um multiplicador, que cobre 5.001 KPIs: "Mil pessoas" em 2.615, "Mil Reais"
em 2.019, "Mil unidades" em 182, "Milhões de Reais" em 39, e outras. Um valor 1.000 em
"Mil pessoas" significa 1.000.000 de pessoas.

Hoje o portal mostra o número sem considerar o multiplicador:
- `formatValue` escreve o número inteiro, que ocupa espaço;
- `formatCompact` abrevia sem conhecer a unidade, e um mesmo eixo pode misturar "mil" e
  "mi".

## Decisões

### D1. A mudança é só visual; dados, API e exportações ficam como a fonte

- **Valor original preservado:** a Gold, a API e as exportações (CSV, JSON, Parquet e
  Excel) mantêm o valor e a unidade publicados, sem conversão nem arredondamento.
- **Escala só na tela:** o portal aplica a escala da unidade e a abreviação apenas no que
  desenha: tooltips, mapa e legenda, gráficos e tabela.
- **Imagens exportadas:** PNG e SVG reproduzem o que está na tela. Por isso levam a nota
  da D7 no rodapé.

### D2. Tabela explícita de unidades; nunca deduzir pelo texto

- **Configuração:** a escala de cada unidade vem de uma configuração versionada,
  `configs/catalog/unidades.toml`, gerada a partir de `unidades.csv`. Cada entrada traz:
  - o tipo;
  - o fator;
  - a unidade base no singular e no plural;
  - se a unidade pode ser abreviada.
- **O texto engana:**
  - "Milímetros de mercúrio" começa com "mil" e é percentil da pressão arterial;
  - "Óbitos por 100 mil habitantes" é uma taxa;
  - "Cômodos", "Filhos", "Watts" e "Centímetros" são médias, taxas ou percentis,
    conferidos pelo nome oficial da variável.
- **Classificação revisada em 05/12/2026:**
  - **pode abreviar:** 8.453 KPIs. Em 4.995 deles a unidade tem fator maior que 1; nos
    outros 3.458, o fator é 1;
  - **nunca abrevia:** 3.654 KPIs. São proporções, índices e escalas, taxas, médias,
    razões e códigos.
- **Prefixos do SI e notações da fonte** (GJ, TJ, hm³, Gg, 10¹² Bq) não são convertidos.
  Só o número é abreviado.
- **Moedas:**
  - "Reais" vira R$, "Dólares" vira US$, e o "FOB" é mantido;
  - os preços constantes mantêm o ano no rótulo: "R$ de 2010" e "US$ de 2023";
  - "Cruzeiros" vira Cr$, sem conversão monetária.
- **Exceção por indicador:** o indicador pode declarar `display.abbreviate = false`,
  com o motivo, quando a unidade permite abreviar e o indicador não deve.
- **Unidade sem entrada:** aparece como foi publicada, sem conversão nem abreviação. A
  geração do release **falha** se uma unidade do release não estiver mapeada.

### D3. Regra de exibição

1. **Valor real:** `valor × fator`. Por exemplo, 2.615 em "Mil pessoas" vira 2.615.000
   pessoas.
2. **Escalas:** mil, milhão, bilhão e trilhão. Valores reais abaixo de 10.000 ficam por
   extenso, com separador de milhar ("4.321").
3. **Precisão:** até 3 algarismos significativos, e **nunca mais precisão do que a fonte
   publicou** (as casas decimais publicadas, ajustadas pelo fator).
4. **Mudança de escala no arredondamento:** 999.950 vira "1 milhão", e não "1.000 mil".
5. **Concordância:**
   - "1 milhão", "1,5 milhão" e "2 milhões";
   - "de" antes do substantivo ("2 milhões de pessoas"), mas não depois de "mil" ("2 mil
     pessoas");
   - na moeda, o símbolo vem antes ("R$ 1,2 bilhão").
6. **Forma curta e longa:**
   - curta ("mi", "bi", "tri") só em **eixos e legendas**;
   - longa ("milhão", "bilhão") nos demais lugares.
7. **Mantidos como hoje:** o sinal dos saldos negativos e os símbolos de situação do
   valor (sigilo, "…", "-", período parcial) (§9.4).
8. **Implementação própria e determinística.** No Node fixado (ICU 78), o
   `Intl.NumberFormat` com `notation: "compact"` gera "1,2 mi" e "3,8 tri", mas o
   resultado varia com a versão do ICU de cada navegador. Isso causaria divergência
   entre o servidor e o navegador e entre navegadores.

### D4. Escala única no eixo Y (e nas legendas)

**Regra 1, uniformidade.** Um eixo nunca muda de escala: todas as marcas usam **a mesma
escala e o mesmo número de casas decimais**. A escala aparece uma vez, no título do eixo,
por exemplo "Pessoas (milhões)" ou "R$ (bilhões)", e não em cada marca.

**Regra 2, prioridade para o enquadramento.** A partir das marcas já calculadas (valores
reais), escolhem-se a escala e as casas decimais pela ordem:
1. no máximo **1 casa decimal**. A opção com 2 casas só entra se não houver outra, e 3
   ou mais casas são proibidas;
2. a **escala natural do topo do eixo**, em que a maior marca absoluta fica entre 1 e
   999;
3. o **rótulo mais estreito** (menos caracteres);
4. a **maior escala**, no empate.

Se a maior marca absoluta for menor que 10.000, o eixo fica sem escala. A mesma regra
vale para os limites da legenda do mapa. A escala é recalculada quando o recorte, o
período ou o território mudam, e fica uma só em cada gráfico desenhado.

**Casos verificados** pelo protótipo `prototipo-eixo.py`:

| Marcas (valor real) | Resultado |
|---|---|
| 0 a 200 milhões de pessoas | milhões: 0 · 50 · 100 · 150 · 200 |
| R$ 0 a 2 trilhões | trilhões: 0,0 · 0,5 · 1,0 · 1,5 · 2,0 |
| R$ 1,20 a 1,35 bilhão | milhões: 1.200 · 1.250 · 1.300 · 1.350 (evita 2 casas) |
| 800 mil a 1,1 milhão de pessoas | milhões: 0,8 · 0,9 · 1,0 · 1,1 (sem mudar de "mil" para "milhão") |
| 0 a 8.000 pessoas | sem escala: 0 · 2.000 · 4.000 · 6.000 · 8.000 |
| R$ −2 a +2 bilhões | bilhões: −2 · −1 · 0 · 1 · 2 |
| 0 a 1 trilhão | bilhões: 0 · 250 · 500 · 750 · 1.000 (evita 0,25 trilhão com 2 casas) |

**Princípio:** a escala é **uniforme onde ela aparece uma só vez**, como no título do
eixo, na legenda ou no cabeçalho da tabela. Ela fica **explícita ao lado do valor** onde
cada valor é lido isoladamente, como no tooltip.

### D5. Tabela

- A tabela usa **uma única escala**, informada no cabeçalho, por exemplo "Pessoas
  (milhões)", e as mesmas casas decimais em todas as células.
- **Escala:** é a natural da **mediana** dos valores absolutos não nulos visíveis.
- **Casas decimais** (iguais em todas as células):
  - 0 se a mediana na escala for ≥ 100;
  - 1 se for ≥ 10;
  - 2 nos demais casos.
- **Valor diferente de zero que arredonda para zero:** aparece como "< 0,01" (ou "< 0,1"),
  nunca como "0". O valor completo fica no `title`.
- **"Valores completos":** um botão guardado na URL mostra os valores na unidade da fonte
  (D6).

### D6. Valor completo na unidade da fonte

Quando o valor completo é mostrado, ele aparece **na unidade publicada**, por exemplo
"2.615 mil pessoas", e não convertido em "2.615.000 pessoas". Isso vale para o `title`, o
leitor de tela, o modo "Valores completos" e a ficha. Converter sugeriria uma precisão
que uma estimativa amostral não tem.

### D7. Tooltip: nota no rodapé, sem repetir em cada valor

- **Cada valor** do tooltip aparece abreviado na forma longa ("18,2 milhões"). O
  substantivo da unidade ("pessoas") aparece uma vez, no cabeçalho ou na legenda do
  bloco.
- **Nenhum valor** ganha uma nota ou uma linha "na fonte" própria.
- **O rodapé** traz uma nota curta, única, sempre que algum valor foi convertido ou
  abreviado. O texto fica em `messages/` (§19.5), por exemplo: "Valores abreviados para
  leitura. Unidade na fonte: mil pessoas. A API e as exportações trazem o valor
  integral."
- **No mapa e no gráfico**, a mesma nota aparece uma vez, junto da fonte do painel.

### D8. Notas, metadados e exportações

1. **Nota do indicador** (botão i e ficha): ganha a seção "Exibição dos valores", gerada
   da tabela de unidades. Ela informa:
   - a unidade publicada, o fator e a unidade base;
   - se o valor é abreviado e com qual regra (escalas, 3 algarismos, precisão da fonte);
   - que a API e as exportações trazem o valor integral.

   Nos indicadores que nunca abreviam, a nota diz isso.
2. **Metadados da API e do catálogo** (L3, ADR-0046): acrescenta-se o bloco
   `display = {unit_published, unit_base, factor, kind, abbreviate, rule_version}`. É um
   campo novo e compatível. O `unit` atual não muda.
3. **Exportações** (objeto de metadados comum da ADR-0043):
   - entram os campos `unidade_publicada`, `fator_unidade`, `unidade_base`,
     `tipo_unidade`, `abreviacao_na_exibicao` (sim/não), `regra_exibicao` (texto e
     versão) e a declaração explícita "Os valores deste arquivo não foram convertidos
     nem abreviados";
   - o Excel registra isso nas abas `metadados` e `metodos`, e o dicionário de campos
     explica cada campo;
   - o esquema passa a `odb-export/1.1.0`, com mudança só aditiva.
4. **Imagens (PNG/SVG):** levam no rodapé a nota da D7 e a escala do eixo.
5. **Versão da regra:** `exibicao-valores/1`. Toda mudança da regra muda a versão, que
   aparece em todos os itens acima.

### D9. Acessibilidade

- Cada valor abreviado leva o valor completo na unidade da fonte em `aria-label` ou
  `title`.
- O título do eixo e o cabeçalho da tabela anunciam a escala.
- A cópia da tabela no modo "Valores completos" leva os números na unidade da fonte.

### D10. Como revalidar

| Decisão | Verificação |
|---|---|
| D1 | teste de contrato: valores e unidades da API e das exportações iguais aos da Gold, sem escala nem arredondamento |
| D2 | teste: toda unidade do release está na configuração; `unidades.csv` confere com o hash abaixo, ou a revisão da nova versão fica registrada |
| D3 | testes unitários: limites (9.999 e 10.000; 999.950), concordância, negativos, símbolos de situação e precisão da fonte |
| D4 | os 7 casos da tabela da D4 como testes unitários; teste de propriedade: num eixo, uma só escala e as mesmas casas decimais |
| D5–D7 | Playwright: cabeçalho com escala, "< 0,01", botão "Valores completos" na URL e nota única no rodapé do tooltip |
| D8 | teste de exportação: os campos da D8 nos 4 formatos e nas 2 imagens; ficha com "Exibição dos valores" |
| D9 | auditoria de acessibilidade do painel (valor completo anunciado) |

## Linha de base

| Item | Valor em 05/12/2026 |
|---|---|
| Release | `062868ba-5742-4dc9-b21f-0450489de24e` (revisão local :3011) |
| Unidades / KPIs | 92 unidades, 12.107 KPIs |
| Com fator maior que 1 | 4.995 KPIs (21 unidades; "Milímetros de mercúrio" excluída) |
| Abreviam / nunca abreviam | 8.453 / 3.654 KPIs |
| `unidades.csv` | SHA-256 `e7fb245b…f7c3` |
| `prototipo-eixo.py` | SHA-256 `79329a0c…ffcc` |

Os hashes completos estão no README das evidências.

## Consequências

- **Mais espaço:** tooltips, legendas e tabelas ficam mais curtos, e as grandezas em "mil"
  ou "milhões" passam a ser lidas pelo valor real.
- **Novas cargas:** uma carga com unidade nova exige revisar e mapear a unidade antes do
  release.
- **Leitura consistente:** comparar indicadores com unidades diferentes ("Mil pessoas" e
  "Pessoas") fica correto, porque os dois passam pela mesma unidade base.
- **Mudança de regra:** mudar a regra de exibição exige uma nova ADR e uma nova versão
  `exibicao-valores/N`.
