"""Pacote BI (ADR-0065): fato e dimensões equivalentes à exportação plana."""

from __future__ import annotations

import io
import json
import zipfile
from decimal import Decimal
from typing import Any

import polars as pl
import pytest

from odb_api import export_bi
from odb_api.exports import frame
from odb_api.kpis import Observation
from tests.unit.api.test_api import stack  # noqa: F401 - fixture da Gold de teste

PAYLOAD = {"kpi_id": "populacao_residente", "level": "uf", "dimensions": ["c86", "c2"]}
BASE_FILES = {
    "fato_observacao",
    "dim_indicador",
    "dim_territorio",
    "dim_periodo",
    "dim_desagregacao",
    "dim_status_valor",
}


def _package(content: bytes) -> tuple[dict[str, pl.DataFrame], dict[str, Any], zipfile.ZipFile]:
    archive = zipfile.ZipFile(io.BytesIO(content))
    tables = {
        name.removeprefix("parquet/").removesuffix(".parquet"): pl.read_parquet(
            io.BytesIO(archive.read(name))
        )
        for name in archive.namelist()
        if name.startswith("parquet/")
    }
    return tables, json.loads(archive.read("metadados.json")), archive


def _assert_integrity(tables: dict[str, pl.DataFrame], relations: list[dict[str, str]]) -> None:
    for rel in relations:
        dst = tables[rel["para_tabela"]]
        key = rel["para_coluna"]
        assert dst.get_column(key).is_unique().all(), rel
        src = tables[rel["de_tabela"]].get_column(rel["de_coluna"]).drop_nulls()
        missing = set(src.to_list()) - set(dst.get_column(key).to_list())
        assert not missing, (rel, sorted(missing)[:5])


def _post(stack: dict[str, Any], payload: dict[str, Any]) -> Any:  # noqa: F811
    response = stack["client"].post("/api/v1/exports", json=payload)
    assert response.status_code == 200, response.text
    return response


def test_pacote_bi_reproduz_a_exportacao_plana(stack: dict[str, Any]) -> None:  # noqa: F811
    bi = _post(stack, PAYLOAD | {"format": "bi"})
    assert bi.headers["content-type"] == "application/zip"
    assert 'filename="populacao_residente_uf_bi.zip"' in bi.headers["content-disposition"]
    assert bi.headers["X-ODB-Format"] == "bi"
    tables, meta, archive = _package(bi.content)
    names = set(archive.namelist())
    assert {f"{n}.csv" for n in BASE_FILES} <= names
    assert {"relacionamentos.json", "power_query.m", "metadados.json", "LEIAME.txt"} <= names
    assert set(tables) == BASE_FILES
    package = meta["pacote_bi"]
    assert package["contrato"] == "odb-export-bi/1.0.0"
    assert package["modelo"] == "estrela"
    _assert_integrity(tables, package["relacionamentos"])

    flat = pl.DataFrame(_post(stack, PAYLOAD | {"format": "json"}).json()["rows"])
    fact = tables["fato_observacao"]
    assert fact.height == flat.height == meta["linhas"]
    joined = (
        fact.join(tables["dim_territorio"], on="territorio_key", how="left")
        .join(tables["dim_desagregacao"], on="desagregacao_key", how="left")
        .join(tables["dim_indicador"], on="indicador_key", how="left")
        .sort("row_id")
    )
    flat = flat.sort("row_id")
    assert joined.get_column("territorio_key").to_list() == flat["geography_key"].to_list()
    assert joined.get_column("nome").to_list() == flat["territorio"].to_list()
    assert joined.get_column("uf_sigla").to_list() == flat["uf"].to_list()
    assert joined.get_column("periodo_key").to_list() == flat["periodo"].to_list()
    assert joined.get_column("value_exact").to_list() == flat["value_exact"].to_list()
    assert joined.get_column("status_key").to_list() == flat["status"].to_list()
    assert joined.get_column("unidade").to_list() == flat["unidade"].to_list()
    for label in ("Cor ou raça", "Sexo"):
        assert joined.get_column(label).to_list() == flat[label].to_list()
    for dim in ("c86", "c2"):
        column = f"{dim}_category_key"
        assert joined.get_column(column).to_list() == flat[column].to_list()

    # 27 UFs, 2 censos e (Total + 5) x (Total + 2) combinações.
    assert tables["dim_territorio"].height == 27
    assert tables["dim_periodo"].height == 2
    breakdown = tables["dim_desagregacao"]
    assert breakdown.height == 6 * 3
    total = breakdown.filter(pl.col("is_total"))
    assert total.height == 1
    assert total.get_column("non_total_count").to_list() == [0]
    assert breakdown.get_column("non_total_count").max() == 2


