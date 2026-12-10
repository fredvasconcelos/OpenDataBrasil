# ADR-0046 — Famílias de tabelas irmãs, macrotemas e catálogo em camadas por release

- **Data:** 05/12/2026.
- **Estado:** aceito. O mantenedor aprovou em 05/12/2026 todas as recomendações da
  proposta: "Aprovo tudo. Mas todas as decisões que fizemos precisam ficar registradas
  para futuras validações". Nenhuma implementação foi feita até esta data.
- **Proposta e evidências:**
  - [`docs/development/proposta-familias-temas-catalogo.md`](../development/proposta-familias-temas-catalogo.md);
  - [`docs/data_catalog/familias-irmas-2026-12-05/`](../data_catalog/familias-irmas-2026-12-05/).
- **Estende** a ADR-0018 (irmãs como detalhe) para a carga integral do SIDRA. **Usa** a
  ADR-0010 (macrotemas), a ADR-0014 (classificações próprias), a ADR-0016 (séries de
  tabelas e detalhes marginais) e a ADR-0025 (Fábrica e Vitrine).
- **Contexto normativo:** CLAUDE.md §5.3, §9.2, §10.2, §10.8, §13.3, §15.3, §15.4,
  §17.4, §26.2 e §28.5.
- **Resolve:** a pendência A4 (tabelas irmãs não consolidadas na carga nativa).

## Contexto

A ingestão integral do SIDRA levou ao portal 12.107 KPIs de 5.147 tabelas, 49 pesquisas e
204 assuntos. Cada tabela virou um subtema e cada variável um KPI, sem juntar as tabelas
irmãs. Os 204 assuntos SIDRA viraram temas, e quase todos ficaram sem o ícone do Design
System.

Na revisão local (release `062868ba-5742-4dc9-b21f-0450489de24e`, snapshot `ensaio-27`),
a Início ficou assim:
- pede `/portal/navigation` (108 MB) e o serializa no HTML (119 MB);
- leva 5,6 s até o primeiro byte e 17 s até ficar interativa;
- usa 333 MB de heap JS.

O painel cria 125 mil nós no DOM. A linha de base completa está na seção "Linha de base para validações futuras" e em
`medicao-navegador.json`.

## Decisões

Cada decisão traz a regra, o motivo e **como revalidar**. A revalidação deve ser possível
sem esta conversa: com o registro das famílias, os descritores oficiais e a Gold do
release.

### D1. Critério da família (indicador consolidado)

Duas tabelas SIDRA formam a mesma família quando cumprem **todas** as condições:
1. são da mesma **pesquisa** (`Pesquisa` do descritor oficial);
2. publicam a mesma **variável** (código SIDRA);
3. têm a mesma **unidade** publicada, como na ADR-0018: "%" e "Proporção (%)" são
   unidades diferentes;
4. têm o mesmo **tipo de período** (`TipoPeriodo`);
5. são do mesmo **assunto SIDRA** (`Assunto`), conforme a D2;
6. **o Total coincide** em todos os territórios e períodos em comum, conforme a D3.

A relação é transitiva: se A = B e B = C, as três formam uma família.

**Por quê:** o código da variável não identifica o universo. A variável 33 (animais
abatidos) aparece nas tabelas de bovinos, suínos e aves, cada uma com o seu Total. A
variável 4396 (hipertensão) está na 4418 a 4423 e também na 7915, que se restringe a quem
teve atendimento médico. Juntar só pela variável criaria Totais falsos.

**Como revalidar:** para cada par de membros, recalcular o Total na Gold (o breakdown com
`non_total_count = 0`) nos pontos em comum, com a mesma regra de igualdade da D3.
Qualquer divergência separa a família. O gerador falha e não publica uma família que
não passa no teste.

### D2. Corte por assunto

O assunto SIDRA faz parte da chave. **Por quê:** sem ele, o "Número de municípios" da
MUNIC juntaria 31 tabelas de cultura, esporte e saúde, e o "Número de estabelecimentos"
do Censo Agro juntaria 151, com até 61 recortes num só "Detalhar por". O corte muda
pouco o total (6.195 → 6.301 famílias).

**Como revalidar:** nenhuma família pode ter membros de assuntos diferentes (teste
unitário do gerador).

### D3. Igualdade do Total: até a precisão publicada

Dois Totais são iguais quando coincidem **arredondados às casas decimais da tabela menos
precisa** do par (`value_decimals` da Gold ou `CasasDecimaisApresentacao` do descritor).
O relatório de cada geração lista a diferença bruta de cada par aceito só pelo
arredondamento.

