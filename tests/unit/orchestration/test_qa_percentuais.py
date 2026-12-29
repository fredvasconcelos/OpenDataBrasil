"""QA (E9): pares unidos pela ADR-0056 mudam os casos esperados."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import polars as pl

from odb_orchestration.profiles import qa


def _ctx(parametros: dict[str, Any]) -> qa.Contexto:
    return cast("qa.Contexto", SimpleNamespace(parametros=parametros))


def test_sem_decisoes_nenhum_par_unido() -> None:
    assert qa._percentuais_unidos(_ctx({})) == (set(), set())


def test_so_pares_unidos_contam(tmp_path: Path) -> None:
    arquivo = tmp_path / "decisoes-percentuais.json"
    pares = [
        {"percentual": "t_v1000183", "basica": "t_v183", "decisao": "unir"},
        {"percentual": "t_v1002317", "basica": "t_v2317", "decisao": "manter_separado"},
    ]
    arquivo.write_text(json.dumps({"pares": pares}), encoding="utf-8")
    unidos, partes = qa._percentuais_unidos(_ctx({"decisoes_percentuais": str(arquivo)}))
    assert unidos == {"t_v1000183"}
    assert partes == {"t_v183"}


def test_total_das_escolhidas_copia_a_celula_de_todas() -> None:
    quadro = pl.DataFrame(
        {
            "geography_key": ["brasil:1"] * 4,
            "period": ["2006"] * 4,
            "breakdown_key": ["a", "b", "c", "d"],
            "category_keys": [[], ["x:1"], ["y:2"], ["x:1", "y:2"]],
            "value": [100, 30, 40, 4],
            "value_status": ["valid", "valid", "valid", "true_zero"],
        }
    )
    saida = qa._total_das_escolhidas(quadro, ["y:2", "x:1"])
    assert saida["value"].to_list() == [4, 4, 4, 4]
    assert set(saida["value_status"]) == {"true_zero"}
    assert saida["breakdown_key"].to_list() == ["a", "b", "c", "d"]


def test_regressao_remapeia_percentual_unido() -> None:
    casos = [
        {"name": "a", "kpi_id": "t_v1002004", "unit": "%", "expected_fragments": ["Acre", "39,2"]},
        {"name": "b", "kpi_id": "t_v27", "unit": "Pessoas", "expected_fragments": ["Norte", "1"]},
        {"name": "c", "kind": "transitions"},
    ]
    saida, remapeados = qa.remapear_unidos(casos, {"t_v1002004": "t_v2004"})
    assert saida[0] == {
        "name": "a",
        "kpi_id": "t_v2004",
        "unit": None,
        "expected_fragments": ["Acre"],
    }
    assert saida[1:] == casos[1:]
    assert remapeados == ["a: t_v1002004 -> t_v2004"]
