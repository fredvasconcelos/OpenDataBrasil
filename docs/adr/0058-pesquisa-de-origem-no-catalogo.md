# ADR-0058 — Pesquisa de origem no catálogo e filtro por pesquisa nas Estatísticas

- Data: 13/12/2026.
- Estado: **aceita em 13/12/2026**. O mantenedor recusou a página própria `/pesquisas/<id>`
  da proposta (`docs/architecture/proposta-catalogo-por-pesquisa-2026-12-13.md`, decisão 4)
  e pediu, no lugar dela, um carrossel de pesquisas abaixo da busca das Estatísticas, que
  filtra os temas. Aprovou o protótipo com dados reais e pediu a implementação (DS 2.27.0).

## Contexto

O catálogo só navegava por macrotema → tema → subtema → indicador. A mesma pesquisa fica
espalhada por vários temas (o Censo Demográfico alimenta 6 macrotemas na release
`0c475f08`), e quem procura "o que o Censo publicou" ou "os dados do Sinesp" não tinha por
onde começar. Os descritores oficiais do SIDRA (`/DescritoresTabela`) já dão a pesquisa de
cada tabela (campo `Pesquisa`), e o índice da Fábrica cobre as 3.783 tabelas SIDRA da
release; as outras duas tabelas são do SIM (DATASUS) e do Sinesp (MJSP).

## Decisão

1. **Segundo eixo, sem trocar o primeiro.** O tema continua sendo a navegação principal. A
   pesquisa é um filtro que vem antes dele: escolhida uma pesquisa, etiquetas de tema, grade
   e busca mostram só os indicadores dela. Não há página por pesquisa.
2. **Configuração curada** em `configs/catalog/pesquisas.toml`: cada entrada tem id estável,
   rótulo, sigla, instituição, se é compilação, os nomes exatos do SIDRA (`nomes_sidra`) e,
   para fontes de fora do SIDRA, as tabelas de origem (`tabelas`).
3. **Famílias** (decisão 3 da proposta): PNAD Contínua anual e trimestral são uma entrada;
   PIA-Empresa, PIA-Produto e PIA são uma entrada; IPCA, IPCA-15 e INPC formam "Índices de
   preços ao consumidor". A PNAD (anual, encerrada) é outra pesquisa e fica separada da PNAD
   Contínua.
4. **Compilações** (decisão 2): IDS e ODS levam `compilacao = true`. O portal as marca como
   "compilação" e explica que a fonte original está nas notas da tabela.
5. **Dados no catálogo em camadas** (ADR-0046): o gerador
   (`gerar_catalogo_camadas.py --pesquisas`, que exige `--descritores`) acrescenta à L1
   (`search.json`) a coluna `survey` em cada indicador e a lista `surveys` das pesquisas
   presentes, na ordem da configuração. Shell, L2 e Gold não mudam.
6. **Falha em vez de chute.** Indicador cuja tabela cai numa pesquisa sem entrada faz a
   geração falhar, com a tabela e o nome do descritor na mensagem. Nome do SIDRA ou tabela
   repetidos em duas entradas também falham. A pesquisa nunca é inferida do nome da tabela
   nem do tema.
7. **Compatibilidade.** L1 sem a coluna (releases anteriores) continua válida: o portal só
   não mostra o carrossel. A coluna nova fica no fim da linha, então o portal antigo lê a L1
   nova sem mudança.

## Resultado na release `0c475f08`

Todos os 10.533 indicadores têm pesquisa: 56 entradas (54 do IBGE, mais SIM e Sinesp). As
maiores: Censo Agropecuário (2.135), Pesquisa Nacional de Saúde (1.349), Censo Demográfico
(932), PNAD Contínua (910) e Pesquisa Anual de Serviços (852).

## Consequências

- Um nome novo de pesquisa no SIDRA exige uma linha em `pesquisas.toml` antes da geração
  (revisão humana, como na proposta, etapa P1).
- A L1 cresce um número por indicador e uma lista de 56 entradas (35 KB a mais
  sobre 5,1 MB na release `0c475f08`).
- As etapas P4 e P5 da proposta (ficha da pesquisa, linha do tempo das edições e o aviso de
  "mesma pesquisa e edição" no painel) continuam em aberto; esta ADR não as cobre.
- Interface: DS 2.27.0 (`design-system/docs/DESIGN-SYSTEM.md`), componentes
  `SurveyFilter` e `HomeCatalog`, funções em `apps/portal/src/lib/surveys.ts`.
