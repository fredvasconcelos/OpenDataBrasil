# ADR-0049 — Nova Início (landing), páginas do projeto e etapa E1 do catálogo em camadas

- **Data:** 05/12/2026.
- **Estado:** aceito e implementado em revisão local, sem commit, push ou beta.
- **Pedido do mantenedor:**
  - usar o canvas de design (prancheta "Landing · primeira versão (interativa)") para
    modificar a página inicial;
  - criar as páginas de Roadmap, Colaboradores e Linha do tempo, com o histórico das
    modificações publicadas no GitHub;
  - revisar com a otimização do índice.
- **Decisões tomadas pelo mantenedor (05/12/2026):**
  - a Landing vira a Início (`/`), e a busca e os temas passam para `/estatisticas`;
  - os Colaboradores vêm de um arquivo-fonte, com só o mantenedor por ora;
  - a revisão é feita sobre os dados do 3011, com a otimização do índice;
  - antes de tudo, o contador da ADR-0048 é commitado.
- **Altera:** a ADR-0039 (navegação de dois blocos), só quanto ao lugar da entrada dos
  blocos.
- **Implementa:** a ADR-0046, D8 e etapa E1, e usa a ADR-0048 (contador).
- **Contexto normativo:** CLAUDE.md §19 e §26.2.

## D1. A Início vira a landing do projeto

- `/` mostra a landing feita a partir do canvas, com nove seções: topo com contador e
  globo, carregamento guiado pela rolagem, abertura, fontes, caminho dos dados com funil,
  cinco passos, princípios, apoio e "Como ajudar / Acompanhe o projeto".
- **Diferenças deliberadas do canvas, para não publicar dado inventado:**
  - **Contador do topo (corrigido em 06/12 pelo mantenedor):** mostra só as visualizações
    do portal (ADR-0027) e de onde vêm, como a página Métricas: as cinco UFs com mais
    visualizações (sem as suprimidas), o número de países e um link para `/metricas`. Sem
    coleta, que é o caso dos ambientes locais, diz que a contagem ainda não começou. As
    linhas processadas (ADR-0048) **não** aparecem no topo: ficam no fluxo de dados do
    "Como funciona". Nunca usa número de exemplo.
  - **Globo:** fica decorativo, sem os pontos de lugares de exemplo do canvas.
  - **Funil:** usa as contagens reais da casca do catálogo do release (L0): tabelas,
    indicadores e temas. Os números da proposta da ADR-0046 (6.301 indicadores, 20 temas)
    só valem quando as famílias forem implementadas.
  - **Fontes do carrossel:** as instituições com dados no catálogo, vindas da API, em vez
    de uma lista fixa.
  - **Ilustrações:** usam os valores servidos pela API, conferidos em 05/12. O canvas
    tinha 146,8 milhões para 1991, e a tabela 1286 dá 146.917.459, ou seja, 146,9.
- **Design System:**
  - tokens `--odbr-*`, sem hexadecimal novo;
  - ícones Font Awesome (`lib/faIcons.ts`) e textos em `messages/pt-BR.json`;
  - claro e escuro, teclado, 390 px e `prefers-reduced-motion`;
  - números animados ficam ocultos para leitores de tela, que recebem o valor final em
    texto.
