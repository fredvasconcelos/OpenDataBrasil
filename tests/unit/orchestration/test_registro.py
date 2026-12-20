from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import polars as pl
import pytest
from sqlalchemy.engine import Engine

from odb_modeling import contracts
from odb_orchestration.catalogo import importar_metadados
from odb_orchestration.model import ContratoError
from odb_orchestration.registro import (
    RegistroError,
    checagens_integracao,
    checagens_produzidas,
    checagens_tabela,
)
from odb_processing.quality import CheckStatus

VERIFICACAO_OK = {
    "polars_igual": True,
    "duckdb_contagem_por_dataset_igual": True,
    "duckdb_amostra_valor_diferente": 0,
    "segundos": 1.0,
}


def _periodo(path: Path, versoes: int) -> Path:
    """``dim_period`` válida, com ``versoes`` commits (a última tem uma linha a mais)."""
    ct = contracts.DIM_PERIOD
    schema = ct.frame_schema()
    vazia = pl.DataFrame(schema=schema)
    for i in range(versoes):
        linhas = []
        for j in range(i + 1):
            linha: dict[str, Any] = {c: None for c in schema}
            linha.update({c: f"{c}-{j}" for c, t in schema.items() if t == pl.String})
            linhas.append(linha)
        frame = pl.concat([vazia, pl.DataFrame(linhas, schema=schema, strict=False)])
        frame = frame.with_columns(
            [pl.col(c).fill_null(pl.lit(0).cast(t)) for c, t in schema.items() if t.is_numeric()]
        )
        frame.write_delta(path, mode="overwrite")
    return path


def test_tabela_lida_na_versao_do_manifesto(tmp_path: Path) -> None:
    tabela = _periodo(tmp_path / "dim_period", versoes=2)
    v0 = checagens_tabela("dim_period", "file://" + str(tabela), 0)
    v1 = checagens_tabela("dim_period", "file://" + str(tabela), 1)
    assert [c.check_id.split(".")[0] for c in v1] == ["dim_period"] * 3
    unico = {c.check_id: c for c in v0}["dim_period.unique.key"]
    assert unico.observed != {c.check_id: c for c in v1}["dim_period.unique.key"].observed


def test_so_as_produzidas_sao_revalidadas(tmp_path: Path) -> None:
    tabela = _periodo(tmp_path / "dim_period", versoes=1)
    manifesto = [
        {"table_id": "dim_period", "uri": "file://" + str(tabela), "version": 0},
        {"table_id": "fact_herdada", "uri": "file:///nao/existe", "version": 3},
    ]
    checks = checagens_produzidas(
        manifesto, {"dim_period"}, disjuntas=set(), acrescimo=False, catalogo=None
    )
    assert len(checks) == 3


def test_acrescimo_sem_prova_de_disjuncao_nao_registra() -> None:
    with pytest.raises(RegistroError, match="coordenadas disjuntas"):
        checagens_produzidas([], set(), disjuntas=set(), acrescimo=True, catalogo=None)


def test_pares_divergentes_viram_aviso_e_verificacao_reprovada_vira_falha() -> None:
    pares = {"pares": 3, "situacao": {"igual": 2, "diverge": 1}}
    ok, aviso = checagens_integracao(VERIFICACAO_OK, pares)
    assert (ok.status, aviso.status) == (CheckStatus.PASS, CheckStatus.WARN)
    assert "segundos" not in (ok.observed or {})
    ruim, _ = checagens_integracao({**VERIFICACAO_OK, "polars_igual": False}, pares)
    assert ruim.status is CheckStatus.FAIL


def test_importacao_recusa_sequencias_antes_de_tocar_o_banco(tmp_path: Path) -> None:
    sql = tmp_path / "dados.sql"
    sql.write_text("SELECT pg_catalog.setval('x', 10);\n", encoding="utf-8")
    with pytest.raises(ContratoError, match="identidades"):
        importar_metadados(cast(Engine, None), sql, [])


def test_importacao_aceita_restrict_do_pg_dump_e_recusa_outro_metacomando(
    tmp_path: Path,
) -> None:
    sql = tmp_path / "dados.sql"
    sql.write_text("\\restrict abc123\nSELECT 1;\n\\connect outro\n\\unrestrict abc123\n")
    with pytest.raises(ContratoError, match="metacomando"):
        importar_metadados(cast(Engine, None), sql, [])
