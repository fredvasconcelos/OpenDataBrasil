# Crítica de UX do portal com o Impeccable (06/12/2026)

Documento de trabalho da renovação do portal por fases (DS 2.25.0). Ele registra o resultado do
comando `critique` do Impeccable 4.13.1, feito sobre a revisão local, localhost:3013, release
a422cd33.

## Método

- **Avaliação A (revisão de design)** em dois subagentes isolados, que não viram o detector:
  - **A1:** Início, Estatísticas, Sobre, Apoie, Roadmap, Linha do tempo, Colaboradores e
    Métricas;
  - **A2:** painéis de Estatísticas e de Contas.
- **Avaliação B (evidência mecânica):** o `impeccable detect` sobre o código e as 8 páginas
  em 1440 e 390 px. Rodou no contexto principal antes da A, mas isolado dela.
- **Painel de Contas:** fica fora do ar na pilha de revisão (503 `release_unavailable`). Foi
  inspecionado na pilha principal (porta 3000, versão anterior ao DS 2.25). Os achados de
  Contas sem arquivo e linha precisam ser confirmados.
- **Não houve:**
  - overlay do detector no navegador;
  - registro (snapshot) da crítica.

  Este documento faz o papel de arquivo.

## Notas (heurísticas de Nielsen, 0–4)

| Superfície | Nota | Faixa |
|---|---|---|
| Páginas de conteúdo e Início (consolidado) | 21/40 | Aceitável |
| Início (modo Persuade, H7 e H10 n/a) | 19/32 | Aceitável |
| Catálogo de Estatísticas | 22/40 | Aceitável |
| Painel de Estatísticas | 25/40 | Aceitável |
| Painel de Contas | 28/40 | Bom |

## Detector (Avaliação B)

- **Varredura por URL:** 105 achados antes das correções da fase 1 e 63 depois. Os que
  restam:
  - texto pequeno: 17, na Início (ilustrações e notas) e no `.contas-hint` da Sobre;
  - contraste: 16, todos a letra "D" do logotipo, um falso positivo (logotipo é exceção na
    WCAG);
  - ícone em quadradinho acima do título: 12, em Estatísticas e Apoie;
  - linha longa: 7;
  - barra lateral em caixa arredondada: 6;
  - nível de título pulado: 2;
  - faixa rolando sozinha: 2;
  - selo acima do título da abertura: 1.
- **Varredura do código:** 5 avisos. Quatro são a barra de "linha selecionada" das tabelas,
  que é o indicador de item ativo do DS e fica. O quinto é a borda grossa no topo dos
  cartões do fluxo da Início.
- **A revisão e o detector concordam** em:
  - a faixa de instituições rolando sozinha (A1-F23);
  - o título pulado em Estatísticas (A1-F26);
  - as linhas longas.
- **O detector não pega o que é semântico:**
  - o fator 1.000 da legenda;
  - o jargão;
  - o interruptor desligado igual ao ligado no escuro;
  - a etiqueta selecionada ilegível sob o ponteiro.

## Achados da Avaliação A1 (páginas de conteúdo e Início)

