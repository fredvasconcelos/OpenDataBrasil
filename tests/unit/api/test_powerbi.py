"""Contrato HTTP do modelo público, com catálogo local e sem acesso à Gold."""

import asyncio
import gzip
import io
import json
import zipfile
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from odb_api.app import create_app
from odb_api.bi_catalog import BiCatalog
from odb_api.config import ApiSettings
from odb_api.deps import ApiDeps
from odb_api.external import service
from odb_api.gold import GoldGateway
from odb_api.kpis import KpiService
from odb_api.release import ReleaseResolver
from odb_api.routes.powerbi import modelo_pbit, modelo_zip
from odb_catalog.publication import Release
from odb_semantics.bi import ARQUIVO_BI, BI_FILE
from tests.unit.api.test_bi_catalog import ARQUIVO, CONFERE, RID, _gravar
from tests.unit.api.test_export_bi import _assert_package
from tests.unit.api.test_external import API, AUTH, COMMON, TOKEN, usage  # noqa: F401

MODELO = "/api/v1/kpis/base/modelo.pbit"
PACOTE = "/api/v1/kpis/base/modelo.zip"
ROTAS = (MODELO, PACOTE)
ORIGEM = "https://api.exemplo.org"


@pytest.fixture
def cliente(tmp_path: Path, usage: Mock) -> Iterator[TestClient]:  # noqa: F811
    release = Release(RID, "demografia", "active", "teste", {})
    gold = Mock(spec_set=GoldGateway)
    kpis = Mock(spec_set=KpiService)
    for metodo in (gold.execute, gold.count_plan, gold.run_plan, kpis.export_rows):
        metodo.side_effect = AssertionError("O modelo não pode consultar a Gold.")
    # Só metadados: o pacote descreve o indicador; observações nunca são lidas.
    gold.indicators.return_value = {
        "indicador": {
            "indicator_id": "indicador",
            "name": "Indicador de teste",
            "unit": "Pessoas",
            "source_table_id": "9606",
            "dataset_id": "conjunto",
            "reference_url": "https://exemplo.org/indicador",
        }
    }
    kpis.kpi.return_value = Mock(label="População de teste")
    catalog = Mock()
    catalog.datasets.return_value = [
        {
            "source_id": "fonte",
            "license_id": "licenca",
            "license_name": "Licença de teste",
            "license_url": "https://exemplo.org/licenca",
            "conditions": "Cite a fonte.",
            "reference_url": "https://exemplo.org/tabela",
        }
    ]
    catalog.sources.return_value = [
        {"source_id": "fonte", "institution_acronym": "INST", "name": "Sistema de teste"}
    ]
    deps = ApiDeps(
        settings=API.model_copy(update={"externa_url": ORIGEM}),
        resolver=ReleaseResolver(lambda: release, ttl_s=0),
        gold=gold,
        kpis=kpis,
        catalog=catalog,
        engine=Mock(),
        bi_catalog=BiCatalog(tmp_path),
    )
    app = create_app(deps, common=COMMON)
    with TestClient(app) as cliente:
        externa = app.state.external
        externa.quotas.clock = lambda: 125.0
        externa.slots = asyncio.Semaphore(0)
        externa.verify = Mock()
        externa.quotas.check = Mock()
        externa.quotas.passthrough = Mock()
        externa.quotas.add_rows = Mock()
        yield cliente
        externa.verify.assert_not_called()
        externa.quotas.check.assert_not_called()
        externa.quotas.passthrough.assert_not_called()
        externa.quotas.add_rows.assert_not_called()
        usage.assert_not_called()
        assert {c[0] for c in gold.mock_calls} <= {"indicators"}
        assert {c[0] for c in kpis.mock_calls} <= {"kpi"}


def test_modelo_anonimo_com_cache_frio_e_sem_vagas(cliente: TestClient, tmp_path: Path) -> None:
    _gravar(tmp_path)
    assert not {modelo_pbit, modelo_zip} & (service.EXPENSIVE | service.EXPORTS)
    resposta = cliente.get(MODELO, params={"level": "municipio"})
    assert resposta.status_code == 200
    headers = resposta.headers
    assert headers["content-type"] == "application/octet-stream"
    assert headers["content-disposition"] == 'attachment; filename="base_municipio.pbit"'
    assert headers["x-odb-release"] == RID
    assert headers["x-odb-kpi"] == "base"
    assert headers["x-odb-format"] == "pbit"
    assert headers["cache-control"] == "private, no-store"
    assert not any(h.startswith(("ratelimit-", "x-odb-quota", "x-odb-rows")) for h in headers)
    with zipfile.ZipFile(io.BytesIO(resposta.content)) as pacote:
        consultas = json.loads(pacote.read("UnappliedChanges").decode("utf-16-le"))["queries"]
    assert [q["name"] for q in consultas] == ["Servidor", "Dados", "OficialUF", "OficialBrasil"]
    assert consultas[0]["text"][0].startswith(f'"{ORIGEM}"')
    # Nem cabeçalhos, nem parâmetros extras podem mudar o modelo ou inserir uma chave.
    outra = cliente.get(
        MODELO,
        params={"level": "municipio", "servidor": "https://outro.invalid"},
        headers={**AUTH, "Host": "outro.invalid", "X-Forwarded-Host": "outro.invalid"},
    )
    assert outra.content == resposta.content
    deps = cast(FastAPI, cliente.app).state.deps
    assert not deps.gold.mock_calls
    assert not deps.kpis.mock_calls


