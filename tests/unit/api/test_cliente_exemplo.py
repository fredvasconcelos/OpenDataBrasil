"""Exercita o cliente distribuído no portal com respostas HTTP simuladas."""

import csv
import importlib.util
import io
import json
import sys
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from odb_api.schemas import CellOut, ColumnOut, Provenance, TableOut, TableRowOut

RAIZ = Path(__file__).resolve().parents[3]
ARQUIVO = RAIZ / "apps/portal/public/downloads/opendatabrasil_api.py"
KPI = "populacao_estimada"
CHAVE = "teste-" * 6
ROTA_TABELA = "/api/v1/kpis/{kpi_id}/table"


@pytest.fixture
def cliente(monkeypatch):
    spec = importlib.util.spec_from_file_location("opendatabrasil_api", ARQUIVO)
    assert spec is not None
    assert spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    monkeypatch.setenv("ODB_CHAVE", CHAVE)
    monkeypatch.delenv("ODB_API_BASE", raising=False)
    return modulo


def _pagina(inicio, fim, total, limite, *, multi=False):
    colunas = [ColumnOut(key="total", label="Total", depth=0)]
    if multi:
        colunas = [
            ColumnOut(key=f"{ano}~total", label=ano, depth=0, period=ano)
            for ano in ("2023", "2024")
        ]
    pagina = TableOut(
        kpi_id=KPI,
        indicator_id="populacao_estimada",
        level="uf",
        period="2024",
        periods=["2023", "2024"] if multi else [],
        unit="Pessoas",
        columns=colunas,
        rows=[
            TableRowOut(
                geography_key=f"uf:{11 + i}",
                name=f"Território {i}",
                uf_abbreviation="RO" if i == 0 else None,
                cells={colunas[0].key: CellOut(value=float(i), status="valid")},
            )
            for i in range(inicio, fim)
        ],
        total_rows=total,
        offset=inicio,
        limit=limite,
        provenance=Provenance(release_id="teste", tables=[]),
    )
    return io.BytesIO(pagina.model_dump_json().encode())


def _erro(pedido, status, codigo, mensagem, retry_after=None):
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    corpo = json.dumps({"error": {"code": codigo, "message": mensagem}}).encode()
    return urllib.error.HTTPError(pedido.full_url, status, mensagem, headers, io.BytesIO(corpo))


def test_tabela_pagina_pelo_total_com_limite_reduzido(cliente, monkeypatch):
    offsets = []
    monkeypatch.setenv("ODB_API_BASE", "https://api.example.test/")

    def abrir(pedido, *, timeout):
        assert timeout > 0
        assert pedido.get_method() == "GET"
        assert pedido.get_header("Authorization") == f"Bearer {CHAVE}"
        assert CHAVE not in pedido.full_url
        url = urlsplit(pedido.full_url)
        assert url.netloc == "api.example.test"
        assert url.path == ROTA_TABELA.format(kpi_id=KPI)
        query = parse_qs(url.query)
        offset = int(query.pop("offset")[0])
        assert query == {
            "level": ["uf"],
            "periods": ["2023", "2024"],
            "dimensions": ["c2", "c86"],
            "limit": ["10000"],
        }
        offsets.append(offset)
        return _pagina(offset, min(offset + 2, 5), total=5, limite=2, multi=True)

    monkeypatch.setattr(urllib.request, "urlopen", abrir)
    linhas = cliente.tabela(KPI, "uf", periods=["2023", "2024"], dimensions=["c2", "c86"])
    assert offsets == [0, 2, 4]
    assert [linha["geography_key"] for linha in linhas] == [
        f"uf:{11 + i}" for i in range(5) for _ in range(2)
    ]
    assert linhas[:2] == [
        {
            "geography_key": "uf:11",
            "name": "Território 0",
            "uf_abbreviation": "RO",
            "periodo": ano,
            "categoria": "Total",
            "categoria_key": "total",
            "profundidade": 0,
            "e_total": True,
            "value": valor,
            "status": status,
            "unit": "Pessoas",
            "kpi_id": KPI,
            "level": "uf",
        }
        for ano, valor, status in [("2023", 0.0, "valid"), ("2024", None, None)]
    ]