| ID | P | H | Onde | O que está errado | Correção |
|---|---|---|---|---|---|
| A1-F1 | P1 | H8/H1 | Início | A oferta (título e "Explorar os dados") só aparece depois de cerca de 2,6 telas, por causa do topo de 100svh mais o carregamento de 160svh | Abertura na primeira tela; contador como faixa compacta |
| A1-F2 | P1 | H1 | Início | A barra "Preparando os dados oficiais…" mede a rolagem, não um processo | Remover, ou trocar pelo fluxo real de números |
| A1-F3 | P1 | H8 | Topo da Início | Métrica de vaidade com globo genérico; o estado vazio parece página quebrada | Dar o topo à oferta e a um dado oficial com fonte; visualizações em faixa secundária; esconder sem coleta |
| A1-F4 | P1 | H4 | Etiquetas de tema | Etiqueta selecionada ilegível sob o ponteiro: `button:hover` vence `.theme-chip[aria-pressed]` (cerca de 1,1:1) | Regras de hover e active para a etiqueta selecionada |
| A1-F5 | P1 | H1 | Estatísticas no celular | "Ver indicadores" abre o catálogo fora da tela, sem retorno visível | Rolar até `#indicadores-do-bloco` e focar o H2 |
| A1-F6 | P1 | H3/H7 | Estatísticas | Bloco, tema, busca e ficha não ficam na URL; o Voltar sai do site | Parâmetros na URL (pushState e replaceState) |
| A1-F7 | P1 | H2/H6/H9 | Busca | "desemprego", "Paraíba" e "Campina Grande" não encontram nada | Sinônimos; estado vazio com sugestões e explicação do território |
| A1-F8 | P2 | H5/H9 | Busca dentro de um tema | O filtro silencioso esconde resultados | "Nenhum em X · N em todos [Buscar em todos]" |
| A1-F9 | P2 | H1 | Etiquetas | As contagens não acompanham a busca | Contagem filtrada ou etiqueta esmaecida com zero |
| A1-F10 | P2 | H4 | Navegação | Um destino com três nomes; faltam títulos de aba em /estatisticas e /sobre | Um nome só; generateMetadata |
| A1-F11 | P2 | H4/H6 | Sobre × Início | 20 temas principais × 210 temas; grafias diferentes | A Sobre com a hierarquia dos macrotemas |
| A1-F12 | P2 | H8/H10 | Sobre | 25 mil px sem índice; cerca de 210 etiquetas; sanfonas sem títulos | Índice ancorado, seletor de macrotema, h3 nas sanfonas |
| A1-F13 | P2 | H2 | Ficha do indicador | Licença como identificador, UUID inteiro, notas internas ("Candidata nativa isolada") | Licença com nome humano, ID curto com copiar, notas reescritas |
| A1-F14 | P2 | H2 | "Como funciona" | Jargão técnico (Bronze/Silver/Gold, DuckDB, FastAPI) para cidadãos | Verbos do usuário; termos técnicos para a Sobre ou uma parte "Para desenvolvedores" |
| A1-F15 | P2 | H8 | Início | Doação pedida 4 vezes, e ela ainda não é possível | "Em breve"; pedir uma vez, depois da prova de valor |
| A1-F16 | P1 | H9 | Apoie | "Como doar" vazio e cartões sem ação (CONTACT_URL vazio no local) | Sempre uma alternativa (issue no GitHub, copiar link) |
| A1-F17 | P2 | H1/H4 | Cartão do bloco aberto | A seleção usa o anel do foco | Borda ou barra de indicador e "Você está aqui" |
| A1-F18 | P2 | H4 | Foco | Dois estilos de foco; o DS §3 ainda diz foco azul | Unificar e atualizar o DS |
| A1-F19 | P2 | H8 | Estatísticas aberto | Cartões acima do catálogo; H2 menor que H3; "Temas" colado na dica | Compactar os cartões; corrigir a hierarquia; 16 px |
| A1-F20 | P2 | H6/H8 | Etiquetas no celular | 21 etiquetas ocupam cerca de 1.100 px | Rolagem horizontal ou seletor |
| A1-F21 | P2 | H8 | Subtema | O título da tabela pesa mais que o link do indicador | O indicador como principal; a tabela como legenda |
| A1-F22 | P3 | H4 | Etiquetas | Sem separador de milhar (12234) | toLocaleString pt-BR |
| A1-F23 | P2 | a11y | Início | Faixa de instituições sem pausa (WCAG 2.2.2) | Pausar no hover e no foco, botão, ou grade fixa |
| A1-F24 | P3 | a11y | Globo | Decorativo anunciado como imagem | aria-hidden |
| A1-F25 | P3 | H4 | Cinco passos | Ilustrações parecem controles; mapa cortado; nome do arquivo quebra | Ligar ao passo real; viewBox; largura |
| A1-F26 | P3 | a11y | Cartões dos blocos | H1 seguido de H3 | H2 |
| A1-F27 | P3 | H8 | Sobre | "0 em preparação" em destaque | Esconder quando zero |
| A1-F28 | P3 | H10 | Roadmap e Linha do tempo | Item já feito listado como futuro; 7 mil px sem índice | Atualizar; âncoras por ano |
| A1-F29 | P3 | H2 | Fluxo da Início | "7,1 bi" inclui reprocessamentos, explicado só na nota pequena | Ressalva no rótulo |
| A1-F30 | P3 | H8 | Cabeçalho | Métricas no menu principal; Roadmap e Colaboradores só no rodapé | Rever a prioridade |
| A1-F31 | P3 | H8 | Início no escuro | Seções iniciais fundidas num marinho contínuo | Alternar os fundos |
| A1-F32 | P3 | H7 | Catálogo e Sobre | Sem os atalhos "/" e Esc que Contas já tem | Reutilizar |

## Achados da Avaliação A2 (painéis)

