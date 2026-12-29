"""API externa com a Gold das fixtures, sem banco, Valkey ou Keycloak reais."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
from collections.abc import Iterator
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from odb_api.app import create_app
from odb_api.config import ApiSettings
from odb_api.external import account, service
from odb_api.external.quotas import SAO_PAULO, Quotas
from odb_catalog.api_access import (
    GlobalLimits,
    IssuedKey,
    KeyIdentity,
    Plan,
    SelfServiceError,
    generate_key,
)
from odb_common.settings import Settings
from tests.unit.api.test_api import stack as gold_stack  # noqa: F401 - fixture da Gold

PREFIX, _, TOKEN = generate_key()
AUTH = {"Authorization": f"Bearer {TOKEN}"}
KEY = KeyIdentity(uuid4(), uuid4(), PREFIX, "piloto")
PATH = "/api/v1/sources"
KPI = "/api/v1/kpis/populacao_residente"
QUERY = {"indicators": ["censo_pessoas_quilombolas_sexo"], "level": "uf", "limit": 20}
EXPORT = {"kpi_id": "populacao_residente", "level": "uf", "format": "json"}
API = ApiSettings(
    mode="externa",
    rate_limit_valkey_url="valkey://teste",
    externa_page_max=3,
    trusted_proxies=("192.0.2.0/24",),
    response_cache_mb=1,
    keycloak_userinfo_url="http://keycloak/userinfo",
)
COMMON = Settings(access_api_password=SecretStr("teste"))
PLAN = Plan("piloto", "Teste", 30, 5, 2000, 500_000)
GLOBAL = GlobalLimits(60, 5000, 1)
# Cliente, userinfo falso, conta atual, sessão da conta e ``sub`` do Keycloak.
Login = tuple[TestClient, Mock, Mock, Mock, UUID]


class FakeValkey:
    def __init__(self) -> None:
        self.store: dict[str, int] = {}
        self.fail = False

    def pipeline(self, transaction: bool) -> Pipeline:
        assert transaction
        return Pipeline(self)

    async def aclose(self) -> None:
        pass


class Pipeline:
    def __init__(self, client: FakeValkey) -> None:
        self.client = client
        self.ops: list[tuple[str, int | None]] = []

    async def __aenter__(self) -> Pipeline:
        return self

    async def __aexit__(self, *_: object) -> None:
        pass

    def incr(self, key: str) -> None:
        self.incrby(key, 1)

    def incrby(self, key: str, amount: int) -> None:
        self.ops.append((key, amount))

    def expire(self, key: str, seconds: int) -> None:
        assert seconds > 0
        self.ops.append((key, None))

    def get(self, key: str) -> None:
        self.ops.append((key, 0))

    async def execute(self) -> list[object]:
        if self.client.fail:
            raise ConnectionError
        out: list[object] = []
        store = self.client.store
        for key, amount in self.ops:
            if amount is None:
                out.append(True)
            else:
                if amount:
                    store[key] = store.get(key, 0) + amount
                out.append(store.get(key))
        return out


@pytest.fixture
def usage(monkeypatch: pytest.MonkeyPatch) -> Mock:
    usage = Mock()
    monkeypatch.setattr(service, "record_usage", usage)
    monkeypatch.setattr(service, "valkey_client", lambda _: FakeValkey())
    return usage


@pytest.fixture
def client(gold_stack: dict[str, Any], usage: Mock) -> Iterator[TestClient]:  # noqa: F811
    deps = replace(cast(FastAPI, gold_stack["client"].app).state.deps, settings=API, closers=[])
    with TestClient(create_app(deps, common=COMMON), client=("192.0.2.1", 50000)) as client:
        external = cast(FastAPI, client.app).state.external
        external.verifier.verify = Mock(side_effect=lambda token: KEY if token == TOKEN else None)
        external.quotas.clock = lambda: 125.0
        yield client


def test_startup_guards(tmp_path: Path) -> None:
    with (
        pytest.raises(ValueError, match="VALKEY_URL"),
        TestClient(
            create_app(None, API.model_copy(update={"rate_limit_valkey_url": ""}), common=COMMON)
        ),
    ):
        pass
    with (
        pytest.raises(ValueError, match="ACCESS_API_PASSWORD"),
        TestClient(create_app(None, API, common=Settings(access_api_password=SecretStr("")))),
    ):
        pass
    wrong = COMMON.model_copy(update={"api_plans_path": str(tmp_path / "ausente")})
    with pytest.raises(FileNotFoundError), TestClient(create_app(None, API, common=wrong)):
        pass


def test_documentacao_publica(client: TestClient, usage: Mock) -> None:
    page = client.get("/docs")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert "no-store" in page.headers["cache-control"]
    assert '<html lang="pt-BR">' in page.text
    assert "<title>API externa — documentação interativa</title>" in page.text
    assert 'href="/docs/static/swagger-ui.css?v=5.36.0"' in page.text
    assert "cdn." not in page.text
    assert "://" not in page.text
    assert re.findall(r"<script\b.*?</script>", page.text, re.DOTALL) == [
        '<script defer src="/docs/static/swagger-ui-bundle.js?v=5.36.0"></script>',
        '<script defer src="/docs/static/init.js?v=5.36.0"></script>',
    ]
    assert client.get("/redoc").status_code == 404
    assert client.get("/docs/oauth2-redirect").status_code == 404
    usage.assert_not_called()


def test_arquivos_da_documentacao(client: TestClient, usage: Mock) -> None:
    base = "/docs/static/"
    for name in ("swagger-ui.css", "swagger-ui-bundle.js", "init.js"):
        response = client.get(f"{base}{name}?v=5.36.0")
        assert response.status_code == 200
        assert response.content
        mime = "text/css" if name.endswith(".css") else "text/javascript"
        assert response.headers["content-type"].split(";")[0] == mime
        assert response.headers["cache-control"] == "public, max-age=604800"
    init = client.get(base + "init.js").text
    assert 'url: "/openapi.json"' in init
    assert "persistAuthorization: false" in init
    assert "validatorUrl: null" in init
    for name in (
        "",
        "LICENSE",
        "NOTICE",
        "VERSION.md",
        "swagger-ui-bundle.js.LICENSE.txt",
        "swagger-ui-bundle.js.map",
        "init.js/",
        # Codificar os pontos preserva o segmento ../ que o HTTPX normalizaria antes do envio.
        "%2e%2e/",
        "../logo-open-data-brasil.png",
        "%2e%2e%2flogo-open-data-brasil.png",
        "%2e%2e%5cinit.js",
    ):
        denied = client.get(f"{base}{name}?v=5.36.0", follow_redirects=False)
        assert denied.status_code == 404, name
        assert "no-store" in denied.headers["cache-control"]
    usage.assert_not_called()


def test_openapi_externo_publico(client: TestClient, usage: Mock) -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    spec = response.json()
    schemes = spec["components"]["securitySchemes"]
    assert set(schemes) == {"chave", "keycloak"}
    for scheme in schemes.values():
        assert scheme["type"] == "http"
        assert scheme["scheme"] == "bearer"
    assert "/conta/chaves" in schemes["chave"]["description"]
    assert "odb_..." in schemes["chave"]["description"]
    paths = spec["paths"]
    assert not any(path.startswith("/docs") for path in paths)
    assert "security" not in paths["/health"]["get"]
    assert paths[PATH]["get"]["security"] == [{"chave": []}]
    assert paths["/api/v1/conta"]["get"]["security"] == [{"keycloak": []}]
    usage.assert_not_called()


def test_documentacao_conta_so_no_limite_por_ip(client: TestClient, usage: Mock) -> None:
    external = cast(FastAPI, client.app).state.external
    paths = ("/docs", "/docs/static/init.js?v=5.36.0", "/openapi.json")
    external.api = API.model_copy(update={"externa_ip_per_minute": len(paths)})
    for path in paths:
        response = client.get(path, headers=AUTH)
        assert response.status_code == 200
        assert "ratelimit-remaining" not in response.headers
    for path in paths:
        assert client.get(path).status_code == 429
    external.verifier.verify.assert_not_called()
    usage.assert_not_called()


def test_authentication_and_scope(client: TestClient, usage: Mock) -> None:
    assert client.get("/health").status_code == 200
    for path in ("portal/index", "portal/navigation", "metrics/summary", "contas/meta"):
        assert client.get("/api/v1/" + path).status_code == 404
    errors = []
    for value in ("", "Basic teste", "Bearer jwt", "Bearer odb_invalida"):
        denied = client.get(PATH, headers={"Authorization": value})
        assert denied.status_code == 401
        assert denied.headers["www-authenticate"] == "Bearer"
        assert denied.json()["error"]["code"] == "nao_autorizado"
        errors.append(denied.text)
    assert len(set(errors)) == 1
    leaked = client.get(PATH, params=[("x", TOKEN), ("x", "outra")], headers=AUTH)
    assert leaked.status_code == 400
    assert leaked.json()["error"]["code"] == "chave_na_url"
    assert TOKEN not in leaked.text
    usage.assert_not_called()
    response = client.get(PATH, headers={**AUTH, "Origin": "http://localhost:3000"})
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
    assert response.headers["ratelimit-limit"] == "30"
    assert response.headers["ratelimit-remaining"] == "29"
    assert response.headers["ratelimit-reset"] == "55"
    assert response.headers["x-odb-quota-day-remaining"] == "1999"
    assert response.headers["x-odb-rows-day-remaining"] == "500000"
    assert usage.call_args.args[3:] == (0, len(response.content))
    assert usage.call_args.kwargs["touch"]
    assert client.get(PATH, headers=AUTH).status_code == 200
    external = cast(FastAPI, client.app).state.external
    assert external.verifier.verify.call_count == 2
    assert list(external._keys) == [hashlib.sha256(TOKEN.encode()).digest()]
    assert not usage.call_args.kwargs["touch"]
    assert TOKEN not in str(external.quotas.client.store)
    usage.side_effect = RuntimeError
    assert client.get(PATH, headers=AUTH).status_code == 200


def test_cache_lifetime_and_usage(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, usage: Mock
) -> None:
    now = 100.0
    monkeypatch.setattr(service, "time", Mock(monotonic=lambda: now))
    verifier = cast(FastAPI, client.app).state.external.verifier.verify
    assert client.get(PATH, headers=AUTH).status_code == 200
    now += 29
    assert client.get(PATH, headers=AUTH).status_code == 200
    assert verifier.call_count == 1
    now += 1
    assert client.get(PATH, headers=AUTH).status_code == 200
    assert verifier.call_count == 2
    assert not usage.call_args.kwargs["touch"]
    now += 30
    assert client.get(PATH, headers=AUTH).status_code == 200
    assert usage.call_args.kwargs["touch"]


def test_expired_key(client: TestClient) -> None:
    external = cast(FastAPI, client.app).state.external
    external.verifier.verify = Mock(return_value=replace(KEY, expires_at=datetime.now(UTC)))
    assert client.get(PATH, headers=AUTH).status_code == 401


@pytest.mark.parametrize("fail", [False, True])
def test_ip_failures_block_before_verification_and_reset(
    client: TestClient, usage: Mock, fail: bool
) -> None:
    external = cast(FastAPI, client.app).state.external
    external.api = API.model_copy(update={"externa_auth_failures_per_10min": 2})
    external.quotas.client.fail = fail
    verifier = external.verifier.verify
    # O proxy confiável acrescenta o IP do cliente ao fim da cadeia.
    for first in ("203.0.113.1", "203.0.113.2"):
        headers = {
            "X-Forwarded-For": f"{first}, 198.51.100.1",
            "Authorization": f"Bearer {generate_key()[2]}",
        }
        assert client.get(PATH, headers=headers).status_code == 401
    blocked = {**AUTH, "X-Forwarded-For": "198.51.100.1"}
    response = client.get(PATH, headers=blocked)
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "quota_excedida"
    assert response.headers["retry-after"] == "475"
    assert verifier.call_count == 2
    usage.assert_not_called()
    assert client.get("/health", headers=blocked).status_code == 200
    assert client.get(PATH, headers={**AUTH, "X-Forwarded-For": "198.51.100.2"}).status_code == 200
    external.quotas.clock = lambda: 599.0
    assert client.get(PATH, headers=blocked).status_code == 429
    external.quotas.clock = lambda: 600.0
    assert client.get(PATH, headers=blocked).status_code == 200


@pytest.mark.parametrize("fail", [False, True])
def test_ip_minute_covers_authenticated_and_anonymous_requests(
    client: TestClient, fail: bool
) -> None:
    external = cast(FastAPI, client.app).state.external
    external.api = API.model_copy(update={"externa_ip_per_minute": 2})
    external.quotas.client.fail = fail
    assert client.get(PATH, headers=AUTH).status_code == 200
    assert client.get(PATH).status_code == 401
    response = client.get(PATH, headers={"Authorization": "Bearer odb_invalida"})
    assert response.status_code == 429
    assert response.headers["retry-after"] == "55"
    assert external.verifier.verify.call_count == 1
    external.quotas.clock = lambda: 180.0
    assert client.get(PATH, headers=AUTH).status_code == 200


def test_ip_windows_shared_by_instances() -> None:
    store = FakeValkey()
    a = Quotas(store, GLOBAL, lambda: 125)
    b = Quotas(store, GLOBAL, lambda: 125)
    ip = "198.51.100.1"
    assert asyncio.run(a.check_ip(ip, 1, 1)) == 0
    assert asyncio.run(b.check_ip(ip, 1, 1)) == 55
    asyncio.run(a.auth_failed(ip))
    assert asyncio.run(b.check_ip(ip, 1, 1)) == 475


def test_datasets(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    catalog = cast(FastAPI, client.app).state.deps.catalog
    row = catalog.datasets()[0]
    rows = [row, {**row, "dataset_id": "aberto", "access_classification": "public_authorized"}]
    monkeypatch.setattr(
        catalog,
        "datasets",
        lambda name=None: [r for r in rows if name is None or r["dataset_id"] == name],
    )
    base = "/api/v1/datasets"
    assert [r["dataset_id"] for r in client.get(base, headers=AUTH).json()] == ["aberto"]
    assert client.get(base + "/aberto", headers=AUTH).status_code == 200
    hidden = client.get(base + "/" + row["dataset_id"], headers=AUTH)
    assert hidden.status_code == 404
    assert hidden.headers["ratelimit-remaining"] == "27"


def test_catalog_lists_come_paginated(client: TestClient) -> None:
    # Sem limit, a lista inteira passava do teto de bytes e voltava 413 (28/12/2026).
    cast(FastAPI, client.app).state.external.plans["piloto"] = replace(PLAN, burst=10)
    for path in ("/api/v1/indicators", "/api/v1/indicators/tree"):
        response = client.get(path, headers=AUTH)
        assert response.status_code == 200, response.text
        assert len(response.json()) == 3  # externa_page_max do teste
        total = int(response.headers["x-total-count"])
        assert total > 3
        last = client.get(f"{path}?limit=3&offset={total - 1}", headers=AUTH)
        assert len(last.json()) == 1
        assert client.get(f"{path}?limit=50", headers=AUTH).status_code == 200


def test_rows_and_limits(client: TestClient, usage: Mock) -> None:
    external = cast(FastAPI, client.app).state.external
    external.plans["piloto"] = replace(PLAN, burst=10)
    calls = [
        ("POST", "/api/v1/query", QUERY, "rows"),
        ("GET", KPI + "/table?level=uf", None, "rows"),
        ("GET", KPI + "/series?geography=brasil:1&dimensions=c2", None, "series"),
        ("GET", KPI + "/map?level=uf", None, "values"),
        ("GET", KPI + "/pivot?level=uf&rows=territorio&cols=periodo", None, "rows"),
        ("POST", "/api/v1/exports", EXPORT, "rows"),
    ]
    total = 0
    for method, path, body, field in calls:
        response = client.request(method, path, json=body, headers=AUTH)
        assert response.status_code == 200, response.text
        rows = response.json()[field]
        count = sum(len(item["points"]) for item in rows) if field == "series" else len(rows)
        if path.endswith(("/query", "table?level=uf")):
            assert count == 3
        assert count > 0
        assert usage.call_args.args[3:] == (count, len(response.content))
        total += count
        assert int(response.headers["x-odb-rows-day-remaining"]) == 500_000 - total
    assert client.get(KPI + "/map?level=uf").status_code == 401
    external.api = API.model_copy(update={"externa_max_response_bytes": 100})
    large = client.get(KPI + "/map?level=uf", headers=AUTH)
    assert large.status_code == 413
    assert large.json()["error"]["code"] == "resposta_grande"
    assert usage.call_args.args[3:] == (0, len(large.content))
    assert client.post("/api/v1/exports", json=EXPORT, headers=AUTH).status_code == 200


def test_busy_and_quota(client: TestClient, usage: Mock) -> None:
    external = cast(FastAPI, client.app).state.external
    external.slots = asyncio.Semaphore(0)
    external.plans["piloto"] = replace(PLAN, requests_per_minute=1)
    busy = client.post("/api/v1/query", json=QUERY, headers=AUTH)
    assert busy.status_code == 503
    assert busy.json()["error"]["code"] == "ocupado"
    assert busy.headers["retry-after"] == "5"
    assert busy.headers["ratelimit-remaining"] == "0"
    denied = client.get(PATH, headers=AUTH)
    assert denied.status_code == 429
    assert denied.json()["error"]["code"] == "quota_excedida"
    assert denied.headers["retry-after"] == "55"
    assert denied.headers["ratelimit-remaining"] == "0"
    assert usage.call_count == 2


@pytest.mark.parametrize(
    ("plan", "limits", "other_key", "retry"),
    [
        (replace(PLAN, burst=1), GLOBAL, False, 1),
        (replace(PLAN, requests_per_minute=1), GLOBAL, False, 55),
        (replace(PLAN, requests_per_day=1), GLOBAL, False, 115),
        (PLAN, replace(GLOBAL, requests_per_minute=1), True, 55),
        (PLAN, replace(GLOBAL, requests_per_day=1), True, 115),
    ],
)
def test_shared_windows(plan: Plan, limits: GlobalLimits, other_key: bool, retry: int) -> None:
    now = datetime(2026, 12, 27, 23, 58, 5, tzinfo=SAO_PAULO).timestamp()
    store = FakeValkey()
    a = Quotas(store, limits, lambda: now)
    b = Quotas(store, limits, lambda: now)
    assert not asyncio.run(a.check(KEY.key_id, plan)).retry_after
    key_id = uuid4() if other_key else KEY.key_id
    assert asyncio.run(b.check(key_id, plan)).retry_after == retry
    now += retry
    assert not asyncio.run(b.check(key_id, plan)).retry_after


@pytest.mark.parametrize("fail", [False, True])
@pytest.mark.parametrize(
    "plan",
    [
        replace(PLAN, burst=1),
        replace(PLAN, requests_per_minute=1),
        replace(PLAN, requests_per_day=1),
        replace(PLAN, rows_per_day=1),
    ],
)
def test_key_refusals_preserve_global_capacity(fail: bool, plan: Plan) -> None:
    store = FakeValkey()
    store.fail = fail
    quotas = Quotas(store, GlobalLimits(2, 2, 1), lambda: 125)
    first = asyncio.run(quotas.check(KEY.key_id, plan))
    assert not first.retry_after
    asyncio.run(quotas.add_rows(first, 1))
    for _ in range(3):
        assert asyncio.run(quotas.check(KEY.key_id, plan)).retry_after
    if not fail:
        counts = [v for k, v in store.store.items() if k.startswith("odb:externa:global:")]
        assert counts == [1, 1]
    assert not asyncio.run(quotas.check(uuid4(), PLAN)).retry_after
    assert asyncio.run(quotas.check(uuid4(), PLAN)).retry_after


@pytest.mark.parametrize("fail", [False, True])
def test_row_window_and_fallback(fail: bool, caplog: pytest.LogCaptureFixture) -> None:
    now = datetime(2026, 12, 27, 23, 59, 20, tzinfo=SAO_PAULO).timestamp()
    store = FakeValkey()
    quotas = Quotas(store, GLOBAL, lambda: now)
    plan = replace(PLAN, rows_per_day=10)
    quota = asyncio.run(quotas.check(KEY.key_id, plan))
    store.fail = fail
    asyncio.run(quotas.add_rows(quota, 12))
    assert quota.headers["X-ODB-Rows-Day-Remaining"] == "0"
    assert asyncio.run(quotas.check(KEY.key_id, plan)).retry_after == 40
    if fail:
        assert "Valkey indisponível (ConnectionError" in caplog.text
        store.fail = False
        now += 31
        assert asyncio.run(quotas.check(KEY.key_id, plan)).retry_after == 9
        now += 9
    else:
        now += 40
    assert not asyncio.run(quotas.check(KEY.key_id, plan)).retry_after


def jwt(client_id: str = "odb-portal") -> dict[str, str]:
    payload = json.dumps({"azp": client_id, "email": "ignorar@exemplo.org"}).encode()
    encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    return {"Authorization": f"Bearer cabecalho.{encoded}.assinatura"}


@pytest.fixture
def login(monkeypatch: pytest.MonkeyPatch, usage: Mock) -> Iterator[Login]:
    sub = uuid4()
    email = "pessoa@exemplo.org"
    info = Mock(return_value=httpx.Response(200, json={"sub": str(sub), "email": email}))

    def userinfo(request: httpx.Request) -> httpx.Response:
        assert request.url == API.keycloak_userinfo_url
        assert request.extensions["timeout"]["read"] == 3.0
        return cast(httpx.Response, info(request.headers["Authorization"]))

    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(userinfo))
    )
    current = Mock(
        email=email, display_name="Pessoa", plan="piloto", status="ativa", terms_version=None
    )
    current.usage.return_value = {"requests": 2, "rows": 15}
    now = datetime.now(UTC)
    expiration = now + timedelta(days=365)
    current.list_keys.return_value = [
        dict(
            prefix=PREFIX,
            label="BI",
            created_at=now,
            expires_at=expiration,
            revoked_at=None,
            last_used_at=None,
            state="active",
        )
    ]
    current.issue_key.return_value = IssuedKey(KEY.key_id, PREFIX, TOKEN, expiration)
    session = Mock(return_value=nullcontext(current))
    monkeypatch.setattr(account, "personal_account", session)
    with TestClient(create_app(None, API, common=COMMON), client=("198.51.100.1", 50000)) as client:
        cast(FastAPI, client.app).state.external.quotas.clock = lambda: 125.0
        yield client, info, current, session, sub


def test_untrusted_forwarded_for_cannot_bypass_shared_auth_failures(login: Login) -> None:
    client, info, _, session, _ = login
    external = cast(FastAPI, client.app).state.external
    external.api = API.model_copy(update={"externa_auth_failures_per_10min": 2})
    external.verifier.verify = Mock(return_value=None)
    assert client.get(PATH, headers={**AUTH, "X-Forwarded-For": "203.0.113.1"}).status_code == 401
    denied = client.get("/api/v1/conta", headers={**jwt("outro"), "X-Forwarded-For": "203.0.113.2"})
    assert denied.status_code == 401
    assert denied.json()["error"]["code"] == "token_invalido"
    for path in (PATH, "/api/v1/conta"):
        headers = AUTH if path == PATH else jwt()
        blocked = client.get(path, headers={**headers, "X-Forwarded-For": "203.0.113.3"})
        assert blocked.status_code == 429
        assert blocked.headers["retry-after"] == "475"
    assert external.verifier.verify.call_count == 1
    assert info.call_count == 1
    session.assert_not_called()


def test_self_service_shares_ip_minute_with_data(login: Login) -> None:
    client, info, _, session, _ = login
    external = cast(FastAPI, client.app).state.external
    external.api = API.model_copy(update={"externa_ip_per_minute": 1})
    assert client.get(PATH).status_code == 401
    response = client.post("/api/v1/conta/chaves", json={"label": "BI"}, headers=jwt())
    assert response.status_code == 429
    assert response.headers["retry-after"] == "55"
    info.assert_not_called()
    session.assert_not_called()


def test_keycloak_refusals(login: Login) -> None:
    client, info, _, session, _ = login
    for headers in ({}, AUTH, jwt("outro"), {"Authorization": "Bearer incompleto"}):
        response = client.get("/api/v1/conta", headers=headers)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "token_invalido"
    assert info.call_count == 2
    info.return_value = httpx.Response(403)
    assert client.get("/api/v1/conta", headers=jwt()).status_code == 401
    info.side_effect = httpx.ReadTimeout("tempo excedido")
    assert client.get("/api/v1/conta", headers=jwt()).status_code == 401
    session.assert_not_called()


def test_self_service_contract(login: Login, usage: Mock) -> None:
    client, info, current, session, sub = login
    base = "/api/v1/conta"
    response = client.get(base, headers=jwt())
    assert response.status_code == 200
    info.assert_called_once_with(jwt()["Authorization"])
    assert session.call_args.args[1:] == (sub, "pessoa@exemplo.org")
    profile = response.json()
    assert set(profile) == {
        "email",
        "display_name",
        "plan",
        "status",
        "terms",
        "quotas",
        "usage_today",
        "keys",
    }
    assert profile["terms"] == {"required_version": None, "accepted_version": None}
    assert profile["usage_today"] == {"requests": 2, "rows": 15}
    assert profile["quotas"] == {
        "requests_per_minute": 30,
        "burst": 5,
        "requests_per_day": 2000,
        "rows_per_day": 500_000,
    }
    assert TOKEN not in response.text
    key = profile["keys"][0]
    assert set(key) == {
        "prefix",
        "label",
        "created_at",
        "expires_at",
        "revoked_at",
        "last_used_at",
        "state",
    }
    assert datetime.fromisoformat(key["expires_at"]).tzinfo
    assert key["state"] == "active"
    external = cast(FastAPI, client.app).state.external
    external.api = API.model_copy(update={"externa_terms_version": "v1"})
    accepted = client.post(base + "/termos", json={"version": "v1"}, headers=jwt())
    assert accepted.status_code == 204
    assert not accepted.content
    current.accept_terms.assert_called_once_with("v1", "v1")
    created = client.post(base + "/chaves", json={"label": "BI"}, headers=jwt())
    assert created.status_code == 201
    assert created.json() == {"prefix": PREFIX, "key": TOKEN, "expires_at": key["expires_at"]}
    assert "no-store" in created.headers["cache-control"]
    current.issue_key.assert_called_once_with("BI", 365, "v1", 5)
    for invalid in [
        {"label": ""},
        {"label": "x" * 81},
        {"label": "BI", "days": 367},
        {"label": "x", "days": 0},
    ]:
        bad = client.post(base + "/chaves", json=invalid, headers=jwt())
        assert bad.status_code == 422
        assert bad.json()["error"]["code"] == "invalid_request"
    external._keys[b"teste"] = (100, KEY)
    revoked = client.post(f"{base}/chaves/{PREFIX}/revogar", json={"reason": None}, headers=jwt())
    assert revoked.status_code == 204
    assert not revoked.content
    current.revoke_key.assert_called_once_with(PREFIX, None)
    assert not external._keys
    usage.assert_not_called()


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("sem_conta", 403),
        ("conta_suspensa", 403),
        ("conta_vinculada_a_outro", 403),
        ("limite_de_chaves", 409),
        ("termos_pendentes", 409),
        ("termos_divergentes", 409),
        ("chave_nao_encontrada", 404),
    ],
)
def test_account_errors(login: Login, code: str, status: int) -> None:
    client, _, _, session, _ = login
    session.side_effect = SelfServiceError(code, "Recusa.")
    response = client.get("/api/v1/conta", headers=jwt())
    assert response.status_code == status
    assert response.json() == {"error": {"code": code, "message": "Recusa."}}


def test_cadastro_so_no_get_com_verificacao_do_userinfo(
    login: tuple[TestClient, Mock, Mock, Mock, UUID],
) -> None:
    client, info, _, session, sub = login
    assert isinstance(client.app, FastAPI)
    external = client.app.state.external
    external.api = API.model_copy(update={"externa_signup_plan": "piloto"})
    path = "/api/v1/conta"
    claims = {"sub": str(sub), "email": "pessoa@exemplo.org"}
    for fields in ({}, {"email_verified": False}, {"email_verified": "true"}):
        info.return_value = httpx.Response(200, json={**claims, **fields})
        denied = client.get(path, headers=jwt())
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "email_nao_verificado"
    direct = client.post(path + "/chaves", json={"label": "BI"}, headers=jwt())
    assert direct.status_code == 403
    info.return_value = httpx.Response(
        200, json={**claims, "email": "invalido", "email_verified": True}
    )
    assert client.get(path, headers=jwt()).status_code == 401
    session.assert_not_called()
    info.return_value = httpx.Response(200, json={**claims, "email_verified": True})
    assert client.get(path, headers=jwt()).status_code == 200
    session.assert_called_once_with(external.engine, sub, claims["email"], signup_plan="piloto")
    session.reset_mock()
    session.side_effect = SelfServiceError("sem_conta", "Sem conta.")
    direct = client.post(path + "/chaves", json={"label": "BI"}, headers=jwt())
    assert direct.status_code == 403
    session.assert_called_once_with(external.engine, sub, claims["email"])
    external.api = API.model_copy(update={"externa_signup_plan": ""})
    assert client.get(path, headers=jwt()).json()["error"]["code"] == "sem_conta"
    assert session.call_args.kwargs == {"signup_plan": ""}
    external.api = API.model_copy(update={"externa_signup_plan": "inexistente"})
    assert client.get(path, headers=jwt()).status_code == 503