- **Revisão de disposição (06/12, a pedido do mantenedor):**
  - **Contêiner único:** todas as seções usam a mesma largura útil (cerca de 1140 px),
    centralizada, com títulos alinhados à esquerda. Assim a página tem a mesma disposição em
    1440×1080 e em 3440×1440. Como o DS reduz a fonte base acima de 1600 px, o contêiner
    compensa em rem. Os espaços entre as seções seguem uma escala única.
  - **Topo (versão D, aprovada pelo mantenedor em 06/12):** a mensagem ("Os dados oficiais
    do Brasil…"), o texto e os botões "Explorar os dados" e "Apoiar o projeto" ficam
    primeiro, na primeira tela. Logo abaixo vêm as visualizações do portal, com a contagem,
    a data, os países e as três UFs com mais acessos, mais "Ver métricas", e o globo fica
    decorativo ao fundo. A barra "Preparando os dados oficiais…" saiu: ela media a rolagem,
    e não um processo (crítica de UX A1-F2). As quatro opções comparadas ficaram num canvas de
    design interno, registrado no repositório privado.
  - **Temas (06/12, a pedido do mantenedor):** todas as faixas da Início seguem o tema claro
    ou escuro: o topo, o fluxo de dados, "Em todas as etapas" e a comunidade. Antes, essas
    faixas ficavam marinhas também no tema claro. Só o rodapé continua marinho nos dois
    temas, como em todo o portal.
  - **Movimento nas ligações do "Como funciona":** o tracejado corre no sentido do fluxo
    (1 ↓ 2 → 3 ↓ 4 → 5) e para com `prefers-reduced-motion`.
  - **Fontes:** sem a nota sobre as marcas.
  - **Como funciona:** sem o texto ao lado do título. A disposição continua a mesma: Fontes
    na primeira linha e as outras etapas duas a duas, cada caixa com o seu texto. Linhas
    pontilhadas ligam cada etapa à seguinte, pelos espaços entre as caixas (1 ↓ 2 → 3 ↓ 4 →
    5). "Em todas as etapas" fica dentro da caixa da Coleta, a pedido do mantenedor.
  - **Comunidade:** faixa azul própria (`--odbr-blue-700`, igual nos dois temas), para a
    passagem dos Princípios para a comunidade ser por cor, não por uma linha.
  - **Fluxo de dados (antes "funil"):** linhas processadas → tabelas da fonte → indicadores
    publicados → **temas principais** (ADR-0050). As ligações têm o movimento de um fluxo
    de dados, feito em CSS, sem biblioteca de animação, e param com `prefers-reduced-motion`.
    O cartão "seções" saiu, e a nota ficou numa frase só.
  - **Cinco passos:** grade de 3 + 2, sem as setas do carrossel e sem a nota das ilustrações.
  - **Princípios e comunidade:** grade regular no mesmo contêiner, com "Para onde vai o
    dinheiro" abaixo do texto.
- **Cabeçalho e rodapé:** continuam os globais do portal. O cabeçalho próprio do canvas não
  foi usado.

## D2. A entrada dos blocos passa para `/estatisticas`

O que antes era a Início passa inteiro para `/estatisticas`: os cartões "O que você quer
consultar?" e o catálogo de cada bloco, com busca, etiquetas e grade. As regras da
ADR-0039 continuam:
- um botão por bloco;
- nada de `?bloco=`;
- o "Painel de análise" do cabeçalho continua sendo o lugar de trocar de painel.

"Explorar os dados", na landing, leva a `/estatisticas`.

## D3. Roadmap, Linha do tempo e Colaboradores vêm de arquivos-fonte

| Rota | Fonte única (raiz do repositório) | Regra |
|---|---|---|
| `/roadmap` | `ROADMAP.md` | Só as fases, em linha do tempo. A seção "Como apoiar" do arquivo **não** é repetida; a página leva a `/apoie`, que é a fonte das formas de doação. |
| `/linha-do-tempo` | `DEVLOG.md` | Cada entrada "## DD/MM/AAAA — título[ — situação]" vira um item, com a situação do título ou da linha "**Situação: …**". Só "publicado" (sem "pendente") aparece como disponível ao público; o resto fica "Em desenvolvimento". |
| `/colaboradores` | `COLABORADORES.md` (novo) | Só aparece na página quem estiver no arquivo. Hoje: o mantenedor, a seção de contribuições (ainda sem externas), as fontes dos dados e os apoiadores (com autorização de cada um). |

- **Build:** os três arquivos são lidos no build. O `Dockerfile` copia-os para
  `apps/portal/content/`, e o `.dockerignore` abre exceção só para eles. As páginas são
  estáticas, e cada uma tem um link para o arquivo no GitHub quando `NEXT_PUBLIC_REPO_URL`
  existe.
- **Leitor de Markdown:** é próprio, em `lib/markdown.ts`, sem dependência nova e sem HTML.
  Interpreta títulos, parágrafos, listas com um nível e continuações de linha, negrito,
  código e links. Um teste lê o `DEVLOG.md` real e exige uma entrada por título de data e
  nenhuma frase solta.
- **Correção no `DEVLOG.md`:** o parágrafo de introdução tinha ficado no meio do arquivo,
  depois de entradas inseridas acima dele. Ele voltou para baixo do título, sem mudar
  nenhuma linha.
- **Navegação:** os botões ficam no rodapé e na gaveta do celular, e a landing tem a seção
  "Acompanhe o projeto". O cabeçalho não mudou. O lugar definitivo dos botões fica para a
  revisão visual do mantenedor.

## D4. Etapa E1 do catálogo em camadas (ADR-0046, D8)

- **Fábrica:**
  - `infrastructure/scripts/gerar_catalogo_camadas.py` (5 testes) lê
    `/api/v1/portal/navigation` e grava, em `<destino>/<release_id>/`:
    - `shell.json` (L0, com o contador);
    - `search.json` (L1, em colunas);
    - `themes/<id>.json` (L2, sem categorias);
    - `manifest.json`, com o SHA-256 de cada arquivo.
  - A mesma entrada gera os mesmos bytes. Identificadores que virariam caminho são
    recusados.
- **Vitrine:**
  - `/catalogo/<release>/<arquivo>` só lê `ODB_CATALOG_DIR` e aceita a lista fechada de
    nomes;
  - responde com `Cache-Control: public, max-age=31536000, immutable` e gzip feito na
    própria rota, porque o Next não comprime rotas;
  - o release vigente vem de `/api/v1/release`, com cache de 60 s.
- **Portal:**
  - a Início e o Sobre não pedem mais `/portal/navigation`;
  - o painel não pede mais `/portal/index`;
  - o índice é montado no navegador a partir da L1 (`toIndex`), e os metadados de prévia
    e do Sobre vêm da L2 dos temas abertos;
  - a barra lateral monta só o tema e o subtema abertos (`LazyDetails`).
- **Contratos:** `/portal/navigation`, `/portal/index` e `/indicators` continuam na API. A
  saída depois de um release de transição segue a ADR-0046, D9.

### Medição em 05/12/2026 (Chromium 1.64.1, 1.440 px)

Comparação entre o 3011 (código atual) e o 3013 (este), sobre a mesma API e o mesmo
release (`a422cd33`, 12.234 KPIs, 5.200 tabelas, 204 temas).

| Página | Antes | Depois |
|---|---|---|
| `/` | HTML de 117 MB; DOM pronto em 24 s; heap de 218 MB | HTML de 102 KB; 0,38 s; 5 MB |
| `/sobre` | 118 MB; 21 s; 218 MB | 81 KB; 0,22 s; 12 MB |
| `/estatisticas/painel` | 9,7 MB; 126.751 nós; heap de 80 MB; 1,3 s de tarefas | 79 KB; 3.307 nós; 49 MB; 0,4 s |
| `/estatisticas` com o bloco aberto | — | 0,9 s; 13 MB |

As camadas trafegam com gzip: L0 de 5,4 KB, L1 de 262 KB e L2 de até 7,5 KB por tema.

## D5. Mudança no Design System que aguarda aprovação

Os tokens `--odbr-on-navy` (`#FFFFFF`) e `--odbr-on-navy-muted` (`#C5D4EB`) foram criados
para o texto sobre o fundo marinho, igual nos dois temas. Eles formalizam os valores que o
rodapé já usava como exceção.
- Estão em `apps/portal/src/styles/tokens.css` e no espelho do portal.
- `design-system/tokens/tokens.css` e `design-system/VERSION` **não** foram alterados.
  Isso depende da aprovação do mantenedor (guia do DS, seção 8).

## Revisão e implantação

- **Revisão:** http://localhost:3013, no contêiner `odb-revisao-landing-portal` (imagem
  `opendatabrasil/portal:landing-e1-20261205`).
  - Está na rede `odb-sidra-onda_default` e usa a API 8011.
  - Monta `data/logs/catalogo-camadas` só para leitura.
