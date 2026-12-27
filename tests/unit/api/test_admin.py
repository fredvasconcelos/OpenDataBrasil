"""Administração local com introspecção simulada e sem dependência da Gold."""

from __future__ import annotations

import base64
import hashlib
import time
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from odb_api import app, telemetry
from odb_api.admin import service
from odb_api.config import ApiSettings
from odb_catalog.api_access import AccessError
from odb_common.settings import Settings

BASE = "/api/v1/admin"
SESSION = BASE + "/sessao"
AUTH = {"Authorization": "Bearer teste"}
API = ApiSettings(
    mode="admin",
    keycloak_introspection_url="http://keycloak/token/introspect",
    keycloak_admin_api_secret=SecretStr("troque"),
)
COMMON = Settings(access_admin_password=SecretStr("troque"))
CLAIMS = {
    "active": True,
    "preferred_username": "ana",
    "email": "ana@exemplo.org",
    "azp": "odb-admin",
    "acr": "otp",
    "realm_access": {"roles": ["outro", "odb-admin"]},
    "exp": int(time.time()) + 3600,
}


@pytest.fixture
def identity(monkeypatch: pytest.MonkeyPatch) -> Mock:
    lookup = Mock(return_value=httpx.Response(200, json=CLAIMS))

    def introspect(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url == API.keycloak_introspection_url
        assert request.headers["Authorization"] == (
            "Basic " + base64.b64encode(b"odb-admin-api:troque").decode()
        )
        assert request.headers["Content-Type"] == "application/x-www-form-urlencoded"
        data = parse_qs(request.content.decode())
        response: httpx.Response = lookup(data["token"][0])
        return response

    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(introspect))
    )
    return lookup


@pytest.fixture
def client(identity: Mock) -> Iterator[TestClient]:
    api = app.create_app(None, API, common=COMMON)
    with TestClient(api) as client:
        assert api.state.admin.engine.url.username == "odb_access_admin"
        assert not hasattr(api.state, "response_cache")
        yield client
    assert api.state.admin.http.is_closed


def test_partida_exige_configuracao(tmp_path: Path) -> None:
    for field, value in (
        ("keycloak_introspection_url", ""),
        ("keycloak_admin_api_secret", SecretStr("")),
    ):
        settings = API.model_copy(update={field: value})
        with (
            pytest.raises(ValueError, match=field.upper()),
            TestClient(app.create_app(None, settings, common=COMMON)),
        ):
            pass
    with (
        pytest.raises(ValueError, match="ACCESS_ADMIN_PASSWORD"),
        TestClient(app.create_app(None, API, common=Settings(access_admin_password=SecretStr("")))),
    ):
        pass
    path = tmp_path / "planos.toml"
    path.write_text("[global]\n", encoding="utf-8")
    common = COMMON.model_copy(update={"api_plans_path": str(path)})
    with (
        pytest.raises(AccessError, match="faltam"),
        TestClient(app.create_app(None, API, common=common)),
    ):
        pass


