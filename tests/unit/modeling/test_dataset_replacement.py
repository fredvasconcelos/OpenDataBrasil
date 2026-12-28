"""Troca delimitada mantém células antigas e os demais datasets da candidata."""

from decimal import Decimal

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from odb_modeling.replacement import ReplacementError, replace_dataset_observations


def _row(
    indicator: str = "old", dataset: str | None = "sinesp", value: str = "3", key: str = "sex:T"
) -> dict[str, object]:
    return {
        "indicator_id": indicator,
        "dataset_id": dataset,
        "geography_key": "uf:12",
        "period": "2023M01",
        "breakdown_key": key,
        "source_table_id": "SINESP-VDE-2023",
        "value": Decimal(value),
        "value_status": "valid",
    }


def _frame(rows: list[dict[str, object]]) -> pl.LazyFrame:
    return pl.DataFrame(
        rows, schema_overrides={"value": pl.Decimal(38, 13), "dataset_id": pl.String}
    ).lazy()


def test_troca_preserva_outros_datasets_inclusive_nulos_e_aceita_detalhes_novos() -> None:
    base = _frame([_row(), _row("sidra", "ibge", "9"), _row("legado", None, "4")])
    new = _frame(
        [
            _row(key="scope:T|sex:T"),
            _row(key="scope:estadual|sex:T"),
            _row("new", value="5", key="scope:T|sex:T"),
        ]
    )
    combined = replace_dataset_observations(
        base, new, dataset_id="sinesp", added_total_categories=["scope:T"]
    ).collect()
    others = combined.filter(~pl.col("dataset_id").eq_missing("sinesp"))
    assert_frame_equal(others, base.collect().filter(~pl.col("dataset_id").eq_missing("sinesp")))
    assert combined.height == 5


def test_celula_antiga_faltante_ou_alterada_bloqueia_substituicao() -> None:
    base = _frame([_row()])
    with pytest.raises(ReplacementError, match="perde coordenadas"):
        replace_dataset_observations(base, _frame([_row("new")]), dataset_id="sinesp")
    with pytest.raises(ReplacementError, match="altera valores"):
        replace_dataset_observations(base, _frame([_row(value="4")]), dataset_id="sinesp")


def test_outra_fonte_ou_id_em_colisao_e_recusado() -> None:
    base = _frame([_row(), _row("other", "ibge")])
    with pytest.raises(ReplacementError, match="fora do dataset"):
        replace_dataset_observations(base, _frame([_row(dataset="ibge")]), dataset_id="sinesp")
    with pytest.raises(ReplacementError, match="colide"):
        replace_dataset_observations(base, _frame([_row(), _row("other")]), dataset_id="sinesp")


def test_detalhe_novo_nao_substitui_o_total_anterior_e_duplicatas_sao_recusadas() -> None:
    base = _frame([_row()])
    with pytest.raises(ReplacementError, match="perde coordenadas"):
        replace_dataset_observations(
            base,
            _frame([_row(key="scope:estadual|sex:T")]),
            dataset_id="sinesp",
            added_total_categories=["scope:T"],
        )
    with pytest.raises(ReplacementError, match="duplicadas"):
        replace_dataset_observations(base, _frame([_row(), _row()]), dataset_id="sinesp")
