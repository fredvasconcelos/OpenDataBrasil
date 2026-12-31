"""Unidades físicas por produto preservam células nativas e Totais não aplicáveis."""

from __future__ import annotations

import copy
import hashlib
import json
import runpy
from dataclasses import asdict
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from odb_ingestion.sidra_batch import (
    SidraPartition,
    category_unit_contracts,
    fingerprint,
    integer_annual_plan,
    split_partition,
    validate_partition,
)


def descriptor() -> dict[str, Any]:
    return {
        "Id": 10,
        "Nome": "Produtos",
        "Pesquisa": "Teste",
        "TipoPeriodo": "Ano",
        "Periodos": [{"Codigo": 2017}],
        "NiveisTerritoriais": [{"Id": 1, "QuantidadeUnidadesAtivas": 1}],
        "Variaveis": [
            {
                "Id": 1,
                "Nome": "Quantidade",
                "Tipo": "Básica",
                "CasasDecimaisArmazenamento": 3,
                "UnidadeMedida": "Vide categorias da classificação 'Produtos'",
            },
            {"Id": 2, "Nome": "Estabelecimentos", "Tipo": "Básica", "UnidadeMedida": "Unidades"},
        ],
        "Classificacoes": [
            {
                "Id": 3,
                "Nome": "Produtos",
                "CategoriasTemUnidadeMedida": True,
                "Categorias": [
                    {"Id": 0, "Nome": "Total", "UnidadeMedida": "", "NivelIdentacao": 0},
                    {
                        "Id": 1,
                        "Nome": "Produto A",
                        "UnidadeMedida": "Toneladas",
                        "NivelIdentacao": 1,
                    },
                    {
                        "Id": 2,
                        "Nome": "Produto B",
                        "UnidadeMedida": "Mil litros",
                        "NivelIdentacao": 1,
                    },
                ],
            }
        ],
    }


def payload() -> list[dict[str, str]]:
    header = {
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
        "D4C": "Produtos (Código)",
        "D4N": "Produtos",
    }
    rows = []
    for var, name in [("1", "Quantidade"), ("2", "Estabelecimentos")]:
        for cat, product, unit, value in [
            ("0", "Total", "Não se aplica", ".."),
            ("1", "Produto A", "Toneladas", "12.345"),
            ("2", "Produto B", "Mil litros", "X"),
        ]:
            rows.append(
                {
                    "NC": "1",
                    "NN": "Brasil",
                    "D1C": "1",
                    "D1N": "Brasil",
                    "D2C": var,
                    "D2N": name,
                    "D3C": "2017",
                    "D3N": "2017",
                    "D4C": cat,
                    "D4N": product,
                    "MC": {"Não se aplica": "1742", "Toneladas": "1017", "Mil litros": "50"}[unit]
                    if var == "1"
                    else "45",
                    "MN": unit if var == "1" else "Unidades",
                    "V": value if var == "1" else "0",
                }
            )
    return [header, *rows]


def partition() -> SidraPartition:
    return integer_annual_plan(
        descriptor(), "abc", allow_decimals=True, category_unit_classifications=("3",)
    )[0]


def test_contrato_novo_nao_muda_checkpoint_antigo_sem_unidade_por_categoria() -> None:
    old = integer_annual_plan(descriptor(), "abc", allow_decimals=True)[0]
    data = asdict(old)
    data.pop("category_units")
    assert old.key == fingerprint(data)
    assert partition().key != old.key
    raw = json.dumps(payload()).encode()
    with pytest.raises(ValueError, match="unidade"):
        validate_partition(raw, old)
    assert validate_partition(raw, partition())["rows"] == 6
    restored = SidraPartition(**json.loads(json.dumps(asdict(partition()))))
    assert restored.key == partition().key
    assert validate_partition(raw, restored)["rows"] == 6


