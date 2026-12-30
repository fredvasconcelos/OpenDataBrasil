"""Confere o pacote do Sinesp sem Power BI Desktop, rede ou dados locais."""

import importlib.util
import json
import sys
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

CAMINHO = Path(__file__).resolve().parents[3] / "infrastructure/scripts/powerbi/gerar_pbit.py"
SPEC = importlib.util.spec_from_file_location("gerar_pbit", CAMINHO)
assert SPEC is not None
assert SPEC.loader is not None
gerador = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = gerador
SPEC.loader.exec_module(gerador)

MANIFESTO = "[Content_Types].xml"
TEMA = "Report/StaticResources/SharedResources/BaseThemes/CY21SU11.json"
DOCUMENTOS = {
    "UnappliedChanges",
    "DataModelSchema",
    "DiagramLayout",
    "Report/Layout",
    "Settings",
    "Metadata",
}
PARTES = DOCUMENTOS | {"Version", MANIFESTO, TEMA}
type Documentos = dict[str, Any]


@pytest.fixture(scope="module")
def modelo() -> bytes:
    conteudo = gerador.gerar_pbit(gerador.SINESP)
    assert isinstance(conteudo, bytes)
    return conteudo


@pytest.fixture
def documentos(modelo: bytes) -> Documentos:
    with ZipFile(BytesIO(modelo)) as pacote:
        return {nome: json.loads(pacote.read(nome).decode("utf-16-le")) for nome in DOCUMENTOS}


def test_pacote_reprodutivel_sem_dados(modelo: bytes) -> None:
    assert modelo == gerador.gerar_pbit(gerador.SINESP)
    with ZipFile(BytesIO(modelo)) as pacote:
        assert pacote.testzip() is None
        assert sorted(pacote.namelist()) == sorted(PARTES)
        assert all(parte.compress_type == ZIP_DEFLATED for parte in pacote.infolist())
        # O próprio teste gera o XML em memória, sem entrada externa.
        raiz = ElementTree.fromstring(pacote.read(MANIFESTO))  # noqa: S314
        espaco = "{http://schemas.openxmlformats.org/package/2006/content-types}"
        assert raiz.tag == f"{espaco}Types"
        tipos = {
            item.attrib["PartName"]: item.attrib["ContentType"]
            for item in raiz.findall(f"{espaco}Override")
        }
        assert set(tipos) == {f"/{nome}" for nome in PARTES - {MANIFESTO, TEMA}}
        assert "DataMashup" not in pacote.namelist()
        assert tipos["/UnappliedChanges"] == "application/json"
        assert json.loads(pacote.read(TEMA))["name"] == "CY21SU11"
        assert tipos["/Settings"] == tipos["/Metadata"] == "application/json"
        assert pacote.read("Version") == "1.30".encode("utf-16-le")
        for nome in DOCUMENTOS:
            assert pacote.read(nome).startswith(b"{\x00")


def test_modelo_parametro_e_ordem(documentos: Documentos) -> None:
    esquema = documentos["DataModelSchema"]
    assert esquema["name"]
    assert esquema["compatibilityLevel"] >= 1550
    modelo = esquema["model"]
    assert modelo["culture"] == modelo["sourceQueryCulture"] == "pt-BR"
    assert modelo["defaultPowerBIDataSourceVersion"] == "powerBI_V3"
    assert [t["name"] for t in modelo["tables"]] == ["Dados", "Calendario"]
    (servidor,) = modelo["expressions"]
    assert servidor["name"] == "Servidor"
    assert servidor["kind"] == "m"
    assert servidor["expression"] == (
        '"http://127.0.0.1:8010" meta [IsParameterQuery=true, Type="Text", '
        "IsParameterQueryRequired=true]"
    )
    anotacoes = {a["name"]: a["value"] for a in modelo["annotations"]}
    assert json.loads(anotacoes["PBI_QueryOrder"]) == ["Servidor", "Dados"]


