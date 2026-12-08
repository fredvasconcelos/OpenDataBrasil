"""Combinação de releases SIDRA: recortes do espaço nativo do lado curado."""

from __future__ import annotations

import argparse
import runpy
from pathlib import Path

import polars as pl
import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "infrastructure/scripts/combinar_releases_sidra.py"
MOD = runpy.run_path(str(SCRIPT))


def recortes(path: Path, keys: list[str]) -> dict:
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
def lados(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[dict, dict]:
    contrato = argparse.Namespace(key=("breakdown_key",))
    monkeypatch.setitem(MOD["combine_breakdown"].__globals__, "contract", lambda _n: contrato)
    cur = recortes(tmp_path / "cur", ["total", "t19c2:4"])
    ond = recortes(tmp_path / "ond", ["total", "t27c1:1"])
    return cur, ond


def test_curado_com_chave_nativa_e_recusado(tmp_path: Path, lados: tuple[dict, dict]) -> None:
    with pytest.raises(MOD["MergeError"], match="espaço nativo"):
        MOD["combine_breakdown"](*lados, args(tmp_path, False), tmp_path)


def test_base_combinada_aceita_recortes_nativos(tmp_path: Path, lados: tuple[dict, dict]) -> None:
    out = MOD["combine_breakdown"](*lados, args(tmp_path, True), tmp_path)
    assert (out["rows"], out["rows_onda_novas"], out["chaves_comuns"]) == (3, 1, 1)
    assert out["files"][-1]["file"] == "part-onda-00000.parquet"
    saida = pl.read_delta(str(tmp_path / "saida/dim_breakdown")).sort("breakdown_key")
    assert saida["breakdown_key"].to_list() == ["t19c2:4", "t27c1:1", "total"]