def test_fabrica_sem_dados_ou_telemetria(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ODB_API_MODE", "admin")
    monkeypatch.setenv("ODB_API_WARM_ON_START", "true")
    monkeypatch.setenv("ODB_API_KEYCLOAK_ADMIN_API_SECRET", "troque")
    monkeypatch.setenv("ODB_API_KEYCLOAK_INTROSPECTION_URL", API.keycloak_introspection_url)
    monkeypatch.setenv("ODB_ACCESS_ADMIN_PASSWORD", "troque")
    build, otel = Mock(), Mock()
    monkeypatch.setattr(app, "build_deps", build)
    monkeypatch.setattr(app, "configure_logging", Mock())
    monkeypatch.setattr(telemetry, "setup", otel)
    with TestClient(app.create_default_app()) as client:
        assert client.get("/health").json() == {"status": "ok"}
    build.assert_not_called()
    otel.assert_not_called()


def test_isolamento(client: TestClient, identity: Mock) -> None:
    for path in (
        "/docs",
        "/openapi.json",
        "/redoc",
        "/api/v1/conta",
        "/api/v1/contas/meta",
        "/api/v1/query",
        "/api/v1/sources",
        "/api/v1/kpis",
        "/api/v1/metrics/summary",
    ):
        response = client.get(path)
        assert response.status_code == 404
        assert response.headers["cache-control"] == "no-store"
        assert set(response.json()) == {"error"}
    for auth in ("", "Basic teste"):
        response = client.get(SESSION, headers={"Authorization": auth})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "token_invalido"
        assert response.headers["www-authenticate"] == "Bearer"
    identity.assert_not_called()


@pytest.mark.parametrize(
    ("changed", "status", "code"),
    [
        ({"active": False}, 401, "token_invalido"),
        ({"active": "true"}, 401, "token_invalido"),
        ({"azp": "odb-portal"}, 401, "token_invalido"),
        ({"exp": 1}, 401, "token_invalido"),
        ({"preferred_username": ""}, 401, "token_invalido"),
        ({"realm_access": {}}, 403, "sem_permissao"),
        ({"realm_access": {"roles": ["outro"]}}, 403, "sem_permissao"),
        ({"realm_access": {"roles": "odb-admin"}}, 403, "sem_permissao"),
        ({"acr": "senha"}, 403, "segundo_fator"),
    ],
)
def test_recusas(
    client: TestClient, identity: Mock, changed: dict[str, object], status: int, code: str
) -> None:
    identity.return_value = httpx.Response(200, json={**CLAIMS, **changed})
    response = client.get(SESSION, headers=AUTH)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert response.headers["cache-control"] == "no-store"
    identity.assert_called_once_with("teste")


def test_indisponibilidade_nao_fica_em_cache(client: TestClient, identity: Mock) -> None:
    identity.side_effect = [
        httpx.ReadTimeout("tempo excedido"),
        httpx.Response(502),
        httpx.Response(200, json=CLAIMS),
    ]
    for _ in range(2):
        response = client.get(SESSION, headers=AUTH)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "identidade_indisponivel"
        assert response.headers["cache-control"] == "no-store"
    assert client.get(SESSION, headers=AUTH).status_code == 200


def test_cache_por_hash_ate_exp_ou_30s(identity: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    now = 100
    monkeypatch.setattr(service, "time", Mock(monotonic=lambda: now, time=lambda: now))
    api = app.create_app(None, API, common=COMMON)
    identity.return_value = httpx.Response(200, json={**CLAIMS, "exp": 132})
    with TestClient(api) as client:
        for instant in (100, 129):
            now = instant
            response = client.get(SESSION, headers=AUTH)
            assert response.headers["cache-control"] == "no-store"
            assert response.json() == {
                "username": "ana",
                "email": CLAIMS["email"],
                "roles": ["outro", "odb-admin"],
            }
        identity.assert_called_once_with("teste")
        assert list(api.state.admin._sessions) == [hashlib.sha256(b"teste").digest()]
        now = 130
        assert client.get(SESSION, headers=AUTH).status_code == 200
        assert identity.call_count == 2
        now = 132
        assert client.get(SESSION, headers=AUTH).status_code == 401
        assert identity.call_count == 3


def test_teto_por_ip_antes_da_introspeccao(client: TestClient, identity: Mock) -> None:
    for i in range(60):
        assert client.get(SESSION, headers={"Authorization": f"Bearer teste{i}"}).status_code == 200
    response = client.get(SESSION, headers={**AUTH, "X-Forwarded-For": "192.0.2.1"})
    assert response.status_code == 429
    assert response.headers["cache-control"] == "no-store"
    assert int(response.headers["retry-after"]) > 0
    assert identity.call_count == 60
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/auditoria?limite=501", None),
        ("/auditoria?limite=0", None),
        ("/uso?dias=91", None),
        ("/uso?dias=0", None),
        ("/chaves", None),
        ("/chaves", {"label": "x", "days": 0}),
        ("/chaves", {"label": "x", "days": 367}),
        ("/chaves", {"label": "x", "days": True}),
        ("/chaves", {"label": "x" * 81, "days": 1}),
        ("/chaves", {"label": " ", "days": 1}),
        ("/chaves", {"label": "BI\x00", "days": 1}),
        ("/contas/situacao", {"status": "ativa", "reason": " "}),
        ("/contas/situacao", {"status": "apagada", "reason": "teste"}),
        ("/chaves/aaaaaaaa/revogar", {"reason": "x" * 201}),
    ],
)
def test_validacao(client: TestClient, path: str, body: dict[str, object] | None) -> None:
    if body is None:
        response = client.get(BASE + path, headers=AUTH)
    else:
        if not path.endswith("/revogar"):
            body = {**body, "email": "a@exemplo.org"}
        response = client.post(BASE + path, headers=AUTH, json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "requisicao_invalida"
    assert response.headers["cache-control"] == "no-store"