def test_consulta_parquet_sem_credenciais(modelo: bytes, documentos: Documentos) -> None:
    dados = documentos["DataModelSchema"]["model"]["tables"][0]
    (particao,) = dados["partitions"]
    assert particao["mode"] == "import"
    fonte = particao["source"]
    assert fonte["type"] == "m"
    assert isinstance(fonte["expression"], list)
    consulta = """let
    Fonte = Parquet.Document(Binary.Buffer(Web.Contents(Servidor, [
        RelativePath = "api/v1/kpis/sinesp_homicidio_doloso/dados.parquet",
        Query = [level = "municipio", dimensions = "sexosinesp"]
    ])))
in
    Fonte"""
    assert "\n".join(fonte["expression"]) == consulta
    partes = gerador.decodificar_data_mashup(_mashup())
    textos = [partes.permissoes.decode("utf-8-sig"), partes.metadados.decode("utf-8-sig")]
    with ZipFile(BytesIO(modelo)) as pacote:
        for nome in PARTES - {"DataMashup"}:
            codificacao = "utf-8-sig" if nome in {MANIFESTO, TEMA} else "utf-16-le"
            textos.append(pacote.read(nome).decode(codificacao))
    with ZipFile(BytesIO(partes.pacote)) as interno:
        textos.extend(interno.read(nome).decode("utf-8-sig") for nome in interno.namelist())
    for texto in textos:
        for termo in (
            "authorization",
            "bearer",
            "basic ",
            "headers",
            "apikey",
            "api_key",
            "password",
            "senha",
            "token",
            "credential",
            "cookie",
        ):
            assert termo not in texto.casefold()


def _mashup(recorte: gerador.Recorte = gerador.SINESP) -> bytes:
    return gerador.gerar_data_mashup(recorte)


def test_tamanhos_e_versoes_ms_qdeff(modelo: bytes) -> None:
    binario = _mashup()
    partes = gerador.decodificar_data_mashup(binario)

    def campo(dados: bytes) -> bytes:
        return len(dados).to_bytes(4, "little") + dados

    versao = bytes(4)
    metadados = versao + campo(partes.metadados) + campo(partes.conteudo)
    assert binario == (
        versao + campo(partes.pacote) + campo(partes.permissoes) + campo(metadados) + campo(b"\x00")
    )
    assert partes.associacoes == b"\x00"
    with ZipFile(BytesIO(partes.conteudo)) as conteudo:
        assert conteudo.namelist() == []
    with ZipFile(BytesIO(partes.pacote)) as interno:
        assert interno.testzip() is None
        assert interno.namelist() == ["Config/Package.xml", MANIFESTO, "Formulas/Section1.m"]
        assert all(p.compress_type == ZIP_DEFLATED for p in interno.infolist())
        for xml in (
            interno.read("Config/Package.xml"),
            interno.read(MANIFESTO),
            partes.permissoes,
            partes.metadados,
        ):
            assert xml.startswith(b'\xef\xbb\xbf<?xml version="1.0" encoding="utf-8"?>')
        config = ElementTree.fromstring(interno.read("Config/Package.xml"))  # noqa: S314
        assert config.findtext("Culture") == "pt-BR"
        assert config.findtext("MinVersion") == "1.5.3296.0"
    permissoes = ElementTree.fromstring(partes.permissoes)  # noqa: S314
    assert permissoes.findtext("FirewallEnabled") == "true"
    assert permissoes.findtext("CanEvaluateFuturePackages") == "false"


def test_rejeita_bloco_invalido(modelo: bytes) -> None:
    binario = _mashup()
    partes = gerador.decodificar_data_mashup(binario)
    inicio = 16 + len(partes.pacote) + len(partes.permissoes)
    for posicao in (0, inicio):
        with pytest.raises(ValueError, match="Versão"):
            gerador.decodificar_data_mashup(binario[:posicao] + b"\x01" + binario[posicao + 1 :])
        tamanho = posicao + 4
        with pytest.raises(ValueError, match="truncado"):
            gerador.decodificar_data_mashup(
                binario[:tamanho] + b"\xff" * 4 + binario[tamanho + 4 :]
            )
    for incorreto in (binario[:2], binario[:-1], binario + b"\x00", binario[:-5] + bytes(4)):
        with pytest.raises(ValueError, match="DataMashup"):
            gerador.decodificar_data_mashup(incorreto)


