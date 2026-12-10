"""Combinação de releases SIDRA: recortes do espaço nativo do lado curado."""

from __future__ import annotations

import argparse
import runpy
from pathlib import Path
from typing import Any

import polars as pl
import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "infrastructure/scripts/combinar_releases_sidra.py"
MOD = runpy.run_path(str(SCRIPT))


def recortes(path: Path, keys: list[str]) -> dict[str, Any]:
    frame = pl.DataFrame(
        {"breakdown_key": keys, "breakdown_label": [k.upper() for k in keys]},
    )
    frame.write_delta(str(path))
    return {"dim_breakdown": {"uri": f"file://{path}", "version": 0}}


def args(tmp_path: Path, combinado: bool) -> argparse.Namespace:
    (tmp_path / "saida").mkdir()
    return argparse.Namespace(
        saida=str(tmp_path / "saida"), onda_raiz=None, curado_combinado=combinado
    )


@pytest.fixture
def lados(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, Any], dict[str, Any]]:
    contrato = argparse.Namespace(key=("breakdown_key",))
    monkeypatch.setitem(MOD["combine_breakdown"].__globals__, "contract", lambda _n: contrato)
    cur = recortes(tmp_path / "cur", ["total", "t19c2:4"])
    ond = recortes(tmp_path / "ond", ["total", "t27c1:1"])
    return cur, ond


def test_curado_com_chave_nativa_e_recusado(
    tmp_path: Path, lados: tuple[dict[str, Any], dict[str, Any]]
) -> None:
    with pytest.raises(MOD["MergeError"], match="espaço nativo"):
        MOD["combine_breakdown"](*lados, args(tmp_path, False), tmp_path)


def test_base_combinada_aceita_recortes_nativos(
    tmp_path: Path, lados: tuple[dict[str, Any], dict[str, Any]]
) -> None:
    out = MOD["combine_breakdown"](*lados, args(tmp_path, True), tmp_path)
    assert (out["rows"], out["rows_onda_novas"], out["chaves_comuns"]) == (3, 1, 1)
    assert out["files"][-1]["file"].startswith("part-onda-")
    assert out["files"][-1]["file"].endswith(".parquet")
    saida = pl.read_delta(str(tmp_path / "saida/dim_breakdown")).sort("breakdown_key")
    assert saida["breakdown_key"].to_list() == ["t19c2:4", "t27c1:1", "total"]


def test_segundo_acrescimo_preserva_o_arquivo_de_recortes_do_primeiro(
    tmp_path: Path, lados: tuple[dict[str, Any], dict[str, Any]]
) -> None:
    primeira = tmp_path / "primeira"
    primeira.mkdir()
    MOD["combine_breakdown"](*lados, args(primeira, True), tmp_path)
    base = {"dim_breakdown": {"uri": f"file://{primeira}/saida/dim_breakdown", "version": 0}}
    terceira = recortes(tmp_path / "terceira", ["total", "t31c1:1"])
    segunda = tmp_path / "segunda"
    segunda.mkdir()
    result = MOD["combine_breakdown"](base, terceira, args(segunda, True), tmp_path)
    assert (result["rows"], result["rows_onda_novas"]) == (4, 1)
    frame = pl.read_delta(segunda / "saida/dim_breakdown").sort("breakdown_key")
    assert frame["breakdown_key"].to_list() == ["t19c2:4", "t27c1:1", "t31c1:1", "total"]


def nos(path: Path, linhas: list[tuple[str, str | None, str, int, int]]) -> dict[str, Any]:
    frame = pl.DataFrame(
        {
            "node_key": [k for k, *_ in linhas],
            "parent_key": [p for _, p, *_ in linhas],
            "node_type": ["group"] * len(linhas),
            "label": [r for _, _, r, *_ in linhas],
            "depth": pl.Series([d for *_, d, _ in linhas], dtype=pl.Int16),
            "path_labels": [["Óbitos"] if d == 0 else ["Óbitos", r] for _, _, r, d, _ in linhas],
            "sort_order": pl.Series([o for *_, o in linhas], dtype=pl.Int32),
        }
    )
    frame.write_delta(str(path))
    return {"dim_indicator_node": {"uri": f"file://{path}", "version": 0}}


@pytest.mark.parametrize(("rotulo", "aceita"), [("Registro Civil", True), ("Outro", False)])
def test_no_interno_comum_so_pode_mudar_a_ordem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rotulo: str, aceita: bool
) -> None:
    contrato = argparse.Namespace(key=("node_key",))
    monkeypatch.setitem(MOD["combine_small"].__globals__, "contract", lambda _n: contrato)
    cur = nos(
        tmp_path / "cur",
        [("obitos", None, "Óbitos", 0, 9), ("obitos/rc", "obitos", "Registro Civil", 1, 10)],
    )
    ond = nos(
        tmp_path / "ond",
        [
            ("obitos", None, "Óbitos", 0, 1),
            ("obitos/rc", "obitos", rotulo, 1, 2),
            ("obitos/rc/t1", "obitos/rc", "Tabela 1", 1, 3),
        ],
    )
    a = args(tmp_path, True)
    if not aceita:
        with pytest.raises(MOD["MergeError"], match="nó interno"):
            MOD["combine_small"]("dim_indicator_node", cur, ond, a)
        return
    out, info = MOD["combine_small"]("dim_indicator_node", cur, ond, a)
    assert info["nos_internos_comuns"] == 1
    assert out.sort("node_key")["sort_order"].to_list() == [9, 10, 14]
