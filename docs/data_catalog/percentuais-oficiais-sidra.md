# Captura de percentuais oficiais do SIDRA

Implementação de 10/12/2026 das decisões D-5 (percentuais oficiais) e D-6
(Brasil, Grande Região e UF) do plano de expansão. Não autoriza cálculos novos.

O descritor oficial distingue variáveis `Básica` e `Derivada`. A seleção padrão
continua capturando as básicas. O contrato de cada remessa pode acrescentar
`official_percentages`, uma lista explícita de IDs publicados com tipo
`Derivada` e unidade `%`. IDs ausentes, repetidos, básicos ou com outra unidade
recusam a seleção. Coeficientes de variação e limites estatísticos conservam seu
tipo e tratamento próprios.

Por exemplo, a [tabela 9514 do IBGE](https://sidra.ibge.gov.br/tabela/9514)
publica `93` (População residente, Pessoas) e `1000093` (População residente —
percentual do total geral, %). A captura pede o ID original e preserva o valor
retornado pela fonte; não divide as categorias capturadas por uma soma local.
Calendários, precisão e estados especiais são validados por variável. Silver e
Gold mantêm o ID, a unidade, a tabela de origem e o vínculo com os bytes Bronze.

A representação da unidade difere entre endpoints oficiais: o descritor usa `%`,
enquanto `/values` retorna `MN: Percentual`, `MC: 2` para a derivada. O plano
contrata esse literal e esse código; outro nome ou código é recusado. Bronze,
Silver, observações Gold e dados exportados conservam `Percentual`; a ficha
semântica mantém `%`, como no descritor. Não há multiplicação nem conversão.

Cada percentual contratado é uma medida oficial independente. A configuração
`category_shares` continua desligada nas candidatas nativas: apresentar uma
variável percentual não autoriza calcular participações, somar percentuais ou
substituir o denominador oficial.

O contrato `native_scope` também aceita `scope_kind: core_native`, com
`geography_reference: native-descriptor`, níveis explícitos entre `1`, `2`, `3`
e períodos explicitamente publicados. Níveis ausentes, repetidos ou com unidades
extintas recusam o recorte. As disponibilidades precisam cobrir o recorte;
municípios e outros níveis continuam exigindo contratos próprios. Não se
redistribuem valores nem se projeta uma geografia histórica na atual.

A assinatura da seleção inclui as partições e o catálogo semântico. Uma execução
não reutiliza o estado de outra seleção apenas porque o descritor é o mesmo.
Planos e candidatas incompatíveis exigem um diretório novo; dados anteriores
permanecem preservados.

Para tabelas cujas básicas já existem, o contrato também pode declarar
`official_percentages_only: true`. Nesse caso só os IDs percentuais explícitos
são pedidos. A captura usa dataset e fato próprios para as medidas adicionais,
preservando os fatos e a linhagem das básicas existentes. Os identificadores
dos indicadores, tabelas, variáveis e classificações oficiais permanecem os
mesmos. Nenhuma básica é baixada ou substituída para acrescentar o percentual.
Tabelas com mudança de unidade por período continuam bloqueadas; o suplemento
não é uma exceção para séries com troca de moeda.

A união de configurações usa `juntar_catalogos_sidra.py`: uma classificação
existente só pode acrescentar datasets, mantendo o mesmo Total, hierarquia e
contrato. Os KPIs entram no subtema existente. Uma identidade com metadados
divergentes interrompe a união; nenhum catálogo anterior é sobrescrito.

As famílias seguem a ADR-0046: mesmo universo e Total coincidente à precisão
publicada. Os percentuais não ganham equivalência por igualdade textual ou pelo
mesmo ID em tabelas distintas. O Total de 100% não prova o mesmo universo:
derivadas permanecem independentes enquanto não houver vínculo documentado à
básica e prova do universo dela. A geração registra explicitamente essa pendência.
Universos diferentes seguem a ADR-0054; séries
entre edições dependem da ADR-0052. Rótulos usam o objetivo e as classificações
completas do descritor, conforme a ADR-0051.
