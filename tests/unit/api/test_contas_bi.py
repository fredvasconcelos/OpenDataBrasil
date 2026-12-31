"""Pacote BI das contas sobre um release Delta com as três lentes."""

import json
from collections.abc import Iterator
from decimal import Decimal
from typing import Any, cast

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response

from odb_api import export_workbook
from tests.unit.api.test_contas_api import PERSON, _contas_client
from tests.unit.api.test_export_bi import (
    _assert_dictionary,
    _assert_integrity,
    _assert_package,
    _data_names,
    _package,
)

BASE = "/api/v1/contas"
TABELAS = [
    "fato_pagamento",
    "dim_periodo",
    "dim_territorio",
    "dim_orgao",
    "dim_favorecido",
    "dim_lente",
]


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    yield from _contas_client(
        tmp_path_factory.mktemp("contas-bi"), {("2033", "Guarabira", "PB", 11): "1.502.001,00"}
    )


@pytest.mark.parametrize("formato", [None, "csv", "xlsx", "parquet", "bi"])
def test_formatos_estrela(client: TestClient, formato: str | None) -> None:
    caminho = f"{BASE}/export?lens=B"
    resposta = client.get(caminho + (f"&format={formato}" if formato else ""))
    assert resposta.status_code == 200, resposta.text
    efetivo = "csv" if formato in (None, "bi") else formato
    assert resposta.headers["Content-Type"] == "application/zip"
    assert resposta.headers["X-ODB-Format"] == efetivo
    assert resposta.headers["X-ODB-Modelo"] == "estrela"
    assert (
        resposta.headers["Content-Disposition"] == f'attachment; filename="contas_B_{efetivo}.zip"'
    )
    assert "CPF mascarado" in resposta.headers["X-ODB-Aviso"]
    arquivo = _assert_package(resposta.content, _data_names(TABELAS, efetivo))
    meta = json.loads(arquivo.read("metadados.json"))
    assert meta["pacote_bi"]["modelo"] == "estrela"
    assert list(meta["pacote_bi"]["tabelas"]) == TABELAS
    pedido = next(p["valor"] for p in meta["proveniencia"] if p["campo"] == "pedido")
    assert pedido.startswith(f"GET {BASE}/export?format={efetivo}&lens=B&")


