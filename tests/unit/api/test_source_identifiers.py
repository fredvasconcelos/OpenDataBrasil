"""A medida interna conserva sua identidade e cita a variável oficial na saída."""

from __future__ import annotations

from typing import Any

import pytest

from odb_api.exports import metadata
from odb_api.routes.catalog import _indicator
from odb_api.schemas import Provenance
from odb_api.source_identifiers import official_variable_id


def _measure() -> dict[str, Any]:
    return {
        "indicator_id": "sidra_t1236_v2594_m121024",
        "dataset_id": "ibge-onda-t1236",
        "source_table_id": "1236",
        "source_variable_id": "2594_m121024",
        "source_variable_name": "Municípios com manejo de residuos sólidos",
        "concept": "sidra_t1236_v2594",
        "name": "Número de cooperativas ou associações de catadores",
        "description": "Municípios com manejo de residuos sólidos - cooperativas",
        "unit": "Unidades",
        "additivity": "additive",
        "theme_path": [],
        "classification_ids": [],
        "available_levels": ["brasil", "regiao", "uf"],
        "periods": ["2008"],
        "caveats": [],
    }


def test_catalogo_e_exportacao_citam_variavel_oficial_sem_mudar_medida() -> None:
    original = _measure()
    described = _indicator(original).model_dump()
    exported = metadata(
        kpi={"kpi_id": original["indicator_id"], "label": original["name"]},
        indicator=original,
        dataset=None,
        filters={},
        provenance=Provenance(release_id="candidata", tables=[]),
        rows=33,
    )["indicador"]
    for row in (described, exported):
        assert row["source_variable_id"] == "2594"
        for key in ("indicator_id", "name", "source_variable_name", "unit", "additivity"):
            assert row[key] == original[key]
    assert original["source_variable_id"] == "2594_m121024"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("dataset_id", "outra-fonte"),
        ("source_table_id", "1235"),
        ("indicator_id", "outro_indicador"),
        ("concept", "sidra_t1236_v2595"),
        ("source_variable_id", "2594_m121024_extra"),
        ("source_variable_id", "2594"),
    ],
)
def test_sufixo_so_e_retirado_no_contrato_exato(field: str, value: str) -> None:
    row = _measure()
    row[field] = value
    assert official_variable_id(row) == row["source_variable_id"]


def test_metadado_sem_variavel_nao_recebe_codigo_inventado() -> None:
    assert official_variable_id({}) is None
