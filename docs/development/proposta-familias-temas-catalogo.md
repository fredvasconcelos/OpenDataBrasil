# Proposta: famílias de tabelas irmãs, macrotemas e carga do catálogo

- **Data:** 2026-12-05
- **Estado:** **aprovada integralmente pelo mantenedor em 05/12/2026**, com todas as
  recomendações da §8. As decisões, as regras exatas e como revalidá-las estão na
  [ADR-0046](../adr/0046-familias-de-tabelas-macrotemas-e-catalogo-por-release.md), que
  prevalece sobre este texto. Até esta data nada foi implementado.
- **Base medida:** revisão local http://127.0.0.1:3011 (API :8011), release
  `062868ba-5742-4dc9-b21f-0450489de24e`, snapshot `ensaio-27`. As medições foram feitas
  durante a verificação HTTP do ensaio-27. A API respondia ao catálogo pelo cache, em
  até 65 ms.
- **Evidências:** [`docs/data_catalog/familias-irmas-2026-12-05/`](../data_catalog/familias-irmas-2026-12-05/)
  - `familias.csv`: as 6.301 famílias propostas, com as tabelas, as classificações e os
    KPIs atuais de cada uma;
  - `assunto-macrotema.csv`: os 204 assuntos SIDRA e o macrotema proposto para cada um;
  - `medicao-navegador.json`: a medição no Chromium;
  - `scripts/`: o código das análises, só de leitura.
- **Usa:** ADR-0010 (macrotemas), ADR-0016 (séries e detalhes marginais), ADR-0018
  (irmãs como detalhe) e ADR-0025 (Fábrica e Vitrine).

## 1. Resumo

| | Hoje | Proposta |
|---|---|---|
| Itens de navegação | 204 temas, 5.147 subtemas (1 por tabela), 12.107 KPIs (1 por variável e tabela) | 20 macrotemas, 204 subtemas (assuntos SIDRA), **6.301 indicadores** (famílias) |
| JSON carregado na Início | `/portal/navigation`: **108 MB** (6,5 MB gzip) | casca: **7 KB** (3 KB gzip); índice de busca: 0,8 MB (83 KB gzip), sob demanda |
| HTML da Início | **119 MB** (6,9 MB gzip) | estimativa abaixo de 100 KB |
| Início até ficar interativa | **17 s**, com 11 s de tarefas longas e 333 MB de heap JS | meta: menos de 2 s |
| Painel | 9,8 MB de HTML, 125 mil nós no DOM, cerca de 4 s até a rede ficar ociosa | meta: menos de 5 mil nós no DOM e 1,5 s |

As duas frentes são independentes. A otimização da carga (§5) pode entrar primeiro e não
muda nenhuma regra semântica. As famílias (§3) dependem das decisões da §8.

## 2. Diagnóstico da carga

### 2.1 Medições

Cada caso foi medido 2 vezes, com Chromium 1.64.1 na rede do Docker.

| Rota | HTML (descomprimido / transferido) | TTFB | DOM interativo | Tarefas longas | Heap JS | Nós no DOM |
|---|---|---|---|---|---|---|
| `/` | 118,9 MB / 6,9 MB | 5,2 a 5,6 s | **17,1 a 17,2 s** | 11,0 a 11,3 s | 333 MB | 182 |
| `/sobre` | 119,5 MB | 5,6 a 6,0 s | (não medido) | | | |
| `/estatisticas/painel` | 9,8 MB / 0,49 MB | 0,27 a 0,37 s | 0,64 a 0,75 s; ociosa em cerca de 4 s | 0,5 s | 80 MB | **125.480** |

| Endpoint da API | Tamanho | Gzip |
|---|---|---|
| `/portal/navigation` | 108,3 MB | 6,5 MB |
| `/indicators` | 45,1 MB | (não medido) |
| `/portal/index` | 5,7 MB | 0,31 MB |
| `/datasets` | 4,5 MB | 0,20 MB |

### 2.2 Causas

