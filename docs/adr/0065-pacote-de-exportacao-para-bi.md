# ADR-0065: Pacote de exportação para BI (estrela e floco de neve)

- **Data:** 27/12/2026.
- **Estado:** aceita pelo mantenedor em 27/12/2026 (etapa 1 da estratégia de BI e API
  externa). Implementada localmente; publicação na beta pendente.
- **Relacionadas:** ADR-0013 (calendário), ADR-0016 (dimensões marginais), ADR-0027
  (contagem de downloads), ADR-0043 (exportação rastreável), ADR-0053 (`value_exact`).

## Contexto

Quem usa Power BI, Looker Studio, Metabase ou Superset precisava remontar o modelo
dimensional a partir do arquivo longo: separar território, período e categorias, criar
chaves e descobrir sozinho que o Total convive com as categorias. A Gold já é dimensional,
mas a `dim_breakdown` tem 31,9 milhões de linhas e guarda as categorias em lista, o que
não serve a uma ferramenta de BI.

## Decisão

1. **Formato novo `bi`** em `POST /api/v1/exports`. Ele usa as mesmas linhas, filtros,
   limites e metadados da exportação plana e só muda a forma de entrega. Juntar o fato às
   dimensões reproduz exatamente o arquivo plano do mesmo pedido (teste obrigatório).
2. **Conteúdo do ZIP** (`<kpi>_<nível>_bi.zip`, contrato `odb-export-bi/1.0.0`):
   `fato_observacao`, `dim_indicador`, `dim_territorio`, `dim_periodo`,
   `dim_desagregacao`, `dim_status_valor` e, no floco de neve,
   `dim_categoria_<classificação>`. Cada tabela vem em CSV (UTF-8 com BOM, ponto decimal,
   datas ISO) e em `parquet/`. Junto vão `relacionamentos.json`, `power_query.m`,
   `metadados.json` (o objeto da ADR-0043 mais o bloco `pacote_bi`) e `LEIAME.txt`.
3. **Chaves naturais**, nunca números locais:
   - `territorio_key` (`uf:35`), `periodo_key` (`2024`, `2024M05`, `2024T2`, `2024S1`);
   - `indicador_key` = KPI, com `@<correção>` quando houver correção de preços;
   - `desagregacao_key` = chaves de categoria das classificações detalhadas, em ordem
     alfabética da classificação, unidas por `|`, ou `total`.
   A ordem não depende da escolha na tela. Pacotes do mesmo release podem ser empilhados
   num modelo só.
4. **Dimensões só com as linhas usadas.** O território traz a hierarquia desnormalizada
   (`<nível>_key` e `<nível>_nome` para cada ancestral, inclusive o próprio). O período sai
   das mesmas regras da Gold (`odb_semantics.periods`); período fora do calendário fica com
   o código e sem datas.
5. **Estrela por padrão; floco de neve só quando o pacote leva pai e filho juntos** numa
   classificação (fora o Total). É o caso em que somar as categorias conta em dobro. A
   classificação vai para `dim_categoria_<classificação>` com `parent_category_key`, e os
   ancestrais entram mesmo sem linha no fato (`no_fato = falso`). Categorias de um mesmo
   nível ficam na estrela, mesmo que tenham pai na fonte. A escolha fica em
   `metadados.json` (`pacote_bi.modelo`) e no LEIAME.
6. **Regras de contexto no pacote:**
   - `is_total` e `non_total_count` na desagregação;
   - `aditividade` e `somavel` no indicador;
   - `(não detalhado)` quando a classificação não foi detalhada num bloco (dimensões
     marginais);
   - valor ausente vazio, nunca zero, com o motivo em `status_key`;
   - texto das regras de soma no LEIAME, diferente para indicador somável e não somável.
7. **Limite e contagem iguais aos dos outros formatos:** 10 mil linhas (200 mil nos dois
   KPIs LSPA); as dimensões não contam. O formato entra na contagem de downloads (`bi`).

## Consequências e limites

- Contas públicas e pessoas físicas (ADR-0031): incluídas em 27/12/2026 por decisão do
  mantenedor (ADR-0066), num pacote próprio: `GET /api/v1/contas/export?format=bi`,
  contrato `odb-export-bi-contas/1.0.0`, com `fato_pagamento` e as dimensões de período,
  território, órgão, favorecido e lente, e o mesmo teto de linhas.
- Um pedido gera um KPI. Vários KPIs num pedido dependem do pedido estruturado (E4a).
- Medidas DAX prontas e `.pbit` ficam para uma subetapa (1c); o LEIAME, o
  `power_query.m` e o `relacionamentos.json` cobrem o uso inicial.
- Pacotes em massa por tema e release, gerados na Fábrica, reaproveitam este formato
  (etapa 1d / E3 do relatório de 13/12/2026).

## Andamento (27/12/2026)

- API: `apps/api/src/odb_api/export_bi.py`, `GoldGateway.geography_hierarchy`, rota de
  exportação, `ExportFormat` e OpenAPI de referência (mudança só aditiva).
- Portal: opção "BI (fatos e dimensões)" na janela de exportação, com nota explicativa.
- Testes: `tests/unit/api/test_export_bi.py` (equivalência com a exportação plana,
  integridade referencial, hierarquia, vários níveis, dimensões marginais, limite, floco
  de neve, período fora do calendário, chave independente da ordem) e
  `apps/portal/src/components/exportBi.test.tsx`.
- Conferência na Gold real (release `428d9652`, API temporária): equivalência e
  integridade em seis recortes, entre eles municípios da Paraíba, Sinesp com mês e ano,
  IPCA (não somável) e a tabela 9131 com pai e filhos, que saiu em floco de neve.
  Download pelo navegador conferido.
