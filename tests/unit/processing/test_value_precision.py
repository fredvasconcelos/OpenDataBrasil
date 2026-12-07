"""Valor com 13 casas decimais (ADR-0053, D-R1): nada da fonte é truncado."""

from __future__ import annotations

from decimal import Decimal

import polars as pl
import pytest

from odb_api.exports import exact_text
from odb_processing.values import VALUE_DTYPE, classify_sidra_values, decimal_text, plain


@pytest.mark.parametrize(
    "raw",
    ["12.40863310", "0.0000000000001", "1234567890123456789012345.1234567890123", "-3.5", "7"],
)
def test_valor_da_fonte_cabe_inteiro_no_tipo(raw: str) -> None:
    frame = pl.DataFrame({"value_raw": [raw]}).with_columns(classify_sidra_values())
    assert frame.schema["value"] == VALUE_DTYPE
    assert frame["value"][0] == Decimal(raw)


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (Decimal("50.0000000000000"), "50"),
        (Decimal("12.4086331000000"), "12.4086331"),
        (Decimal("-0.0000000000000"), "0"),
        (Decimal("1E+3"), "1000"),
        (Decimal("0.0000000000001"), "0.0000000000001"),
    ],
)
def test_texto_do_decimal_sem_zeros_a_direita(value: Decimal, text: str) -> None:
    assert exact_text(value) == text
    assert plain(value) == text


def test_texto_calculado_na_gold_sem_zeros_a_direita() -> None:
    frame = pl.DataFrame(
        {"v": [Decimal("50"), Decimal("12.4086331"), Decimal("-7.25")]},
        schema={"v": VALUE_DTYPE},
    )
    assert frame.select(decimal_text(pl.col("v")))["v"].to_list() == ["50", "12.4086331", "-7.25"]
