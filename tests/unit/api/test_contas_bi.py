"""Pacote BI das contas sobre um release Delta com as três lentes."""

import json
from collections.abc import Iterator
from decimal import Decimal
from typing import cast

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.unit.api.test_contas_api import PERSON, _contas_client
from tests.unit.api.test_export_bi import _assert_integrity, _package

BASE = "/api/v1/contas"


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    yield from _contas_client(
        tmp_path_factory.mktemp("contas-bi"), {("2033", "Guarabira", "PB", 11): "1.502.001,00"}
    )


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
    assert response.headers["X-ODB-Format"] == "bi"
    tables, meta, archive = _package(response.content)
    package = meta["pacote_bi"]
    assert package["contrato"] == "odb-export-bi-contas/1.0.0"
    assert package["modelo"] == "estrela"
    assert set(tables) == {
        "fato_pagamento",
        "dim_periodo",
        "dim_territorio",
        "dim_orgao",
        "dim_favorecido",
        "dim_lente",
    }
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
    assert sum(map(Decimal, fact["value_exact"])) == Decimal(str(body["value_total"]))
    assert fact["valor"].to_list() == list(map(Decimal, fact["value_exact"]))
    readme = archive.read("LEIAME.txt").decode()
    for expected in (
        "contas-1",
        "Filtros",
        "licença",
        "homônimos",
        "intermediários",
        "lentes não se somam",
        package["contrato"],
    ):
        assert expected.lower() in readme.lower()
    assert "Parquet.Document" in archive.read("power_query.m").decode()
    if "group_by=value_source" in query:
        assert set(fact["fonte_valor"]) == {"cgu", "tesouro_fpm"}
        assert "ODbL" in readme
    if "inexistente" in query:
        assert all(data.is_empty() for data in tables.values())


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
        "format=csv",
        "lens=C",
        "filter=function:10",
        "group_by=invalid",
        "filter=" + ",".join(["organ:1"] * 11),
    ):
        assert client.get(path + "&" + invalid).status_code == 422
