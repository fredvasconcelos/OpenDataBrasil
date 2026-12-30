"""Gera um modelo do Power BI sem buscar dados nem guardar credenciais (ADR-0067)."""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from struct import Struct
from tempfile import TemporaryDirectory
from typing import NoReturn
from uuid import NAMESPACE_URL, uuid5
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


@dataclass(frozen=True)
class Coluna:
    """Campo do Parquet, na ordem da fonte."""

    nome: str
    tipo: str
    oculta: bool = False
    #: Coluna (da fonte ou calculada) que ordena esta, como "Idade" por "Idade inicial".
    ordenar_por: str | None = None


@dataclass(frozen=True)
class ColunaCalculada:
    """Coluna DAX da tabela Dados, calculada pelo Power BI depois da carga."""

    nome: str
    tipo: str
    expressao: str
    oculta: bool = False


@dataclass(frozen=True)
class ColunaM:
    """Coluna acrescentada na consulta Power Query, antes da carga.

    Serve para colunas de ordenação: uma coluna DAX calculada a partir da coluna que ela
    ordena cria dependência circular no Power BI (teste de 30/12/2026).
    """

    nome: str
    #: Tipo M, como ``Int64.Type``.
    tipo: str
    #: Expressão M de cada linha (corpo do ``each``).
    expressao: str


@dataclass(frozen=True)
class Medida:
    """Cálculo DAX definido por quem conhece a aditividade do indicador."""

    nome: str
    descricao: str
    expressao: str
    #: Formato de exibição do Power BI, como "0.0%" ou "#,0".
    formato: str | None = None


@dataclass(frozen=True)
class Recorte:
    """Consulta da ADR-0067 e metadados para a tabela Dados."""

    kpi: str
    nivel: str
    detalhamentos: tuple[str, ...]
    colunas: tuple[Coluna, ...]
    medidas: tuple[Medida, ...] = ()
    calendario: bool = False
    calculadas: tuple[ColunaCalculada, ...] = ()
    #: Colunas M, na ordem; cada uma também precisa estar em ``colunas``.
    colunas_m: tuple[ColunaM, ...] = ()


SINESP = Recorte(
    kpi="sinesp_homicidio_doloso",
    nivel="municipio",
    detalhamentos=("sexosinesp",),
    colunas=(
        Coluna("row_id", "UInt32", oculta=True),
        Coluna("geography_key", "String"),
        Coluna("territorio", "String"),
        Coluna("uf", "String"),
        Coluna("periodo", "String"),
        Coluna("Sexo", "String"),
        Coluna("valor", "Int64"),
        Coluna("status", "String"),
        Coluna("unidade", "String"),
        Coluna("value_exact", "String", oculta=True),
        Coluna("source_table_id", "String", oculta=True),
        Coluna("sexosinesp_code", "String"),
        Coluna("sexosinesp_category_key", "String", oculta=True),
        Coluna("block_id", "String", oculta=True),
        Coluna("kpi_id", "String", oculta=True),
        Coluna("indicator_id", "String", oculta=True),
        Coluna("release_id", "String", oculta=True),
        Coluna("sexosinesp_e_total", "Boolean"),
        Coluna("periodo_inicio", "Date"),
        Coluna("periodo_fim", "Date"),
        Coluna("periodo_rotulo", "String"),
        Coluna("ano", "Int32"),
    ),
    medidas=(
        Medida(
            "Total oficial",
            "Soma os homicídios dolosos apenas nas linhas de Total.",
            "CALCULATE(SUM(Dados[valor]), Dados[sexosinesp_e_total] = TRUE())",
        ),
        Medida(
            "Soma das categorias",
            "Soma os homicídios por categoria de sexo, sem incluir o Total.",
            "CALCULATE(SUM(Dados[valor]), Dados[sexosinesp_e_total] = FALSE())",
        ),
        Medida(
            "Municípios com registro",
            "Conta cada município uma vez se houver Total positivo no período selecionado.",
            "CALCULATE(DISTINCTCOUNT(Dados[geography_key]), "
            "Dados[sexosinesp_e_total] = TRUE(), Dados[valor] > 0)",
        ),
    ),
    calendario=True,
)