1. **A Início e o Sobre pedem a navegação completa.** O servidor Next baixa 108 MB,
   faz o parse e serializa tudo de novo no payload RSC dentro do HTML (`page.tsx` passa
   `nav` como prop ao `HomeExplorer`). Isso explica os 5,6 s de TTFB, mesmo com a API
   respondendo em 65 ms. O navegador faz então o parse de 119 MB e a hidratação, que
   levam os 11 s de tarefas longas.
2. **72% do peso são categorias repetidas.** `dimensions` soma 76,8 MB, dos quais
   `explorable_categories` e `categories` somam 68,6 MB. Só 14,4 MB desses blocos são
   distintos (10.356 conjuntos), porque a mesma classificação se repete em cada KPI.
   `caveats` soma 9,5 MB, mas só 1.463 textos são distintos (1,3 MB).
3. **A Início não usa as dimensões.** A busca, a grade de temas e a prévia precisam de
   rótulo, tema, unidade, níveis e períodos. As dimensões só servem ao painel, que já
   busca o KPI sob demanda (`/kpis/{id}`).
4. **O painel monta a árvore inteira.** O índice leve (5,7 MB) chega a 9,8 MB no HTML
   por causa do escape do RSC, e a barra lateral cria um nó para cada um dos 12 mil KPIs,
   mesmo com os temas recolhidos.
5. **Sem cache por release.** As rotas são `force-dynamic` e as chamadas usam
   `no-store`. O mesmo catálogo, que é imutável dentro de um release, é baixado e
   processado a cada visita.

## 3. Indicadores atuais e proposta de famílias (tabelas irmãs)

### 3.1 Inventário

- Os 12.107 KPIs vêm de 5.147 tabelas SIDRA de 49 pesquisas e 204 assuntos. Os
  descritores oficiais de todas as tabelas estão no snapshot de 02/12
  (`data/logs/dimensionamento-sidra-20261202`).
- Hoje cada tabela vira um subtema e cada variável vira um KPI. As tabelas irmãs (a
  mesma medida com outro recorte) aparecem como itens separados, e a ADR-0018 não foi
  aplicada à carga integral, como já registra a pendência A4.
- Pesquisas com mais tabelas: PNS (1.828), PNAD Contínua anual (897), Censo Agropecuário
  (661), Censo Demográfico (336), PNAD (273), ODS (176), PNSB (162), MUNIC (132) e IDS
  (131).

### 3.2 Por que a variável SIDRA não basta

O mesmo código de variável aparece em universos diferentes:
- a variável 33 ("Quantidade de animais abatidos") está nas tabelas de bovinos, suínos e
  aves, cada uma com o seu Total;
- a variável 4396 (hipertensão) está na 4418 a 4423, mas também na 7915, que se
  restringe a quem teve atendimento médico.

Juntar só pela variável misturaria universos e criaria Totais falsos. Por isso a proposta
usa um teste empírico do universo.

### 3.3 Regra proposta para a família

Duas tabelas são da mesma família (o mesmo indicador) quando:
1. são da mesma **pesquisa**, publicam a mesma **variável** com a mesma **unidade** e
   têm o mesmo tipo de período, como na ADR-0018;
2. **o Total coincide** em todos os territórios e períodos em comum. A leitura é feita
   na Gold de cada tabela, no breakdown com `non_total_count = 0`, no nível Brasil ou no
   mais alto publicado;
3. são do mesmo **assunto SIDRA**. Sem esse corte, "Número de municípios" (MUNIC) juntaria
   31 tabelas de cultura, esporte e saúde, e "Número de estabelecimentos" (Censo Agro)
   juntaria 151. Com o corte, essas famílias se dividem por assunto.

A relação é transitiva: se A = B e B = C, as três ficam na mesma família. Tabelas sem
período ou território em comum **não se juntam** só por isso. A exceção são as séries de
edições (§3.5).

### 3.4 Resultado

| Regra de igualdade do Total | Famílias | Famílias com mais de 1 tabela | KPIs absorvidos |
|---|---|---|---|
| Tolerância de 0,1% (arredondamento) | 6.195; **6.301** com o corte por assunto | 1.737 | 7.649 |
| Igualdade exata | 6.551 | 1.664 | 7.220 |