def test_dimensoes_trazem_hierarquia_calendario_e_regras(stack: dict[str, Any]) -> None:  # noqa: F811
    tables, _, archive = _package(_post(stack, PAYLOAD | {"format": "bi"}).content)
    territory = tables["dim_territorio"]
    sp = territory.filter(pl.col("territorio_key") == "uf:35").row(0, named=True)
    assert sp["regiao_nome"] == "Sudeste"
    assert sp["brasil_key"] == "brasil:1"
    assert sp["uf_key"] == "uf:35"
    period = tables["dim_periodo"]
    assert period.schema["inicio"] == pl.Date
    assert set(period.get_column("grao")) == {"ano"}
    indicator = tables["dim_indicador"].row(0, named=True)
    assert indicator["indicador_key"] == "populacao_residente"
    assert indicator["somavel"] is True
    status = tables["dim_status_valor"]
    assert {"valid", "suppressed", "absent"} <= set(status.get_column("status_key"))
    assert not status.filter(pl.col("status_key") == "suppressed")["tem_valor"].item()
    readme = archive.read("LEIAME.txt").decode()
    assert "is_total" in readme
    assert "Valor vazio nunca é zero" in readme
    # CSV com BOM, ponto decimal e as mesmas linhas do Parquet.
    csv = archive.read("fato_observacao.csv").decode("utf-8-sig")
    assert csv.splitlines()[0].startswith("row_id,indicador_key,territorio_key,periodo_key")
    assert len(csv.splitlines()) - 1 == tables["fato_observacao"].height
    assert "Parquet.Document" in archive.read("power_query.m").decode()


def test_varios_niveis_e_sem_dimensoes(stack: dict[str, Any]) -> None:  # noqa: F811
    payload = {
        "kpi_id": "populacao_residente",
        "level": "uf",
        "levels": ["uf", "regiao"],
        "format": "bi",
    }
    tables, meta, _ = _package(_post(stack, payload).content)
    _assert_integrity(tables, meta["pacote_bi"]["relacionamentos"])
    assert set(tables["dim_territorio"].get_column("nivel_id")) == {"uf", "regiao"}
    assert {"nivel", "grao", "tipo"} <= set(tables["fato_observacao"].columns)
    assert tables["dim_desagregacao"].get_column("desagregacao_key").to_list() == ["total"]
    assert tables["dim_desagregacao"].get_column("rotulo").to_list() == ["Total"]