# Estoque (Censo): soma no último ano do contexto, nunca entre anos. O Total de cada
# classificação entra quando ela não está filtrada; filtrada, entram as categorias.
_POP_BASE = (
    "VAR ano = MAX(Dados[ano]) "
    'VAR sexo = NOT ISFILTERED(Dados[Sexo]) || SELECTEDVALUE(Dados[Sexo]) = "Total" '
    "VAR idade = (NOT ISFILTERED(Dados[Idade]) && NOT ISFILTERED(Dados[Idade inicial])) "
    '|| SELECTEDVALUE(Dados[Idade]) = "Total" '
    "RETURN CALCULATE(SUM(Dados[valor]), Dados[c2_e_total] = sexo, "
    "Dados[c287_e_total] = idade, Dados[ano] = ano)"
)

POPULACAO = Recorte(
    kpi="populacao_sexo_idade",
    nivel="municipio",
    detalhamentos=("c2", "c287"),
    colunas=(
        Coluna("row_id", "UInt32", oculta=True),
        Coluna("geography_key", "String"),
        Coluna("territorio", "String"),
        Coluna("uf", "String"),
        Coluna("periodo", "String"),
        Coluna("Sexo", "String"),
        Coluna("Idade", "String", ordenar_por="Idade inicial"),
        Coluna("valor", "Int64"),
        Coluna("status", "String"),
        Coluna("unidade", "String"),
        Coluna("value_exact", "String", oculta=True),
        Coluna("source_table_id", "String", oculta=True),
        Coluna("c2_code", "String", oculta=True),
        Coluna("c2_category_key", "String", oculta=True),
        Coluna("c287_code", "String", oculta=True),
        Coluna("c287_category_key", "String", oculta=True),
        Coluna("block_id", "String", oculta=True),
        Coluna("kpi_id", "String", oculta=True),
        Coluna("indicator_id", "String", oculta=True),
        Coluna("release_id", "String", oculta=True),
        Coluna("c2_e_total", "Boolean"),
        Coluna("c287_e_total", "Boolean"),
        Coluna("periodo_inicio", "Date"),
        Coluna("periodo_fim", "Date"),
        Coluna("periodo_rotulo", "String"),
        Coluna("ano", "Int32"),
        Coluna("Idade inicial", "Int64", oculta=True),
    ),
    colunas_m=(
        ColunaM(
            "Idade inicial",
            "Int64.Type",
            # "0 a 4 anos" -> 0; "100 anos ou mais" -> 100; Total por último.
            'if [c287_e_total] then 999 else Number.From(Text.BeforeDelimiter([Idade], " "))',
        ),
    ),
    medidas=(
        Medida(
            "População",
            "Pessoas residentes no último ano do contexto, sem somar anos nem o Total em dobro.",
            _POP_BASE,
            "#,0",
        ),
        Medida(
            "Crescimento desde 2010",
            "Variação da população entre 2010 e o último ano do contexto.",
            "VAR atual = [População] "
            "VAR base = CALCULATE([População], Dados[ano] = 2010, REMOVEFILTERS(Calendario)) "
            "RETURN IF(MAX(Dados[ano]) > 2010, DIVIDE(atual - base, base))",
            "0.0%",
        ),
        Medida(
            "Mulheres (%)",
            "Participação das mulheres na população.",
            'DIVIDE(CALCULATE([População], Dados[Sexo] = "Mulheres"), '
            'CALCULATE([População], Dados[Sexo] = "Total"))',
            "0.0%",
        ),
        Medida(
            "60 anos ou mais (%)",
            "Participação das pessoas com 60 anos ou mais na população.",
            "DIVIDE(CALCULATE([População], Dados[Idade inicial] >= 60, "
            "Dados[Idade inicial] < 999), "
            "CALCULATE([População], REMOVEFILTERS(Dados[Idade], Dados[Idade inicial])))",
            "0.0%",
        ),
    ),
    calendario=True,
)

RECORTES = {"sinesp": SINESP, "populacao": POPULACAO}

