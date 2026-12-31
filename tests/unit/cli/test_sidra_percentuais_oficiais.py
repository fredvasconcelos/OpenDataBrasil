"""D-5: percentuais publicados preservam ID, calendário, valor e estado oficiais."""

from __future__ import annotations

import copy
import hashlib
import json
import runpy
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from odb_ingestion.sidra_batch import (
    SidraPartition,
    integer_annual_plan,
    native_variables,
    validate_partition,
)

SCRIPT = Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py"
CAPTURA = runpy.run_path(str(SCRIPT))


def descritor() -> dict[str, Any]:
    """Forma da 9514: população e percentual do total geral são variáveis distintas."""
    return {
        "Id": 9514,
        "Nome": "População residente",
        "Pesquisa": "Censo Demográfico",
        "TipoPeriodo": "Ano",
        "Periodos": [{"Codigo": 2022}, {"Codigo": 2023}],
        "NiveisTerritoriais": [{"Id": 1, "QuantidadeUnidadesAtivas": 1}],
        "Classificacoes": [],
        "Variaveis": [
            {"Id": 93, "Nome": "População residente", "Tipo": "Básica", "UnidadeMedida": "Pessoas"},
            {
                "Id": 1000093,
                "Nome": "População residente - percentual do total geral",
                "Tipo": "Derivada",
                "UnidadeMedida": "%",
                "CasasDecimaisArmazenamento": 5,
                "PeriodoDisponibilidadeExcecao": "2023",
            },
        ],
    }


def test_percentual_oficial_exige_selecao_e_respeita_o_calendario_da_fonte() -> None:
    desc = descritor()
    original = copy.deepcopy(desc)
    assert [str(v["Id"]) for v in native_variables(desc)] == ["93"]
    with pytest.raises(ValueError, match="Precisão ou disponibilidade"):
        integer_annual_plan(desc, "sha", official_percentages=("1000093",))
    plano = integer_annual_plan(
        desc,
        "sha",
        allow_decimals=True,
        variable_calendar=True,
        official_percentages=("1000093",),
    )
    assert plano[0].variables == (("93", "Pessoas"),)
    assert plano[1].variables == (("93", "Pessoas"), ("1000093", "Percentual"))
    assert sum(p.expected_rows for p in plano) == 3
    assert desc == original


@pytest.mark.parametrize("ids", [("999",), ("93",), ("1000093", "1000093")])
def test_id_ausente_basico_ou_repetido_recusa_a_selecao(ids: tuple[str, ...]) -> None:
    with pytest.raises(ValueError, match="Percentuais oficiais"):
        native_variables(descritor(), ids)


def test_derivada_com_outra_unidade_nao_entra_pela_selecao_de_percentual() -> None:
    desc = descritor()
    desc["Variaveis"][1]["UnidadeMedida"] = "Número-índice"
    with pytest.raises(ValueError, match="Percentuais oficiais"):
        native_variables(desc, ("1000093",))


def test_percentual_publicado_exige_o_nome_e_o_codigo_de_unidade_da_resposta() -> None:
    parte = SidraPartition("136", "1991", (("1", 1),), (("1000093", "Percentual"),), (), "sha")
    header = {
        "D1C": "Brasil (Código)",
        "D1N": "Brasil",
        "D2C": "Variável (Código)",
        "D3C": "Ano (Código)",
    }
    row = {
        "NC": "1",
        "D1C": "1",
        "D2C": "1000093",
        "D3C": "1991",
        "MN": "Percentual",
        "MC": "2",
        "V": "12.34567",
    }
    assert validate_partition(json.dumps([header, row]).encode(), parte)["rows"] == 1
    with pytest.raises(ValueError, match="código oficial 2"):
        validate_partition(json.dumps([header, {**row, "MC": "45"}]).encode(), parte)
    with pytest.raises(ValueError, match="Variável ou unidade"):
        validate_partition(json.dumps([header, {**row, "MN": "%"}]).encode(), parte)


def test_selecao_de_basicas_nao_apaga_o_percentual_contratado() -> None:
    desc = CAPTURA["select_basic_variables"](descritor(), ["93"], official_percentages=("1000093",))
    assert [v["Id"] for v in desc["Variaveis"]] == [93, 1000093]


def test_suplemento_percentual_nao_recaptura_basicas_nem_troca_seus_fatos() -> None:
    desc = descritor()
    plano = integer_annual_plan(
        desc,
        "sha",
        allow_decimals=True,
        variable_calendar=True,
        official_percentages=("1000093",),
        include_basics=False,
    )
    assert len(plano) == 1
    assert plano[0].period == "2023"
    assert plano[0].variables == (("1000093", "Percentual"),)
    basico = CAPTURA["native_catalog"](desc)
    suplemento = CAPTURA["native_catalog"](
        desc, official_percentages=("1000093",), percentages_only=True
    )
    assert basico.facts[0].id == "fact_onda_t9514"
    assert suplemento.facts[0].id == "fact_onda_t9514_percentuais"
    assert suplemento.facts[0].dataset == "ibge-onda-t9514-percentuais"
    assert [i.id for i in suplemento.indicators] == ["sidra_t9514_v1000093"]
    assert suplemento.indicators[0].variable == "1000093"
    with pytest.raises(ValueError, match="exige IDs oficiais"):
        integer_annual_plan(desc, "sha", include_basics=False)
    desc["Variaveis"][0]["UnidadeMedida"] = "Mil Cruzeiros [1980 a 1993], Mil Reais [1994 a 2023]"
    with pytest.raises(ValueError, match="Unidade por período"):
        CAPTURA["native_catalog"](desc, official_percentages=("1000093",), percentages_only=True)


