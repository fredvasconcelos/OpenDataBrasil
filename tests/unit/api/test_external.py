"""API externa com a Gold das fixtures, sem banco, Valkey ou Keycloak reais."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import re
import threading
import zipfile
from collections.abc import Iterator
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx
import polars as pl
import polars.selectors as cs
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from odb_api.app import create_app
from odb_api.bi_catalog import BiCatalog
from odb_api.config import ApiSettings
from odb_api.external import account, service
from odb_api.external.flat_cache import FlatCache
from odb_api.external.quotas import SAO_PAULO, Quotas
from odb_api.flat_schema import flat_columns
from odb_api.gold import NotFoundError
from odb_api.release import ReleaseResolver
from odb_api.schemas import Provenance
from odb_catalog.api_access import (
    GlobalLimits,
    IssuedKey,
    KeyIdentity,
    Plan,
    SelfServiceError,
    generate_key,
)
from odb_common.settings import Settings
from odb_query_engine import DuckDBConfig
from tests.unit.api.test_api import stack as gold_stack  # noqa: F401 - fixture da Gold
from tests.unit.api.test_bi_catalog import ARQUIVO, FICHA, _gravar

PREFIX, _, TOKEN = generate_key()
AUTH = {"Authorization": f"Bearer {TOKEN}"}
BASIC = {"Authorization": "Basic " + base64.b64encode(f"usuário:{TOKEN}".encode()).decode()}
CHALLENGE = 'Bearer, Basic realm="OpenDataBrasil", charset="UTF-8"'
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
def client(
    gold_stack: dict[str, Any],  # noqa: F811
    usage: Mock,
    tmp_path: Path,
) -> Iterator[TestClient]:
    deps = replace(cast(FastAPI, gold_stack["client"].app).state.deps, settings=API, closers=[])
    with TestClient(create_app(deps, common=COMMON), client=("192.0.2.1", 50000)) as client:
        external = cast(FastAPI, client.app).state.external
        external.flat_cache = FlatCache(tmp_path / "dados-planos", 3600)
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
    assert set(schemes) == {"chave", "basica", "keycloak"}
    for name, scheme in schemes.items():
        assert scheme["type"] == "http"
        assert scheme["scheme"] == ("basic" if name == "basica" else "bearer")
    assert "/conta/chaves" in schemes["chave"]["description"]
    assert "odb_..." in schemes["chave"]["description"]
    paths = spec["paths"]
    assert not any(path.startswith("/docs") for path in paths)
    assert "security" not in paths["/health"]["get"]
    for path in (PATH, "/api/v1/kpis/{kpi_id}/dados.{formato}"):
        assert paths[path]["get"]["security"] == [{"chave": []}, {"basica": []}]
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
        assert denied.headers["www-authenticate"] == CHALLENGE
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


def test_basica_invalida_conta_falhas_sem_expor_segredo(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    external = cast(FastAPI, client.app).state.external
    external.api = API.model_copy(update={"externa_auth_failures_per_10min": 2})
    for header in (
        BASIC["Authorization"] + "!",
        "Basic " + base64.b64encode(TOKEN.encode()).decode(),
    ):
        response = client.get(PATH, headers={"Authorization": header})
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == CHALLENGE
        assert response.json()["error"]["code"] == "nao_autorizado"
        assert TOKEN not in response.text + caplog.text
        assert header not in response.text + caplog.text
    assert client.get(PATH, headers=BASIC).status_code == 429
    external.verifier.verify.assert_not_called()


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
        if path == "/api/v1/exports":
            # Pacote ZIP (ADR-0068): as linhas ficam em dados.json, uma lista.
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                rows = json.loads(archive.read("dados.json"))
        else:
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


def test_estrela_conta_apenas_linhas_do_fato(client: TestClient, usage: Mock) -> None:
    pedido = EXPORT | {"format": "parquet", "modelo": "estrela"}
    resposta = client.post("/api/v1/exports", json=pedido, headers=AUTH)
    assert resposta.status_code == 200, resposta.text
    assert resposta.headers["X-ODB-Format"] == "parquet"
    assert resposta.headers["X-ODB-Modelo"] == "estrela"
    with zipfile.ZipFile(io.BytesIO(resposta.content)) as pacote:
        linhas = pl.read_parquet(pacote.read("fato_observacao.parquet")).height
    assert linhas > 0
    assert usage.call_args.args[3] == linhas
    assert int(resposta.headers["X-ODB-Rows-Day-Remaining"]) == PLAN.rows_per_day - linhas


def test_opcoes_powerbi_por_recorte(client: TestClient, tmp_path: Path) -> None:
    deps = cast(FastAPI, client.app).state.deps
    caminho = KPI + "/export-options?within=uf:29"
    original = client.get(caminho, headers=AUTH).json()
    assert original["powerbi"] is None
    deps.bi_catalog = BiCatalog(tmp_path)
    assert client.get(caminho, headers=AUTH).json() == original
    arquivo = replace(
        ARQUIVO, release_id=deps.resolver.current().release_id, kpis={EXPORT["kpi_id"]: FICHA}
    )
    _gravar(tmp_path, arquivo, dados=b"invalido")
    assert client.get(caminho, headers=AUTH).json() == original
    _gravar(tmp_path, arquivo)
    sugestao = {
        "classe": "soma_diverge",
        "niveis_sugeridos": ["municipio", "uf"],
        "modelo_disponivel": True,
    }
    assert client.get(caminho, headers=AUTH).json() == {**original, "powerbi": sugestao}
    _gravar(tmp_path, replace(arquivo, conferencia_municipios={}))
    deps.bi_catalog = BiCatalog(tmp_path)
    assert client.get(caminho, headers=AUTH).json()["powerbi"] == {
        "classe": None,
        "niveis_sugeridos": [],
        "modelo_disponivel": True,
    }


PLANAS = cs.ends_with("_e_total") | cs.by_name(
    "periodo_inicio", "periodo_fim", "periodo_rotulo", "ano", "regiao", require_all=False
)
CONSTANTES = ("kpi_id", "indicator_id", "release_id", "block_id")


def _sem_total(content: bytes) -> pl.DataFrame:
    """CSV como texto, sem as colunas que só os dados planos têm (ADR-0067).

    Também sem as constantes que o pacote do portal tira dos dados (ADR-0068) e que os
    dados planos mantêm para empilhar indicadores.
    """
    frame = pl.read_csv(io.BytesIO(content), infer_schema_length=0)
    return frame.drop(PLANAS, strict=False).drop(CONSTANTES, strict=False)


def _conferir_colunas(
    csv: bytes,
    parquet: bytes,
    nivel: str,
    dimensoes: tuple[tuple[str, str], ...],
    *,
    totais: frozenset[str],
    serie: str | None = None,
) -> pl.DataFrame:
    dados = pl.read_parquet(io.BytesIO(parquet))
    colunas = flat_columns(
        level=nivel,
        dimensions=dimensoes,
        totais=totais,
        tipo_valor="Int64" if dados.schema["valor"] == pl.Int64 else "Float64",
        serie_classification_id=serie,
    )
    assert pl.read_csv(io.BytesIO(csv), infer_schema_length=0).columns == dados.columns
    assert [(nome, str(tipo)) for nome, tipo in dados.schema.items()] == [
        (coluna.nome, coluna.tipo) for coluna in colunas
    ]
    return dados


def test_dados_planos_reproduzem_exportacao(client: TestClient, usage: Mock) -> None:
    params = {"level": "uf", "dimensions": "c86,c2"}
    body = {**EXPORT, "format": "csv", "dimensions": ["c86", "c2"]}
    external = cast(FastAPI, client.app).state.external
    external.api = API.model_copy(update={"externa_max_response_bytes": 100})
    zipped = client.post("/api/v1/exports", json=body, headers=AUTH)
    assert zipped.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zipped.content)) as archive:
        expected = archive.read("dados.csv")
    csv = client.get(KPI + "/dados.csv", params=params, headers=BASIC)
    assert csv.status_code == 200, csv.text
    assert csv.headers["content-type"] == "text/csv; charset=utf-8"
    assert csv.content.startswith(b"\xef\xbb\xbf")
    plano = pl.read_csv(io.BytesIO(csv.content), infer_schema_length=0)
    assert [c for c in plano.columns if c.endswith("_e_total")] == ["c86_e_total", "c2_e_total"]
    for dim in ("c86", "c2"):
        total = plano.filter(pl.col(f"{dim}_e_total") == "true")[f"{dim}_category_key"]
        assert total.n_unique() == 1
        assert total[0].startswith(f"{dim}:")
    assert _sem_total(csv.content).equals(_sem_total(expected))
    assert usage.call_args.args[3:] == (972, len(csv.content))
    parquet = client.get(KPI + "/dados.parquet", params=params, headers=AUTH)
    assert parquet.status_code == 200
    assert parquet.headers["content-type"] == "application/vnd.apache.parquet"
    assert usage.call_args.args[3:] == (972, len(parquet.content))
    for response, fmt in ((csv, "csv"), (parquet, "parquet")):
        headers = response.headers
        assert (
            headers["content-disposition"] == f'attachment; filename="populacao_residente_uf.{fmt}"'
        )
        assert headers["x-odb-release"] == "rel-1"
        assert headers["x-odb-kpi"] == "populacao_residente"
        assert headers["x-odb-format"] == fmt
        assert headers["x-odb-rows"] == "972"
    assert int(parquet.headers["x-odb-rows-day-remaining"]) == PLAN.rows_per_day - 3 * 972
    frame = _conferir_colunas(
        csv.content,
        parquet.content,
        "uf",
        (("c86", "Cor ou raça"), ("c2", "Sexo")),
        totais=frozenset({"c86", "c2"}),
    )
    assert frame.schema["c2_e_total"] == pl.Boolean
    assert frame.schema["periodo_inicio"] == pl.Date
    datas = (
        frame.select("periodo", "periodo_inicio", "periodo_rotulo", "ano").unique().sort("periodo")
    )
    assert datas.rows() == [
        ("2010", date(2010, 1, 1), "2010", 2010),
        ("2022", date(2022, 1, 1), "2022", 2022),
    ]
    assert _sem_total(frame.drop(PLANAS).write_csv().encode()).equals(_sem_total(expected))
    assert set(frame["periodo"]) == {"2010", "2022"}
    meta = json.loads(pl.read_parquet_metadata(io.BytesIO(parquet.content))["odb_metadata"])
    assert meta["filtros"]["periods"] == "todos"
    assert meta["linhas"] == frame.height
    assert len(meta["blocos"]) == 1


def test_dados_planos_parquet_por_intervalos(
    client: TestClient, usage: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O Power BI lê o Parquet aos saltos: o arquivo fica pronto e responde a ``Range``."""
    external = cast(FastAPI, client.app).state.external
    path = KPI + "/dados.parquet?level=uf&dimensions=c2"
    full = client.get(path, headers=AUTH)
    assert full.status_code == 200
    assert full.headers["accept-ranges"] == "bytes"
    assert full.headers["cache-control"] == "private, max-age=3600"
    assert "content-encoding" not in full.headers
    size = len(full.content)

    def chave() -> dict[str, int]:
        return {k: v for k, v in external.quotas.client.store.items() if str(KEY.key_id) in k}

    store = chave()
    monkeypatch.setattr(service, "FLAT_QUEUE_SECONDS", 0.1)
    # Com a fila fechada, só o arquivo pronto pode responder.
    external.slots = asyncio.Semaphore(0)
    tail = client.get(path, headers={**BASIC, "Range": "bytes=-8", "Accept-Encoding": "gzip"})
    assert tail.status_code == 206
    assert tail.content == full.content[-8:]
    assert tail.headers["content-range"] == f"bytes {size - 8}-{size - 1}/{size}"
    assert tail.headers["x-odb-rows"] == full.headers["x-odb-rows"]
    info = client.head(path, headers=BASIC)
    assert info.status_code == 200
    assert info.headers["content-length"] == str(size)
    assert info.content == b""
    head = client.get(path, headers={**AUTH, "Range": "bytes=0-3"})
    assert head.content == b"PAR1"
    # Os saltos não consomem a quota da chave nem cobram linhas de novo.
    assert chave() == store
    assert usage.call_args.args[3] == 0
    # Baixar de novo o arquivo pronto não consome a quota nem cobra as linhas.
    for _ in range(PLAN.requests_per_minute + 1):
        again = client.get(path, headers=AUTH)
        assert again.status_code == 200
    assert again.content == full.content
    assert again.headers["x-odb-rows"] == full.headers["x-odb-rows"]
    assert chave() == store
    assert usage.call_args.args[3] == 0
    assert client.get(path, headers={"Range": "bytes=0-3"}).status_code == 401
    # Outro plano ou outra consulta não reaproveitam o arquivo.
    other = client.get(path + "&periods=2022", headers={**AUTH, "Range": "bytes=0-3"})
    assert other.status_code == 503