TIPOS = {
    "UInt32": "int64",
    "Int32": "int64",
    "Int64": "int64",
    "String": "string",
    "Boolean": "boolean",
    "Date": "dateTime",
}


def _id(nome: str) -> str:
    """Mantém os identificadores estáveis entre gerações do mesmo recorte."""
    return str(uuid5(NAMESPACE_URL, f"urn:opendatabrasil:pbit:{nome}"))


_XML = '<?xml version="1.0" encoding="utf-8"?>'
_TIPOS = '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
_ESPACOS = (
    'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
)
_TEMA = "Report/StaticResources/SharedResources/BaseThemes/CY21SU11.json"
_UINT32 = Struct("<I")


@dataclass(frozen=True)
class DataMashup:
    """Campos binários das seções 2.2 e 2.5 da MS-QDEFF, sem executar as consultas."""

    pacote: bytes
    permissoes: bytes
    metadados: bytes
    conteudo: bytes
    associacoes: bytes


def _bloco(*campos: bytes) -> bytes:
    """Escreve a versão zero e os tamanhos em bytes, inclusive nos metadados."""
    return _UINT32.pack(0) + b"".join(_UINT32.pack(len(c)) + c for c in campos)


def _ler_bloco(dados: bytes, quantidade: int) -> list[bytes]:
    """Recusa versões desconhecidas, campos incompletos e bytes excedentes."""
    fluxo = BytesIO(dados)

    def inteiro() -> int:
        valor = fluxo.read(_UINT32.size)
        if len(valor) != _UINT32.size:
            raise ValueError("Inteiro truncado na DataMashup.")
        return int.from_bytes(valor, "little")

    if inteiro() != 0:
        raise ValueError("Versão desconhecida na DataMashup.")
    campos = []
    for _ in range(quantidade):
        tamanho = inteiro()
        campo = fluxo.read(tamanho)
        if len(campo) != tamanho:
            raise ValueError("Campo truncado na DataMashup.")
        campos.append(campo)
    if fluxo.read(1):
        raise ValueError("Bytes excedentes na DataMashup.")
    return campos


def decodificar_data_mashup(dados: bytes) -> DataMashup:
    """Separa os ZIPs e os XMLs de uma parte DataMashup binária de um .pbit."""
    pacote, permissoes, bloco, associacoes = _ler_bloco(dados, 4)
    metadados, conteudo = _ler_bloco(bloco, 2)
    if not associacoes:
        raise ValueError("Associações de permissão ausentes na DataMashup.")
    return DataMashup(pacote, permissoes, metadados, conteudo, associacoes)


def _zip(partes: dict[str, bytes]) -> bytes:
    """Fixa as datas e mantém a ordem das partes em cada pacote."""
    destino = BytesIO()
    with ZipFile(destino, "w") as pacote:
        for nome, conteudo in partes.items():
            pacote.writestr(ZipInfo(nome), conteudo, ZIP_DEFLATED)
    return destino.getvalue()