def _abrir(conteudo: bytes, arquivo: str) -> tuple[zipfile.ZipFile, dict[str, Any]]:
    pacote = _assert_package(conteudo, [arquivo])
    return pacote, json.loads(pacote.read("metadados.json"))


def test_pacote_do_modelo(cliente: TestClient, tmp_path: Path) -> None:
    _gravar(tmp_path)
    consulta = "?level=municipio&within=uf:29&periods=2024&dimensions=c1&grain=ano"
    solto = cliente.get(MODELO + consulta)
    resposta = cliente.get(PACOTE + consulta)
    assert resposta.status_code == 200, resposta.text
    headers = resposta.headers
    assert headers["content-type"] == "application/zip"
    assert headers["content-disposition"] == (
        'attachment; filename="base_municipio_ano_powerbi.zip"'
    )
    for nome in ("x-odb-release", "x-odb-kpi", "x-odb-format", "cache-control"):
        assert headers[nome] == solto.headers[nome]
    assert not any(h.startswith(("ratelimit-", "x-odb-quota", "x-odb-rows")) for h in headers)

    pacote, meta = _abrir(resposta.content, "base_municipio_ano.pbit")
    assert pacote.read("base_municipio_ano.pbit") == solto.content
    assert meta["contrato"] == "odb-export/2.0.0"
    assert meta["release"] == {"release_id": RID}
    assert meta["indicador"] == {
        "indicator_id": "indicador",
        "unit": "Pessoas",
        "source_table_id": "9606",
    }
    capa = meta["capa"]
    assert capa["titulo"] == "População de teste"
    assert capa["fonte"] == "INST — Sistema de teste, tabela 9606"
    assert capa["licenca"] == "Licença de teste. Cite a fonte."
    assert capa["licenca_url"] == "https://exemplo.org/licenca"
    assert f"release {RID[:8]}, em " in capa["citacao"]
    assert "Dados obtidos via Open Data Brasil" in capa["citacao"]
    uso = " ".join(capa["como_usar"])
    for trecho in (ORIGEM, "Básica", "/conta/chaves", "Medida Total oficial"):
        assert trecho in uso
    avisos = " ".join(capa["avisos"])
    assert "diverge" in avisos
    assert "0 de 1 linhas iguais" in avisos
    assert "diferença líquida -1" in avisos
    assert [m["method_id"] for m in meta["metodos"]] == ["conferencia_municipios"]
    assert meta["conferencia"]["classe"] == "soma_diverge"
    colunas = {linha["campo"]: linha for linha in meta["dicionario"]}
    assert {"geography_key", "Detalhe", "valor", "c1_category_key", "regiao"} <= set(colunas)
    assert colunas["valor"]["tipo"] == "inteiro (Int64)"
    assert all(linha["definicao"] for linha in colunas.values())
    provas = {linha["campo"]: linha["valor"] for linha in meta["proveniencia"]}
    assert provas["release"] == RID
    assert "within=uf:29" in provas["tabela Dados"]
    assert TOKEN not in json.dumps(meta)


@pytest.mark.parametrize("classe", ["soma_diverge", "soma_confere"])
def test_pacote_descreve_a_classe(cliente: TestClient, tmp_path: Path, classe: str) -> None:
    arquivo = ARQUIVO
    if classe == "soma_confere":
        arquivo = replace(ARQUIVO, conferencia_municipios={"indicador": CONFERE})
    _gravar(tmp_path, arquivo)
    resposta = cliente.get(PACOTE + "?level=uf")
    assert resposta.status_code == 200, resposta.text
    _, meta = _abrir(resposta.content, "base_uf.pbit")
    uso = " ".join(meta["capa"]["como_usar"])
    tabelas = [linha["campo"] for linha in meta["proveniencia"]]
    if classe == "soma_diverge":
        assert meta["modelo"]["tabelas"] == ["Dados", "OficialUF", "OficialBrasil"]
        assert "tabela OficialBrasil" in tabelas
        assert "Medida Diferença para o oficial" in uso
        assert "OficialUF" in uso
    else:
        assert meta["modelo"]["tabelas"] == ["Dados"]
        assert "a soma dos municípios confere" in uso.lower()
        assert "Diferença para o oficial" not in uso