`[A]` é acabamento, aplicável já. `[C]` é mudança de disposição, que vai para o canvas.

| ID | P | H | Onde | O que está errado | Correção |
|---|---|---|---|---|---|
| A2-F1 | P1 | H5/H2 | Painel sem ?kpi | O indicador padrão é o primeiro do catálogo (abate de animais, 1989–1996) | Indicador de destaque configurável [A] |
| A2-F2 | P1 | H1/H4 | Interruptores no escuro | Desligado com a cor do ligado (`border-strong` = `primary`) | Token neutro para o desligado [A] |
| A2-F3 | P1 | H8/H2 | Série com um período (61% dos indicadores) | Pontos empilhados; a nota sai do cartão | Estado vazio explicativo [A]; barras ordenadas [C] |
| A2-F4 | P1 | H2/H5 | Legenda e tooltip em "Mil pessoas" | "Até 2 mil" se lê como 2 mil, quando são 2 milhões (fator 1.000) | Aplicar a ADR-0047 [A] |
| A2-F5 | P1 | H2 | "Limitações" | Jargão interno; "1 unidades" | Texto público; notas internas fora do release [A] |
| A2-F6 | P1 | H6/H2 | H1 do painel | Dezenas de "População residente" iguais | Subtítulo com a tabela ou o subtema [A] |
| A2-F7 | P2 | H4/H1 | "Período por" | Segmentado com uma opção só | Texto simples ou ocultar [A] |
| A2-F8 | P2 | H8 | Legenda da série | Categorias cortadas sem "+N" | Até 2 linhas e "+N · veja a tabela" [A] |
| A2-F9 | P2 | H8 | Eixo Y | `.nice()` e `ticks(5)` desalinhados | `.nice(5)` [A] |
| A2-F10 | P2 | H8/H4 | Linha "Fonte:" de 900 a 1599 px | Espremida em 170 px pela regra `.meta` | Limitar a regra [A] |
| A2-F11 | P2 | H2 | Licença | Identificador cru | Rótulo humano com link [A] |
| A2-F12 | P2 | H3 | Botão i da tabela | Não fecha com Esc nem com clique fora; cobre o cabeçalho | Corrigir [A] |
| A2-F13 | P2 | H2/H6 | Tooltip com categoria ordinal | Ordem por valor em zigue-zague; cores repetidas | Ordem oficial; sem cor acima de 10 [A] |
| A2-F14 | P2 | H5/H2 | Dica do mapa | Promete Município onde não há | Montar a partir de map_levels [A] |
| A2-F15 | P3 | H8 | Rodapé do tooltip | Repete a unidade | Só quando houver nota [A] |
| A2-F16 | P2 | H8 | Tabela dinâmica | Coluna fixa sem separador; fundo da linha Total | Borda ou sombra; fundo [A] |
| A2-F17 | P2 | H8 | "Detalhar por" | A contagem quebra o rótulo | Contagem discreta [A] |
| A2-F18 | P1 | H6/H8 | "Trocar indicador" | 204 temas em lista plana | Macrotemas [C]; ordem alfabética e cabeçalho [A] |
| A2-F19 | P2 | H6 | Busca do catálogo | Nomes repetidos; grifo pesado | Meta-linha diferenciadora [A] |
| A2-F20 | P3 | H4 | Foco | Token × DS §3; tracejado ocre parece erro | Atualizar o DS [A] |
| A2-F21 | P2 | H8/H5 | Diálogo de exportação | Rótulo colado; caixas marcadas e desabilitadas; jargão | Rótulo acima; "(nível atual)"; texto simples [A] |
| A2-F22 | P3 | H8 | Véu dos diálogos | Escuro demais na exportação | Véu translúcido coerente [A] |
| A2-F23 | P2 | H1 | Toque no mapa no celular | O valor aparece fora da tela | Chip no mapa ou rolagem [A] |
| A2-F24 | P2 | H4 | Abas do celular no escuro | O ativo fica mais escuro que os inativos | bg-selected e indicador [A] |
| A2-F25 | P2 | H4 | Abas do celular | SVG/PNG do mapa visível nas abas Série e Tabela; H2 repetido | Só na aba Mapa [A] |
| A2-F26 | P2 | H8 | Legenda no celular | Cobre um terço do mapa | Faixa abaixo do mapa [A] |
| A2-F27 | P2 | H6 | Tabela no celular | Colunas cortadas sem pista de rolagem | Sombra e "role →" [A] |
| A2-F28 | P3 | H6 | Indicadores no celular | Não abre no tema atual; atalho "/" na tela de toque | Abrir o atual; esconder o atalho [A] |
| A2-F29 | P3 | H7 | Filtros no celular | "Ver resultado" no topo | Rodapé fixo [A] |
| A2-F30 | P2 | H8 | Amostras da legenda | Classes extremas abaixo de 3:1 | Borda de 1 px [A] |
| A2-F31 | P3 | H4 | Sidebar.tsx:164 | " (sem mapa)" fixo no código | Mover para messages [A] |
| A2-F32 | P3 | H1 | Série e tabela ao trocar | Só "Carregando…" | Esqueleto [A] |
| A2-F33 | P3 | H8 | Tabela com uma linha | Painel vazio | Dica de nível [A] |
| A2-F34 | P3 | H2 | Controles da tabela | "+ campo", "Trocar", "‹" | Rótulos claros [A] |
| A2-F35 | P1 | H7/H5 | Mapa e tabela | Sem busca de território pelo nome | "Buscar município" [C] |
| A2-F36 | P2 | H4 | Lateral de Contas | Ordem de "Limpar" e margem da busca diferentes das Estatísticas | Alinhar [A] |
| A2-F37 | P2 | H8 | Contas, lente A | "Indisponível" com o peso de um valor | Estado discreto [A] |
| A2-F38 | P2 | H2 | Contas, lentes B e C | "1651394 categorias" | Plural, milhar e substantivo certo [A] |
| A2-F39 | P2 | H5/H1 | Contas, lente A | Total × ranking diferem em R$ 4,4 bi, explicado só nas notas | Linha no pé da tabela [A] |
| A2-F40 | P2 | H8 | Contas, lente C | 6 colunas com centavos; rótulos pequenos; corte | Valor compacto com o exato; sombra [A] |
| A2-F41 | P3 | H4 | Contas, lente C | Sinal negativo inconsistente | "−R$" (U+2212) [A] |
| A2-F42 | P3 | H4 | Contas, lente A | "royalties" × "Royalties" | Uma grafia [A] |
| A2-F43 | P3 | H8 | Contas | Cartão esticado; título centralizado; rótulo repetido | Corrigir [A] |
| A2-F44 | P3 | H8 | Ranking de favorecidos | Maiúsculas sublinhadas | Sublinhar só no hover e no foco [A] |
| A2-F45 | P3 | H8 | Dica do mapa de Contas | Truncada | Quebrar ou encurtar [A] |
| A2-F46 | P2 | H4 | Contas no celular | Padrão diferente das Estatísticas | Painéis inferiores [C] |
| A2-F47 | P3 | H8 | Contas no celular | Total cortado | Quebra ou fonte menor [A] |

