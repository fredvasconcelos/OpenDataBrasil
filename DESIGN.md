---
name: Open Data Brasil
description: Dados oficiais do Brasil, abertos, conferidos com a fonte e fáceis de consultar.
colors:
  civic-blue: "#1351B4"
  civic-blue-deep: "#0C3F94"
  navy-ink: "#071D41"
  deep-blue: "#0C326F"
  sky-blue: "#5992ED"
  sun-yellow: "#FFCD07"
  gold-yellow: "#F2B600"
  forest-green: "#168821"
  leaf-green: "#2DB34A"
  page-mist: "#F4F6F9"
  surface-white: "#FFFFFF"
  selected-tint: "#E8F0FC"
  body-slate: "#333E4F"
  muted-slate: "#555F6E"
  border-haze: "#DDE3EC"
  border-control: "#C5D0DE"
  focus-bronze: "#936F38"
  warning-ink: "#5C4300"
  warning-cream: "#FFF6D6"
  danger-red: "#B3261E"
typography:
  display:
    fontFamily: "Nunito, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "clamp(2.5rem, 1.5rem + 3.6vw, 4.75rem)"
    fontWeight: 900
    lineHeight: 1.05
    letterSpacing: "-1px"
  headline:
    fontFamily: "Nunito, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "2.6127rem"
    fontWeight: 900
    lineHeight: 1.1
    letterSpacing: "-0.8px"
  title:
    fontFamily: "Nunito, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "1.05rem"
    fontWeight: 800
    lineHeight: 1.2
  body:
    fontFamily: "Nunito, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "0.9585rem"
    fontWeight: 500
    lineHeight: 1.5
  label:
    fontFamily: "Nunito, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 800
    lineHeight: 1.3
  data:
    fontFamily: "Nunito, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 700
    fontFeature: "tnum"
rounded:
  xs: "4px"
  sm: "8px"
  md: "10px"
  lg: "16px"
  pill: "999px"
spacing:
  space-1: "4px"
  space-2: "8px"
  space-3: "12px"
  space-4: "16px"
  space-5: "20px"
  space-6: "24px"
  space-8: "32px"
  space-10: "40px"
components:
  button-primary:
    backgroundColor: "{colors.civic-blue}"
    textColor: "{colors.surface-white}"
    rounded: "{rounded.pill}"
    height: "40px"
    padding: "0 20px"
    typography: "{typography.label}"
  button-primary-hover:
    backgroundColor: "{colors.civic-blue-deep}"
    textColor: "{colors.surface-white}"
  button-secondary:
    backgroundColor: "{colors.surface-white}"
    textColor: "{colors.civic-blue}"
    rounded: "{rounded.pill}"
    height: "40px"
    padding: "0 14px"
  button-support:
    backgroundColor: "{colors.sun-yellow}"
    textColor: "{colors.navy-ink}"
    rounded: "{rounded.pill}"
  input-field:
    backgroundColor: "{colors.surface-white}"
    textColor: "{colors.navy-ink}"
    rounded: "{rounded.md}"
    height: "44px"
    padding: "0 12px"
  card:
    backgroundColor: "{colors.surface-white}"
    rounded: "{rounded.lg}"
    padding: "24px"
  chip-theme-selected:
    backgroundColor: "{colors.selected-tint}"
    textColor: "{colors.civic-blue}"
    rounded: "{rounded.pill}"
  notice-beta:
    backgroundColor: "{colors.warning-cream}"
    textColor: "{colors.warning-ink}"
    padding: "9px 24px"
---

<!-- Gerado com o Impeccable `document` (modo scan) em 06/12/2026 a partir do Design System ODBr
     2.25.0, atualizado para o 2.26.0 em 13/12/2026 (painel das contas) e para o 2.27.0 no mesmo dia (pesquisa de origem nas Estatísticas) e para o 2.27.1 (cores, ordem e respiro dos temas). É um retrato DERIVADO para agentes de design: a fonte única continua sendo
     apps/portal/src/styles/tokens.css (valores) e design-system/docs/DESIGN-SYSTEM.md (regras).
     Em caso de conflito, vale o Design System; regenere este arquivo a cada versão nova do DS.
     Os títulos das seções seguem o formato DESIGN.md (lidos por ferramentas); o texto é em pt-BR.
     Os valores do frontmatter são os do tema claro; o tema escuro troca os mesmos tokens. -->