def test_recorte_na_consulta_parquet(cliente: TestClient, tmp_path: Path) -> None:
    _gravar(tmp_path)
    resposta = cliente.get(
        MODELO + "?level=municipio&within=uf:29&periods=2024&dimensions=c1"
        "&categories=c1:b&grain=ano&correction=corr"
    )
    assert resposta.status_code == 200
    # Com grão, o nome do arquivo o inclui, para não sobrescrever o modelo de outro grão.
    assert resposta.headers["content-disposition"] == (
        'attachment; filename="base_municipio_ano.pbit"'
    )
    with zipfile.ZipFile(io.BytesIO(resposta.content)) as pacote:
        consultas = json.loads(pacote.read("UnappliedChanges").decode("utf-16-le"))["queries"]
    assert len(consultas) == 2
    consulta = "\n".join(consultas[1]["text"])
    assert 'RelativePath = "api/v1/kpis/base/dados.parquet"' in consulta
    assert (
        'Query = [level = "municipio", within = "uf:29", periods = "2024", '
        'dimensions = "c1", categories = "c1:b", grain = "ano", correction = "corr"]'
    ) in consulta


@pytest.mark.parametrize("rota", ROTAS)
def test_limite_por_ip(cliente: TestClient, tmp_path: Path, rota: str) -> None:
    _gravar(tmp_path)
    externa = cast(FastAPI, cliente.app).state.external
    externa.api = API.model_copy(update={"externa_ip_per_minute": 1})
    assert cliente.get(rota + "?level=uf").status_code == 200
    recusada = cliente.get(rota + "?level=uf", headers=AUTH)
    assert recusada.status_code == 429
    assert recusada.json()["error"]["code"] == "quota_excedida"
    assert recusada.headers["retry-after"] == "55"


@pytest.mark.parametrize("rota", ROTAS)
def test_chave_no_endereco(
    cliente: TestClient, caplog: pytest.LogCaptureFixture, rota: str
) -> None:
    resposta = cliente.get(rota, params=[("level", "uf"), ("x", TOKEN), ("x", "outra")])
    assert resposta.status_code == 400
    assert resposta.json()["error"]["code"] == "chave_na_url"
    assert TOKEN not in resposta.text + str(resposta.headers) + caplog.text


@pytest.mark.parametrize("rota", ROTAS)
def test_modelo_so_na_externa(rota: str) -> None:
    with TestClient(create_app(None, ApiSettings(mode="portal"))) as interna:
        assert interna.get(rota + "?level=uf").status_code == 404
    admin = create_app(None, ApiSettings(mode="admin"))
    assert rota.replace("base", "{kpi_id}") not in admin.openapi()["paths"]


@pytest.mark.parametrize("rota", ROTAS)
@pytest.mark.parametrize(
    ("consulta", "codigo"),
    [
        ("", "invalid_request"),
        ("level=uf&periods=20-24", "invalid_request"),
        ("level=uf&within=29", "invalid_request"),
        ("level=uf&grain=dia", "invalid_request"),
        ("level=uf&level=brasil", "semantic_rule"),
        ("level=uf&dimensions=inexistente", "semantic_rule"),
    ],
)
def test_parametros_invalidos(
    cliente: TestClient, tmp_path: Path, consulta: str, codigo: str, rota: str
) -> None:
    _gravar(tmp_path)
    resposta = cliente.get(f"{rota}?{consulta}")
    assert resposta.status_code == 422
    assert resposta.json()["error"]["code"] == codigo


@pytest.mark.parametrize("rota", ROTAS)
def test_kpi_ausente(cliente: TestClient, tmp_path: Path, rota: str) -> None:
    _gravar(tmp_path)
    resposta = cliente.get(rota.replace("base", "ausente") + "?level=uf")
    assert resposta.status_code == 404
    assert resposta.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize("rota", ROTAS)
@pytest.mark.parametrize(
    "falha", ["sem_release", "sem_leitor", "ausente", "gzip", "sha", "outro_release"]
)
def test_catalogo_indisponivel(cliente: TestClient, tmp_path: Path, falha: str, rota: str) -> None:
    deps = cast(FastAPI, cliente.app).state.deps
    if falha == "sem_release":
        _gravar(tmp_path)
        deps.resolver = ReleaseResolver(lambda: None, ttl_s=0)
    elif falha == "sem_leitor":
        deps.bi_catalog = None
    elif falha == "gzip":
        _gravar(tmp_path, dados=b"invalido")
    elif falha == "sha":
        (_gravar(tmp_path) / (BI_FILE + ".sha256")).write_text("0" * 64)
    elif falha == "outro_release":
        bruto = ARQUIVO_BI.dump_json(replace(ARQUIVO, release_id="outro"))
        _gravar(tmp_path, dados=gzip.compress(bruto, mtime=0))
    resposta = cliente.get(rota + "?level=uf")
    assert resposta.status_code == 503
    assert resposta.json()["error"]["code"] == "release_unavailable"


def test_origem_configurada(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ODB_API_EXTERNA_URL", raising=False)
    assert ApiSettings().externa_url == "https://api.opendatabrasil.org"
    monkeypatch.setenv("ODB_API_EXTERNA_URL", ORIGEM + "/")
    assert ApiSettings().externa_url == ORIGEM
    for invalida in ("https://usuario@api.exemplo.org", ORIGEM + "?x=1", ORIGEM + "#parte"):
        monkeypatch.setenv("ODB_API_EXTERNA_URL", invalida)
        with pytest.raises(ValidationError):
            ApiSettings()