def test_mesmas_consultas_nas_tres_partes(modelo: bytes, documentos: Documentos) -> None:
    esquema = documentos["DataModelSchema"]["model"]
    (servidor,) = esquema["expressions"]
    dados = esquema["tables"][0]
    alteracoes = documentos["UnappliedChanges"]
    assert alteracoes["firewallEnabled"] is True
    assert alteracoes["culture"] == esquema["sourceQueryCulture"]
    parametro, tabela = alteracoes["queries"]
    assert parametro["text"] == [servidor["expression"]]
    assert parametro["loadAsTableDisabled"] is True
    assert tabela["text"] == dados["partitions"][0]["source"]["expression"]
    assert tabela["isDirectQuery"] is False
    for consulta, origem in ((parametro, servidor), (tabela, dados)):
        assert consulta["name"] == origem["name"]
        assert consulta["lineageTag"] == origem["lineageTag"]
        anotacoes = {a["name"]: a["value"] for a in origem["annotations"]}
        assert consulta["navigationStepName"] == anotacoes["PBI_NavigationStepName"] == "Navigation"
        assert consulta["resultType"] == anotacoes["PBI_ResultType"]
    partes = gerador.decodificar_data_mashup(_mashup())
    with ZipFile(BytesIO(partes.pacote)) as interno:
        secao = interno.read("Formulas/Section1.m").decode("utf-8")
    assert secao == (
        "section Section1;\r\n\r\nshared Servidor = "
        + servidor["expression"]
        + ";\r\n\r\nshared Dados = "
        + "\n".join(tabela["text"])
        + ";"
    )


def test_metadados_por_consulta(modelo: bytes, documentos: Documentos) -> None:
    partes = gerador.decodificar_data_mashup(_mashup())
    raiz = ElementTree.fromstring(partes.metadados)  # noqa: S314
    assert raiz.tag == "LocalPackageMetadataFile"
    itens = raiz.findall("Items/Item")
    assert len(itens) == 3
    entradas = {
        (item.findtext("ItemLocation/ItemType"), item.findtext("ItemLocation/ItemPath")): {
            e.attrib["Type"]: e.attrib["Value"] for e in item.findall("StableEntries/Entry")
        }
        for item in itens
    }
    assert entradas["AllFormulas", ""]["Relationships"] == "sAAAAAA=="
    for consulta in documentos["UnappliedChanges"]["queries"]:
        valores = entradas["Formula", "Section1/" + consulta["name"]]
        assert valores["IsPrivate"] == valores["FillEnabled"] == "l0"
        assert valores["NavigationStepName"] == "s" + consulta["navigationStepName"]
        assert valores["ResultType"] == "s" + consulta["resultType"]
    servidor = entradas["Formula", "Section1/Servidor"]
    assert servidor["LoadToReportDisabled"] == "l1"
    assert servidor["FillToDataModelEnabled"] == "l0"
    assert servidor["FillObjectType"] == "sConnectionOnly"
    dados = entradas["Formula", "Section1/Dados"]
    assert dados["FillToDataModelEnabled"] == "l1"
    assert dados["IsDirectQuery"] == "l0"
    assert json.loads(dados["FillColumnNames"][1:]) == [c.nome for c in gerador.SINESP.colunas]


@pytest.mark.parametrize(
    "nome", ["Pulse_CoEDashboard.pbit", "Simple.pbit", "AzureBlobStorageAnalytics.pbit"]
)
def test_referencia_local_opcional(nome: str, modelo: bytes) -> None:
    caminho = Path("/tmp/odb-pbit-ref") / nome  # noqa: S108 - pasta de referências da tarefa
    if not caminho.is_file():
        pytest.skip(f"Referência local ausente em {caminho}.")
    with ZipFile(caminho) as pacote:
        if nome == "Pulse_CoEDashboard.pbit" and "DataMashup" not in pacote.namelist():
            assert pacote.read("Version").decode("utf-16-le") == "1.30"
            alteracoes = json.loads(pacote.read("UnappliedChanges").decode("utf-16-le"))
            esquema = json.loads(pacote.read("DataModelSchema").decode("utf-16-le"))["model"]
            parametro = esquema["expressions"][0]
            tabela = esquema["tables"][0]
            assert alteracoes["queries"][0]["text"] == [parametro["expression"]]
            assert (
                alteracoes["queries"][1]["text"] == tabela["partitions"][0]["source"]["expression"]
            )
            return
        partes = gerador.decodificar_data_mashup(pacote.read("DataMashup"))
    with ZipFile(BytesIO(partes.pacote)) as interno:
        assert interno.read("Formulas/Section1.m").startswith(b"section Section1;\r\n\r\nshared ")
    assert b"<LocalPackageMetadataFile " in partes.metadados
    assert partes.associacoes
    geradas = gerador.decodificar_data_mashup(_mashup())
    assert partes.permissoes == geradas.permissoes
    assert partes.conteudo == geradas.conteudo
    with ZipFile(BytesIO(partes.pacote)) as referencia, ZipFile(BytesIO(geradas.pacote)) as atual:
        assert referencia.namelist() == atual.namelist()
        assert referencia.read(MANIFESTO) == atual.read(MANIFESTO)
        if nome == "Simple.pbit":
            config = referencia.read("Config/Package.xml")
            assert config.replace(b"en-GB", b"pt-BR") == atual.read("Config/Package.xml")