def test_blocos_marginais_marcam_classificacao_nao_detalhada(
    stack: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deps = stack["client"].app.state.deps
    cfg = deps.kpis.kpi(deps.resolver.current(), "populacao_residente")
    monkeypatch.setattr(
        deps.kpis, "kpi", lambda *_args: cfg.model_copy(update={"exclusive_dimensions": True})
    )
    tables, meta, _ = _package(_post(stack, PAYLOAD | {"format": "bi"}).content)
    _assert_integrity(tables, meta["pacote_bi"]["relacionamentos"])
    breakdown = tables["dim_desagregacao"]
    assert export_bi.NOT_DETAILED in set(breakdown.get_column("Sexo"))
    assert set(breakdown.get_column("classificacoes").drop_nulls()) <= {"c2", "c86"}


def test_limite_de_linhas_vale_para_o_pacote(stack: dict[str, Any]) -> None:  # noqa: F811
    deps = stack["client"].app.state.deps
    original = deps.settings
    deps.settings = original.model_copy(update={"export_max_rows": 10})
    try:
        refused = stack["client"].post("/api/v1/exports", json=PAYLOAD | {"format": "bi"})
        assert refused.status_code == 413
    finally:
        deps.settings = original


# --------------------------------------------------------------- floco de neve

CATEGORIES: dict[str, dict[str, Any]] = {
    "c1:0": {"category_key": "c1:0", "name": "Total", "is_total": True, "depth": 0,
             "parent_category_key": None, "sort_order": 0},
    "c1:10": {"category_key": "c1:10", "name": "Lavouras", "is_total": False, "depth": 1,
              "parent_category_key": "c1:0", "sort_order": 1},
    "c1:11": {"category_key": "c1:11", "name": "Temporárias", "is_total": False, "depth": 2,
              "parent_category_key": "c1:10", "sort_order": 2},
    "c1:12": {"category_key": "c1:12", "name": "Permanentes", "is_total": False, "depth": 2,
              "parent_category_key": "c1:10", "sort_order": 3},
}  # fmt: skip


def _synthetic(combos: list[str]) -> tuple[pl.DataFrame, export_bi.BiContext]:
    observations = [
        Observation("uf:25", "Paraíba", "2024M05", (key,), Decimal(i), "valid", "1234")
        for i, key in enumerate(combos, start=1)
    ]
    data = frame(
        observations,
        dims=["c1"],
        labels={"c1": "Tipo"},
        category_names={k: c["name"] for k, c in CATEGORIES.items()},
        ufs={"uf:25": "PB"},
        unit="Hectares",
    ).with_row_index("row_id", offset=1)
    data = data.with_columns(pl.lit("rel").alias("release_id"))
    ctx = export_bi.BiContext(
        kpi_id="area",
        kpi_label="Área",
        indicator={"indicator_id": "area", "name": "Área", "additivity": "additive"},
        unit="Hectares",
        correction=None,
        release_id="rel",
        dims=["c1"],
        labels={"c1": "Tipo"},
        categories=CATEGORIES,
        geographies=[],
    )
    return data, ctx


def test_pai_e_filho_juntos_viram_floco_de_neve() -> None:
    data, ctx = _synthetic(["c1:10", "c1:11", "c1:12"])
    tables, relations, snow = export_bi.build_tables(data, ctx, {"valid": "valor publicado"})
    assert snow == ["c1"]
    categories = tables["dim_categoria_c1"]
    assert categories.get_column("category_key").to_list() == ["c1:0", "c1:10", "c1:11", "c1:12"]
    assert categories.filter(pl.col("category_key") == "c1:0")["no_fato"].item() is False
    assert categories.filter(pl.col("category_key") == "c1:11")["parent_category_key"].item() == (
        "c1:10"
    )
    assert "Tipo" not in tables["dim_desagregacao"].columns
    assert relations[-1]["para_tabela"] == "dim_categoria_c1"
    _assert_integrity(tables, relations)
    # Território fora da dim_geography do release: fica com o nome e o nível da linha.
    assert tables["dim_territorio"].row(0, named=True)["nivel_id"] == "uf"
    period = tables["dim_periodo"].row(0, named=True)
    assert (period["grao"], period["mes"], period["trimestre"]) == ("mes", 5, 2)


def test_categorias_do_mesmo_nivel_ficam_na_estrela() -> None:
    data, ctx = _synthetic(["c1:0", "c1:11", "c1:12"])
    tables, _, snow = export_bi.build_tables(data, ctx, {})
    assert snow == []
    breakdown = tables["dim_desagregacao"]
    assert breakdown.get_column("Tipo").to_list() == ["Total", "Temporárias", "Permanentes"]
    assert breakdown.get_column("is_total").to_list() == [True, False, False]


def test_periodo_fora_do_calendario_nao_inventa_datas() -> None:
    table = export_bi.period_calendar(["2017-2018"])
    row = table.row(0, named=True)
    assert row["grao"] == "outro"
    assert row["inicio"] is None
    assert row["rotulo"] == "2017-2018"


def test_chave_da_desagregacao_nao_depende_da_ordem_das_dimensoes() -> None:
    data = pl.DataFrame({"c86_category_key": ["c86:1"], "c2_category_key": ["c2:4"]})
    a = data.select(export_bi.breakdown_key_expr(["c86", "c2"], data.columns)).item()
    b = data.select(export_bi.breakdown_key_expr(["c2", "c86"], data.columns)).item()
    assert a == b == "c2:4|c86:1"