- **Por quê:** a mesma medida pode ser publicada com casas decimais diferentes em
  tabelas irmãs. Na análise de 05/12:
  - 32.367 pares têm o Total exatamente igual;
  - outros 2.723 são iguais com tolerância de 0,1%;
  - 6.111 diferem além disso e são universos distintos.
- **Registro da análise:** a tolerância relativa de 0,1% foi uma aproximação. A regra
  aprovada é a da precisão publicada. A primeira geração deve recontar as famílias com
  ela e registrar a diferença em relação às 6.301 desta análise.
- **Como revalidar:** a coluna `divide_se_total_exato` de `familias.csv` marca as famílias
  que só existem pela tolerância. Cada uma deve ter os pares e as diferenças no relatório.

### D4. Tabelas sem ponto em comum e séries de edições

- Tabelas sem período ou território em comum **não se juntam** só pela chave da D1.
  Foram 28.997 pares nessa situação.
- **Exceção, as séries de edições** (ADR-0016): tabelas com as mesmas classificações, o
  mesmo título sem os anos e períodos disjuntos. Exemplo: PNS 2013 na 5716 e PNS 2019 na
  8220. Foram 59 pares.
  - Elas formam uma família **depois de conferir os conceitos** de cada edição (notas,
    universo e metodologia).
  - O membro mais recente é o representante, e cada observação guarda a tabela de origem.
  - Uma edição com conceito diferente fica separada, com nota.
- **Como revalidar:** cada série aceita tem a conferência dos conceitos registrada no
  relatório da geração, com a referência às notas oficiais.

### D5. A família é uma entidade do catálogo, não uma Gold nova

- **Registro versionado:** `configs/catalog/familias/` é gerado e depois **congelado**.
  Ele guarda:
  - o id estável da família (§15.3);
  - os membros, a tabela base, a regra aplicada (D1 a D4);
  - as evidências do Total e os `kpi_id` antigos como aliases.
- **Tabela base:** a de menos classificações. No empate, vence a de maior cobertura de
  níveis e períodos e depois o menor código. O Total da família vem dela.
- **Resolução de cada pedido:** a API envia cada combinação de recortes à tabela membro
  que a publica, no fato que já existe (como em `table_rules`, ADR-0016). Nada é
  recalculado nem copiado. A Gold continua sendo a única fonte (§5.3 e §10.2), e o
  DuckDB e o PostgreSQL não ganham réplicas.
- **Ids estáveis:**
  - uma tabela nova entra na família existente se passar nas regras, e o id não muda;
  - uma família só muda de id se for dividida por uma divergência de Total (D1). Nesse
    caso, o id antigo vira alias da parte que mantém a tabela base, e a divisão fica
    registrada.
- **Como revalidar:**
  - Total da família = Total de cada membro (teste de reconciliação);
  - todo `kpi_id` antigo resolve para uma família e um recorte (teste de aliases).

### D6. "Detalhar por", cruzamentos e tooltips

1. O "Detalhar por" lista a **união dos recortes** dos membros, agrupada:
   - Pessoa: sexo, idade, cor ou raça, instrução;
   - Domicílio;
   - Trabalho;
   - recortes do assunto;
   - "Outros recortes", para as classificações fora do dicionário de grupos.
2. **Só se cruza o que o IBGE publica junto.** Cada família leva a matriz das
   combinações publicadas, uma por tabela membro. Um recorte que não cruza com o já
   escolhido fica **desabilitado**, com um tooltip que nomeia as tabelas de cada
   recorte. A API recusa uma combinação fora da matriz com **422 `semantic_rule`**.
   Isso generaliza o "Uma por vez" da ADR-0016 sem inventar cruzamento (§9.2 e §15.4).
3. O **tooltip de cada opção** mostra a tabela de origem, os períodos e os níveis
   territoriais do recorte.
4. Quando o membro tem **menos cobertura**, o painel restringe período e território ao
   que existe e avisa, por exemplo "Por rendimento: só até UF".