Relações entre os pares de tabelas da mesma pesquisa e variável (70.198 pares):
- 32.367 têm o Total exatamente igual;
- outros 2.723 têm o Total igual só até o arredondamento;
- 6.111 têm o Total diferente e são universos distintos, que ficam separados;
- 28.997 não têm período ou território em comum e ficam separados, a menos que formem
  uma série.

Outros resultados:
- **Cruzamentos publicados:** em 1.330 das 1.737 famílias, alguma tabela cruza 2 ou mais
  classificações. Nas outras 397 só há marginais, um recorte por vez.
- **Classificações homônimas com categorias diferentes:** aparecem em 160 famílias.
  As mais comuns são "grupo de idade" (41), "nível de instrução" (22) e faixas de
  receita (11).
- **Cobertura:** em 247 das 5.147 tabelas o Total não foi lido, porque a Gold delas está
  em snapshots anteriores e não em `t<id>`. Até essa leitura, elas ficam como
  independentes (coluna `tabelas_sem_total_lido`).

**Exemplo:** hipertensão na PNS (família `F04674`, variável 4396, Mil pessoas)
- reúne a 4418 (sexo × situação), a 4420 (instrução), a 4421 (cor ou raça), a 4422
  (rendimento) e a 4423 (força de trabalho);
- a 7915 (local do último atendimento) fica fora, porque o Total é outro;
- a 4419 (idade) não está neste release.

### 3.5 Séries de edições

Há 59 pares com as mesmas classificações, o mesmo título sem os anos e períodos
disjuntos, por exemplo PNS 2013 na 5716 e PNS 2019 na 8220. Eles se encaixam na série de
tabelas da ADR-0016, com o membro mais recente como representante e a tabela de origem em
cada observação. A proposta é tratá-los como família, mas só depois de conferir os
conceitos de cada edição.

### 3.6 Onde a família vive (sem nova Gold)

A família é uma **entidade do catálogo e da camada semântica**, não uma nova tabela Gold:
- O registro `configs/catalog/familias/*.toml` é gerado e depois congelado. Ele guarda o
  id estável da família (§15.3), os membros, a tabela base, a regra aplicada e as
  evidências do Total. Os `kpi_id` atuais viram aliases.
- A API resolve cada pedido de "Detalhar por" para a tabela membro que publica o
  recorte, no fato que já existe, como faz `table_rules` (ADR-0016). Nada é recalculado
  nem copiado, e a Gold continua sendo a fonte única (§5.3, §10.2).
- O **Total** vem da tabela base: a de menos classificações e maior cobertura de
  território e período. Pela regra 2, ele é igual nos outros membros.
- Uma tabela nova que chegue depois entra na família existente se passar nas mesmas
  regras. O id não muda.

### 3.7 "Detalhar por" e tooltips

Hoje o "Detalhar por" lista as classificações de uma tabela (com `exclusive_dimensions`,
"Uma por vez"). Com as famílias, ele passa a listar **a união dos recortes das tabelas
irmãs**, e só permite cruzar o que o IBGE publica junto.

1. **Lista agrupada.** Com até 22 recortes numa família, a lista fica agrupada:
   - Pessoa: sexo, idade, cor ou raça, instrução;
   - Domicílio: situação, rendimento;
   - Trabalho;
   - recortes próprios do assunto.

   O grupo vem de um dicionário curto de classificações. O que não estiver no dicionário
   cai em "Outros recortes".
2. **Matriz de cruzamentos.** Cada família leva a lista das combinações publicadas (uma
   por tabela membro). Depois do primeiro recorte escolhido, os demais ficam:
   - **habilitados**, se alguma tabela cruza os dois;
   - **desabilitados com explicação**, se não. O tooltip diz: "O IBGE não publica Cor ou
     raça × Sexo para este indicador. Cada recorte está numa tabela própria: 4421 (cor
     ou raça) e 4418 (sexo)."

   Isso generaliza o "Uma por vez" da ADR-0016 sem nunca inventar cruzamento (§9.2 e
   §15.4).