def test_limite_excel(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(export_workbook, "MAX_ROWS", 1)
    resposta = client.get(f"{BASE}/export?lens=B&format=xlsx")
    assert resposta.status_code == 413
    assert resposta.json()["error"]["code"] == "too_large"


@pytest.mark.parametrize(
    "query",
    [
        "lens=B",
        "lens=B&group_by=recipient",
        "lens=B&group_by=recipient&include_intermediaries=true&periods=2024T4",
        "lens=B&filter=cnae_section:K&periods=2024M10",
        "lens=B&geography_key=uf:24&filter=recipient_class:pessoa_fisica",
        "lens=A&periods=2024M10&filter=transfer_type:Constitucionais e Royalties",
        "lens=A&group_by=value_source&geography_key=municipio:2506301&periods=2024M11",
        "lens=A&filter=function:inexistente",
    ],
)
def test_export_reconciles_with_table(client: TestClient, query: str) -> None:
    table = client.get(f"{BASE}/table?{query}")
    assert table.status_code == 200
    response = client.get(f"{BASE}/export?format=bi&{query}")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["X-ODB-Release"] == "contas-1"
    assert response.headers["X-ODB-Format"] == "csv"
    assert response.headers["X-ODB-Modelo"] == "estrela"
    tables, meta, archive = _package(response.content)
    package = meta["pacote_bi"]
    assert package["contrato"] == "odb-export-bi-contas/1.0.0"
    assert package["modelo"] == "estrela"
    assert set(tables) == set(TABELAS)
    assert package["relacionamentos"] == json.loads(archive.read("relacionamentos.json"))
    assert len(package["relacionamentos"]) == 5
    _assert_integrity(tables, package["relacionamentos"])
    fact = tables["fato_pagamento"]
    for rel in package["relacionamentos"]:
        key = rel["de_coluna"]
        assert fact[key].null_count() == 0
        assert set(fact[key]) == set(tables[rel["para_tabela"]][key])
    for name, data in tables.items():
        assert archive.read(f"{name}.csv").decode("utf-8-sig") == data.write_csv()
    body = table.json()
    assert meta["release"]["periods"] == body["provenance"]["periods"]
    assert meta["release"]["partial"] == body["provenance"]["partial"]
    assert meta["filtros"]["filter"] == body["filters"]
    assert meta["linhas"] == fact.height
    _assert_package(response.content, _data_names(TABELAS))
    _assert_dictionary(tables, meta)
    assert sum(map(Decimal, fact["value_exact"])) == Decimal(str(body["value_total"]))
    assert fact["valor"].to_list() == list(map(Decimal, fact["value_exact"]))
    _assert_cover(client, response, tables, meta)
    assert "Csv.Document" in archive.read("power_query.m").decode()
    if "group_by=value_source" in query:
        assert set(fact["fonte_valor"]) == {"cgu", "tesouro_fpm"}
        assert "ODbL" in meta["capa"]["licenca"]
        assert {f["source_id"] for f in meta["fontes"]} == {"cgu", "tesouro_fpm"}
    if "inexistente" in query:
        assert all(data.is_empty() for data in tables.values())


def _assert_cover(
    client: TestClient,
    response: Response,
    tables: dict[str, pl.DataFrame],
    meta: dict[str, Any],
) -> None:
    """Capa, aviso de CPF e pedido que refaz o recorte."""
    package, fact, capa = meta["pacote_bi"], tables["fato_pagamento"], meta["capa"]
    cover = json.dumps(capa, ensure_ascii=False)
    for expected in ("contas-1", "CGU", "intermediários", "lentes não se somam"):
        assert expected.lower() in cover.lower()
    assert "Gold" not in cover
    assert capa["release_id"] == "contas-1"
    assert "Dados obtidos via Open Data Brasil" in capa["citacao"]
    assert capa["filtros"][0]["campo"] == "Lente"
    # O aviso de CPF mascarado só aparece quando há pessoa física no recorte.
    has_person = bool(tables["dim_favorecido"]["pessoa_fisica"].any())
    assert ("homônimos" in cover) == has_person == ("X-ODB-Aviso" in response.headers)
    provenance = {row["campo"]: row["valor"] for row in meta["proveniencia"]}
    assert provenance["contrato do pacote"] == "odb-export/2.0.0"
    assert provenance["contrato das tabelas"] == package["contrato"]
    assert provenance["pedido"].startswith("GET /api/v1/contas/export?format=csv&lens=")
    assert "versão" in provenance["tabelas"]
    # O pedido registrado refaz o mesmo recorte.
    again, _, _ = _package(client.get(provenance["pedido"].removeprefix("GET ")).content)
    rows = again["fato_pagamento"].drop("row_id").sort(pl.all())
    assert rows.equals(fact.drop("row_id").sort(pl.all()))


def test_mask_and_intermediaries(client: TestClient) -> None:
    response = client.get(f"{BASE}/export?lens=B")
    tables, _, archive = _package(response.content)
    people = tables["dim_favorecido"].filter(pl.col("pessoa_fisica"))
    assert people.select("favorecido_key", "codigo", "nome", "classe").rows() == [
        (PERSON, "***.810.079-**", "FULANA DE TAL", "pessoa_fisica")
    ]
    assert "***.810.079-**" in archive.read("dim_favorecido.csv").decode()
    assert "CPF mascarado" in response.headers["X-ODB-Aviso"]
    fact = tables["fato_pagamento"]
    excluded = fact.filter(~pl.col("elegivel_ranking"))
    assert set(excluded["classe_pagamento"]) == {"instituicao_financeira", "sigiloso"}


def test_limit_and_invalid_filters(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    deps = cast(FastAPI, client.app).state.deps
    monkeypatch.setattr(deps, "settings", deps.settings.model_copy(update={"export_max_rows": 1}))
    path = f"{BASE}/export?lens=B&geography_key=uf:24"
    assert client.get(path + "&periods=2024M10").status_code == 200
    assert client.get(path).status_code == 413
    for invalid in (
        "format=json",
        "lens=C",
        "filter=function:10",
        "group_by=invalid",
        "filter=" + ",".join(["organ:1"] * 11),
    ):
        assert client.get(path + "&" + invalid).status_code == 422