def test_recorte_sem_detalhamento_preserva_xml_e_tamanhos() -> None:
    nome = 'Município & "região"'
    recorte = replace(
        gerador.SINESP,
        detalhamentos=(),
        colunas=(gerador.Coluna(nome, "String"),),
        medidas=(),
        calendario=False,
    )
    partes = gerador.decodificar_data_mashup(_mashup(recorte))
    with ZipFile(BytesIO(partes.pacote)) as interno:
        secao = interno.read("Formulas/Section1.m")
        assert b'Query = [level = "municipio"]' in secao
        assert b"dimensions" not in secao
    raiz = ElementTree.fromstring(partes.metadados)  # noqa: S314
    colunas = raiz.find(".//Entry[@Type='FillColumnNames']")
    assert colunas is not None
    assert json.loads(colunas.attrib["Value"][1:]) == [nome]


def test_colunas_do_parquet_na_ordem_e_sem_soma_implicita(documentos: Documentos) -> None:
    colunas = documentos["DataModelSchema"]["model"]["tables"][0]["columns"]
    assert [(c["name"], c["dataType"]) for c in colunas] == [
        ("row_id", "int64"),
        ("geography_key", "string"),
        ("territorio", "string"),
        ("uf", "string"),
        ("periodo", "string"),
        ("Sexo", "string"),
        ("valor", "int64"),
        ("status", "string"),
        ("unidade", "string"),
        ("value_exact", "string"),
        ("source_table_id", "string"),
        ("sexosinesp_code", "string"),
        ("sexosinesp_category_key", "string"),
        ("block_id", "string"),
        ("kpi_id", "string"),
        ("indicator_id", "string"),
        ("release_id", "string"),
        ("sexosinesp_e_total", "boolean"),
        ("periodo_inicio", "dateTime"),
        ("periodo_fim", "dateTime"),
        ("periodo_rotulo", "string"),
        ("ano", "int64"),
    ]
    assert {c["name"] for c in colunas if c.get("isHidden")} == {
        "row_id",
        "value_exact",
        "source_table_id",
        "block_id",
        "kpi_id",
        "indicator_id",
        "release_id",
        "sexosinesp_category_key",
    }
    for coluna in colunas:
        assert coluna["sourceColumn"] == coluna["name"]
        assert coluna["summarizeBy"] == "none"
        if coluna["dataType"] == "dateTime":
            assert coluna["formatString"] == "Short Date"


def test_calendario_dax_e_relacao(documentos: Documentos) -> None:
    modelo = documentos["DataModelSchema"]["model"]
    calendario = modelo["tables"][1]
    (particao,) = calendario["partitions"]
    assert particao["source"] == {
        "type": "calculated",
        "expression": "CALENDAR(MIN(Dados[periodo_inicio]), MAX(Dados[periodo_fim]))",
    }
    data, *calculadas = calendario["columns"]
    assert data["name"] == "Date"
    assert data["type"] == "calculatedTableColumn"
    assert data["dataType"] == "dateTime"
    assert data["sourceColumn"] == "[Date]"
    assert data["formatString"] == "Short Date"
    assert all(c["type"] == "calculated" for c in calculadas)
    assert {c["name"]: (c["dataType"], c["expression"]) for c in calculadas} == {
        "Ano": ("int64", "YEAR([Date])"),
        "Mês": ("int64", "MONTH([Date])"),
        "Nome do mês": ("string", 'FORMAT([Date], "mmmm", "pt-BR")'),
        "Ano-mês": ("string", 'FORMAT([Date], "yyyy-MM")'),
    }
    (relacao,) = modelo["relationships"]
    assert (relacao["fromTable"], relacao["fromColumn"]) == ("Dados", "periodo_inicio")
    assert (relacao["toTable"], relacao["toColumn"]) == ("Calendario", "Date")
    assert (relacao["fromCardinality"], relacao["toCardinality"]) == ("many", "one")


