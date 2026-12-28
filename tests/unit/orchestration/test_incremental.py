from __future__ import annotations

import json
import os
from pathlib import Path

import deltalake as dl
import duckdb
import polars as pl
import pytest

from odb_orchestration.delta_log import arquivos_ativos, linhas
from odb_orchestration.incremental import (
    acrescentar_arquivos,
    acrescentar_chaves_novas,
    provar_commit,
)
from odb_orchestration.model import ContratoError, DadoError

CHAVE = ["indicator_id", "period"]


def _duckdb() -> duckdb.DuckDBPyConnection:
    """Conexão com a extensão Delta onde o ambiente a instalou (a imagem usa /opt)."""
    pasta = os.environ.get("ODB_DUCKDB_EXTENSION_DIRECTORY")
    return duckdb.connect(config={"extension_directory": pasta} if pasta else {})


def _obs(path: Path, dataset: list[str], ind: list[str], period: list[str]) -> Path:
    pl.DataFrame(
        {
            "dataset_id": dataset,
            "indicator_id": ind,
            "period": period,
            "value": [float(i) for i in range(len(ind))],
        }
    ).write_delta(path, mode="append", delta_write_options={"partition_by": ["dataset_id"]})
    return path


def test_acrescimo_so_add_preserva_base_e_conta_pelo_log(tmp_path: Path) -> None:
    base = _obs(tmp_path / "base", ["a", "a", "b"], ["i1", "i1", "i2"], ["2020", "2021", "2020"])
    remessa = _obs(tmp_path / "remessa", ["c", "c"], ["i3", "i3"], ["2020", "2021"])
    antes = set(arquivos_ativos(base, 0))

    prova, inventario = acrescentar_arquivos(
        base, 0, remessa, 0, chave=CHAVE, particao="dataset_id", rotulo="teste"
    )

    assert prova.acoes_no_commit == ["add", "commitInfo"]
    assert prova.base_contida
    assert antes <= set(arquivos_ativos(base, 1))
    assert (prova.linhas_base, prova.linhas_novas, prova.linhas_total) == (3, 2, 5)
    assert prova.particoes_novas == ["c"]
    assert prova.particoes_comuns == []
    assert len(inventario) == 1
    # A versão anterior continua legível e igual (é o que o release antigo fixa).
    assert pl.read_delta(str(base), version=0).height == 3
    assert pl.read_delta(str(base), version=1).height == 5


def test_duckdb_le_as_duas_versoes(tmp_path: Path) -> None:
    base = _obs(tmp_path / "base", ["a"], ["i1"], ["2020"])
    remessa = _obs(tmp_path / "remessa", ["b"], ["i2"], ["2020"])
    acrescentar_arquivos(base, 0, remessa, 0, chave=CHAVE, particao="dataset_id", rotulo="t")
    con = _duckdb()
    try:
        con.execute("LOAD delta")
    except duckdb.Error:
        pytest.skip("extensão delta do DuckDB indisponível neste ambiente")
    uri = "file://" + str(base)
    contar = "SELECT count(*) FROM delta_scan(?, version => ?)"
    assert con.execute(contar, [uri, 0]).fetchone() == (1,)
    assert con.execute(contar, [uri, 1]).fetchone() == (2,)


def test_particao_comum_com_chave_nova_e_aceita(tmp_path: Path) -> None:
    base = _obs(tmp_path / "base", ["a"], ["i1"], ["2020"])
    remessa = _obs(tmp_path / "remessa", ["a"], ["i1"], ["2021"])
    prova, _ = acrescentar_arquivos(
        base, 0, remessa, 0, chave=CHAVE, particao="dataset_id", rotulo="t"
    )
    assert prova.particoes_comuns == ["a"]
    assert prova.linhas_total == 2


def test_coordenada_repetida_e_recusada_sem_escrever(tmp_path: Path) -> None:
    base = _obs(tmp_path / "base", ["a"], ["i1"], ["2020"])
    remessa = _obs(tmp_path / "remessa", ["a"], ["i1"], ["2020"])
    with pytest.raises(DadoError, match="já presentes"):
        acrescentar_arquivos(base, 0, remessa, 0, chave=CHAVE, particao="dataset_id", rotulo="t")
    assert dl.DeltaTable(str(base)).version() == 0