# Design System: Open Data Brasil

## Overview

**Creative North Star: "O Instrumento Público"**

O Open Data Brasil é uma ferramenta cívica: precisa, confiável e de todos. A interface é neutra
e some na tarefa (azul-marinho, cinzas frios, superfícies planas), para que a cor forte apareça
onde importa, nos dados: no mapa, na série e no destaque de um número. Cada número carrega a
sua procedência (unidade, período, fonte e versão). O design nunca troca a integridade do dado
por efeito visual.

O tom é **claro e acolhedor** para quem não é técnico: linguagem simples, títulos que dizem o
que a página faz e respiro generoso nas páginas de leitura. Ao mesmo tempo, é **preciso e denso
quando precisa ser**: os painéis de análise usam uma escala compacta, números tabulares e
controles próximos, porque ali a pessoa trabalha. A identidade é **brasileira e cívica**: a faixa
azul, amarela e verde no topo assina o portal, sem imitar a marca do gov.br. O projeto é
independente.

Uma renovação visual aplicada de uma só vez foi rejeitada pelo mantenedor em 28/11/2026. A
evolução do sistema é incremental e passa pela revisão dele.

**Key Characteristics:**
- Uma família tipográfica (Nunito, pesos de 500 a 900), com hierarquia feita por peso e tamanho.
- Superfícies planas com borda fina. Sombra só no que flutua (menus e tooltip).
- Cor de marca contida: azul para ação e seleção, amarelo para apoio e destaque, verde para
  sucesso e realce de dados.
- Dois temas com a mesma marcação: claro e escuro trocam só os tokens.
- Duas densidades: páginas de leitura em 16 px e painéis em escala compacta.

## Colors

Paleta institucional fria, ancorada no azul cívico e no marinho, com o amarelo e o verde da
bandeira usados como acento, nunca como fundo de leitura.

### Primary
- **Azul Cívico** (civic-blue): botão principal, links, item ativo, barra do indicador e a
  sequência do mapa. É a cor da ação.
- **Azul Cívico Profundo** (civic-blue-deep): ponteiro sobre o botão principal.

### Secondary
- **Amarelo Sol** (sun-yellow): botão "Apoie", selo "Versão beta" e destaques sobre o marinho.
  Nunca como texto sobre branco (contraste de 1,9:1).
- **Amarelo Ouro** (gold-yellow): a letra "D" do logotipo e o território selecionado no mapa.

### Tertiary
- **Verde Floresta** (forest-green): sucesso, a letra "Br" do logotipo e o realce no gráfico.
- **Verde Folha** (leaf-green): acentos sobre o marinho (faixa da marca, barras dos cartões da
  Início).

### Neutral
- **Tinta Marinho** (navy-ink): títulos e rótulos; também o fundo do rodapé, igual nos dois
  temas, e o fundo da página no tema escuro. As faixas da Início seguem o tema (06/12/2026).
- **Azul Profundo** (deep-blue): cabeçalho no tema escuro e cartões sobre o marinho.
- **Azul Céu** (sky-blue): ação principal no tema escuro e acentos sobre o marinho.
- **Névoa** (page-mist): fundo da página no tema claro.
- **Branco Superfície** (surface-white): cartões, menus, tooltip e mapa.
- **Tom de Seleção** (selected-tint): item selecionado e etiqueta de tema ativa.
- **Ardósia** (body-slate): texto corrido e números.
- **Ardósia Suave** (muted-slate): texto de apoio, eixos e legendas.
- **Borda Névoa** (border-haze), **Borda de Controle** (border-control): cartões e controles.
- **Bronze do Foco** (focus-bronze): anel de foco tracejado no tema claro (no escuro, o foco é
  amarelo).
- **Aviso** (warning-ink sobre warning-cream) e **Perigo** (danger-red): avisos do portal e
  erros.