5. **Homônimas com categorias diferentes** (160 famílias; as mais comuns são "grupo de
   idade", "nível de instrução" e faixas de receita) viram **opções separadas**, com um
   qualificador como "Grupo de idade (5 faixas)". Só se unificam com uma correspondência
   documentada (§13.3 e ADR-0014), nunca de forma automática.
6. O **tooltip do valor** (mapa, gráfico e tabela) mostra a tabela SIDRA de origem. As
   exportações mantêm a tabela de origem por linha.
7. A **nota do indicador** lista os membros e o recorte de cada um, gerada do registro.

**Como revalidar:**
- testes da API: 422 fora da matriz e 200 dentro dela;
- Playwright: recorte desabilitado com explicação, cobertura restrita e tooltip com a
  tabela;
- exportação com `source_table_id` em todas as linhas.

### D7. Macrotemas, subtemas, pesquisa e coleções

- **Hierarquia:** **macrotema** (os 20 da ADR-0010, com os ícones e cores de
  `themes.ts`) → **subtema = assunto SIDRA** → **indicador = família**.
- **Mapa:** o mapa dos 204 assuntos está em `assunto-macrotema.csv` e passa a ser a
  configuração `configs/catalog/assunto-macrotema.toml`. Todo assunto novo que chegar
  numa carga precisa de entrada: a geração falha se faltar o mapeamento.
- **Pesquisa:** vira um filtro transversal e uma rota própria, além de continuar
  visível no indicador.
- **ODS e IDS:** são uma **coleção transversal**, "Desenvolvimento sustentável". O
  indicador fica no tema natural e também aparece no filtro da coleção, sem duplicar o
  item. Foram 474 indicadores na análise.
- **Assunto "Geral":** como não diz nada sozinho (MUNIC e Censo), aparece dividido por
  pesquisa dentro do macrotema.
- **Fora desta ADR:** a curadoria de grupos de variáveis da PIA e da PAIC (Indústria com
  558 indicadores de 54 tabelas; Construção com 469 de 38).
- **Como revalidar:**
  - teste de cobertura do mapa (todo assunto do release tem macrotema);
  - nenhum tema com o ícone genérico no portal.

### D8. Catálogo em camadas, fixo por release

O catálogo é imutável dentro de um release. Ele é **gerado na Fábrica, no empacotamento
do release**, com o hash de cada arquivo no manifesto (ADR-0025 e §26.2). A Vitrine só
serve os arquivos e não transforma nada.

| Camada | Conteúdo | Medido em 05/12 (bruto / gzip) |
|---|---|---|
| L0, casca | macrotemas, subtemas e contagens | 7 KB / 3 KB |
| L1, busca | um registro por indicador, em colunas, com dicionários de códigos | 0,84 MB / 83 KB (3,1 MB / 177 KB com os títulos das tabelas) |
| L2, tema | indicadores de um macrotema | uma fração da L1 |
| L3, indicador | membros, recortes, matriz de cruzamentos, notas | mediana de 0,7 KB, p95 de 4,3 KB e máximo de 53 KB (gzip) |
| L3c, classificações | conjuntos de categorias deduplicados por hash | sob demanda |

- **Formato:** JSON em colunas, comprimido no proxy. Não há formato binário novo, e o
  catálogo continua auditável.
- **Cache:** a URL contém o `release_id` (`/api/v1/catalog/{release_id}/…`) e responde
  com `Cache-Control: public, max-age=31536000, immutable` e um ETag igual ao hash do
  manifesto.
  - Só o `/api/v1/release` é dinâmico, com cache curto.
  - A troca de release muda a URL e invalida o cache sozinha (§10.8). O cache nunca é
    fonte oficial.
- **Portal:**
  - a Início e o Sobre recebem só a L0;
  - a L1 chega quando o campo de busca recebe foco ou quando o navegador fica ocioso;
  - a busca roda no cliente, sem acento e sem diferenciar maiúsculas, com
    `/api/v1/catalog/search` como alternativa;
  - a barra lateral renderiza só o tema aberto, com lista virtualizada;
  - o catálogo nunca mais é serializado inteiro no HTML.
- **Como revalidar:**
  - o hash de cada camada confere com o manifesto do release;
  - os orçamentos da D10 passam no CI.

### D9. Novas rotas e compatibilidade de contratos

- **Rotas novas:**
  - `/estatisticas`;
  - `/estatisticas/[tema]`;
  - `/estatisticas/[tema]/[subtema]`;
  - `/estatisticas/indicador/[id]`;
  - `/estatisticas/pesquisa/[pesquisa]`;
  - `/estatisticas/tabela/[sidra]`, que redireciona para o indicador e o recorte da
    tabela.
- **Links antigos:** `/estatisticas/painel?kpi=sidra_t…_v…` responde **308** para o
  indicador, com o recorte da tabela antiga pré-selecionado. Nenhum link publicado
  quebra.
- **Contratos antigos:** `/portal/navigation`, `/portal/index` e `/indicators` sem filtro
  ficam **por um release de transição**, marcados como descontinuados no OpenAPI, e
  depois saem.
  - Esta ADR é a aprovação exigida pela §28.5 para essa mudança incompatível.
  - A remoção só acontece depois de conferir que o portal e a documentação pública não
    usam mais esses endpoints.
- **Como revalidar:**
  - teste de redirecionamento para uma amostra de `kpi_id` antigos;
  - teste de contrato do OpenAPI com `deprecated: true` no release de transição.

### D10. Ordem de implementação e orçamentos

1. **E1, carga:** vem primeiro e isolada. Monta as camadas sobre a estrutura atual, sem
   regra semântica nova, e pode ir à beta antes das famílias.
2. **E2:** macrotemas e rotas.
3. **E3:** gerador e registro das famílias, resolução de recortes na API e relatório de
   revisão.
4. **E4:** a interface do "Detalhar por".

**Orçamentos de aceite** (Playwright no CI; a comparação é com a linha de base abaixo):

| Medida | Orçamento |
|---|---|
| HTML da Início | abaixo de 200 KB |
| DOM interativo da Início | abaixo de 2 s |
| Heap JS da Início | abaixo de 60 MB |
| Nós no DOM do painel | abaixo de 5 mil |
| Painel ocioso | abaixo de 1,5 s |

### D11. Lacunas registradas

- **Tabelas sem Total lido:** em 247 tabelas o Total não foi lido, porque a Gold delas
  está em snapshots anteriores, fora de `t<id>`. Elas ficam **independentes** até a
  leitura.
- **Famílias confirmadas por um só ponto:** o teste da D3 usa o nível Brasil, ou o mais
  alto publicado. O relatório da E3 lista as famílias confirmadas por um único
  território e período, para revisão.
- **Volume:** o "Detalhar por" sobre famílias lê várias tabelas. Os limites atuais (45
  mil valores por requisição, municípios só com até 3 períodos) continuam valendo e
  passam por teste de carga na E3.

## Linha de base para validações futuras

| Item | Valor em 05/12/2026 |
|---|---|
| Release / snapshot | `062868ba-5742-4dc9-b21f-0450489de24e` / `ensaio-27` (validated, sem ativo) |
| `release.json` do snapshot | SHA-256 `918c2ba4…be38` |
| Índice dos descritores oficiais (`data/logs/dimensionamento-sidra-20261202/indice-entradas-dimensionamento.json`) | SHA-256 `9c7ca162…0871`, com 9.349 tabelas |
| `familias.csv` | SHA-256 `ade58d7e…c6e3`, com 6.301 famílias |
| `assunto-macrotema.csv` | SHA-256 `d7fc90a3…dee1`, com 204 assuntos |
| `medicao-navegador.json` | SHA-256 `d12d7031…8929` |
| Itens servidos | 204 temas, 5.147 subtemas, 12.107 KPIs |
| `/portal/navigation` | 108,3 MB (6,5 MB gzip), com 72% em `dimensions` |
| Início | HTML de 118,9 MB, TTFB de 5,2 a 5,6 s, DOM interativo de 17,1 a 17,2 s, heap de 333 MB |
| Painel | HTML de 9,8 MB, 125.480 nós no DOM, cerca de 4 s até a rede ficar ociosa |
| Pares avaliados | 70.198: 32.367 iguais, 2.723 iguais só até 0,1%, 6.111 diferentes e 28.997 sem ponto comum |

Os hashes completos estão no README das evidências. As medições foram feitas na revisão
local, com Chromium 1.64.1 e a API sob a verificação HTTP do ensaio-27.

## Consequências

- O portal passa de 12.107 itens a cerca de 6.300 indicadores, com recortes das tabelas
  irmãs e sem cruzamentos inventados.
- Cada valor continua rastreável à tabela SIDRA que o publica.
- A carga do catálogo deixa de crescer com o acervo: a Início recebe uma casca fixa, e o
  resto vem sob demanda, em cache por release.
- Uma nova carga do SIDRA passa a exigir:
  - o mapeamento de assuntos novos;
  - a geração do registro de famílias, com relatório;
  - a recontagem das famílias pela regra da D3.
- **Uma mudança destas regras exige uma nova ADR.** Os números da linha de base são a
  referência de comparação.


## Compatibilidade na expansão — 10/12/2026

Novas tabelas podem conectar grupos anteriormente separados pela regra transitiva D1–D4.
A regra estatística permanece a mesma. O gerador conserva o identificador da primeira
família anterior e, mediante `--aliases-de-fusao`, guarda as demais em `legacy_families`.
Cada visão antiga conserva seu ID, seus membros, opções e matriz de cruzamentos; não
recebe silenciosamente o significado de outra seleção. A API atende essas URLs, mas
coloca apenas a família canônica na navegação. O indicador Gold da resposta continua
sendo o do membro que publica a célula; exportações continuam pelo membro original.

Expansões seguintes transportam as visões de compatibilidade anteriores. IDs duplicados,
perda ou divisão de membros interrompem a geração. Sem a opção explícita, fusões também
interrompem, preservando a conferência obrigatória antes do empacotamento do release.
