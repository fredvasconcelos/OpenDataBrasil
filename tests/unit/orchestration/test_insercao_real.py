"""Modo real da E7 (inserção): a base é a raiz permanente consolidada (D-I1)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from odb_orchestration.checks import AvisosConhecidos
from odb_orchestration.profiles import reproducao
from odb_orchestration.profiles.reproducao import COMPARTILHADAS, GRANDES
from odb_orchestration.runner import Etapa, Orquestrador
from tests.unit.orchestration.test_consolidacao import (  # noqa: F401 - fixture autouse
    RELEASE,
    _cenario,
    _executar,
    _sem_rede,
)

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="root escreve em pasta só leitura")


def _base_na_origem(tmp_path: Path) -> list[dict[str, Any]]:
    """Manifesto da base no formato da reprodução, ainda na pasta de origem."""
    return [
        {
            "table_id": nome,
            "uri": f"file:///o/{nome}",
            "version": 1 if nome in GRANDES else 0,
            "contract": "1",
            "quality": "passed",
        }
        for nome in COMPARTILHADAS
    ]


def _ancorar(tmp_path: Path, gold: Path, manifesto: list[dict[str, Any]]) -> dict[str, Any]:
    caminho = tmp_path / "manifesto-base.json"
    caminho.write_text(json.dumps(manifesto))
    parametros = {
        "raiz_permanente": str(gold / "integrado"),
        "manifesto_base": str(caminho),
        "release_base": RELEASE,
        "mapear": [f"file:///o={tmp_path / 'origem'}"],
    }
    orq = Orquestrador(
        tmp_path / "insercao",
        "insercao-teste",
        "reproducao",
        parametros,
        avisos=AvisosConhecidos({}),
        trava=tmp_path / "trava-insercao.lock",
    )
    return orq.executar([Etapa("consolidar", "âncora", reproducao.ancorar)])


def test_ancora_na_versao_consolidada_sem_copiar(tmp_path: Path) -> None:
    gold, parametros = _cenario(tmp_path)
    assert _executar(tmp_path, parametros).get("parou_em") is None

    estado = _ancorar(tmp_path, gold, _base_na_origem(tmp_path))

    assert estado.get("parou_em") is None
    assert {c["resultado"] for c in estado["checagens"]} == {"pass"}
    saidas = estado["etapas"]["consolidar"]["saidas"]
    assert saidas["indicator_observation"] == {"versao": 1, "linhas": 1, "origem": "marca"}
    assert saidas["dim_category"] == {"versao": 0, "linhas": 2, "origem": "marca"}


def test_commit_orfao_para_antes_de_escrever(tmp_path: Path) -> None:
    gold, parametros = _cenario(tmp_path)
    _executar(tmp_path, parametros)
    orfa = gold / "integrado" / "dim_category"
    pl.DataFrame({"dataset_id": ["c"], "chave": ["x"], "v": [3.0]}).write_delta(orfa, mode="append")

    estado = _ancorar(tmp_path, gold, _base_na_origem(tmp_path))

    assert estado["parou_em"] == "consolidar"
    falhas = [c["id"] for c in estado["checagens"] if c["resultado"] == "fail"]
    assert falhas == ["ancora.dim_category.sem_commit_orfao"]


def test_base_ja_na_raiz_permanente_usa_a_versao_do_release(tmp_path: Path) -> None:
    gold, parametros = _cenario(tmp_path)
    _executar(tmp_path, parametros)
    raiz = gold / "integrado"
    # Uma inserção anterior aprovada levou dim_category à versão 1 na raiz.
    pl.DataFrame({"dataset_id": ["c"], "chave": ["x"], "v": [3.0]}).write_delta(
        raiz / "dim_category", mode="append"
    )
    manifesto = _base_na_origem(tmp_path)
    for t in manifesto:
        if t["table_id"] == "dim_category":
            t.update(uri=f"file://{raiz / 'dim_category'}", version=1)

    estado = _ancorar(tmp_path, gold, manifesto)

    assert estado.get("parou_em") is None
    saidas = estado["etapas"]["consolidar"]["saidas"]
    assert saidas["dim_category"] == {"versao": 1, "linhas": 3, "origem": "release_base"}


def test_raiz_permanente_sem_marca_bloqueia_o_prevoo(tmp_path: Path) -> None:
    gold, _ = _cenario(tmp_path)
    ctx_pars = {
        "gold": str(gold),
        "raiz_permanente": str(gold / "integrado"),
        "memoria_minima_gib": 0,
        "reserva_disco_gib": 0,
    }
    orq = Orquestrador(
        tmp_path / "p",
        "prevoo-teste",
        "reproducao",
        ctx_pars,
        avisos=AvisosConhecidos({}),
        trava=tmp_path / "t.lock",
    )
    orq.contexto.etapa_atual = "prevoo"
    reproducao._raiz_permanente_escrevivel(orq.contexto)
    falhas = {c["id"] for c in orq.estado.checagens() if c["resultado"] == "fail"}
    assert falhas == {"prevoo.raiz_permanente.consolidada"}