@pytest.mark.parametrize("defect", ["unidade", "total_numerico", "total_sigilo", "categoria"])
def test_recusa_unidade_de_outro_produto_ou_total_quantitativo(defect: str) -> None:
    body = payload()
    if defect == "unidade":
        body[2]["MN"] = "Mil litros"
    elif defect == "total_numerico":
        body[1]["V"] = "0"
    elif defect == "total_sigilo":
        body[1]["V"] = "X"
    else:
        body[2]["D4C"] = "999"
    with pytest.raises(ValueError, match=r"unidade|aplicável"):
        validate_partition(json.dumps(body).encode(), partition())


@pytest.mark.parametrize("defect", ["ausente", "repetida", "sem_declaracao", "sem_unidade"])
def test_recusa_contrato_sem_prova_literal_do_descritor(defect: str) -> None:
    d = descriptor()
    chosen: tuple[str, ...] = ("3",)
    if defect == "ausente":
        chosen = ("9",)
    elif defect == "repetida":
        chosen = ("3", "3")
    elif defect == "sem_declaracao":
        d["Classificacoes"][0]["CategoriasTemUnidadeMedida"] = False
    else:
        d["Classificacoes"][0]["Categorias"][1]["UnidadeMedida"] = ""
    with pytest.raises(ValueError, match=r"unidade|Classificação"):
        category_unit_contracts(d, chosen)


def test_divisao_preserva_todas_as_unidades_e_coordenadas() -> None:
    parts = split_partition(partition(), max_values=2)
    assert sum(p.expected_rows for p in parts) == 6
    assert all(p.category_units == partition().category_units for p in parts)


def test_bronze_silver_gold_conservam_unidade_por_produto_sem_converter(tmp_path: Path) -> None:
    script = Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py"
    module = runpy.run_path(str(script))
    d = descriptor()
    original = copy.deepcopy(d)
    resolved = module["resolve_category_units"](d, ["3"], varying=True)
    catalog = module["native_catalog"](
        resolved, measure_classifications=["3"], category_unit_classifications=("3",)
    )
    assert d == original
    assert {i.variable: i.unit for i in catalog.indicators} == {
        "1_m0": "Não se aplica",
        "1_m1": "Toneladas",
        "1_m2": "Mil litros",
        "2_m0": "Unidades",
        "2_m1": "Unidades",
        "2_m2": "Unidades",
    }
    assert not catalog.classifications
    raw = json.dumps(payload()).encode()
    source = tmp_path / "values.json"
    source.write_bytes(raw)
    sha = hashlib.sha256(raw).hexdigest()
    (tmp_path / "capture.json").write_text(json.dumps({"sha256": sha}))
    candidate = module["materialize"](
        resolved,
        catalog,
        [
            {
                "raw_path": str(source),
                "sha256": sha,
                "url": partition().url,
                "retrieved_at": "2026-12-10T00:00:00+00:00",
            }
        ],
        tmp_path / "out",
        measure=d["Classificacoes"][0],
    )
    assert candidate["rows"] == 6
    assert source.read_bytes() == raw
    gold = pl.read_delta(tmp_path / "out/lakehouse/gold/indicator_observation")
    rows = {r["indicator_id"]: r for r in gold.iter_rows(named=True)}
    assert {i.id: i.unit for i in catalog.indicators} == {
        r["indicator_id"]: r["unit"] for r in gold.iter_rows(named=True)
    }
    assert rows["sidra_t10_v1_m0"]["value_status"] == "not_applicable"
    assert rows["sidra_t10_v1_m0"]["value"] is None
    assert rows["sidra_t10_v1_m1"]["value_raw"] == "12.345"
    assert rows["sidra_t10_v1_m1"]["unit"] == "Toneladas"
    assert rows["sidra_t10_v1_m2"]["value_raw"] == "X"
    assert rows["sidra_t10_v1_m2"]["unit"] == "Mil litros"
    assert set(gold["source_variable_id"]) == {"1", "2"}