3. **Tooltip de cada opção.** Mostra a tabela de origem, os períodos e os níveis
   territoriais do recorte, por exemplo: "Tabela 4422 · 2013 e 2019 · Brasil, Grandes
   Regiões, UF, capitais".
4. **Cobertura diferente entre membros.** Ao escolher um recorte de uma tabela com menos
   períodos ou níveis, o painel restringe período e território ao que existe e avisa "Por
   rendimento: só até UF". O mesmo vale para as edições de uma série.
5. **Homônimas com categorias diferentes.** Viram opções separadas, com um qualificador:
   "Grupo de idade (5 faixas)" e "Grupo de idade (10 faixas)". Só se unificam com uma
   correspondência documentada (§13.3 e ADR-0014).
6. **Tooltip do valor** (mapa, gráfico e tabela). Ganha a linha "Fonte: SIDRA, tabela
   4421". As exportações já levam a tabela de origem por linha.
7. **Nota do indicador.** Lista os membros e o recorte de cada um, como na ADR-0018,
   gerada a partir do registro da família.

## 4. Agregação por temas

Os 20 macrotemas curados da ADR-0010 já têm ícone e cor no Design System (`themes.ts`).
A carga integral passou a usar os 204 assuntos SIDRA como tema, e quase todos caem no
ícone genérico. A proposta é:
- **Macrotema** (20, os da ADR-0010) → **subtema = assunto SIDRA** (204) →
  **indicador = família**;
- a **pesquisa** passa a ser um filtro transversal, como no agrupamento por pesquisa da
  API de agregados do IBGE;
- o mapa dos 204 assuntos está em `assunto-macrotema.csv`. Nenhum assunto ficou sem
  macrotema;
- os **ODS e os IDS** são coleções transversais. Os 474 indicadores ficam no tema
  natural e também na coleção "Desenvolvimento sustentável" (um filtro), sem duplicar o
  item;
- o assunto "Geral" (MUNIC 131 tabelas, Censo 25) não diz nada sozinho. Dentro do
  macrotema, ele aparece dividido por pesquisa.

| Macrotema | Tabelas | Indicadores | Assuntos |
|---|---|---|---|
| Saúde | 1.976 | 1.295 | 30 |
| Agropecuária | 716 | 804 | 22 |
| Trabalho e rendimento | 680 | 661 | 23 |
| Serviços | 165 | 635 | 16 |
| Indústria | 54 | 558 | 2 |
| Construção | 38 | 469 | 1 |
| Empresas e organizações | 36 | 306 | 7 |
| Tecnologia e comunicação | 332 | 225 | 4 |
| Gestão pública municipal | 175 | 213 | 6 |
| Comércio | 29 | 203 | 2 |
| Saneamento básico | 184 | 199 | 11 |
| População e demografia | 128 | 128 | 26 |
| Meio ambiente | 62 | 120 | 17 |
| Domicílios e famílias | 200 | 117 | 5 |
| Educação | 130 | 99 | 7 |
| Registro civil | 77 | 77 | 5 |
| Consumo e orçamentos familiares | 78 | 65 | 6 |
| Segurança e vitimização | 54 | 54 | 3 |
| Contas nacionais e regionais | 25 | 50 | 9 |
| Preços | 8 | 23 | 2 |

Na Indústria e na Construção, o número de indicadores passa o de tabelas porque cada
tabela da PIA e da PAIC publica dezenas de variáveis. Ali o nível útil de navegação é a
tabela ou o grupo de variáveis (receita, pessoal, custos). Essa curadoria fica para uma
etapa posterior e não entra nesta proposta.

## 5. Otimização da carga do catálogo

### 5.1 Catálogo em camadas, fixo por release

O catálogo é imutável dentro de um release. A proposta é gerá-lo **uma vez**, na Fábrica,
no empacotamento do release (ADR-0025): arquivos com hash no manifesto, que a Vitrine só
serve, sem transformar. Cada camada é carregada quando a tela precisa dela.

