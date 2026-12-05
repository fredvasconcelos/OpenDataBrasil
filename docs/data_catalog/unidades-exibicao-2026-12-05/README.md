# Unidades e abreviação na exibição: evidências de 2026-12-05

Material de apoio da [ADR-0047](../../adr/0047-escala-e-abreviacao-dos-valores-na-exibicao.md).
É uma análise só de leitura do release `062868ba-5742-4dc9-b21f-0450489de24e`.

| Arquivo | Conteúdo |
|---|---|
| `unidades.csv` | As 92 unidades do release, com o nº de KPIs, um KPI de exemplo, o tipo, o fator, a unidade base (singular e plural), a regra (`sim`/`nunca`) e uma observação. As unidades ambíguas foram conferidas pelo nome oficial da variável nos descritores do SIDRA. |
| `prototipo-eixo.py` | O protótipo da escala única do eixo (ADR-0047, D4). |
| `prototipo-eixo-saida.txt` | A saída do protótipo nos 8 casos verificados. |

A implementação gera `configs/catalog/unidades.toml` a partir de `unidades.csv`. Mudar uma
classificação exige uma nova versão revisada deste arquivo e o registro na ADR (ou numa nova
ADR, se a regra mudar).

## Integridade (SHA-256)

```text
e7fb245b88e76bd6a237df9f7cc2fd3b0d1bf91c307adf3b4da2391bd258f7c3  unidades.csv
79329a0ca84c92413bc4ebf577b86b0912a6d5d13b11ff4c7218bca57802ffcc  prototipo-eixo.py
86fe4537fe90197c1f6293e349dd9b1315375eddd0d9250219ce29c6b7e435dd  prototipo-eixo-saida.txt
```
