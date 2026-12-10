# Unidades e abreviação na exibição: evidências de 2026-12-05

Material de apoio da [ADR-0047](../../adr/0047-escala-e-abreviacao-dos-valores-na-exibicao.md).
É uma análise só de leitura do release `062868ba-5742-4dc9-b21f-0450489de24e`.

| Arquivo | Conteúdo |
|---|---|
| `unidades.csv` | As 94 unidades (92 do release de 05/12 e 2 do Sinesp acrescentadas em 06/12), com o nº de KPIs, um KPI de exemplo, o tipo, o fator, a unidade base (singular e plural), a regra (`sim`/`nunca`) e uma observação. As unidades ambíguas foram conferidas pelo nome oficial da variável nos descritores do SIDRA. |
| `prototipo-eixo.py` | O protótipo da escala única do eixo (ADR-0047, D4). |
| `prototipo-eixo-saida.txt` | A saída do protótipo nos 8 casos verificados. |

A implementação gera `configs/catalog/unidades.toml` a partir de `unidades.csv`. Mudar uma
classificação exige uma nova versão revisada deste arquivo e o registro na ADR (ou numa nova
ADR, se a regra mudar).

## Integridade (SHA-256)

Versão atual (06/12/2026). A geração do catálogo do release beta f1b77232 parou, como pede a
D2, em duas unidades do Sinesp (MJSP) sem entrada: "Ocorrências" (1 KPI) e "Vítimas" (5 KPIs).
As duas foram revisadas como quantidade, fator 1, abreviável.

```text
748a50a2282532e81f4485a57142adcee3a782cbee1b12456e3305ab556e0ddd  unidades.csv
79329a0ca84c92413bc4ebf577b86b0912a6d5d13b11ff4c7218bca57802ffcc  prototipo-eixo.py
86fe4537fe90197c1f6293e349dd9b1315375eddd0d9250219ce29c6b7e435dd  prototipo-eixo-saida.txt
```

Versão de 05/12/2026 (92 unidades): `e7fb245b88e76bd6a237df9f7cc2fd3b0d1bf91c307adf3b4da2391bd258f7c3`.

## Extensão de 10/12/2026 — codificação e produtos

O cadastro tem agora 98 unidades. As 96 entradas anteriores permanecem idênticas,
incluindo Dólares/dia e Litros por Real, acrescentadas em 08/12.

- `Sim/Não`: categoria nominal, sem fator e sem abreviação; fonte
  [7459, variável 10818](https://sidra.ibge.gov.br/tabela/7459), codificada conforme ADR-0055.
- `Não se aplica`: Total de quantidade física sem unidade, sem fator e sem abreviação;
  [contrato por produto](../sidra-unidades-por-produto.md). O zero na contagem do CSV
  indica que essa entrada ainda não integra o release de referência, e não um valor.

A extensão não muda tipos, fatores ou textos das unidades anteriores nem a regra
de formatação. A cópia enxuta do portal permanece idêntica, pois só inclui abreviáveis.
SHA-256 atual do CSV: `8decc60e621f7cd543fafa3d9ab9f266cc3c81f803855d35f292ead520a5b36a`.