@pytest.mark.parametrize(("status", "codigo"), [(429, "quota_excedida"), (503, "ocupado")])
def test_retry_after_curto(cliente, monkeypatch, status, codigo):
    esperas = []
    respostas = iter(["2", "120", None])

    def abrir(pedido, *, timeout):
        retry_after = next(respostas)
        if retry_after:
            raise _erro(pedido, status, codigo, "Tente novamente.", retry_after)
        return _pagina(0, 0, total=0, limite=10_000)

    monkeypatch.setattr(urllib.request, "urlopen", abrir)
    monkeypatch.setattr(cliente.time, "sleep", esperas.append)
    assert cliente.tabela(KPI, "uf") == []
    assert esperas == [2, 120]


@pytest.mark.parametrize(
    ("status", "codigo", "chamadas"), [(422, "semantic_rule", 1), (429, "quota_excedida", 4)]
)
def test_erro_da_api_inclui_codigo_e_mensagem(cliente, monkeypatch, status, codigo, chamadas):
    pedidos = []
    esperas = []

    def abrir(pedido, *, timeout):
        pedidos.append(pedido)
        raise _erro(pedido, status, codigo, "A consulta foi recusada.", "1")

    monkeypatch.setattr(urllib.request, "urlopen", abrir)
    monkeypatch.setattr(cliente.time, "sleep", esperas.append)
    with pytest.raises(cliente.ODBError, match=rf"Erro da API \({codigo}\).*recusada\."):
        cliente.tabela(KPI, "uf")
    assert len(pedidos) == chamadas
    assert esperas == [1] * (chamadas - 1)


@pytest.mark.parametrize(("status", "codigo"), [(429, "quota_excedida"), (503, "ocupado")])
def test_retry_after_longo_orienta_quando_renova(cliente, monkeypatch, status, codigo):
    pedidos = []
    esperas = []

    def abrir(pedido, *, timeout):
        pedidos.append(pedido)
        raise _erro(pedido, status, codigo, "Tente novamente.", "121")

    monkeypatch.setattr(urllib.request, "urlopen", abrir)
    monkeypatch.setattr(cliente.time, "sleep", esperas.append)
    with pytest.raises(cliente.ODBError, match=r"renova à meia-noite.*São Paulo.*121 s"):
        cliente.tabela(KPI, "uf")
    assert len(pedidos) == 1
    assert esperas == []


def test_tabela_recusa_pagina_vazia_antes_do_total(cliente, monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: _pagina(0, 0, 1, 10_000))
    with pytest.raises(cliente.ODBError, match="antes do total informado"):
        cliente.tabela(KPI, "uf")


def test_recusa_base_http_remota_antes_do_pedido(cliente, monkeypatch):
    monkeypatch.setenv("ODB_API_BASE", "http://localhost@192.0.2.1:8000")
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: pytest.fail("Enviou a chave."))
    with pytest.raises(cliente.ODBError, match="deve usar HTTPS"):
        cliente.tabela(KPI, "uf")


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1"])
def test_aceita_http_local(cliente, monkeypatch, host):
    monkeypatch.setenv("ODB_API_BASE", f"http://{host}:8000/")

    def abrir(pedido, *, timeout):
        assert pedido.full_url.startswith(f"http://{host}:8000/")
        assert pedido.get_header("Authorization") == f"Bearer {CHAVE}"
        return _pagina(0, 0, total=0, limite=10_000)

    monkeypatch.setattr(urllib.request, "urlopen", abrir)
    assert cliente.tabela(KPI, "uf") == []


def test_exportar_grava_resposta_post(cliente, monkeypatch, tmp_path):
    destino = tmp_path / "populacao.xlsx"
    corpo = {"level": "uf", "periods": ["2024"]}

    def abrir(pedido, *, timeout):
        assert pedido.get_method() == "POST"
        assert pedido.get_header("Authorization") == f"Bearer {CHAVE}"
        assert pedido.get_header("Content-type") == "application/json"
        assert pedido.full_url == "https://api.opendatabrasil.org/api/v1/exports"
        assert json.loads(pedido.data) == {**corpo, "kpi_id": KPI, "format": "xlsx"}
        return io.BytesIO(b"arquivo exportado")

    monkeypatch.setattr(urllib.request, "urlopen", abrir)
    cliente.exportar(KPI, corpo, "xlsx", destino)
    assert destino.read_bytes() == b"arquivo exportado"
    assert corpo == {"level": "uf", "periods": ["2024"]}


