"""ADR-0047, D8.2 e D8.3: a API descreve a exibição dos valores, sem converter nenhum."""

from __future__ import annotations

import io
import json
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from odb_api.display_units import (
    RULE_VERSION,
    UNCHANGED,
    display_block,
    export_block,
    load_display_units,
)
from odb_api.exports import frame, metadata, render_pacote
from odb_api.kpis import Observation
from odb_api.schemas import DisplayOut, ExportFormat, Provenance

ROOT = Path(__file__).resolve().parents[3]
UNITS = load_display_units(ROOT / "configs/catalog/unidades.toml")


def test_bloco_display_da_api_e_do_catalogo() -> None:
    block = display_block("Mil pessoas", UNITS)
    assert block == {
        "unit_published": "Mil pessoas",
        "unit_base": "pessoas",
        "factor": 1000,
        "kind": "quantidade",
        "abbreviate": True,
        "rule_version": RULE_VERSION,
    }
    assert DisplayOut(**block).factor == 1000
    assert display_block("%", UNITS)["abbreviate"] is False  # type: ignore[index]
    assert display_block("Unidade inventada", UNITS) is None
    assert load_display_units(ROOT / "nao-existe.toml") == {}


def test_campos_de_exportacao_e_declaracao_de_valor_integral() -> None:
    block = export_block("Mil pessoas", display_block("Mil pessoas", UNITS))
    assert block["fator_unidade"] == 1000
    assert block["abreviacao_na_exibicao"] == "sim"
    assert block["regra_exibicao"].startswith(RULE_VERSION)
    assert block["declaracao"] == UNCHANGED
    assert export_block("Furlongs", None)["abreviacao_na_exibicao"] == "não"


@pytest.mark.parametrize("unit", ["Sim/Não", "Não se aplica", "Óbitos por 100.000 habitantes"])
def test_codigos_e_totais_nao_aplicaveis_nao_recebem_escala(unit: str) -> None:
    block = display_block(unit, UNITS)
    assert block is not None
    assert block["abbreviate"] is False
    assert block["factor"] is None
    assert block["unit_base"] is None


def _example() -> tuple[pl.DataFrame, dict[str, Any]]:
    data = frame(
        [Observation("uf:25", "Paraíba", "2024", (), Decimal("2615"), "valid")],
        dims=[],
        labels={},
        category_names={},
        ufs={},
        unit="Mil pessoas",
    )
    meta = metadata(
        kpi={"kpi_id": "pop", "label": "População"},
        indicator={"unit": "Mil pessoas"},
        dataset=None,
        filters={},
        provenance=Provenance(release_id="teste", tables=[]),
        rows=data.height,
        data=data,
        display=display_block("Mil pessoas", UNITS),
    )
    return data, meta


@pytest.mark.parametrize("fmt", ["csv", "json", "parquet", "xlsx"])
def test_exibicao_nos_quatro_formatos_com_valor_integral(fmt: ExportFormat) -> None:
    data, meta = _example()
    assert meta["artifact"]["schema_version"] == "odb-export/2.0.0"
    assert any(m["method_id"] == RULE_VERSION for m in meta["metodos"])
    # Os campos de exibição não são colunas: ficam na proveniência (ADR-0068).
    assert not any(f["campo"].startswith("exibicao.") for f in meta["dicionario"])
    content = render_pacote(data, meta, fmt, pedido=None)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        exported = json.loads(archive.read("metadados.json"))
        rows = archive.read(f"dados.{fmt}")
    if fmt == "csv":
        assert "2615" in rows.decode("utf-8-sig")
    elif fmt == "json":
        assert json.loads(rows)[0]["valor"] == 2615
    elif fmt == "parquet":
        footer = pl.read_parquet_metadata(io.BytesIO(rows))["odb_metadata"]
        assert json.loads(footer)["exibicao"] == exported["exibicao"]
    else:
        sheet = pl.read_excel(io.BytesIO(rows), sheet_name="proveniencia")
        provenance = dict(sheet.select("campo", "valor").iter_rows())
        assert provenance["Unidade publicada"] == "Mil pessoas"
        assert provenance["Fator da unidade"] == "1000"
        assert provenance["Regra de exibição na tela"].startswith(RULE_VERSION)
        assert provenance["Valores do arquivo"] == UNCHANGED
    assert exported["exibicao"]["unidade_publicada"] == "Mil pessoas"
    assert exported["exibicao"]["declaracao"] == UNCHANGED


@pytest.mark.parametrize("fmt", ["csv", "json", "parquet", "xlsx"])
def test_exportacao_nominal_declara_codigos_e_rotulos(fmt: ExportFormat) -> None:
    data, _ = _example()
    meta = metadata(
        kpi={"kpi_id": "existencia"},
        indicator={
            "unit": "Sim/Não",
            "caveats": ['Codificação nominal (ADR-0055): {"Não": 0, "Sim": 1}'],
        },
        dataset=None,
        filters={},
        provenance=Provenance(release_id="teste", tables=[]),
        rows=data.height,
        data=data,
    )
    assert meta["codificacao"]["labels"] == {"Não": 0, "Sim": 1}
    assert meta["codificacao"]["aggregatable"] is False
    assert "codificados" in meta["exibicao"]["declaracao"]
    assert UNCHANGED not in str(meta)
    with zipfile.ZipFile(io.BytesIO(render_pacote(data, meta, fmt, pedido=None))) as archive:
        exported = json.loads(archive.read("metadados.json"))
    assert exported["codificacao"]["labels"] == {"Não": 0, "Sim": 1}
    assert any("0 = Não; 1 = Sim" in notice for notice in exported["capa"]["avisos"])
    assert not any("ADR-0055" in notice for notice in exported["capa"]["avisos"])
