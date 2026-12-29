"""Prova automática da ADR-0056 para % oficiais novos."""

from __future__ import annotations

from typing import Any

import polars as pl
import pytest

from odb_orchestration.percentuais import (
    basica_de,
    decisoes_para_aplicar,
    primeiras_categorias,
    provar,
)

PCT, BAS = "sidra_t10_v1000093", "sidra_t10_v93"
DESCRITOR = {
    "Id": 10,
    "Classificacoes": [
        {"Id": 2, "Categorias": [{"Id": 6794}, {"Id": 4}, {"Id": 5}]},
        {"Id": 58, "Categorias": [{"Id": 95253}, {"Id": 100}]},
    ],
}
TOTAIS = {"t10c2": "t10c2:6794", "t10c58": "t10c58:0"}


def _kpi(*classes: str) -> dict[str, Any]:
    return {"dimensions": [{"classification": c, "total_published": True} for c in classes]}


def _obs(linhas: list[tuple[str, str, float | None]]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "indicator_id": [r[0] for r in linhas],
            "geography_key": ["BR"] * len(linhas),
            "period": ["2022"] * len(linhas),
            "breakdown_key": [r[1] for r in linhas],
            "value": [r[2] for r in linhas],
        }
    )


def _provar(kpi: dict[str, Any], linhas: list[tuple[str, str, float | None]]) -> dict[str, Any]:
    return provar(
        PCT,
        kpi_basica=kpi,
        primeiras=primeiras_categorias(DESCRITOR),
        totais_gold=TOTAIS,
        observacoes=_obs(linhas),
    )


def test_basica_e_primeiras_categorias() -> None:
    assert basica_de(PCT) == BAS
    assert basica_de(BAS) is None
    assert primeiras_categorias(DESCRITOR) == {"t10c2": "t10c2:6794", "t10c58": "t10c58:95253"}


def test_une_pelo_total_quando_todas_as_celulas_reproduzem() -> None:
    d = _provar(
        _kpi("t10c2"),
        [
            (BAS, "t10c2:6794", 300.0),
            (BAS, "t10c2:4", 100.0),
            (PCT, "t10c2:6794", 100.0),
            (PCT, "t10c2:4", 33.33333),
        ],
    )
    assert (d["decisao"], d["motivo"]) == ("unir", "unir_total")
    assert d["dimensoes"] == [
        {"classification": "t10c2", "share_basis": "published_total", "share_base_category": None}
    ]


def test_chave_do_recorte_e_comparada_como_conjunto() -> None:
    den = "t10c58:95253|t10c2:6794"  # ordem da Gold diferente da ordenada
    d = _provar(
        _kpi("t10c2", "t10c58"),
        [(BAS, den, 50.0), (BAS, "t10c2:4|t10c58:100", 5.0), (PCT, "t10c2:4|t10c58:100", 10.0)],
    )
    assert (d["decisao"], d["motivo"]) == ("unir", "unir_primeira_categoria")
    assert d["dimensoes"][1]["share_base_category"] == "t10c58:95253"


def test_uma_celula_divergente_mantem_separado() -> None:
    d = _provar(
        _kpi("t10c2"),
        [(BAS, "t10c2:6794", 300.0), (BAS, "t10c2:4", 100.0), (PCT, "t10c2:4", 33.4)],
    )
    assert (d["decisao"], d["motivo"]) == ("manter_separado", "diverge")
    assert d["prova"]["comparadas"] == 1
    assert d["prova"]["iguais"] == 0


def test_zero_sobre_zero_reproduz_e_denominador_ausente_separa() -> None:
    zero = _provar(
        _kpi("t10c2"), [(BAS, "t10c2:6794", 0.0), (BAS, "t10c2:4", 0.0), (PCT, "t10c2:4", 0.0)]
    )
    assert zero["decisao"] == "unir"
    assert zero["prova"]["zero_sobre_zero"] == 1
    sem = _provar(_kpi("t10c2"), [(BAS, "t10c2:4", 1.0), (PCT, "t10c2:4", 50.0)])
    assert sem["motivo"] == "denominador_ausente_em_parte"


def test_sem_basica_e_classificacao_fora_do_descritor() -> None:
    assert _provar(None, [])["motivo"] == "sem_basica"  # type: ignore[arg-type]
    assert _provar(_kpi("t10c9"), [])["motivo"] == "classificacao_fora_do_descritor:t10c9"
    sem_celula = _provar(_kpi("t10c2"), [(BAS, "t10c2:6794", 1.0), (PCT, "t10c2:4", 50.0)])
    assert sem_celula["motivo"] == "pct_em_recorte_sem_basica"


def test_decisoes_para_aplicar() -> None:
    anteriores = {
        "schema": "percentuais-oficiais/1",
        "pares": [
            {"percentual": "sidra_t1_v1000001", "decisao": "unir"},
            {"percentual": "sidra_t2_v1000001", "decisao": "manter_separado"},
            {"percentual": "sidra_t3_v1000001", "decisao": "manter_separado"},
        ],
    }
    nova = {"percentual": PCT, "decisao": "unir", "prova": {"iguais": 1}}
    out = decisoes_para_aplicar(anteriores, [nova], {"sidra_t2_v1000001", PCT})
    assert out["schema"] == "percentuais-oficiais/1"
    assert [p["percentual"] for p in out["pares"]] == ["sidra_t2_v1000001", PCT]
    assert "prova" not in out["pares"][1]
    with pytest.raises(ValueError, match="já unido"):
        decisoes_para_aplicar(anteriores, [], {"sidra_t1_v1000001"})
    with pytest.raises(ValueError, match="já decidido"):
        decisoes_para_aplicar(anteriores, [{"percentual": "sidra_t3_v1000001"}], set())