| Camada | Conteúdo | Quem usa | Tamanho medido (bruto / gzip) |
|---|---|---|---|
| **L0 casca** | macrotemas, subtemas e contagens | Início, menu, barra lateral recolhida | 7 KB / 3 KB |
| **L1 busca** | um registro por indicador em colunas (id, rótulo, assunto, pesquisa, unidade, período inicial e final, níveis, nº de tabelas), com dicionários de pesquisa, assunto e unidade | busca da Início e do painel | 0,84 MB / 83 KB; com os títulos das tabelas, 3,1 MB / 177 KB |
| **L2 tema** | os indicadores de um macrotema, com o título da tabela base e a cobertura | página do tema e tema aberto na barra lateral | uma fração da L1 |
| **L3 indicador** | membros, recortes, matriz de cruzamentos, notas e categorias | painel do indicador | mediana de 0,7 KB, p95 de 4,3 KB e máximo de 53 KB (gzip) |
| **L3c classificações** | conjuntos de categorias deduplicados por hash (10.356 conjuntos, 14,4 MB no total) | L3, sob demanda | cada um baixado uma só vez e guardado em cache |

**Formato:** JSON em colunas (arrays com dicionários de códigos), sem repetir as chaves
em cada objeto, com gzip ou brotli no proxy. Não há formato binário novo, e o catálogo
continua legível e auditável. Isso segue o artigo de referência sobre JSON grande: paginar
ou dividir, carregar só o necessário e não fazer parse do arquivo inteiro de uma vez.

### 5.2 Cache

- **URL com o release:** `/api/v1/catalog/{release_id}/shell.json`, `search.json`,
  `themes/{tema}.json` e `classifications/{hash}.json`. Elas respondem com
  `Cache-Control: public, max-age=31536000, immutable` e um ETag igual ao hash do
  manifesto. Quando o release muda, a URL muda, e a invalidação é automática (§10.8 e
  §26.2).
- **Release vigente:** só `/api/v1/release` (pequeno) é dinâmico, com cache curto de 60 s.
  O portal descobre o `release_id` por ele e pede as camadas.
- **Navegador:** o cache HTTP já basta. Opcionalmente, a L1 vai para a Cache API ou o
  IndexedDB, com a chave igual ao `release_id`, para a busca abrir instantânea na
  segunda visita.
- **Servidor Next:** as páginas deixam de ser `force-dynamic` para o catálogo e usam
  `fetch` com `revalidate` e tag `release:{id}`. O Next não serializa mais o catálogo no
  HTML: o componente de servidor passa só a L0.

### 5.3 Mudanças no portal

1. **A Início e o Sobre** passam a usar só a L0. A busca baixa a L1 quando o campo
   recebe foco, ou quando o navegador fica ocioso após a primeira pintura.
2. **A busca** roda no cliente sobre a L1 (6.301 registros), sem acento e sem diferenciar
   maiúsculas. Para quem não tem JS, ou para busca profunda nos títulos, há o fallback
   `/api/v1/catalog/search?q=`.
3. **A barra lateral do painel** renderiza só o tema aberto, com a L2 sob demanda, e usa
   uma lista virtualizada nos temas grandes (Saúde tem 1.295 indicadores). A meta é ficar
   abaixo de 5 mil nós no DOM.
4. **A prévia e o painel** usam a L3 do indicador escolhido. O `/kpis/{id}` atual continua
   como compatibilidade.
5. **Contratos:** `/portal/navigation`, `/portal/index` e `/indicators` sem filtro ficam
   como compatibilidade por um release, com aviso de descontinuação no OpenAPI, e depois
   saem. Mudar um contrato público exige aprovação (§28.5).

### 5.4 Ganho esperado

O ganho principal vem de não serializar o catálogo no HTML. Esta parte (L0 na Início, L1
sob demanda e barra lateral preguiçosa) **não depende das famílias**: com a estrutura
atual de 12.107 KPIs, a L1 teria, por estimativa (não medida), cerca de 1,6 MB bruto e
160 KB gzip, contra os 119 MB de hoje. As metas estão na §7.

## 6. Novas rotas e estrutura de páginas