def test_dados_planos_so_na_externa(client: TestClient, gold_stack: dict[str, Any]) -> None:  # noqa: F811
    path = KPI + "/dados.csv?level=uf"
    assert client.get(path).status_code == 401
    assert client.get(KPI + "/dados.parquet?level=uf").status_code == 401
    portal = gold_stack["client"]
    assert portal.get(path).status_code == 404
    for app in (portal.app, create_app(None, ApiSettings(mode="admin"))):
        assert "/api/v1/kpis/{kpi_id}/dados.{formato}" not in app.openapi()["paths"]
    assert client.get(KPI + "/dados.csv", headers=AUTH).status_code == 422
    assert client.get(path + "&level=brasil", headers=AUTH).status_code == 422
    assert client.get(KPI + "/dados.json?level=uf", headers=AUTH).status_code == 422


def test_dados_planos_recusam_blocos_exclusivos(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    deps = cast(FastAPI, client.app).state.deps
    cfg = deps.kpis.kpi(deps.resolver.current(), EXPORT["kpi_id"])
    exclusive = cfg.model_copy(update={"exclusive_dimensions": True})
    monkeypatch.setattr(deps.kpis, "kpi", lambda *_args: exclusive)
    response = client.get(KPI + "/dados.csv?level=uf&dimensions=c86,c2", headers=AUTH)
    assert response.status_code == 422
    assert "um endereço para cada detalhamento" in response.json()["error"]["message"]


def test_dados_planos_respeitam_tetos(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    state = cast(FastAPI, client.app).state
    path = KPI + "/dados.csv?level=uf"
    state.deps.settings = API.model_copy(update={"export_max_rows": 53})
    assert client.get(path, headers=AUTH).status_code == 413
    state.external.plans["piloto"] = replace(PLAN, rows_per_file=54)
    assert client.get(path, headers=AUTH).status_code == 200
    assert client.post("/api/v1/exports", json=EXPORT, headers=AUTH).status_code == 413
    state.external.plans["piloto"] = replace(PLAN, rows_per_file=1)
    refused = client.get(path + "&periods=2022", headers=AUTH)
    assert refused.status_code == 413
    assert refused.json()["error"]["code"] == "too_large"
    assert "limite de 1" in refused.json()["error"]["message"]
    state.external.plans["piloto"] = PLAN
    engine = state.deps.engine
    monkeypatch.setenv("ODB_DUCKDB_EXPORT_MAX_ROWS", "10")
    ceiling = DuckDBConfig.from_settings(Settings()).export_max_rows
    assert ceiling == 10
    monkeypatch.setattr(engine, "_config", replace(engine._config, export_max_rows=ceiling))
    cut = client.get(path + "&periods=2022", headers=AUTH)
    assert cut.status_code == 413
    assert "motor" in cut.json()["error"]["message"]


def test_dados_planos_municipais_em_lotes(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A fixture só publica a 9606 até UF. Em duas tabelas Delta temporárias,
    # associe as observações de teste a um município de cada UF da geografia real.
    state = cast(FastAPI, client.app).state
    deps = state.deps
    ctx = deps.resolver.current()
    indicator = deps.kpis.kpi(ctx, EXPORT["kpi_id"]).indicator
    tables = dict(ctx.release.tables)
    geo = pl.read_delta(tables["dim_geography"].storage_uri)
    towns = (
        geo.filter(pl.col("level_id") == "municipio")
        .group_by("uf_code")
        .agg(pl.col("geography_key").min().alias("municipio"))
    )
    mapping = dict(zip("uf:" + towns["uf_code"], towns["municipio"], strict=True))
    obs = (
        pl.read_delta(tables["indicator_observation"].storage_uri)
        .filter((pl.col("indicator_id") == indicator) & (pl.col("level_id") == "uf"))
        .with_columns(
            pl.col("geography_key").replace_strict(mapping),
            level_id=pl.lit("municipio"),
        )
    )
    indicators = pl.read_delta(tables["dim_indicator"].storage_uri).with_columns(
        pl.when(pl.col("indicator_id") == indicator)
        .then(pl.lit(["municipio"]))
        .otherwise(pl.col("available_levels"))
        .alias("available_levels")
    )
    for name, data in (("indicator_observation", obs), ("dim_indicator", indicators)):
        uri = tables[name].storage_uri + "-municipal"
        data.write_delta(uri)
        tables[name] = replace(tables[name], storage_uri=uri, delta_version=0)
    release = replace(ctx.release, release_id="municipal", tables=tables)
    deps.resolver = ReleaseResolver(lambda: release, ttl_s=0)
    body = {**EXPORT, "format": "csv", "level": "municipio", "dimensions": ["c2"]}
    single = client.post("/api/v1/exports", json=body, headers=AUTH)
    assert single.status_code == 200, single.text
    with zipfile.ZipFile(io.BytesIO(single.content)) as archive:
        expected = archive.read("dados.csv")
    assert not pl.read_csv(io.BytesIO(expected)).select(PLANAS).columns
    read = Mock(wraps=deps.kpis.export_rows)
    monkeypatch.setattr(deps.kpis, "export_rows", read)
    path = KPI + "/dados.csv?level=municipio&dimensions=c2"
    batched = client.get(path, headers=AUTH)
    assert batched.status_code == 200, batched.text
    assert _sem_total(batched.content).equals(_sem_total(expected))
    assert int(batched.headers["x-odb-rows"]) == len(mapping) * 2 * 3
    assert {call.kwargs["within"] for call in read.call_args_list} == set(mapping)
    assert read.call_count == len(mapping)
    parquet = client.get(path.replace(".csv", ".parquet"), headers=AUTH)
    assert parquet.status_code == 200
    dados = _conferir_colunas(
        batched.content, parquet.content, "municipio", (("c2", "Sexo"),), totais=frozenset({"c2"})
    )
    bahia = dados.filter(pl.col("geography_key") == mapping["uf:29"])
    assert bahia["regiao"].unique().to_list() == ["Nordeste"]
    assert pl.read_csv(io.BytesIO(batched.content))["regiao"].equals(dados["regiao"])
    meta = json.loads(pl.read_parquet_metadata(io.BytesIO(parquet.content))["odb_metadata"])
    assert meta["filtros"]["within"] is None
    assert len(meta["blocos"]) == 1
    assert meta["blocos"][0]["rows"] == meta["linhas"] == len(mapping) * 2 * 3
    assert meta["blocos"][0]["periods_exported"] == ["2010", "2022"]
    read.reset_mock()
    scoped = client.get(path + "&within=uf:29&periods=2022", headers=AUTH)
    assert scoped.status_code == 200
    assert scoped.headers["x-odb-rows"] == "3"
    read.assert_called_once()
    state.external.plans["piloto"] = replace(PLAN, rows_per_file=6)
    assert client.get(path, headers=AUTH).status_code == 413


def test_dados_municipais_vazios_preservam_colunas(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    deps = cast(FastAPI, client.app).state.deps
    ctx = deps.resolver.current()
    cfg = deps.kpis.kpi(ctx, EXPORT["kpi_id"])
    prov = Provenance(release_id=ctx.release_id, tables=[])
    monkeypatch.setattr(deps.kpis, "export_rows", Mock(return_value=(cfg, ["c2"], [], prov)))
    # Uma série sem Total mantém as colunas de fase e nome original mesmo sem observações.
    serie = {"serie": "teste", "classification_id": "c2", "fases": [], "originais": {}}
    monkeypatch.setattr(deps.gold, "series", Mock(return_value={cfg.indicator: serie}))
    monkeypatch.setattr(deps.gold, "total_category", Mock(side_effect=NotFoundError))
    params = {"level": "municipio", "within": "uf:29", "dimensions": "c2"}
    csv = client.get(KPI + "/dados.csv", params=params, headers=AUTH)
    parquet = client.get(KPI + "/dados.parquet", params=params, headers=AUTH)
    assert csv.status_code == parquet.status_code == 200
    dados = _conferir_colunas(
        csv.content, parquet.content, "municipio", (("c2", "Sexo"),), totais=frozenset(), serie="c2"
    )
    assert dados.is_empty()


@pytest.mark.parametrize("path", ["/api/v1/query", KPI + "/dados.csv?level=uf"])
def test_busy_and_quota(
    client: TestClient, usage: Mock, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "FLAT_QUEUE_SECONDS", 0.05)
    external = cast(FastAPI, client.app).state.external
    external.slots = asyncio.Semaphore(0)
    external.plans["piloto"] = replace(PLAN, requests_per_minute=1)
    busy = (
        client.post(path, json=QUERY, headers=AUTH)
        if path == "/api/v1/query"
        else client.get(path, headers=AUTH)
    )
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
        assert response.headers["www-authenticate"] == CHALLENGE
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


def test_dados_planos_esperam_na_fila(client: TestClient, usage: Mock) -> None:
    """Um pedido de dados planos espera a vaga em vez de receber 503 na hora."""
    external = cast(FastAPI, client.app).state.external
    external.slots = asyncio.Semaphore(0)
    portal = client.portal
    assert portal is not None
    # A vaga abre depois de 0,3 s, bem antes da espera máxima de 60 s.
    timer = threading.Timer(0.3, lambda: portal.call(external.slots.release))
    timer.start()
    response = client.get(KPI + "/dados.csv?level=uf", headers=AUTH)
    timer.join()
    assert response.status_code == 200, response.text