def test_schema_diferente_exige_contrato(tmp_path: Path) -> None:
    base = _obs(tmp_path / "base", ["a"], ["i1"], ["2020"])
    remessa = tmp_path / "remessa"
    pl.DataFrame(
        {"dataset_id": ["b"], "indicator_id": ["i2"], "period": ["2020"], "value": [1]}
    ).write_delta(remessa, delta_write_options={"partition_by": ["dataset_id"]})
    with pytest.raises(ContratoError, match="schema"):
        acrescentar_arquivos(base, 0, remessa, 0, chave=CHAVE, particao="dataset_id", rotulo="t")


def test_base_que_mudou_depois_do_plano_e_recusada(tmp_path: Path) -> None:
    base = _obs(tmp_path / "base", ["a"], ["i1"], ["2020"])
    _obs(base, ["b"], ["i2"], ["2020"])  # outra escrita: versão 1
    remessa = _obs(tmp_path / "remessa", ["c"], ["i3"], ["2020"])
    with pytest.raises(ContratoError, match="versão atual 1"):
        acrescentar_arquivos(base, 0, remessa, 0, chave=CHAVE, particao="dataset_id", rotulo="t")


def test_prova_recusa_commit_com_remove(tmp_path: Path) -> None:
    base = _obs(tmp_path / "base", ["a"], ["i1"], ["2020"])
    pl.DataFrame(
        {"dataset_id": ["a"], "indicator_id": ["i9"], "period": ["2020"], "value": [9.0]}
    ).write_delta(base, mode="overwrite", delta_write_options={"partition_by": ["dataset_id"]})
    with pytest.raises(DadoError, match="acréscimo só admite add"):
        provar_commit(base, 0)


def _recortes(path: Path, chaves: list[str], rotulos: list[str]) -> Path:
    pl.DataFrame({"breakdown_key": chaves, "label": rotulos}).write_delta(path, mode="append")
    return path


def test_recortes_so_chaves_novas_entram(tmp_path: Path) -> None:
    base = _recortes(tmp_path / "base", ["k1", "k2"], ["A", "B"])
    remessa = _recortes(tmp_path / "remessa", ["k2", "k3"], ["B", "C"])
    prova, comuns = acrescentar_chaves_novas(
        base, 0, remessa, 0, chave=["breakdown_key"], rotulo="dim_breakdown"
    )
    assert comuns == 1
    assert prova.linhas_novas == 1
    assert prova.linhas_total == 3
    final = pl.read_delta(str(base), version=1).sort("breakdown_key")
    assert final["breakdown_key"].to_list() == ["k1", "k2", "k3"]
    assert linhas(arquivos_ativos(base, 0)) == 2


def test_recorte_comum_com_conteudo_diferente_e_recusado(tmp_path: Path) -> None:
    base = _recortes(tmp_path / "base", ["k1"], ["A"])
    remessa = _recortes(tmp_path / "remessa", ["k1", "k2"], ["Outro", "B"])
    with pytest.raises(DadoError, match="label diferente"):
        acrescentar_chaves_novas(base, 0, remessa, 0, chave=["breakdown_key"], rotulo="r")
    assert dl.DeltaTable(str(base)).version() == 0


def test_estatisticas_do_arquivo_copiado_sao_as_da_remessa(tmp_path: Path) -> None:
    base = _obs(tmp_path / "base", ["a"], ["i1"], ["2020"])
    remessa = _obs(tmp_path / "remessa", ["b", "b"], ["i2", "i3"], ["2020", "2020"])
    acrescentar_arquivos(base, 0, remessa, 0, chave=CHAVE, particao="dataset_id", rotulo="t")
    commit = [
        json.loads(x) for x in (base / "_delta_log" / f"{1:020d}.json").read_text().splitlines()
    ]
    stats = [json.loads(a["add"]["stats"]) for a in commit if "add" in a]
    assert [s["numRecords"] for s in stats] == [2]
