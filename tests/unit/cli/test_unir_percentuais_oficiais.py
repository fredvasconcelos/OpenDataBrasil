"""União do % oficial SIDRA ao KPI da básica (ADR-0056)."""

from __future__ import annotations

import copy
import importlib.util
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parents[3]
SCRIPT = ROOT / "infrastructure/scripts/unir_percentuais_oficiais.py"
SPEC = importlib.util.spec_from_file_location("unir_percentuais_oficiais", SCRIPT)
assert SPEC is not None
assert SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def dim(classe: str) -> dict[str, Any]:
    return {
        "classification": classe,
        "partition": "p0",
        "label": classe,
        "share_basis": "none",
        "share_base_category": None,
        "levels": [],
        "native_categories": True,
        "sum_categories": False,
        "total_published": True,
    }


def kpi(ident: str, *classes: str) -> dict[str, Any]:
    return {
        "id": ident,
        "label": ident,
        "indicator": ident,
        "dimensions": [dim(c) for c in classes],
        "map_share": None,
        "category_shares": False,
        "exclusive_dimensions": False,
        "crossed": [],
        "crossed_levels": [],
        "map_levels": None,
        "corrections": [],
    }


def portal() -> dict[str, Any]:
    return {
        "config_version": "1",
        "scope": "demografia",
        "dimension_order": ["t920c218", "t920c220", "t1024c12970"],
        "themes": [
            {
                "id": "agro",
                "label": "Agro",
                "subthemes": [
                    {
                        "id": "t920",
                        "label": "920",
                        "kpis": [
                            kpi("sidra_t920_v2095", "t920c218", "t920c220"),
                            kpi("sidra_t920_v1002095", "t920c218", "t920c220"),
                        ],
                    },
                    {
                        "id": "t1024",
                        "label": "1024",
                        "kpis": [kpi("sidra_t1024_v1002601", "t1024c12970")],
                    },
                    {
                        "id": "t1024b",
                        "label": "1024",
                        "kpis": [kpi("sidra_t1024_v2601", "t1024c12970")],
                    },
                ],
            }
        ],
    }


def panorama() -> dict[str, Any]:
    return {
        "temas": [
            {
                "id": "agro",
                "subtemas": [
                    {
                        "id": "t920",
                        "kpis": [{"id": "sidra_t920_v2095"}, {"id": "sidra_t920_v1002095"}],
                    },
                    {"id": "t1024", "kpis": [{"id": "sidra_t1024_v1002601"}]},
                ],
            }
        ]
    }


def decisoes() -> dict[str, Any]:
    return {
        "schema": MODULE.SCHEMA,
        "pares": [
            {
                "percentual": "sidra_t920_v1002095",
                "basica": "sidra_t920_v2095",
                "decisao": "unir",
                "motivo": "unir_total",
                "dimensoes": [
                    {"classification": "t920c218", "share_basis": "published_total"},
                    {"classification": "t920c220", "share_basis": "published_total"},
                ],
            },
            {
                "percentual": "sidra_t1024_v1002601",
                "basica": "sidra_t1024_v2601",
                "decisao": "unir",
                "motivo": "unir_primeira_categoria",
                "dimensoes": [
                    {
                        "classification": "t1024c12970",
                        "share_basis": "published_group",
                        "share_base_category": "t1024c12970:120973",
                    }
                ],
            },
        ],
    }


def test_par_oficial_pelo_deslocamento() -> None:
    assert MODULE.par_oficial("sidra_t920_v1002095") == "sidra_t920_v2095"
    assert MODULE.par_oficial("sidra_t920_v2095") is None
    assert MODULE.par_oficial("populacao_residente") is None


def test_une_bases_e_remove_percentuais() -> None:
    p, pan, rel = MODULE.aplicar(portal(), panorama(), MODULE.carregar_decisoes(decisoes()))
    kpis = {k["id"]: k for t in p["themes"] for s in t["subthemes"] for k in s["kpis"]}
    assert set(kpis) == {"sidra_t920_v2095", "sidra_t1024_v2601"}
    base = kpis["sidra_t920_v2095"]
    assert base["category_shares"] is True
    assert {d["share_basis"] for d in base["dimensions"]} == {"published_total"}
    grupo = kpis["sidra_t1024_v2601"]["dimensions"][0]
    assert grupo["share_basis"] == "published_group"
    assert grupo["share_base_category"] == "t1024c12970:120973"
    # Subtema que só tinha o % some; o panorama perde os dois KPIs de %.
    assert [s["id"] for s in p["themes"][0]["subthemes"]] == ["t920", "t1024b"]
    assert rel["unidos"] == 2
    assert rel["removidos_do_panorama"] == 2
    assert [s["id"] for s in pan["temas"][0]["subtemas"]] == ["t920"]
    MODULE._validar(p)


def test_manter_separado_nao_altera() -> None:
    d = decisoes()
    d["pares"][0] = {
        "percentual": "sidra_t920_v1002095",
        "basica": "sidra_t920_v2095",
        "decisao": "manter_separado",
        "motivo": "pct_em_recorte_sem_basica",
    }
    entrada = portal()
    p, _, rel = MODULE.aplicar(entrada, panorama(), MODULE.carregar_decisoes(d))
    kpis = {k["id"]: k for t in p["themes"] for s in t["subthemes"] for k in s["kpis"]}
    assert "sidra_t920_v1002095" in kpis
    assert kpis["sidra_t920_v2095"]["category_shares"] is False
    assert rel["mantidos_separados"] == 1
    assert entrada == portal()


def test_percentual_sem_decisao_interrompe() -> None:
    d = decisoes()
    d["pares"] = d["pares"][1:]
    with pytest.raises(MODULE.DecisaoInvalidaError, match="sem decisão"):
        MODULE.aplicar(portal(), panorama(), MODULE.carregar_decisoes(d))


def test_dimensoes_diferentes_interrompem() -> None:
    d = decisoes()
    d["pares"][0]["dimensoes"] = d["pares"][0]["dimensoes"][:1]
    with pytest.raises(MODULE.DecisaoInvalidaError, match="dimensões"):
        MODULE.aplicar(portal(), panorama(), MODULE.carregar_decisoes(d))


def test_classificacao_sem_total_interrompe() -> None:
    p = portal()
    p["themes"][0]["subthemes"][0]["kpis"][0]["dimensions"][0]["total_published"] = False
    with pytest.raises(MODULE.DecisaoInvalidaError, match="sem Total"):
        MODULE.aplicar(p, panorama(), MODULE.carregar_decisoes(decisoes()))


@pytest.mark.parametrize(
    ("campo", "valor", "erro"),
    [
        ("basica", "sidra_t920_v2096", "Id - "),
        ("decisao", "talvez", "inválido"),
    ],
)
def test_forma_da_decisao(campo: str, valor: str, erro: str) -> None:
    d = decisoes()
    d["pares"][0][campo] = valor
    with pytest.raises(MODULE.DecisaoInvalidaError, match=erro):
        MODULE.carregar_decisoes(d)


def test_categoria_base_de_outra_classificacao() -> None:
    d = copy.deepcopy(decisoes())
    d["pares"][1]["dimensoes"][0]["share_base_category"] = "t920c218:0"
    with pytest.raises(MODULE.DecisaoInvalidaError, match="fora da classificação"):
        MODULE.carregar_decisoes(d)
