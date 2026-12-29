from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

import deltalake as dl
import polars as pl
import pytest

from odb_orchestration import preflight
from odb_orchestration.checks import AvisosConhecidos, afirmar
from odb_orchestration.profiles import consolidacao
from odb_orchestration.profiles.reproducao import COMPARTILHADAS, GRANDES
from odb_orchestration.runner import Orquestrador

RELEASE = "rel-base"


def _tabela(caminho: Path, nome: str) -> int:
    """Tabela pequena; as grandes têm partição e uma segunda versão com remoção."""
    df = pl.DataFrame({"dataset_id": ["a", "b"], "chave": [nome, nome + "-2"], "v": [1.0, 2.0]})
    if nome in GRANDES:
        df.write_delta(caminho, delta_write_options={"partition_by": ["dataset_id"]})
        dl.DeltaTable(str(caminho)).delete("dataset_id = 'b'")
        return 1
    df.write_delta(caminho)
    return 0


def _cenario(tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    gold = tmp_path / "gold"
    origem = tmp_path / "origem"
    oficial = gold / "combinado"
    oficial.mkdir(parents=True)
    tabelas = []
    for nome in COMPARTILHADAS:
        versao = _tabela(origem / nome, nome)
        tabelas.append(
            {"table_id": nome, "storage_uri": f"file:///o/{nome}", "delta_version": versao}
        )
    tabelas.append({"table_id": "fact_x", "storage_uri": "file:///o/fact_x", "delta_version": 0})
    manifesto = tmp_path / "manifesto.json"
    manifesto.write_text(json.dumps({"release_id": RELEASE, "tables": tabelas}))
    oficial.chmod(stat.S_IRUSR | stat.S_IXUSR)
    (gold / "integrado").mkdir()
    return gold, {
        "gold": str(gold),
        "raiz": str(gold / "integrado"),
        "release": RELEASE,
        "manifesto": str(manifesto),
        "mapear": [f"file:///o={origem}"],
        "memoria_minima_gib": 0,
        "reserva_disco_gib": 0,
    }


def _executar(tmp_path: Path, parametros: dict[str, Any]) -> dict[str, Any]:
    orq = Orquestrador(
        tmp_path / "exec",
        "consolidacao-teste",
        "consolidacao",
        parametros,
        avisos=AvisosConhecidos({}),
        trava=tmp_path / "trava.lock",
    )
    return orq.executar(consolidacao.etapas())


@pytest.fixture(autouse=True)
def _sem_rede(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        preflight, "sem_rede", lambda: afirmar("prevoo.sem_rede", True, "teste sem rede")
    )


@pytest.mark.skipif(os.geteuid() == 0, reason="root escreve em pasta só leitura")
def test_consolida_copia_na_mesma_versao_e_le_pelo_duckdb(tmp_path: Path) -> None:
    gold, parametros = _cenario(tmp_path)
    estado = _executar(tmp_path, parametros)

    assert estado.get("parou_em") is None
    assert {c["resultado"] for c in estado["checagens"]} == {"pass"}
    for nome in COMPARTILHADAS:
        copia = gold / "integrado" / nome
        versao = 1 if nome in GRANDES else 0
        assert dl.DeltaTable(str(copia)).version() == versao
        esperado = pl.read_delta(str(tmp_path / "origem" / nome), version=versao)
        assert pl.read_delta(str(copia), version=versao).equals(esperado)
    # As grandes perderam a partição b na versão 1: a cópia não traz arquivo removido.
    obs = gold / "integrado" / "indicator_observation"
    assert not (obs / "dataset_id=b").exists()
    marcador = json.loads((gold / "integrado" / consolidacao.MARCADOR).read_text())
    assert marcador["release_origem"] == RELEASE
    assert marcador["tabelas"]["dim_breakdown"] == {"versao": 1, "linhas": 1}
    assert "fact_x" not in marcador["tabelas"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root escreve em pasta só leitura")
def test_raiz_nao_vazia_para_antes_de_copiar(tmp_path: Path) -> None:
    gold, parametros = _cenario(tmp_path)
    (gold / "integrado" / "sobra").mkdir()

    estado = _executar(tmp_path, parametros)

    assert estado["parou_em"] == "prevoo"
    falhas = [c["id"] for c in estado["checagens"] if c["resultado"] == "fail"]
    assert falhas == ["prevoo.raiz.nova"]
    assert sorted(p.name for p in (gold / "integrado").iterdir()) == ["sobra"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root escreve em pasta só leitura")
def test_pasta_oficial_gravavel_e_manifesto_de_outro_release_bloqueiam(tmp_path: Path) -> None:
    gold, parametros = _cenario(tmp_path)
    (gold / "combinado").chmod(stat.S_IRWXU)
    parametros["release"] = "outro"

    estado = _executar(tmp_path, parametros)

    assert estado["parou_em"] == "prevoo"
    falhas = {c["id"] for c in estado["checagens"] if c["resultado"] == "fail"}
    assert falhas == {"prevoo.somente_leitura.gold_oficial.combinado", "prevoo.manifesto.release"}
    assert not any((gold / "integrado").iterdir())


@pytest.mark.skipif(os.geteuid() == 0, reason="root escreve em pasta só leitura")
def test_extras_copiam_tabela_fora_da_gold_e_registram_na_marca(tmp_path: Path) -> None:
    gold, parametros = _cenario(tmp_path)
    assert _executar(tmp_path, parametros).get("parou_em") is None
    pl.DataFrame({"x": [1, 2, 3]}).write_delta(tmp_path / "origem" / "fact_x")
    extras = {**parametros, "extras": ["file:///o/fact=externas"]}
    orq = Orquestrador(
        tmp_path / "exec-extras",
        "consolidacao-extras",
        "consolidacao",
        extras,
        avisos=AvisosConhecidos({}),
        trava=tmp_path / "trava.lock",
    )

    estado = orq.executar(consolidacao.etapas(extras=True))

    assert estado.get("parou_em") is None
    assert {c["resultado"] for c in estado["checagens"]} == {"pass"}
    copia = gold / "integrado" / "externas" / "fact_x"
    assert pl.read_delta(str(copia)).height == 3
    marca = json.loads((gold / "integrado" / consolidacao.MARCADOR).read_text())
    assert marca["extras"] == {"fact_x": {"uri": f"file://{copia}", "versao": 0, "linhas": 3}}
    assert "dim_breakdown" in marca["tabelas"]

    # Uma segunda cópia das mesmas tabelas para no prevoo.
    orq2 = Orquestrador(
        tmp_path / "exec-extras-2",
        "consolidacao-extras-2",
        "consolidacao",
        extras,
        avisos=AvisosConhecidos({}),
        trava=tmp_path / "trava.lock",
    )
    estado2 = orq2.executar(consolidacao.etapas(extras=True))
    assert estado2["parou_em"] == "prevoo"
    falhas = {c["id"] for c in estado2["checagens"] if c["resultado"] == "fail"}
    assert falhas == {"prevoo.extras.fact_x.livre", "prevoo.extras.fact_x.ja_registrada"}