def test_cli_json_e_csv_usam_a_mesma_tabela(cliente, monkeypatch, tmp_path, capsys):
    saida = tmp_path / "populacao.csv"
    consultas = []

    def abrir(pedido, *, timeout):
        assert pedido.get_method() == "GET"
        consultas.append(pedido.full_url)
        return _pagina(0, 1, total=1, limite=10_000)

    monkeypatch.setattr(urllib.request, "urlopen", abrir)
    argumentos = [str(ARQUIVO), KPI, "uf"]
    monkeypatch.setattr(sys, "argv", argumentos)
    cliente._main()
    linhas_json = json.loads(capsys.readouterr().out)
    monkeypatch.setattr(sys, "argv", [*argumentos, "--csv", str(saida)])
    cliente._main()
    with saida.open(encoding="utf-8-sig", newline="") as arquivo:
        linhas_csv = list(csv.DictReader(arquivo))
    assert len(consultas) == 2
    assert consultas[0] == consultas[1]
    assert urlsplit(consultas[0]).path == ROTA_TABELA.format(kpi_id=KPI)
    assert linhas_json[0]["periodo"] == "2024"  # sem period na coluna, vale o da resposta
    assert linhas_csv == [
        {chave: "" if valor is None else str(valor) for chave, valor in linha.items()}
        for linha in linhas_json
    ]


def test_parametros_da_tabela_no_openapi(cliente):
    contrato = json.loads(
        (RAIZ / "tests/contracts/openapi-externa.json").read_text(encoding="utf-8")
    )
    parametros = contrato["paths"][ROTA_TABELA]["get"]["parameters"]
    consulta = {p["name"]: p["schema"] for p in parametros if p["in"] == "query"}
    assert {"level", "period", "limit", "offset"} | cliente.FILTROS_TABELA <= consulta.keys()
    assert consulta["limit"]["maximum"] == cliente.LIMITE_PAGINA
    assert any(p["in"] == "path" and p["name"] == "kpi_id" for p in parametros)


def test_linha_separa_periodo_categoria_e_total(cliente):
    pagina = {"period": "2022", "unit": "Pessoas", "kpi_id": KPI, "level": "uf"}
    territorio = {
        "geography_key": "uf:29",
        "name": "Bahia",
        "uf_abbreviation": "BA",
        "cells": {"2022~c2:4": {"value": 7.0, "status": "valid"}},
    }
    total = {"key": "2022~c2:6794", "label": "2022", "depth": 0, "period": "2022"}
    homens = {"key": "2022~c2:4", "label": "2022 \u203a Homens", "depth": 1, "period": "2022"}
    cruzado = {"key": "c86:2776|c2:4", "label": "Branca \u203a Homens", "depth": 2, "period": None}
    assert cliente._linha(territorio, total, pagina)["categoria"] == "Total"
    assert cliente._linha(territorio, total, pagina)["e_total"] is True
    linha = cliente._linha(territorio, homens, pagina)
    assert (linha["categoria"], linha["categoria_key"], linha["e_total"], linha["value"]) == (
        "Homens",
        "c2:4",
        False,
        7.0,
    )
    linha = cliente._linha(territorio, cruzado, pagina)
    assert (linha["periodo"], linha["categoria"], linha["profundidade"]) == (
        "2022",
        "Branca \u203a Homens",
        2,
    )


def test_cli_repassa_as_opcoes(cliente, monkeypatch, capsys):
    consultas = []

    def abrir(pedido, *, timeout):
        consultas.append(parse_qs(urlsplit(pedido.full_url).query))
        return _pagina(0, 1, total=1, limite=10_000)

    monkeypatch.setattr(urllib.request, "urlopen", abrir)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(ARQUIVO),
            KPI,
            "uf",
            "--periods",
            "2010,2022",
            "--dimensions",
            "c2",
            "--within",
            "regiao:2",
        ],
    )
    cliente._main()
    capsys.readouterr()
    assert consultas[0]["periods"] == ["2010,2022"]
    assert consultas[0]["dimensions"] == ["c2"]
    assert consultas[0]["within"] == ["regiao:2"]