| Rota | Página | Dados |
|---|---|---|
| `/estatisticas` | grade dos 20 macrotemas, busca e filtro por pesquisa ou coleção (ODS) | L0, mais a L1 sob demanda |
| `/estatisticas/[tema]` | subtemas (assuntos) com contagens e destaques, e filtro por pesquisa | L2 |
| `/estatisticas/[tema]/[subtema]` | lista de indicadores, cada um com unidade, cobertura, pesquisa e nº de recortes | L2 |
| `/estatisticas/indicador/[id]` | painel do indicador, com o "Detalhar por" da família | L3 e as consultas atuais |
| `/estatisticas/pesquisa/[pesquisa]` | indicadores de uma pesquisa, como na API de agregados do IBGE | L1 filtrada |
| `/estatisticas/tabela/[sidra]` | redireciona para o indicador e recorte que contém a tabela SIDRA | registro de famílias |
| `/estatisticas/painel?kpi=sidra_t…_v…` | **308** para `/estatisticas/indicador/[id]?det=…`, com o recorte da tabela antiga pré-selecionado | aliases |

O id estável da família segue §15.3. Os ids antigos continuam resolvendo, e nenhum link
publicado quebra.

## 7. Etapas e critérios de aceite

| Etapa | Escopo | Aceite verificável |
|---|---|---|
| **E1, carga** (sem regra nova) | L0/L1/L2/L3 a partir da estrutura atual; Início e Sobre sem navegação completa; barra lateral preguiçosa; cache por release | HTML da Início abaixo de 200 KB; DOM interativo abaixo de 2 s; heap abaixo de 60 MB; painel com menos de 5 mil nós no DOM; testes Playwright com esses orçamentos no CI |
| **E2, macrotemas e rotas** | `configs/catalog/assunto-macrotema.toml`; rotas da §6; redirecionamentos | os 204 assuntos mapeados (teste); links antigos com 308; sem tema com ícone genérico |
| **E3, famílias** | gerador e registro congelado; relatório de revisão; resolução de recorte para membro na API; ADR nova estendendo a 0018 | Total da família igual ao de cada membro (teste de reconciliação); nenhum cruzamento fora da matriz (a API recusa com 422); exportação com tabela de origem por linha |
| **E4, "Detalhar por"** | lista agrupada, matriz de cruzamentos, tooltips e cobertura | Playwright: recorte desabilitado com explicação; período e território restritos ao membro; tooltip com a tabela |

E1 pode começar logo após a aprovação, porque não toca nos dados nem nas regras.

## 8. Decisões para o mantenedor

1. **Igualdade do Total.** Exata (6.551 famílias) ou até a precisão publicada (6.301,
   com corte por assunto)? Recomendo **até a precisão publicada**, comparando nas casas
   decimais da tabela menos precisa e registrando a diferença no relatório.
2. **Corte por assunto.** Recomendo **sim**: ele impede famílias de 31 a 151 tabelas de
   assuntos diferentes.
3. **Séries de edições** (59 pares). Recomendo juntar após conferir os conceitos, pela
   ADR-0016.
4. **Homônimas com categorias diferentes** (160 famílias). Recomendo opções separadas com
   qualificador, sem correspondência automática.
5. **ODS e IDS.** Recomendo coleção transversal, com o indicador no tema natural.
6. **Onde gerar o catálogo fixo.** Recomendo **a Fábrica, no empacotamento do release**,
   com hash no manifesto. A alternativa é a API gerar no início e guardar em memória.
7. **Descontinuar `/portal/navigation` e `/indicators` sem filtro** depois de um release
   de transição.
8. **Ordem:** E1 primeiro e isolada, ou junto com E2?

## 9. Limitações

- A medição foi feita em homologação local, com a API sob verificação. Os números
  absolutos mudam na beta, mas as proporções e as causas não.
- O Total de 247 tabelas não foi lido. Essas tabelas ficam como independentes até a
  leitura.
- O teste do Total olha o nível Brasil, ou o mais alto publicado. Uma coincidência num
  só período e território é improvável, mas o relatório da E3 deve listar as famílias
  confirmadas por um único ponto.
- O "Detalhar por" sobre a família lê várias tabelas por consulta. Os limites atuais (45
  mil valores por requisição, municípios só com até 3 períodos) continuam valendo e
  precisam de teste de carga na E3.
