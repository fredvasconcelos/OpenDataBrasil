"""Catálogos suplementares conservam básicas e compartilham só contratos iguais."""

from __future__ import annotations

import copy
import runpy
from pathlib import Path
from typing import Any

import pytest

from odb_semantics.portal import PortalConfig

SCRIPTS = Path(__file__).resolve().parents[3] / "infrastructure/scripts"
MOD = runpy.run_path(str(SCRIPTS / "juntar_catalogos_sidra.py"))
CAPTURA = runpy.run_path(str(SCRIPTS / "carga_sidra_contratos.py"))


def catalogos() -> tuple[dict[str, Any], dict[str, Any]]:
    desc = {
        "Id": 10,
        "Nome": "População por sexo",
        "Pesquisa": "Censo",
        "TipoPeriodo": "Ano",
        "Variaveis": [
            {"Id": 93, "Nome": "População", "Tipo": "Básica", "UnidadeMedida": "Pessoas"},
            {
                "Id": 1000093,
                "Nome": "População - percentual do total geral",
                "Tipo": "Derivada",
                "UnidadeMedida": "%",
            },
        ],
        "Classificacoes": [
            {
                "Id": 2,
                "Nome": "Sexo",
                "Categorias": [
                    {"Id": 0, "Nome": "Total", "NivelIdentacao": 0},
                    {"Id": 1, "Nome": "Grupo", "NivelIdentacao": 1},
                ],
            }
        ],
    }
    base = CAPTURA["native_catalog"](desc).model_dump(mode="json")
    suplemento = CAPTURA["native_catalog"](
        desc, official_percentages=("1000093",), percentages_only=True
    ).model_dump(mode="json")
    return base, suplemento


def portal(kpi: str) -> dict[str, Any]:
    return PortalConfig.model_validate(
        {
            "scope": "demografia",
            "config_version": "sidra-onda-1",
            "dimension_order": ["t10c2"],
            "themes": [
                {
                    "id": "populacao",
                    "label": "População",
                    "subthemes": [
                        {
                            "id": "t10",
                            "label": "População por sexo",
                            "kpis": [
                                {
                                    "id": kpi,
                                    "label": kpi,
                                    "indicator": kpi,
                                    "category_shares": False,
                                    "dimensions": [
                                        {
                                            "classification": "t10c2",
                                            "partition": "p0",
                                            "label": "Sexo",
                                            "sum_categories": False,
                                            "share_basis": "none",
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ],
        }
    ).model_dump(mode="json")


def test_suplemento_mantem_basicas_e_unifica_so_os_datasets_da_classificacao() -> None:
    base, extra = catalogos()
    original = copy.deepcopy(base)
    result = MOD["merge_semantics"](base, extra)
    assert base == original
    assert len(result["classifications"]) == 1
    assert result["classifications"][0]["datasets"] == [
        "ibge-onda-t10",
        "ibge-onda-t10-percentuais",
    ]
    assert [f["id"] for f in result["facts"]] == ["fact_onda_t10", "fact_onda_t10_percentuais"]
    assert result["indicators"][0] == base["indicators"][0]
    assert len(result["indicators"]) == 2


def test_total_divergente_na_mesma_classificacao_nao_e_sobrescrito() -> None:
    base, extra = catalogos()
    extra["classifications"][0]["total"] = "99"
    with pytest.raises(ValueError, match="contrato de classificação divergente"):
        MOD["merge_semantics"](base, extra)


def test_kpi_adicional_entra_no_mesmo_subtema_sem_duplicar_dimensoes() -> None:
    base, extra = portal("sidra_t10_v93"), portal("sidra_t10_v1000093")
    original = copy.deepcopy(base)
    result = MOD["merge_portal"](base, extra)
    assert base == original
    assert result["dimension_order"] == ["t10c2"]
    assert len(result["themes"]) == len(result["themes"][0]["subthemes"]) == 1
    assert [k["id"] for k in result["themes"][0]["subthemes"][0]["kpis"]] == [
        "sidra_t10_v93",
        "sidra_t10_v1000093",
    ]


def test_id_existente_com_outro_rotulo_nao_e_substituido() -> None:
    base = portal("sidra_t10_v93")
    extra = copy.deepcopy(base)
    extra["themes"][0]["subthemes"][0]["kpis"][0]["label"] = "Outro universo"
    with pytest.raises(ValueError, match="contrato divergente"):
        MOD["merge_portal"](base, extra)