### Dados
O mapa usa uma sequência de 7 tons de azul por quantis (`--odbr-seq-1` a `--odbr-seq-7`),
cinza para "sem dado" e hachura para valores suprimidos; zero verdadeiro tem cor própria. As
séries usam até 10 cores categóricas (`--odbr-series-1` a `--odbr-series-10`). Os valores ficam
em `tokens.css`.

### Named Rules
**A Regra da Cor nos Dados.** A interface é neutra; a cor forte pertence aos dados. Um elemento
de interface só usa azul, amarelo ou verde quando indica ação, estado ou marca.

**A Regra do Token.** Componentes nunca usam hexadecimal: sempre `var(--odbr-…)`. Cor nova
entra primeiro no Design System.

## Typography

**Display Font:** Nunito (com system-ui, Segoe UI, Roboto)
**Body Font:** Nunito
**Label/Mono Font:** Nunito para rótulos; monoespaçada só para códigos e identificadores de
release.

**Character:** uma única família arredondada e legível, que soa acolhedora para o cidadão e
firme nos títulos em peso 900.

### Hierarchy
- **Display** (900, clamp de 2,5 a 4,75 rem, 1,05): só no título de abertura da Início.
- **Headline** (900, 2,61 rem, 1,1): o h1 das páginas de conteúdo, com até 60ch de abertura
  logo abaixo.
- **Title** (800, 1,05 rem, 1,2): títulos de cartão e de bloco do painel.
- **Body** (500, cerca de 0,96 rem, 1,5): texto corrido. Linhas de leitura até 60ch (cerca de
  75 caracteres na Nunito).
- **Label** (800, 0,875 rem): rótulos, abas, botões e filtros, sempre em caixa normal.
- **Data** (700, algarismos tabulares): números em tabelas, eixos, tooltip e funil.

### Named Rules
**A Regra da Caixa Normal.** Rótulos e sobrelinhas em caixa normal, sem espaçamento extra entre
letras (DS 2.25.0). Siglas oficiais (IBGE, SIDRA) mantêm a grafia da fonte.

**A Regra do Número Brasileiro.** Números em formato pt-BR (12.345,6) com `tabular-nums`. A
abreviação (mil, mi, bi) é só visual e vem sempre com a unidade (ADR-0047).

## Layout

- **Páginas de conteúdo** (Estatísticas, Sobre, Apoie, Roadmap, Linha do tempo, Colaboradores,
  ficha do favorecido): contêiner centrado de 1.360 px mais a margem lateral de 20 a 48 px,
  com títulos e texto alinhados à esquerda.
- **Larguras fixas:**
  - Métricas usa 1.600 px, com mapa e três rankings.
  - A Início usa uma medida editorial de 1.140 px, com faixas de fundo de ponta a ponta.
  - As larguras de contêiner ficam em px.
- **Painéis de análise:** tela cheia, barra lateral de 260 px à esquerda e "filtros só na
  barra lateral". Cada exportação fica junto do que exporta.
  - Abaixo de 900 px: uma coluna, com filtros em painéis inferiores e mapa, série e tabela em
    abas.
  - A partir de 1.600 px: tela cheia sem rolagem.
  - Painel das contas (DS 2.26): o caminho numerado 1 Onde chegou (mapa, coluna inteira) →
    2 Em que área → 3 Quem recebeu, com a evolução mensal sob as colunas 2 e 3. A página
    tem a mesma altura do painel anterior.
- **Densidade:** a fonte base é 16 px nas páginas. Nos painéis, cai para 15 px a partir de
  1.280 px e para 13 px a partir de 1.600 px.
- **Ritmo:** espaços na base 4 (4, 8, 12, 16, 20, 24, 32 e 40 px). Seções da Início com
  respiro de 64 a 96 px.

### Named Rules
**A Regra da Medida Única.** Toda página de conteúdo usa o mesmo contêiner, para a página ter a
mesma disposição em 1.440 e em 3.440 px.

## Elevation & Depth