def test_medidas_separam_total_das_categorias(documentos: Documentos) -> None:
    medidas = documentos["DataModelSchema"]["model"]["tables"][0]["measures"]
    assert all(m["description"].strip() for m in medidas)
    assert {m["name"]: m["expression"] for m in medidas} == {
        "Total oficial": "CALCULATE(SUM(Dados[valor]), Dados[sexosinesp_e_total] = TRUE())",
        "Soma das categorias": "CALCULATE(SUM(Dados[valor]), Dados[sexosinesp_e_total] = FALSE())",
        "Municípios com registro": (
            "CALCULATE(DISTINCTCOUNT(Dados[geography_key]), "
            "Dados[sexosinesp_e_total] = TRUE(), Dados[valor] > 0)"
        ),
    }


def test_pagina_em_branco_e_diagrama(documentos: Documentos) -> None:
    relatorio = documentos["Report/Layout"]
    (pagina,) = relatorio["sections"]
    assert pagina["displayName"] == "Visão geral"
    assert pagina["visualContainers"] == []
    assert json.loads(pagina["filters"]) == []
    assert json.loads(pagina["config"]) == {}
    assert json.loads(relatorio["config"])["activeSectionIndex"] == 0
    (diagrama,) = documentos["DiagramLayout"]["diagrams"]
    assert {no["nodeIndex"] for no in diagrama["nodes"]} == {"Dados", "Calendario"}
    assert documentos["Settings"]["Version"] == 3
    assert documentos["Metadata"]["Version"] == 5


def test_recorte_define_visibilidade_medidas_e_calendario() -> None:
    recorte = replace(
        gerador.SINESP,
        colunas=(gerador.Coluna("row_id", "UInt32"),),
        medidas=(),
        calendario=False,
    )
    with ZipFile(BytesIO(gerador.gerar_pbit(recorte))) as pacote:
        modelo = json.loads(pacote.read("DataModelSchema").decode("utf-16-le"))["model"]
        (dados,) = modelo["tables"]
        (coluna,) = dados["columns"]
        assert not coluna.get("isHidden")
        assert dados["measures"] == []
        assert modelo["relationships"] == []
    with pytest.raises(ValueError, match="periodo_inicio"):
        gerador.gerar_pbit(replace(recorte, calendario=True))


def test_recorte_populacao_ordena_idade_e_formata_medidas() -> None:
    modelo = gerador.gerar_pbit(gerador.POPULACAO)
    with ZipFile(BytesIO(modelo)) as pacote:
        assert "DataMashup" not in pacote.namelist()
        esquema = json.loads(pacote.read("DataModelSchema").decode("utf-16-le"))["model"]
    dados = next(t for t in esquema["tables"] if t["name"] == "Dados")
    colunas = {c["name"]: c for c in dados["columns"]}
    assert colunas["Idade"]["sortByColumn"] == "Idade inicial"
    ordem = colunas["Idade inicial"]
    # Coluna da consulta M, não DAX: a DAX criaria dependência circular com "Idade".
    assert "type" not in ordem
    assert ordem["sourceColumn"] == "Idade inicial"
    assert ordem["dataType"] == "int64"
    assert ordem["isHidden"] is True
    fonte = "\n".join(dados["partitions"][0]["source"]["expression"])
    assert '#"Idade inicial" = Table.AddColumn(Fonte, "Idade inicial", each if' in fonte
    assert fonte.endswith('in\n    #"Idade inicial"')
    assert 'Query = [level = "municipio", dimensions = "c2,c287"]' in fonte
    assert "populacao_sexo_idade/dados.parquet" in fonte
    medidas = {m["name"]: m for m in dados["measures"]}
    assert medidas["População"]["formatString"] == "#,0"
    assert medidas["Mulheres (%)"]["formatString"] == "0.0%"
    assert "MAX(Dados[ano])" in medidas["População"]["expression"]
    assert any(t["name"] == "Calendario" for t in esquema["tables"])
    assert gerador.RECORTES["populacao"] is gerador.POPULACAO
