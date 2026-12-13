# Product

<!-- impeccable:product-schema 1 -->

<!-- Registro de produto para agentes de design (Impeccable `init`, 06/12/2026). Os títulos
     seguem o formato que a ferramenta lê; o conteúdo é em pt-BR. Fatos confirmados pelo
     mantenedor em 06/12/2026 ou tirados do Prompt Mestre (CLAUDE.md) e das ADRs. A identidade
     visual não fica aqui: está no Design System (design-system/) e, derivada dele, em DESIGN.md. -->

## Platform

web

## Users

- **Público prioritário (decisão do mantenedor, 06/12/2026): cidadãos e estudantes.** Pessoas
  sem formação técnica que querem um número confiável sobre o seu município, o seu estado ou
  o Brasil, entender o que ele significa e de onde veio. Quando houver conflito de design,
  otimizar para elas: linguagem simples e caminho curto até o número.
- **Também atendidos, sem perder o público prioritário:**
  - jornalistas e pesquisadores, que precisam achar rápido, conferir a fonte e a versão e
    exportar para citar;
  - gestores públicos, que comparam o próprio território com outros e acompanham séries;
  - analistas e desenvolvedores, que usam filtros, tabela dinâmica, exportações (CSV, XLSX,
    Parquet, JSON) e, no futuro, a API pública.
- O uso principal não exige login nem cadastro.

## Product Purpose

O Open Data Brasil reúne, preserva, trata, cataloga e disponibiliza dados oficiais públicos do
Brasil numa interface única. A pessoa escolhe um indicador, vê no mapa, acompanha no tempo,
confere na tabela e baixa os dados, sempre com a fonte e a versão de onde o número veio.

Sucesso é a pessoa chegar a um número correto, entender o que ele mede e conseguir provar de
onde ele veio, sem precisar conhecer o sistema de cada instituição.

## Positioning

Os quatro diferenciais, confirmados pelo mantenedor, guiam o design:
1. **Número conferido e versionado.** Cada valor publicado é conferido com o valor oficial da
   fonte e mostra o release (versão identificada e imutável) de onde veio.
2. **Várias fontes num só lugar.** IBGE (SIDRA), Ministério da Saúde (DATASUS), Ministério da
   Justiça e Segurança Pública, Controladoria-Geral da União e Tesouro Nacional, entre outras,
   com a mesma navegação, o mesmo mapa, a mesma série e a mesma tabela.
3. **Gratuito, independente e aberto.** Sem cadastro, sem anúncio, sem venda de dados, com
   código aberto e mantido por doações.
4. **Dado preservado como veio.** O arquivo original é guardado com impressão digital
   (SHA-256), as classificações da fonte são mantidas e nada é inventado: ausência não vira
   zero e território não é completado.

## Operating Context

- **Duas seções de dados:** Estatísticas oficiais (indicadores por tema, território e período)
  e Contas públicas (transferências federais a estados e municípios).
- **Navegação das Estatísticas:** 20 temas principais com subtemas (ADR-0050), busca, painel
  de análise com mapa coroplético, série temporal, tabela dinâmica e exportação.
- **Páginas do projeto:** Início, Sobre os dados, Métricas de acesso, Apoie, Roadmap, Linha do
  tempo e Colaboradores.
- **Situação atual:** versão beta, com aviso de que alguns indicadores e funções ainda não
  estão disponíveis.
- **Contexto de uso:** do celular em rede móvel ao monitor largo (1.440 a 3.440 px). Os
  painéis de análise são usados em tela cheia.

## Capabilities and Constraints

- **Arquitetura (Fábrica e Vitrine, ADR-0025).** A Fábrica processa os dados localmente. A
  Vitrine, servidor público, só serve releases aprovados e nunca transforma dados. O portal
  lê os dados pela API e nunca acessa a Bronze, a Silver nem SQL livre.
- **Stack:** Next.js com React e TypeScript, CSS global com tokens `--odbr-*`, d3 para mapas e
  gráficos, Font Awesome Free e textos em `messages/` (next-intl).
- **Idioma:** pt-BR. A arquitetura está preparada para inglês e espanhol, sem textos fixos nos
  componentes.
- **Custo:** orçamento R$ 0, software livre, sem dependência proprietária nem custo novo sem
  aprovação do mantenedor.
- **Regras estatísticas que o design não pode contrariar:**
  - todo número mostra unidade, período e fonte;
  - não somar o que não é somável;
  - não converter ausência em zero;
  - não inventar observações;
  - a exportação mantém o valor integral (a abreviação é só visual, ADR-0047).
- **Em aberto:** a API pública ainda não está publicada, as contas de doação ainda estão sendo
  criadas e a coleta de métricas de acesso só existe na beta pública.

## Brand Commitments

- Nome: **Open Data Brasil**, logotipo "ODBr" (O azul, D amarelo, Br verde).
- Identidade visual definida no Design System ODBr (`design-system/`, versão 2.27.0). Ela é
  mantida por padrão: uma renovação visual aplicada de uma só vez foi rejeitada pelo
  mantenedor em 28/11/2026. Mudanças vão por fases e passam pela revisão do mantenedor.
- Não reproduzir a marca do gov.br. O projeto é independente e não oficial; as marcas das
  instituições só indicam a origem dos dados.
- Voz: português claro e direto, frases curtas, sem jargão técnico na interface pública e sem
  exagero de marketing.

## Evidence on Hand

- **Dados reais publicados por release:** milhares de indicadores e tabelas da fonte, além de
  um contador de linhas processadas (ADR-0048). Os números vêm sempre da API ou da casca do
  catálogo; o design nunca usa número de exemplo.
- **Documentação pública:**
  - ADRs em `docs/adr/`;
  - `ROADMAP.md`, `DEVLOG.md` (Linha do tempo) e `COLABORADORES.md`.
- **Não existem e não devem ser inventados:**
  - depoimentos, parcerias oficiais, selos ou prêmios;
  - contagens de usuários fora da coleta real de métricas;
  - formas de doação ainda não abertas.

## Product Principles

1. **Dados em primeiro lugar:** a interface é neutra e a cor forte fica nos dados.
2. **Fonte sempre visível:** todo número leva unidade, período, fonte e versão.
3. **Integridade antes da aparência:** nada de simplificar um dado a ponto de mudar o sentido
   dele.
4. **Caminho curto para quem não é técnico,** sem esconder a profundidade de quem precisa dela.
5. **Transparência do processo:** decisões registradas em ADRs públicas e original preservado.

## Accessibility & Inclusion

- WCAG 2.1 AA: contraste, navegação por teclado em tudo, foco visível (tracejado de 4 px),
  rótulos e textos alternativos, nada comunicado só por cor.
- `prefers-reduced-motion` respeitado. Temas claro e escuro com a mesma marcação.
- Layout responsivo do celular ao monitor largo. Alvos de toque de 44 px.
- Números com algarismos tabulares e formato brasileiro (12.345,6).
