"""Confronto da tabela integrada com as origens (ADR-0062, item 5 e item 6).

Dois modos, com o mesmo resumo por linha:

- **acréscimo** (toda remessa): só as partições tocadas pelo commit novo. As linhas da
  tabela integrada nessas partições têm de ser exatamente as da base nessas partições
  mais as da remessa;
- **integral** (a cada cinco remessas e antes de beta ou produção): a tabela inteira
  contra a união das origens, mais a leitura pelo DuckDB (contagem por partição e uma
  amostra de valores). É o confronto que as integrações por cópia faziam a cada vez.

O resumo é por grupo (``indicator_id``): número de linhas e soma de um hash de 32 bits
de todas as colunas, convertidas para texto. Valores decimais são comparados no tipo
vigente (``Decimal(38, 13)``), que só acrescenta zeros a bases de 13 casas.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import polars as pl

VALOR = pl.Decimal(38, 13)
SEMENTE = 7


@dataclass(frozen=True)
class Versao:
    """Uma tabela Delta numa versão fixada."""

    caminho: Path
    versao: int

    @property
    def uri(self) -> str:
        """URI ``file://`` da tabela."""
        return "file://" + str(self.caminho)

    def ler(self, valor: str | None = "value") -> pl.LazyFrame:
        """Leitura preguiçosa, com ``valor`` convertido para o tipo vigente."""
        lf = pl.scan_delta(str(self.caminho), version=self.versao)
        return lf.with_columns(pl.col(valor).cast(VALOR)) if valor else lf


def resumo(lf: pl.LazyFrame, colunas: Sequence[str], grupo: str) -> pl.DataFrame:
    """Linhas e soma de hashes por ``grupo``, em streaming."""
    cols = list(colunas)
    texto = [
        pl.col(c).list.join("\x1f") if lf.collect_schema()[c] == pl.List(pl.String) else pl.col(c)
        for c in cols
    ]
    return (
        lf.select(cols)
        .with_columns(*texto)
        .with_columns(*[pl.col(c).cast(pl.String) for c in cols])
        .with_columns(
            h=(
                pl.concat_str(cols, separator="\x1e", ignore_nulls=False)
                .fill_null("NULL")
                .hash(seed=SEMENTE)
                % (1 << 32)
            )
        )
        .group_by(grupo)
        .agg(n=pl.len(), h=pl.col("h").sum())
        .collect(engine="streaming")
        .sort(grupo)
    )


def _somar(resumos: Sequence[pl.DataFrame], grupo: str) -> pl.DataFrame:
    return (
        pl.concat(list(resumos))
        .group_by(grupo)
        .agg(pl.col("n").sum(), pl.col("h").sum())
        .sort(grupo)
    )


def _divergentes(esperado: pl.DataFrame, obtido: pl.DataFrame, grupo: str) -> pl.DataFrame:
    return esperado.join(obtido, on=grupo, how="full", suffix="_obtido", coalesce=True).filter(
        (pl.col("n") != pl.col("n_obtido"))
        | (pl.col("h") != pl.col("h_obtido"))
        | pl.col("n").is_null()
        | pl.col("n_obtido").is_null()
    )


def confronto_acrescimo(
    base: Versao,
    remessa: Versao,
    integrada: Versao,
    *,
    colunas: Sequence[str],
    grupo: str,
    particao: str,
) -> dict[str, Any]:
    """Integrada nas partições da remessa = base nessas partições + remessa."""
    particoes = (
        remessa.ler(None).select(particao).unique().collect(engine="streaming")[particao].to_list()
    )
    filtro = pl.col(particao).is_in(particoes)
    esperado = _somar(
        [
            resumo(base.ler().filter(filtro), colunas, grupo),
            resumo(remessa.ler(), colunas, grupo),
        ],
        grupo,
    )
    obtido = resumo(integrada.ler().filter(filtro), colunas, grupo)
    divergentes = _divergentes(esperado, obtido, grupo)
    return {
        "particoes": len(particoes),
        "grupos": obtido.height,
        "linhas": int(obtido["n"].sum()),
        "linhas_esperadas": int(esperado["n"].sum()),
        "igual": esperado.equals(obtido),
        "divergentes": divergentes.height,
        "amostra_divergentes": divergentes.head(20).to_dicts(),
    }