def _json(valor: object) -> str:
    return json.dumps(valor, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class _Consulta:
    """Origem comum do M no modelo, em UnappliedChanges e na DataMashup."""

    nome: str
    linhas: list[str]
    tipo: str
    navegacao: str = "Navigation"

    def anotacoes(self) -> list[dict[str, str]]:
        return [
            {"name": "PBI_NavigationStepName", "value": self.navegacao},
            {"name": "PBI_ResultType", "value": self.tipo},
        ]

    def alteracao(self) -> dict[str, object]:
        return {
            "name": self.nome,
            "lineageTag": _id(self.nome),
            "navigationStepName": self.navegacao,
            "text": self.linhas,
            **({"isDirectQuery": False} if self.tipo == "Table" else {"loadAsTableDisabled": True}),
            "resultType": self.tipo,
        }


def _metadados(consultas: tuple[_Consulta, ...], recorte: Recorte) -> bytes:
    """Descreve as consultas sem registrar uma atualização fictícia do modelo."""
    itens = ElementTree.Element("Items")

    def adicionar(caminho: str, entradas: dict[str, str]) -> None:
        item = ElementTree.SubElement(itens, "Item")
        local = ElementTree.SubElement(item, "ItemLocation")
        ElementTree.SubElement(local, "ItemType").text = "Formula" if caminho else "AllFormulas"
        ElementTree.SubElement(local, "ItemPath").text = caminho
        estaveis = ElementTree.SubElement(item, "StableEntries")
        for tipo, valor in entradas.items():
            ElementTree.SubElement(estaveis, "Entry", Type=tipo, Value=valor)

    # Zero relações entre consultas M. A relação com Calendario pertence ao modelo DAX.
    adicionar("", {"RunBackgroundAnalysis": "sFalse", "Relationships": "sAAAAAA=="})
    for consulta in consultas:
        entradas = {
            "IsPrivate": "l0",
            "NavigationStepName": "s" + consulta.navegacao,
            "ResultType": "s" + consulta.tipo,
            # Em MS-QDEFF §2.5.1, FillEnabled se refere à planilha.
            "FillEnabled": "l0",
        }
        if consulta.tipo == "Table":
            entradas.update(
                IsDirectQuery="l0",
                FillToDataModelEnabled="l1",
                FillColumnNames="s" + _json([c.nome for c in recorte.colunas]),
                BufferNextRefresh="l0",
            )
        else:
            entradas.update(
                LoadToReportDisabled="l1",
                FillToDataModelEnabled="l0",
                FillObjectType="sConnectionOnly",
                BufferNextRefresh="l1",
            )
        adicionar(f"Section1/{consulta.nome}", entradas)
    xml = ElementTree.tostring(itens, encoding="unicode")
    return (f"{_XML}<LocalPackageMetadataFile {_ESPACOS}>{xml}</LocalPackageMetadataFile>").encode(
        "utf-8-sig"
    )


def _data_mashup(consultas: tuple[_Consulta, ...], recorte: Recorte) -> bytes:
    """Monta o fluxo binário MS-QDEFF, sem o invólucro Base64 usado no Excel."""
    declaracoes = ["section Section1;"]
    for consulta in consultas:
        expressao = "\n".join(consulta.linhas)
        declaracoes.append(f"shared {consulta.nome} = {expressao};")
    pacote = _zip(
        {
            "Config/Package.xml": (
                f"{_XML}<Package {_ESPACOS}><Version>2.56.5023.942</Version>"
                "<MinVersion>1.5.3296.0</MinVersion><Culture>pt-BR</Culture></Package>"
            ).encode("utf-8-sig"),
            "[Content_Types].xml": (
                f"{_XML}{_TIPOS}"
                '<Default Extension="xml" ContentType="text/xml" />'
                '<Default Extension="m" ContentType="application/x-ms-m" /></Types>'
            ).encode("utf-8-sig"),
            "Formulas/Section1.m": "\r\n\r\n".join(declaracoes).encode("utf-8"),
        }
    )
    permissoes = (
        f"{_XML}<PermissionList {_ESPACOS}>"
        "<CanEvaluateFuturePackages>false</CanEvaluateFuturePackages>"
        "<FirewallEnabled>true</FirewallEnabled></PermissionList>"
    ).encode("utf-8-sig")
    metadados = _bloco(_metadados(consultas, recorte), _zip({}))
    # MS-QDEFF §2.6 permite um único byte nulo sem vínculo com uma conta do Windows.
    return _bloco(pacote, permissoes, metadados, b"\x00")


def _consultas(recorte: Recorte) -> tuple[_Consulta, _Consulta]:
    """Limita o texto variável aos identificadores do recorte."""
    # Só identificadores da API podem entrar nos literais de texto de M.
    for codigo in (recorte.kpi, recorte.nivel, *recorte.detalhamentos):
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", codigo):
            raise ValueError("Identificador inválido no recorte.")
    parametros = f'level = "{recorte.nivel}"'
    if recorte.detalhamentos:
        parametros += f', dimensions = "{",".join(recorte.detalhamentos)}"'
    linhas = [
        "let",
        "    Fonte = Parquet.Document(Binary.Buffer(Web.Contents(Servidor, [",
        f'        RelativePath = "api/v1/kpis/{recorte.kpi}/dados.parquet",',
        f"        Query = [{parametros}]",
        "    ])))",
    ]
    anterior = "Fonte"
    for coluna in recorte.colunas_m:
        passo = f'#"{coluna.nome}"'
        linhas[-1] += ","
        linhas.append(
            f'    {passo} = Table.AddColumn({anterior}, "{coluna.nome}", '
            f"each {coluna.expressao}, {coluna.tipo})"
        )
        anterior = passo
    linhas += ["in", f"    {anterior}"]
    parametro = (
        '"http://127.0.0.1:8010" meta [IsParameterQuery=true, Type="Text", '
        "IsParameterQueryRequired=true]"
    )
    return _Consulta("Servidor", [parametro], "Text"), _Consulta("Dados", linhas, "Table")


def _coluna(coluna: Coluna) -> dict[str, object]:
    anotacoes = [{"name": "SummarizationSetBy", "value": "User"}]
    campo: dict[str, object] = {
        "name": coluna.nome,
        "dataType": TIPOS[coluna.tipo],
        "sourceColumn": coluna.nome,
        "lineageTag": _id(f"Dados/{coluna.nome}"),
        "summarizeBy": "none",
        "annotations": anotacoes,
    }
    if coluna.oculta:
        campo["isHidden"] = True
    if coluna.ordenar_por:
        campo["sortByColumn"] = coluna.ordenar_por
    if coluna.tipo == "Date":
        campo["formatString"] = "Short Date"
        anotacoes.append({"name": "UnderlyingDateTimeDataType", "value": "Date"})
    return campo


def _calculada(coluna: ColunaCalculada) -> dict[str, object]:
    campo: dict[str, object] = {
        "type": "calculated",
        "name": coluna.nome,
        "dataType": TIPOS[coluna.tipo],
        "isDataTypeInferred": True,
        "expression": coluna.expressao,
        "summarizeBy": "none",
        "lineageTag": _id(f"Dados/{coluna.nome}"),
    }
    if coluna.oculta:
        campo["isHidden"] = True
    return campo


def _medida(medida: Medida) -> dict[str, object]:
    campo: dict[str, object] = {
        "name": medida.nome,
        "description": medida.descricao,
        "expression": medida.expressao,
        "lineageTag": _id(f"Medida/{medida.nome}"),
    }
    if medida.formato:
        campo["formatString"] = medida.formato
    return campo


def _dados(recorte: Recorte, consulta: _Consulta) -> dict[str, object]:
    return {
        "name": consulta.nome,
        "lineageTag": _id(consulta.nome),
        "columns": [_coluna(c) for c in recorte.colunas]
        + [_calculada(c) for c in recorte.calculadas],
        "partitions": [
            {
                "name": consulta.nome,
                "mode": "import",
                "source": {"type": "m", "expression": consulta.linhas},
            }
        ],
        "measures": [_medida(m) for m in recorte.medidas],
        "annotations": consulta.anotacoes(),
    }


def _calendario() -> dict[str, object]:
    # CALENDAR fornece [Date]. As demais colunas são calculadas sobre essa coluna.
    data: dict[str, object] = {
        "type": "calculatedTableColumn",
        "name": "Date",
        "sourceColumn": "[Date]",
        "dataType": "dateTime",
        "isNameInferred": True,
        "isDataTypeInferred": True,
        "formatString": "Short Date",
        "summarizeBy": "none",
        "lineageTag": _id("Calendario/Date"),
    }
    colunas = [data]
    for nome, tipo, expressao in (
        ("Ano", "int64", "YEAR([Date])"),
        ("Mês", "int64", "MONTH([Date])"),
        ("Nome do mês", "string", 'FORMAT([Date], "mmmm", "pt-BR")'),
        ("Ano-mês", "string", 'FORMAT([Date], "yyyy-MM")'),
    ):
        campo: dict[str, object] = {
            "type": "calculated",
            "name": nome,
            "dataType": tipo,
            "isDataTypeInferred": True,
            "expression": expressao,
            "summarizeBy": "none",
            "lineageTag": _id(f"Calendario/{nome}"),
        }
        if nome == "Nome do mês":
            campo["sortByColumn"] = "Mês"
        colunas.append(campo)
    return {
        "name": "Calendario",
        "lineageTag": _id("Calendario"),
        "columns": colunas,
        "partitions": [
            {
                "name": "Calendario",
                "mode": "import",
                "source": {
                    "type": "calculated",
                    "expression": "CALENDAR(MIN(Dados[periodo_inicio]), MAX(Dados[periodo_fim]))",
                },
            }
        ],
    }


def _esquema(recorte: Recorte, parametro: _Consulta, dados: _Consulta) -> dict[str, object]:
    tabelas = [_dados(recorte, dados)]
    relacoes = []
    if recorte.calendario:
        datas = {c.nome for c in recorte.colunas if c.tipo == "Date"}
        if not {"periodo_inicio", "periodo_fim"} <= datas:
            raise ValueError("O calendário exige periodo_inicio e periodo_fim do tipo Date.")
        tabelas.append(_calendario())
        relacoes.append(
            {
                "name": _id("Dados/periodo_inicio/Calendario/Date"),
                "fromTable": "Dados",
                "fromColumn": "periodo_inicio",
                "fromCardinality": "many",
                "toTable": "Calendario",
                "toColumn": "Date",
                "toCardinality": "one",
                "crossFilteringBehavior": "oneDirection",
            }
        )
    servidor = {
        "name": parametro.nome,
        "kind": "m",
        "expression": parametro.linhas[0],
        "lineageTag": _id(parametro.nome),
        "annotations": parametro.anotacoes(),
    }
    return {
        "name": _id(f"{recorte.kpi}/{recorte.nivel}/{','.join(recorte.detalhamentos)}"),
        "compatibilityLevel": 1550,
        "model": {
            "culture": "pt-BR",
            "sourceQueryCulture": "pt-BR",
            "defaultPowerBIDataSourceVersion": "powerBI_V3",
            "tables": tabelas,
            "relationships": relacoes,
            "expressions": [servidor],
            # A ordem inclui apenas as consultas M. O calendário é calculado em DAX.
            "annotations": [
                {"name": "PBI_QueryOrder", "value": _json([parametro.nome, dados.nome])}
            ],
        },
    }


def _diagrama(recorte: Recorte) -> dict[str, object]:
    nome = "Todas as tabelas"
    tabelas = ["Dados", "Calendario"] if recorte.calendario else ["Dados"]
    return {
        "version": "1.1.0",
        "diagrams": [
            {
                "name": nome,
                "ordinal": 0,
                "scrollPosition": {"x": 0, "y": 0},
                "zoomValue": 100,
                "nodes": [
                    {
                        "nodeIndex": tabela,
                        "location": {"x": 40 + 400 * i, "y": 40},
                        "size": {"width": 280, "height": 360},
                        "zIndex": i,
                    }
                    for i, tabela in enumerate(tabelas)
                ],
            }
        ],
        "selectedDiagram": nome,
        "defaultDiagram": nome,
    }


def _relatorio() -> dict[str, object]:
    return {
        "id": 0,
        "resourcePackages": [
            {
                "resourcePackage": {
                    "name": "SharedResources",
                    "type": 2,
                    "items": [
                        {"type": 202, "path": "BaseThemes/CY21SU11.json", "name": "CY21SU11"}
                    ],
                    "disabled": False,
                }
            }
        ],
        "sections": [
            {
                "id": 0,
                "name": "ReportSection",
                "displayName": "Visão geral",
                "ordinal": 0,
                "filters": "[]",
                "visualContainers": [],
                "config": "{}",
                "displayOption": 1,
                "width": 1280,
                "height": 720,
            }
        ],
        "config": _json(
            {
                "version": "5.37",
                "themeCollection": {
                    "baseTheme": {"name": "CY21SU11", "version": "5.29", "type": 2}
                },
                "activeSectionIndex": 0,
            }
        ),
        "layoutOptimization": 0,
    }


def _manifesto(partes: list[str]) -> bytes:
    # O Desktop registra ContentType vazio nas partes sem tipo declarado.
    linhas = [_XML, _TIPOS, '<Default Extension="json" ContentType="" />']
    for nome in partes:
        tipo = "application/json" if nome in {"Settings", "Metadata", "UnappliedChanges"} else ""
        linhas.append(f'<Override PartName="/{nome}" ContentType="{tipo}" />')
    linhas.append("</Types>")
    return "".join(linhas).encode("utf-8-sig")


def gerar_data_mashup(recorte: Recorte) -> bytes:
    """DataMashup (MS-QDEFF) das mesmas consultas, para pacotes sem UnappliedChanges."""
    return _data_mashup(_consultas(recorte), recorte)


def gerar_pbit(recorte: Recorte) -> bytes:
    """Produz o ZIP em memória com data fixa e sem acessar a API."""
    consultas = _consultas(recorte)
    documentos = {
        "UnappliedChanges": {
            "version": "1.0",
            "conceptualSchemaSettings": {},
            "queries": [consulta.alteracao() for consulta in consultas],
            "queryGroups": [],
            "culture": "pt-BR",
            "firewallEnabled": True,
        },
        "DataModelSchema": _esquema(recorte, *consultas),
        "DiagramLayout": _diagrama(recorte),
        "Report/Layout": _relatorio(),
        "Settings": {
            "Version": 3,
            "ReportSettings": {},
            "QueriesSettings": {
                "TypeDetectionEnabled": True,
                "RelationshipImportEnabled": True,
                "Version": "2.102.561.0",
            },
        },
        "Metadata": {"Version": 5, "AutoCreatedRelationships": []},
    }
    partes = {nome: _json(doc).encode("utf-16-le") for nome, doc in documentos.items()}
    return _zip(
        {
            "Version": "1.30".encode("utf-16-le"),
            # O Desktop recusa o pacote com DataMashup e UnappliedChanges juntos ("mutually
            # exclusive", teste de 30/12/2026 no 2.161); modelos V3 levam só UnappliedChanges.
            "[Content_Types].xml": _manifesto(["Version", *partes]),
            **partes,
            _TEMA: _json({"name": "CY21SU11"}).encode("utf-8"),
        }
    )


class _Argumentos(argparse.ArgumentParser):
    """Mantém as mensagens em português mesmo sem tradução local do argparse."""

    def error(self, message: str) -> NoReturn:
        self.exit(2, f"Argumentos inválidos. Use {self.prog} --saida ARQUIVO.\n")


def main() -> None:
    """Grava o recorte de exemplo escolhido somente no caminho indicado."""
    parser = _Argumentos(
        description=(
            "Gera um modelo do Power BI de um recorte de exemplo.\n"
            "Uso: %(prog)s [--recorte sinesp|populacao] --saida ARQUIVO"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=False,
        allow_abbrev=False,
        usage=argparse.SUPPRESS,
    )
    grupo = parser.add_argument_group("Opções")
    grupo.add_argument("-h", "--ajuda", "--help", action="help", help="Mostra esta ajuda.")
    grupo.add_argument(
        "--saida", type=Path, required=True, metavar="ARQUIVO", help="Destino .pbit."
    )
    grupo.add_argument(
        "--recorte",
        choices=sorted(RECORTES),
        default="sinesp",
        help="sinesp: homicídio doloso por município e sexo; "
        "populacao: população por município, sexo e idade (Censo).",
    )
    argumentos = parser.parse_args()
    saida: Path = argumentos.saida
    conteudo = gerar_pbit(RECORTES[argumentos.recorte])
    try:
        saida.parent.mkdir(parents=True, exist_ok=True)
        # Uma interrupção durante a gravação não pode truncar o exemplo anterior.
        with TemporaryDirectory(dir=saida.parent) as pasta:
            temporario = Path(pasta) / saida.name
            temporario.write_bytes(conteudo)
            temporario.replace(saida)
    except OSError as erro:
        parser.exit(1, f"Não foi possível gravar {saida} (erro {erro.errno}).\n")
    print(f"Modelo gerado em {saida} ({len(conteudo)} bytes).")


if __name__ == "__main__":
    main()
