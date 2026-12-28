# ADR-0056 — Percentual oficial do SIDRA unido ao KPI da variável básica

- Data: 13/12/2026.
- Estado: pedida pelo mantenedor em 13/12 ("validar o cálculo do % contra os valores
  oficiais e, uma vez confirmado, associar os % ao indicador do total"); prova feita e
  aplicada numa candidata local. Atende à D-4 do plano de merge (ADR própria antes do
  código do % calculado). **Aceita em 13/12/2026**: o mantenedor aprovou o release local
  `0c475f08-a72e-48d9-87cb-97664f97d61f` (mesmas versões Delta da 024d, com os % unidos),
  conferido no portal de teste. Sem ativação, beta ou push.

## Contexto

O SIDRA publica 7.168 variáveis derivadas, todas do tipo "percentual do total geral".
Em todas, o Id é o da básica + 1.000.000, o nome começa pelo nome da básica e a básica tem
`AdmitePercentual = true`. Só 262 básicas admitem % sem derivada publicada.

A captura da D-5 trouxe 2.377 dessas derivadas para a revisão 024d como KPIs próprios
(ex.: `sidra_t920_v1002095`), ao lado da básica, que não oferecia %. Isso duplica a
navegação e exige baixar uma variável que o portal já calcula nos KPIs curados.

## Prova (Gold 024d, `indicator_observation` versão 0)

- **Denominador.** Para cada par, o % calculado é a célula da básica dividida pela célula
  com todas as classificações na mesma categoria-base, na mesma unidade territorial e no
  mesmo período. O resultado é arredondado a 5 casas, a precisão de armazenamento da
  derivada, e comparado.
- **Resultado com a categoria Total da Gold.** De 56.244.410 células, 56.241.367 são
  exatamente iguais e 56.241.369 iguais até uma unidade da 5ª casa. A hipótese de
  denominador "Total Brasil" acerta só 24,8 milhões e foi descartada.
- **Categoria-base.** O IBGE usa a primeira categoria do descritor, não a categoria
  chamada "Total". Nas tabelas da PNSB e da MUNIC elas diferem: por exemplo, na 1024
  "Total geral de municípios" (5.564) fica acima de "Total" (3.069, só os municípios com
  serviço), e na 2718 a base é "Total de empresas ativas", numa classificação sem Total.
  Refeita com a primeira categoria, a conferência dos 119 KPIs com falha ou sem Total
  deu 110 iguais, 7 sem célula-base e 2 divergentes.
- **Estados.** Onde o estado difere, o cálculo coincide com a fonte. São 33 mil
  células em que o IBGE grava 0 por arredondamento (o portal mostra 0,00) e 132 mil em
  que o próprio Total é `..` (sem denominador, sem %).
- **Ponta a ponta.** Pela API, 250 KPIs (todos os de categoria-base própria e o resto
  sorteado) em Brasil e em São Paulo: 6.363 valores de `share_pct` iguais ao % oficial com
  2 casas, nenhum diferente e nenhum faltando.

Evidências no ops, em `data/logs/percentuais-oficiais-20261213/`: scripts, resultados,
`SHA256SUMS` e o arquivo de decisões.

## Decisão

1. O % oficial é unido à básica quando a igualdade foi provada em todas as células e a
   união não perde nenhum valor publicado. A básica passa a ter `category_shares = true`.
   Em cada dimensão, a base é `published_total` quando a primeira categoria do descritor
   é o Total da Gold. Quando não é, a base é `published_group`, com
   `share_base_category` igual a essa primeira categoria.
2. O KPI separado do % sai da configuração do portal e do panorama. Os dados continuam na
   Gold, versionados, e nada é apagado. Esses KPIs só existiram em candidatas locais, e a
   beta nunca os publicou.
3. **Ficam separados**, com o motivo registrado por KPI:
   - o % existe num recorte em que a básica não foi capturada (ex.: % em UF e básica só no
     Brasil): 201 KPIs;
   - não há básica publicada: 46;
   - a classificação não tem Total publicado e o validador recusa o %: 31;
   - falta a célula-base de Total em parte das células de %: 7 + 27;
   - o % diverge do cálculo (2359 e 2368, PNSB de resposta múltipla): 2.
4. **Semântica nos cruzamentos.** O SIDRA dá o % de cada célula sobre o total geral. O
   portal, ao detalhar uma dimensão, dá o % sobre o Total, igual ao SIDRA. Ao cruzar
   duas, o portal dá o % sobre o nó pai (a idade dentro de cada sexo, por exemplo), como
   já faz nos KPIs curados. O tooltip mostra a base usada. Um % de cruzamento sobre o
   total geral fica fora desta ADR.
5. A regra vale só para derivadas "percentual do total geral" com par provado. Taxas,
   índices, médias e percentuais básicos continuam com o seu tipo original.

## Implementação

- `infrastructure/scripts/unir_percentuais_oficiais.py` aplica o arquivo de decisões
  (`percentuais-oficiais/1`) às configurações geradas.
  - Interrompe se algum KPI de % não tiver decisão, se uma decisão não tiver par na
    configuração, se as dimensões diferirem da básica ou se faltar o Total.
  - Valida o resultado com `PortalConfig`, nunca sobrescreve uma saída e registra os
    hashes das entradas e das saídas.
- Testes em `tests/unit/cli/test_unir_percentuais_oficiais.py`.

## Consequências

- Na candidata 024d, 2.063 KPIs de % saem da navegação: de 20.310 para 18.247 KPIs. As
  básicas correspondentes passam a mostrar o % em cada detalhe.
- Os 201 KPIs com % em UF e básica só no Brasil podem ser unidos depois de recapturar a
  básica nesses níveis. Isso é uma nova ingestão e depende de pedido expresso, porque as
  ingestões estão pausadas.
- Captura futura: para tabelas cujas básicas tenham par provado e todos os níveis, a
  derivada não precisa ser baixada. Basta a básica completa nos níveis e recortes.
