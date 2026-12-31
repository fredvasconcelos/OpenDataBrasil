# Gerador de modelos Power BI (`.pbit`) — demonstração

O script [gerar_pbit.py](gerar_pbit.py) é uma casca de demonstração do subpacote
genérico `odb_api.powerbi`. Ele monta dois exemplos sintéticos a partir dos
metadados do contrato (`RecorteBi` e `BiKpiMetadata`) e gera arquivos `.pbit` sem
dados nem credenciais.

## Gerar os dois exemplos na raiz do repositório

```bash
uv run python infrastructure/scripts/powerbi/gerar_pbit.py \
  --recorte sinesp \
  --saida /tmp/odb-pbit/sinesp.pbit

uv run python infrastructure/scripts/powerbi/gerar_pbit.py \
  --recorte populacao \
  --saida /tmp/odb-pbit/populacao.pbit
```

Para apontar para outro servidor público da API externa (sem caminho, query string
ou credenciais), passe `--servidor`:

```bash
uv run python infrastructure/scripts/powerbi/gerar_pbit.py \
  --recorte sinesp \
  --servidor https://api.opendatabrasil.org \
  --saida /tmp/odb-pbit/sinesp.pbit
```

Caso execute fora do ambiente do workspace com `odb_api` e `odb_semantics`
instalados em modo editável, informe `PYTHONPATH`:

```bash
PYTHONPATH=apps/api/src:packages/semantics/src \
  .venv/bin/python infrastructure/scripts/powerbi/gerar_pbit.py \
  --recorte sinesp \
  --saida /tmp/odb-pbit/sinesp.pbit
```

Os exemplos usam `release_id = "release-exemplo-sintetico"` e classes sintéticas:

- `sinesp`: homicídio doloso com `sexosinesp` (`regra_temporal = "sum"`, classe
  `soma_diverge`). Gera três tabelas M (`Dados`, `OficialUF`, `OficialBrasil`),
  calendário DAX, hierarquia territorial (`regiao`, `uf`, `territorio`) e as
  medidas `Total oficial`, `Soma das categorias`, `Municípios com registro`,
  `Oficial UF`, `Oficial Brasil` e `Diferença para o oficial`.
- `populacao`: população por sexo (`c2`) e idade quinquenal (`c287`)
  (`regra_temporal = "last"`, classe `soma_confere`). Gera a tabela `Dados`,
  colunas auxiliares de ordenação em Power Query M (`_ordem_c2` e `_ordem_c287`)
  geradas a partir de `sort_order` do metadado (com o Total sempre por último),
  calendário DAX, hierarquia territorial e medidas que selecionam o último
  período publicado do contexto sem somar períodos.

## Uso programático

```python
from odb_api.powerbi import gerar_pbit, planejar_modelo

plano = planejar_modelo(recorte, resolver=resolver)
pacote_bytes = gerar_pbit(plano, servidor="https://api.opendatabrasil.org")
```

As colunas físicas vêm sempre de `odb_api.flat_schema.flat_columns`. O subpacote
não inclui medidas analíticas próprias de um KPI (como crescimento desde 2010 ou
percentuais específicos).

## Abrir e conferir no Power BI Desktop

1. Abra o `.pbit` no Power BI Desktop (validado no 2.161.851.0 x64, pt-BR).
   Confirme o parâmetro **Servidor** (`http://127.0.0.1:8010` por padrão, ou a
   origem HTTPS confiável).
2. Na primeira conexão, escolha **Básica** para a origem. Use qualquer nome no
   usuário (ignorado pela API) e informe sua chave de API apenas na senha.
3. Confira:
   - em `sinesp`: `Dados` (23 colunas do Parquet + `_ordem_sexosinesp`),
     `OficialUF` (22 + `_ordem_sexosinesp`), `OficialBrasil` (22 +
     `_ordem_sexosinesp`), `Calendario` com relações ativas muitos-para-um a
     partir de `periodo_inicio`, hierarquia `Território` em `Dados` e
     `Diferença para o oficial` retornando vazio quando o oficial não estiver
     disponível ou em recortes por região ou município individual;
   - em `populacao`: `Dados` (27 colunas do Parquet + `_ordem_c2` +
     `_ordem_c287`), `Sexo` ordenado por `_ordem_c2`, `Idade` ordenado por
     `_ordem_c287` (ambas colunas M ocultas, nunca DAX), `Calendario` e
     hierarquia `Território`.

## Regras preservadas do protótipo validado no Desktop

- `UnappliedChanges` presente e **sem** `DataMashup` (mutuamente exclusivos no
  Desktop 2.161).
- Consultas M idênticas em `DataModelSchema` e `UnappliedChanges`.
- `Parquet.Document(Binary.Buffer(Web.Contents(Servidor, [RelativePath, Query])))`.
- Colunas de ordenação usadas em `sortByColumn` sempre criadas em M
  (`Table.AddColumn`), nunca em DAX (evita dependência circular).
- Cultura `pt-BR`, compatibilidade `1550`, `powerBI_V3`, `summarizeBy = "none"`.
- ZIP determinístico, sem dados e sem credenciais.

## Testes

```bash
.venv/bin/pytest -q tests/unit/powerbi
```
