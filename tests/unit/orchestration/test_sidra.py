from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest

from odb_orchestration.model import ContratoError
from odb_orchestration.profiles import sidra


def _indicadores() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "indicator_id": ["curado.pop", "sidra.t1.v2", "sidra.t9.v1", "curado.outro"],
            "dataset_id": ["ibge-censo", "ibge-onda-t1", "ibge-onda-t9", "ibge-pnad"],
            "source_table_id": ["1", "1", "9", "5"],
            "source_variable_id": ["2", "2", "1", "7"],
            "unit": ["Pessoas", "Pessoas", "%", "%"],
        }
    )


def test_pares_pela_tabela_e_variavel() -> None:
    pares = sidra.pares_d3(_indicadores())
    assert pares.columns == sidra.COLUNAS_PARES
    assert pares.select("curado", "nativo").rows() == [("curado.pop", "sidra.t1.v2")]


def test_pares_gravados_relidos_no_mesmo_schema(tmp_path: Path) -> None:
    pares = sidra.pares_d3(_indicadores())
    pares.write_csv(tmp_path / "pares-d3.csv")
    relidos = sidra.ler_pares(tmp_path / "pares-d3.csv", pares.schema)
    assert sidra.mesmos_pares(pares, relidos)
    assert not sidra.mesmos_pares(pares, relidos.head(0))


def test_promover_fato_copia_a_arvore_e_recusa_sobrescrever(tmp_path: Path) -> None:
    origem = tmp_path / "remessa" / "fact_onda_t1"
    pl.DataFrame({"a": [1, 2]}).write_delta(origem)
    destino = tmp_path / "nativo" / "fact_onda_t1"
    h = sidra.promover_fato(origem, destino)
    assert h == sidra.hash_arvore(origem)
    assert pl.read_delta(str(destino)).height == 2
    with pytest.raises(ContratoError, match="já existe"):
        sidra.promover_fato(origem, destino)


def test_hash_da_arvore_muda_com_o_conteudo(tmp_path: Path) -> None:
    a = tmp_path / "a"
    a.mkdir()
    (a / "x").write_text("1")
    antes = sidra.hash_arvore(a)
    (a / "x").write_text("2")
    assert sidra.hash_arvore(a) != antes