def conectar_duckdb(memoria: str = "4GB", threads: int = 4) -> duckdb.DuckDBPyConnection:
    """DuckDB sem download de extensão: usa a pasta pré-instalada da imagem."""
    config: dict[str, Any] = {
        "memory_limit": memoria,
        "threads": threads,
        "autoinstall_known_extensions": False,
    }
    if os.environ.get("ODB_DUCKDB_EXTENSION_DIRECTORY"):
        config["extension_directory"] = os.environ["ODB_DUCKDB_EXTENSION_DIRECTORY"]
    con = duckdb.connect(config=config)
    con.execute("LOAD delta")
    return con


def confronto_integral(
    origens: Sequence[Versao],
    integrada: Versao,
    *,
    colunas: Sequence[str],
    grupo: str,
    particao: str,
    chave: Sequence[str],
    amostra: int = 200_000,
    contar: dict[str, Versao] | None = None,
    con: duckdb.DuckDBPyConnection | None = None,
) -> dict[str, Any]:
    """Tabela inteira contra a união das origens, por Polars e por DuckDB.

    Devolve os mesmos campos da verificação das integrações por cópia
    (``verificacao-combinado.json``), sem os de tempo e memória.
    """
    r: dict[str, Any] = {}
    esperado = _somar([resumo(o.ler(), colunas, grupo) for o in origens], grupo)
    obtido = resumo(integrada.ler(), colunas, grupo)
    r["polars_indicadores"] = obtido.height
    r["polars_linhas"] = int(obtido["n"].sum())
    r["polars_igual"] = esperado.equals(obtido)
    r["polars_divergentes"] = _divergentes(esperado, obtido, grupo).height
    con = con or conectar_duckdb()
    sql_versao = "delta_scan(?, version => ?)"
    for nome, tabela in (contar or {}).items():
        consulta = f"SELECT count(*) FROM {sql_versao}"  # noqa: S608 - texto fixo
        linha = con.execute(consulta, [tabela.uri, tabela.versao]).fetchone()
        r[f"duckdb_{nome}"] = int(linha[0]) if linha else None
    consulta = f"SELECT {particao}, count(*) n FROM {sql_versao} GROUP BY 1"  # noqa: S608
    por_particao = (
        con.execute(consulta, [integrada.uri, integrada.versao])
        .pl()
        .with_columns(pl.col("n").cast(pl.UInt32))
        .sort(particao)
    )
    polars_particao = (
        integrada.ler(None)
        .group_by(particao)
        .agg(n=pl.len())
        .collect(engine="streaming")
        .sort(particao)
    )
    r["duckdb_contagem_por_dataset_igual"] = por_particao.equals(polars_particao)
    linha = con.execute(
        f"SELECT typeof(value) FROM {sql_versao} LIMIT 1",  # noqa: S608 - texto fixo
        [integrada.uri, integrada.versao],
    ).fetchone()
    r["duckdb_tipo_valor"] = linha[0] if linha else None
    k = list(chave)
    cols_sql = ", ".join(k)
    sorteio = con.execute(
        f"SELECT {cols_sql}, value v FROM {sql_versao} USING SAMPLE {int(amostra)} ROWS",  # noqa: S608
        [integrada.uri, integrada.versao],
    ).pl()
    achados = (
        pl.concat([o.ler().select(*k, "value") for o in origens])
        .join(sorteio.lazy(), on=k, how="inner")
        .collect(engine="streaming")
    )
    r["duckdb_amostra"] = sorteio.height
    r["duckdb_amostra_encontrada"] = achados.height
    r["duckdb_amostra_valor_diferente"] = achados.filter(
        ~pl.col("value").eq_missing(pl.col("v").cast(VALOR))
    ).height
    return r