O sistema é plano. A profundidade vem do contraste entre a página e a superfície e da borda
fina, não de sombra. A sombra existe só no que flutua sobre o conteúdo: `shadow-1` em menus
suspensos e `shadow-2` no tooltip do mapa e da série.

### Named Rules
**A Regra do Plano.** Cartões e blocos ficam planos, só com borda. Sombra só em elemento
flutuante (menu, tooltip, diálogo).

## Shapes

Cantos suaves e consistentes por hierarquia:
- 4 px (xs) em legendas;
- 8 px (sm) em itens de menu;
- 10 px (md) em campos e na legenda do mapa;
- 16 px (lg) em cartões e no tooltip;
- pílula em botões e etiquetas.

A **faixa da marca** é uma linha de 4 px no topo do portal e do tooltip, em azul, amarelo e
verde na proporção 2 : 1 : 1.

## Components

### Buttons
Firmes e amigáveis: pílula, peso forte e estado de clique visível.
- **Shape:** pílula.
- **Primary:** azul cívico com texto branco, 40 px de altura (44 px em ações de toque).
- **Hover / Focus:** azul cívico profundo no ponteiro e tom pressionado no clique (transição de
  120 ms). Foco com anel tracejado de 4 px (bronze no claro, amarelo no escuro).
- **Secondary:** superfície branca, texto azul e borda de controle; a borda fica azul no
  ponteiro.
- **Apoie:** amarelo sol com texto marinho, só para o apoio ao projeto.

### Chips
- **Style:** etiquetas de tema em pílula, com ícone, nome e contagem.
- **State:** selecionada com o tom de seleção e texto azul. Na seção Estatísticas, as etiquetas
  são só dos 20 temas principais, nunca de subtemas (ADR-0050).

### Cards / Containers
- **Corner Style:** 16 px.
- **Background:** superfície branca sobre a névoa da página.
- **Shadow Strategy:** nenhuma (A Regra do Plano).
- **Border:** 1 px na borda névoa.
- **Internal Padding:** 24 px.
- Cartão só para o que se clica ou se compara; o resto é lista ou seção.

### Inputs / Fields
- **Style:** 44 px de altura, borda forte, 10 px de canto, texto 700.
- **Focus:** anel de foco tracejado; no ponteiro, a borda fica azul.
- **Error / Disabled:** fundo sutil e texto desabilitado; erros em vermelho com fundo de
  perigo.

### Navigation
- **Cabeçalho:** 64 px mais a faixa da marca. Logotipo ODBr com "Open Data Brasil", abas de
  texto com sublinhado azul no item atual, o botão "Apoie" em amarelo, e idioma e tema à
  direita.
- **Aviso de versão beta:** logo abaixo do cabeçalho.
- **Rodapé:** faixa marinha com os links do projeto. No celular, uma gaveta.

### Mapa coroplético (componente-assinatura)
- Sete classes de azul por quantis, contorno branco entre territórios e o território
  selecionado em amarelo ouro.
- Legenda sempre com a unidade.
- O tooltip leva a faixa da marca, o total e as notas da fonte no rodapé.

## Do's and Don'ts

### Do:
- **Do** usar os tokens `--odbr-*` para toda cor, espaço, raio e movimento.
- **Do** mostrar unidade, período, fonte e versão junto de todo número.
- **Do** manter os rótulos em caixa normal e as linhas de leitura até 60ch.
- **Do** respeitar `prefers-reduced-motion` e o contraste AA nos dois temas.
- **Do** usar movimento só para explicar mudança de estado ou num único momento autoral (o
  fluxo de dados da Início).

### Don't:
- **Don't** reproduzir a marca do gov.br nem usar as marcas das instituições como se fossem
  parceria.
- **Don't** usar o amarelo como texto sobre branco.
- **Don't** usar número de exemplo: todo número vem da API ou da casca do catálogo do release.
- **Don't** pôr sombra em cartão nem gradiente decorativo no fundo.
- **Don't** usar etiquetas de subtema na seção Estatísticas.
- **Don't** aplicar uma renovação visual inteira de uma vez: as mudanças vão por fases, com a
  revisão do mantenedor.