- **O 3011 não foi trocado:** a validação automática do ensaio-28 roda provas de navegador
  contra ele. A troca fica para depois da conclusão dessa prova, com nova geração das
  camadas se o release mudar:

  ```bash
  docker run --rm --network odb-sidra-onda_default --user 1000:1000 \
    -v "$PWD/infrastructure/scripts":/scripts:ro -v "$PWD/data/logs/catalogo-camadas":/out \
    -v "$PWD/data/logs/contador-linhas":/contador:ro <imagem odb> python /scripts/gerar_catalogo_camadas.py \
    --navegacao http://api:8000/api/v1/portal/navigation --destino /out \
    --contador /contador/contador-publico.json
  ```

- **Sem camadas do release vigente:** as páginas mostram "Não foi possível carregar o
  catálogo" com "Tentar de novo". Por isso, gerar as camadas faz parte do empacotamento de
  cada release.

## Como revalidar

- **Portal:** `npx tsc --noEmit && npx eslint . && npx vitest run` (213 testes), com
  `lib/markdown.test.ts` e `lib/catalogLayers.test.ts`.
- **Python:** `pytest tests/unit/cli/test_gerar_catalogo_camadas.py` (5 testes), mais Ruff
  e mypy.
- **Navegador:** a medição acima, refeita com o script de Playwright da revisão, mais
  capturas claro, escuro e 390 px, sem erros de console.

## Pendências

- Aceite visual do mantenedor (claro, escuro e celular).
- Commit e espelho por commit separado. Os arquivos do portal no público também têm
  alterações não commitadas de outra sessão (tabela dinâmica), e o commit deve separar as
  duas.
- Troca do 3011 depois do ensaio-28.
- Atualização dos testes Playwright `e2e/` que procuravam a busca na Início.
- Aprovação dos tokens da D5.
- Entrada da Linha do tempo para esta entrega quando for publicada.
