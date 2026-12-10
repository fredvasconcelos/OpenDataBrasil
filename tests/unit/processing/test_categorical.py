"""Provas da codificação nominal sem perda de rótulos e estados."""

from __future__ import annotations

from decimal import Decimal

import polars as pl
import pytest

from odb_processing.categorical import encode_values, extend_labels, validate_labels
from odb_processing.values import classify_sidra_values


def test_codigos_sao_estaveis_ao_acrescentar_categorias() -> None:
    first = extend_labels(["Zonal", "Regional"], {})
    second = extend_labels(["Local", "Regional"], first)
    assert second["Zonal"] == first["Zonal"]
    assert second["Regional"] == first["Regional"]
    assert second["Local"] > max(first.values())
    assert extend_labels(["Sim"], {}) == {"Sim": 1}
    assert extend_labels(["Não"], {"Sim": 1}) == {"Sim": 1, "Não": 0}


def test_binario_preserva_texto_estados_e_variavel_nao_contratada() -> None:
    frame = pl.DataFrame(
        {"variable_id": ["1"] * 5 + ["2"], "value_raw": ["Sim", "Não", "X", "..", "...", "10.125"]}
    )
    frame = frame.with_columns(*classify_sidra_values())
    result = encode_values(frame, {"1": {"Não": 0, "Sim": 1}})
    assert result["value_raw"].to_list() == frame["value_raw"].to_list()
    assert result["value"].to_list() == [
        Decimal(1),
        Decimal(0),
        None,
        None,
        None,
        Decimal("10.125"),
    ]
    assert result["value_status"].to_list() == [
        "valid",
        "valid",
        "suppressed",
        "not_applicable",
        "not_available",
        "valid",
    ]
    assert frame["value_status"][0] == "conversion_error"
    with pytest.raises(ValueError, match="fora do dicionário"):
        encode_values(frame, {"1": {"Sim": 1}})


@pytest.mark.parametrize(
    "labels",
    [
        {"Sim": 0},
        {"Não": 1},
        {"Regional": 2, "Local": 2},
        {"NA": 2},
        {"Não se aplica": 2},
        {"NÃO DISPONÍVEL": 2},
        {"...": 2},
        {"X": 2},
        {"0": 2},
        {" Local": 2},
        {"Local": True},
        {},
    ],
)
def test_dicionario_ambiguo_e_marcadores_sao_recusados(labels: dict[str, int]) -> None:
    with pytest.raises(ValueError, match=r"Dicionário|Rótulo|Código|Codificação"):
        validate_labels(labels)