## Ideias para o canvas do painel (de A2)

1. Adaptar o painel à forma do dado: ranking e barras quando há um período, série quando há
   vários.
2. Um campo único "Território ou indicador", com a escada Brasil → UF → Município como trilha
   clicável.
3. Um cartão-resumo do território selecionado, com valor, unidade, posição, variação e
   "Copiar citação".
4. Entre 1.280 e 1.599 px, o arranjo de tela cheia com o mapa menor.
5. A linha de proveniência como selo do painel.

### Canvas e decisão (06/12/2026)

O canvas de propostas (artefato privado do mantenedor) mostrou a tela atual, as ideias 1 e 3
juntas, a 2, as ideias 4 e 5 juntas e uma versão para celular. O mantenedor aprovou começar
pelo que reforça a confiança no dado e mexe pouco na estrutura:

- **Feito: cartão-resumo do território** (`TerritorySummary`): valor na escala da ADR-0047 com
  o valor publicado, posição entre os territórios do mapa (empates dividem a posição) e
  participação na soma do mapa só quando a soma vale (indicador aditivo, medida em total, todos
  os valores válidos e não negativos; `lib/summary.ts`). "Copiar citação" leva o dado, a
  fonte, a tabela, a versão dos dados, a data de acesso e o link. A variação entre períodos
  ficou de fora.
- **Feito: selo de proveniência** na ficha do indicador: Fonte, Licença e Versão dos dados
  rotuladas, com "Copiar citação do indicador". Sem "conferido com a fonte": a API ainda não
  informa a data da conferência.
- **Pendentes:** ranking no lugar da série com um só período (1), campo único com trilha (2) e
  tela cheia entre 1.280 e 1.599 px (4).
