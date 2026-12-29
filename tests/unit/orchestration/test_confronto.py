"""Perfil ``confronto`` (D-I2): leitura das versões."""

from __future__ import annotations

from pathlib import Path

import deltalake as dl
import duckdb
import polars as pl
import pytest

from odb_orchestration.checks import AvisosConhecidos
from odb_orchestration.model import ContratoError
from odb_orchestration.profiles import confronto
from odb_orchestration.runner import Etapa, Orquestrador


def test_versao_de() -> None:
    v = confronto.versao_de("/lakehouse/gold/integrado/indicator_observation@5")
    assert v.caminho == Path("/lakehouse/gold/integrado/indicator_observation")
    assert v.versao == 5


@pytest.mark.parametrize("texto", ["relativo@1", "/a/b", "/a/b@x"])
def test_versao_de_recusa(texto: str) -> None:
    with pytest.raises(ContratoError):
        confronto.versao_de(texto)


def test_retencao_usa_versoes_fixadas_com_salto(tmp_path: Path) -> None:
    try:
        confronto.conectar_duckdb().close()
    except duckdb.IOException:
        pytest.skip("extensão delta do DuckDB indisponível neste ambiente")

    integrada = tmp_path / "integrada"
    origens = []
    for i, valores in enumerate(([1], [2, 3], [4])):
        origem = tmp_path / f"origem-{i}"
        dados = pl.DataFrame({"valor": valores})
        dados.write_delta(origem)
        dados.write_delta(integrada, mode="append")
        origens.append(f"{origem}@0")
        if i == 1:
            dl.DeltaTable(integrada).optimize.compact()

    orq = Orquestrador(
        tmp_path / "confronto",
        "confronto-teste",
        "confronto",
        {"origem": origens, "integrada": f"{integrada}@3", "versoes_integradas": [0, 2, 3]},
        avisos=AvisosConhecidos({}),
        trava=tmp_path / "trava",
    )
    estado = orq.executar([Etapa("retencao", "versões fixadas", confronto.retencao)])
    assert estado["parou_em"] is None
    assert orq.contexto.saidas["retencao"] == {"por_versao": {"v0": 1, "v2": 3, "v3": 4}}
    assert pl.read_delta(integrada, version=1).height == pl.read_delta(integrada, version=2).height
