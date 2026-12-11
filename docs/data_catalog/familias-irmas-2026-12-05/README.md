# Famílias de tabelas irmãs: evidências de 2026-12-05

Material de apoio da [proposta](../../development/proposta-familias-temas-catalogo.md).
É uma análise só de leitura do release `062868ba-5742-4dc9-b21f-0450489de24e`
(revisão :3011/:8011, snapshot `ensaio-27`).

| Arquivo | Conteúdo |
|---|---|
| `familias.csv` | 6.301 famílias propostas: Total igual até 0,1%, cortadas por assunto. Uma linha por família, com macrotema, pesquisa, variável, unidade, tabelas, tabela base, união das classificações, KPIs atuais e se a família se divide com igualdade exata (`divide_se_total_exato`). |
| `assunto-macrotema.csv` | Os 204 assuntos SIDRA e o macrotema proposto (os 20 da ADR-0010). |
| `medicao-navegador.json` | Chromium 1.64.1: TTFB, DOM interativo, heap, tarefas longas e nós do DOM da Início e do painel. |
| `scripts/` | `inventario.py` cruza a navegação com os descritores. `totais.py` lê os Totais da Gold, em contêiner temporário só leitura, sem rede, com 4 GB. `familias.py` agrupa as famílias. `macrotemas.py` monta o mapa de temas. `medir.cjs` faz a medição no Playwright. Os caminhos `/s` e `/work` são as montagens usadas na execução (scratchpad e `data/logs/carga-sidra-20261203`). |

Fontes:
- descritores oficiais em `data/logs/dimensionamento-sidra-20261202`;
- Totais da Gold em `data/logs/carga-sidra-20261203/t<id>/lakehouse/gold`.

Nenhum dado foi alterado.

## Integridade (SHA-256, 05/12/2026)

Decisões aprovadas na [ADR-0046](../../adr/0046-familias-de-tabelas-macrotemas-e-catalogo-por-release.md).

```text
918c2ba446a668c3483c7ea6253af5cc24e1745c1b1fe12f6b6f8d826328be38  data/logs/carga-sidra-20261203/ensaio-27/release.json
9c7ca162cc0f9da0fbe8791be18b2c261140621840afac7a9ca4450c23c20871  data/logs/dimensionamento-sidra-20261202/indice-entradas-dimensionamento.json
ade58d7eeedb6f9148d9f3a745dafa741e904a9217b2f1fed3ec019f22e3c6e3  docs/data_catalog/familias-irmas-2026-12-05/familias.csv
d7fc90a33f305887428dde22cf815d8a1d651452743673adea3c523b4189dee1  docs/data_catalog/familias-irmas-2026-12-05/assunto-macrotema.csv
d12d70316f32e173bb95dab50ef483ef2678dc48a94c1bb00b38239af0888929  docs/data_catalog/familias-irmas-2026-12-05/medicao-navegador.json
a6ba77e21c0621120d55d7fafe09c871fc7f8d2fd8bee94fd4210e00f4d37ebe  docs/data_catalog/familias-irmas-2026-12-05/scripts/familias.py
381ccd9f2f3dbaf89df2d78ed9e42a3bf096043f55f0f87f23ced322d1451911  docs/data_catalog/familias-irmas-2026-12-05/scripts/inventario.py
672cc26706043f3772e19490651af09688595cf057d92f734fa0bacb7a70e1d6  docs/data_catalog/familias-irmas-2026-12-05/scripts/macrotemas.py
c1ae6c98b9acc3d206dd1d123e1cc20d092db2000c96288c782840b07eb7bb61  docs/data_catalog/familias-irmas-2026-12-05/scripts/medir.cjs
08fbccb2ceba63fa142164745821c492e4278b185879be80034f710639a06e62  docs/data_catalog/familias-irmas-2026-12-05/scripts/totais.py
```

Para reproduzir o inventário: `ODB_ROOT=<raiz do ops> python3 scripts/inventario.py <pasta com portal_navigation.json>`.

## Continuidade dos universos — 11/12/2026

Ao ampliar o acervo, novos homônimos com o mesmo qualificador ficam independentes:
não apagam as opções de universo já conferidas. O gerador confere a chave V2,
o rótulo original, o qualificador e a permanência das tabelas anteriores. Uma
perda ou mudança de significado interrompe a geração.

Se uma opção avulsa ingressa numa família comprovada pela ADR-0046, sua identidade
permanece no registro, com `target_kpi_id` indicando a família atual. Esse destino
é interno ao registro: a API mantém o contrato das opções. No catálogo abre a
família; num link antigo conserva o membro original selecionado. As consultas
e exportações continuam usando o KPI pedido, sem mudar os identificadores da Gold.
A nota metodológica anterior é preservada. Os CSVs selados desta pasta permanecem
como evidência histórica.