def test_recorte_gr_uf_usa_periodos_e_niveis_publicados_sem_harmonizar() -> None:
    desc = descritor()
    desc["NiveisTerritoriais"] += [
        {"Id": 2, "QuantidadeUnidadesAtivas": 5},
        {"Id": 3, "QuantidadeUnidadesAtivas": 27},
        {"Id": 6, "QuantidadeUnidadesAtivas": 5570},
    ]
    contrato = {
        "scope_kind": "core_native",
        "period_type": "Ano",
        "levels": ["1", "2", "3"],
        "periods": ["2022", "2023"],
        "geography_reference": "native-descriptor",
    }
    original = copy.deepcopy(desc)
    recorte, niveis = CAPTURA["current_geography_scope"](desc, contrato)
    assert niveis == (1, 2, 3)
    assert [n["Id"] for n in recorte["NiveisTerritoriais"]] == [1, 2, 3]
    assert desc == original
    desc["NiveisTerritoriais"][2]["QuantidadeUnidadesExtintas"] = 1
    with pytest.raises(ValueError, match="extinta"):
        CAPTURA["current_geography_scope"](desc, contrato)
    for invalido in [
        {**contrato, "levels": ["6"]},
        {**contrato, "levels": ["1", "1"]},
        {**contrato, "periods": ["1991"]},
    ]:
        with pytest.raises(ValueError, match=r"Recorte nacional|Período não publicado"):
            CAPTURA["current_geography_scope"](original, invalido)


@pytest.mark.parametrize("percentages_only", [False, True])
def test_percentual_oficial_atravessa_bronze_silver_gold_sem_recalculo(
    tmp_path: Path, percentages_only: bool
) -> None:
    desc = descritor()
    catalogo = CAPTURA["native_catalog"](
        desc, official_percentages=("1000093",), percentages_only=percentages_only
    )
    percentual = next(i for i in catalogo.indicators if i.variable == "1000093")
    assert (percentual.variable, percentual.unit, percentual.additivity) == (
        "1000093",
        "%",
        "non_additive",
    )
    assert "Percentual oficial" in " ".join(percentual.caveats)
    payload = [
        {
            "NC": "Nível Territorial (Código)",
            "NN": "Nível Territorial",
            "MC": "Unidade de Medida (Código)",
            "MN": "Unidade de Medida",
            "V": "Valor",
            "D1C": "Brasil (Código)",
            "D1N": "Brasil",
            "D2C": "Variável (Código)",
            "D2N": "Variável",
            "D3C": "Ano (Código)",
            "D3N": "Ano",
        }
    ]
    for ano, basica, percentual_raw in [("2022", "-", "X"), ("2023", "9", "12.34567")]:
        for var, nome, unidade, valor in [
            ("93", "População residente", "Pessoas", basica),
            ("1000093", percentual.name, "Percentual", percentual_raw),
        ]:
            if percentages_only and var == "93":
                continue
            payload.append(
                {
                    "NC": "1",
                    "NN": "Brasil",
                    "D1C": "1",
                    "D1N": "Brasil",
                    "D2C": var,
                    "D2N": nome,
                    "D3C": ano,
                    "D3N": ano,
                    "MC": "45" if var == "93" else "2",
                    "MN": unidade,
                    "V": valor,
                }
            )
    raw = json.dumps(payload).encode()
    bronze = tmp_path / "values.json"
    bronze.write_bytes(raw)
    sha = hashlib.sha256(raw).hexdigest()
    (tmp_path / "capture.json").write_text(json.dumps({"sha256": sha}))
    CAPTURA["materialize"](
        desc,
        catalogo,
        [
            {
                "raw_path": str(bronze),
                "sha256": sha,
                "url": "https://apisidra.ibge.gov.br/values/t/9514",
                "retrieved_at": "2026-12-10T00:00:00Z",
            }
        ],
        tmp_path / "saida",
    )
    obs = pl.read_delta(tmp_path / "saida/lakehouse/gold/indicator_observation")
    assert obs.height == (2 if percentages_only else 4)
    if percentages_only:
        assert set(obs["dataset_id"]) == {"ibge-onda-t9514-percentuais"}
    pct = obs.filter(pl.col("source_variable_id") == "1000093").sort("period")
    assert pct["value_raw"].to_list() == ["X", "12.34567"]
    assert pct["value_status"].to_list() == ["suppressed", "valid"]
    assert pct["value"].to_list()[0] is None
    assert str(pct["value"][1]) == "12.3456700000000"
    assert set(pct["source_table_id"]) == {"9514"}
    assert set(pct["unit"]) == {"Percentual"}
