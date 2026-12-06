# ADR-0050 — Temas principais e subtemas na seção Estatísticas oficiais

- **Data:** 05/12/2026.
- **Estado:** aceito e implementado em revisão local (http://localhost:3013), sem commit.
- **Pedido do mantenedor:** "corrigir os temas e pesquisas da seção Estatísticas oficiais
  baseado na nova classificação":
  - os temas têm os seus ícones, que agregam tudo;
  - os subtemas são criados quando for necessário;
  - a parte inicial mostra só os temas principais, em blocos e etiquetas;
  - cada bloco tem os seus subtemas, agregados, para facilitar a visualização;
  - as etiquetas mostram só os temas principais, nunca subtemas.
- **Implementa** a ADR-0046, D7 (macrotemas). **Usa** a ADR-0049 (catálogo em camadas, E1).

## D1. Configuração versionada dos macrotemas

O arquivo `configs/catalog/assunto-macrotema.toml` reúne os 20 temas principais da ADR-0010,
com o rótulo, a ordem e a lista dos assuntos SIDRA de cada um.
- O mapa é o aprovado em 05/12 (`assunto-macrotema.csv` da ADR-0046).
- Cada assunto entra em exatamente um tema principal. Um assunto repetido, ou um assunto do
  release fora do arquivo, faz a geração do catálogo **falhar**.
- Os ícones e as cores são os de `lib/themes.ts`, agora também por `id` (`THEME_BY_ID`).

## D2. Divisão do assunto "Geral" por pesquisa (subtemas novos)

"Geral" (276 KPIs, 165 tabelas) mistura pesquisas sem relação entre si. Pela ADR-0046, D7,
ele vira **um subtema por pesquisa**:
- o rótulo do subtema é o nome da pesquisa;
- o id é `geral_<pesquisa>`;
- a pesquisa de cada tabela vem do descritor oficial (índice da Fábrica);
- cada subtema vai para o tema principal do seu conteúdo.

**Proposta do agente, sujeita à confirmação do mantenedor:**

| Pesquisa | Tabelas | Tema principal |
|---|---|---|
| Pesquisa de Informações Básicas Municipais | 131 | Gestão pública municipal |
| Censo Demográfico | 25 | População e demografia |
| Objetivos de Desenvolvimento Sustentável | 4 | Meio ambiente |
| Contas de Espécies Ameaçadas | 2 | Meio ambiente |
| Estimativas de População | 1 | População e demografia |
| Contas Nacionais Anuais | 1 | Contas nacionais e regionais |
| Contribuição dos Polinizadores para as Produções Agrícola e Extrativista do Brasil | 1 | Agropecuária |

Uma pesquisa nova dentro de "Geral", sem entrada na configuração, faz a geração falhar.

## D3. Onde os temas principais entram

- **Gerador** (`gerar_catalogo_camadas.py --macrotemas … --descritores …`): aplica D1 e D2 e
  grava `macrothemes` na casca (L0, com as contagens) e na busca (L1, com os índices dos
  temas). Os dados não mudam: só o agrupamento.
- **Seção Estatísticas oficiais** (`/estatisticas`, `HomeCatalog`):
  - **etiquetas:** "Todos" e os 20 temas principais, nunca subtemas;
  - **grade:** um bloco por tema principal, com o ícone, as contagens (indicadores e
    subtemas) e os cinco maiores subtemas com o número de indicadores; "Ver os N subtemas"
    abre o tema;
  - **tema escolhido ou busca:** cada subtema é uma seção recolhível, com as tabelas e os
    indicadores dentro. Clicar num subtema na grade abre o tema com ele aberto;
  - **busca:** também acha pelo nome do tema principal, e desenha no máximo 400 indicadores
    por vez, com aviso para refinar;
  - **compatibilidade:** um catálogo sem `macrothemes` mantém o comportamento antigo, com
    cada tema como grupo.
- **Fora desta decisão:** o Sobre e a barra lateral do painel continuam organizados pelos
  temas da carga (assuntos). Agrupá-los pelos temas principais é o próximo passo, se o
  mantenedor quiser.

## D4. Versão do catálogo na URL

Regenerar as camadas do mesmo release mudaria o conteúdo de URLs servidas como imutáveis.
Por isso:
- as páginas passam a versão do catálogo (12 primeiros caracteres do SHA-256 do
  `manifest.json`) e as camadas são pedidas com `?v=<versão>`;
- o servidor do portal invalida o cache em memória pela data do arquivo.

Assim, uma regeneração vale na hora e não fica presa no cache do navegador.

## Resultado no release `a422cd33` (05/12/2026)

20 temas principais e 210 subtemas (204 assuntos, menos "Geral", mais os 7 subtemas da D2),
cobrindo os 12.234 indicadores.

| Tema principal | Subtemas | Indicadores |
|---|---|---|
| Saúde | 30 | 3.890 |
| Agropecuária | 23 | 1.803 |
| Trabalho e rendimento | 23 | 1.398 |
| Serviços | 16 | 746 |
| Tecnologia e comunicação | 4 | 721 |
| Indústria | 2 | 665 |
| Construção | 1 | 553 |
| Empresas e organizações | 7 | 361 |
| Domicílios e famílias | 5 | 328 |
| Comércio | 2 | 264 |
| Saneamento básico | 11 | 260 |
| Gestão pública municipal | 6 | 226 |
| População e demografia | 28 | 220 |
| Educação | 7 | 214 |
| Meio ambiente | 19 | 152 |
| Consumo e orçamentos familiares | 6 | 142 |
| Registro civil | 5 | 104 |
| Segurança e vitimização | 3 | 103 |
| Contas nacionais e regionais | 10 | 60 |
| Preços | 2 | 24 |

**Navegador** (Chromium, claro, escuro e 390 px, sem erros):
- 21 etiquetas e 20 blocos, com cerca de 800 nós no DOM;
- a busca "municípios" acha 396 indicadores, com cerca de 1.950 nós.

## Como revalidar

- **Python:** `pytest tests/unit/cli/test_gerar_catalogo_camadas.py` (8 testes: agrupamento,
  divisão do "Geral", falha sem tema principal, falha sem pesquisa), mais Ruff e mypy.
- **Portal:** `npx vitest run` (214 testes), com o teste das etiquetas só de temas
  principais e dos subtemas no bloco.
- **Geração real:** comando da ADR-0049 acrescido de
  `--macrotemas configs/catalog/assunto-macrotema.toml --descritores <índice> --raiz <raiz>`
  (o índice aponta para mais de uma pasta de `data/logs`, que deve estar montada).
