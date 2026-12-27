"""Chave pessoal, consumo e salvaguardas das contas no modo externo."""

from collections.abc import Iterator
from dataclasses import replace
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from odb_api.app import create_app
from tests.unit.api.test_contas_api import ATLAS, PERSON
from tests.unit.api.test_contas_api import client as contas_client  # noqa: F401
from tests.unit.api.test_export_bi import _package
from tests.unit.api.test_external import (
    API,
    AUTH,
    COMMON,
    KEY,
    PLAN,
    TOKEN,
    usage,  # noqa: F401
)

BASE = "/api/v1/contas/"


@pytest.fixture
def external(contas_client: TestClient, usage: Mock) -> Iterator[TestClient]:  # noqa: F811
    original = cast(FastAPI, contas_client.app).state.deps
    app = create_app(replace(original, settings=API, closers=[]), common=COMMON)
    with TestClient(app) as client:
        service = app.state.external
        service.verifier.verify = Mock(side_effect=lambda token: KEY if token == TOKEN else None)
        service.quotas.clock = lambda: 125.0
        yield client


@pytest.mark.parametrize(
    ("path", "person"),
    [
        ("meta", False),
        ("map?level=uf", False),
        ("composition?geography_key=uf:25&dimension=recipient_class", False),
        ("series?lens=B&geography_key=uf:24", False),
        ("ranking?lens=B", True),
        ("table?lens=B&group_by=recipient", True),
        ("busca?q=atlas", False),
        ("execucao?dimension=action", False),
        (f"favorecidos/{PERSON}", True),
        (f"favorecidos/{ATLAS}", False),
        ("export?format=bi&lens=B", True),
        ("export?format=bi&lens=A", False),
    ],
)
def test_external_contas(
    external: TestClient,
    usage: Mock,  # noqa: F811
    path: str,
    person: bool,
) -> None:
    assert external.get(BASE + path).status_code == 401
    usage.assert_not_called()
    response = external.get(BASE + path, headers=AUTH)
    assert response.status_code == 200, response.text
    assert response.headers["X-ODB-Release"] == "contas-1"
    if person:
        warning = response.headers["X-ODB-Aviso"]
        assert "CPF mascarado nao distingue pessoas" in warning
        assert "homonimos" in warning
        assert "CGU" in warning
        assert "https://portaldatransparencia.gov.br/" in warning
        if path.startswith(("favorecidos", "export")):
            assert response.headers["X-Robots-Tag"] == "noindex, nofollow"
    else:
        assert "X-ODB-Aviso" not in response.headers
    if path.startswith("export"):
        tables, _, _ = _package(response.content)
        count = tables["fato_pagamento"].height
    else:
        body = response.json()
        assert "***" not in response.text
        if path.startswith("series"):
            count = sum(len(line["points"]) for line in body["lines"])
        elif path.startswith("favorecidos"):
            count = sum(len(body[key]) for key in ("totals", "organs", "series"))
        elif path == "meta":
            count = len(body["lenses"])
        elif path.startswith("busca"):
            count = len(body["hits"])
        else:
            count = len(body["rows"])
    assert count > 0
    assert int(response.headers["X-ODB-Rows-Day-Remaining"]) == PLAN.rows_per_day - count
    assert usage.call_args.args[3] == count


def test_export_refusal_does_not_consume_rows(
    external: TestClient,
    usage: Mock,  # noqa: F811
) -> None:
    deps = cast(FastAPI, external.app).state.deps
    deps.settings = deps.settings.model_copy(update={"export_max_rows": 1})
    path = BASE + "export?lens=B&geography_key=uf:24"
    refused = external.get(path, headers=AUTH)
    assert refused.status_code == 413
    assert refused.json()["error"]["code"] == "too_large"
    assert usage.call_args.args[3] == 0
    assert int(refused.headers["X-ODB-Rows-Day-Remaining"]) == PLAN.rows_per_day
    accepted = external.get(path + "&periods=2024M10", headers=AUTH)
    assert accepted.status_code == 200
    assert usage.call_args.args[3] == 1
    assert int(accepted.headers["X-ODB-Rows-Day-Remaining"]) == PLAN.rows_per_day - 1


def test_export_ignores_page_byte_ceiling(external: TestClient) -> None:
    """O ZIP das contas tem teto de linhas próprio; o de bytes vale só para as páginas."""
    service = cast(FastAPI, external.app).state.external
    service.api = service.api.model_copy(update={"externa_max_response_bytes": 100})
    assert external.get(BASE + "table?lens=B", headers=AUTH).status_code == 413
    response = external.get(BASE + "export?format=bi&lens=B", headers=AUTH)
    assert response.status_code == 200
    assert len(response.content) > 100
