from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path

import duckdb
import polars as pl
import pytest

from odb_orchestration.incremental import acrescentar_arquivos
from odb_orchestration.verificacao import (
    VALOR,
    Versao,
    confronto_acrescimo,
    confronto_integral,
    resumo,
)

COLUNAS = ["indicator_id", "dataset_id", "period", "value", "flags"]
CHAVE = ["indicator_id", "period"]


def _duckdb() -> duckdb.DuckDBPyConnection:
    """Conexão com a extensão Delta onde o ambiente a instalou (a imagem usa /opt)."""
    pasta = os.environ.get("ODB_DUCKDB_EXTENSION_DIRECTORY")
    return duckdb.connect(config={"extension_directory": pasta} if pasta else {})


def _obs(path: Path, linhas: list[tuple[str, str, str, str]]) -> Path:
    pl.DataFrame(
        {
            "dataset_id": [d for d, _, _, _ in linhas],
            "indicator_id": [i for _, i, _, _ in linhas],
            "period": [p for _, _, p, _ in linhas],
            "value": pl.Series([Decimal(v) for *_, v in linhas], dtype=pl.Decimal(38, 13)),
            "flags": [["x"] for _ in linhas],
        }
    ).write_delta(path, mode="append", delta_write_options={"partition_by": ["dataset_id"]})
    return path


def _integrar(tmp_path: Path) -> tuple[Versao, Versao, Versao]:
    base = _obs(
        tmp_path / "base",
        [("a", "i1", "2020", "1"), ("a", "i1", "2021", "2"), ("b", "i2", "2020", "3")],
    )
    remessa = _obs(tmp_path / "remessa", [("a", "i1", "2022", "4"), ("c", "i3", "2020", "5")])
    integrada = tmp_path / "integrada"
    _obs(
        integrada,
        [("a", "i1", "2020", "1"), ("a", "i1", "2021", "2"), ("b", "i2", "2020", "3")],
    )
    acrescentar_arquivos(integrada, 0, remessa, 0, chave=CHAVE, particao="dataset_id", rotulo="t")
    return Versao(base, 0), Versao(remessa, 0), Versao(integrada, 1)


def test_resumo_converte_valor_e_lista() -> None:
    lf = pl.LazyFrame(
        {
            "indicator_id": ["i"],
            "value": pl.Series([Decimal("1.5")], dtype=pl.Decimal(38, 6)),
            "flags": [["a", "b"]],
        }
    ).with_columns(pl.col("value").cast(VALOR))
    r = resumo(lf, ["indicator_id", "value", "flags"], "indicator_id")
    assert r["n"].to_list() == [1]


def test_acrescimo_confere_so_particoes_tocadas(tmp_path: Path) -> None:
    base, remessa, integrada = _integrar(tmp_path)
    r = confronto_acrescimo(
        base, remessa, integrada, colunas=COLUNAS, grupo="indicator_id", particao="dataset_id"
    )
    assert r["igual"]
    assert r["divergentes"] == 0
    # Partições a (comum) e c (nova); b não é lida.
    assert (r["particoes"], r["linhas"], r["linhas_esperadas"]) == (2, 4, 4)


def test_acrescimo_acusa_linha_alterada(tmp_path: Path) -> None:
    base, _remessa, integrada = _integrar(tmp_path)
    # Uma remessa "declarada" diferente da que foi acrescentada.
    outra = Versao(
        _obs(tmp_path / "outra", [("a", "i1", "2022", "9"), ("c", "i3", "2020", "5")]), 0
    )
    r = confronto_acrescimo(
        base, outra, integrada, colunas=COLUNAS, grupo="indicator_id", particao="dataset_id"
    )
    assert not r["igual"]
    assert r["divergentes"] == 1
    assert r["amostra_divergentes"][0]["indicator_id"] == "i1"


def test_integral_por_polars_e_duckdb(tmp_path: Path) -> None:
    base, remessa, integrada = _integrar(tmp_path)
    con = _duckdb()
    try:
        con.execute("LOAD delta")
    except duckdb.Error:
        pytest.skip("extensão delta do DuckDB indisponível neste ambiente")
    r = confronto_integral(
        [base, remessa],
        integrada,
        colunas=COLUNAS,
        grupo="indicator_id",
        particao="dataset_id",
        chave=CHAVE,
        amostra=3,
        contar={"indicator_observation": integrada},
        con=con,
    )
    assert r["polars_igual"]
    assert r["polars_divergentes"] == 0
    assert r["polars_linhas"] == 5
    assert r["duckdb_indicator_observation"] == 5
    assert r["duckdb_contagem_por_dataset_igual"]
    assert r["duckdb_tipo_valor"] == "DECIMAL(38,13)"
    assert r["duckdb_amostra_encontrada"] == r["duckdb_amostra"] == 3
    assert r["duckdb_amostra_valor_diferente"] == 0


def test_integral_acusa_origem_faltante(tmp_path: Path) -> None:
    base, _remessa, integrada = _integrar(tmp_path)
    con = _duckdb()
    try:
        con.execute("LOAD delta")
    except duckdb.Error:
        pytest.skip("extensão delta do DuckDB indisponível neste ambiente")
    r = confronto_integral(
        [base],
        integrada,
        colunas=COLUNAS,
        grupo="indicator_id",
        particao="dataset_id",
        chave=CHAVE,
        amostra=5,
        con=con,
    )
    assert not r["polars_igual"]
    assert r["polars_divergentes"] == 2
