"""Montagem do pacote ZIP determinístico do modelo Power BI (.pbit)."""

from __future__ import annotations

import json
from io import BytesIO
from typing import Final
from uuid import NAMESPACE_URL, uuid5
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from odb_api.flat_schema import FlatColumn
from odb_api.powerbi.consultas import (
    ColunaOrdemM,
    ConsultaM,
    colunas_ordem_m,
    consulta_servidor,
    consulta_tabela,
)
from odb_api.powerbi.escapes import ref_coluna_dax
from odb_api.powerbi.medidas import MedidaDAX, medidas_da_tabela
from odb_api.powerbi.modelo import PlanoModelo, TabelaModelo

TIPOS_MODELO: Final[dict[str, str]] = {
    "UInt32": "int64",
    "Int32": "int64",
    "Int64": "int64",
    "Float64": "double",
    "String": "string",
    "Boolean": "boolean",
    "Date": "dateTime",
}

_XML: Final = '<?xml version="1.0" encoding="utf-8"?>'
_TIPOS_XML: Final = '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
_TEMA: Final = "Report/StaticResources/SharedResources/BaseThemes/CY21SU11.json"
_NOMES_HIERARQUIA: Final[dict[str, str]] = {
    "regiao": "Região",
    "uf": "UF",
    "territorio": "Território",
}


def _id(nome: str) -> str:
    """Mantém os identificadores determinísticos entre gerações do mesmo plano."""
    return str(uuid5(NAMESPACE_URL, f"urn:opendatabrasil:pbit:{nome}"))


def _json(valor: object) -> str:
    return json.dumps(valor, ensure_ascii=False, separators=(",", ":"))


def _zip(partes: dict[str, bytes]) -> bytes:
    """Fixa datas e mantém a ordem das entradas para reprodutibilidade binária."""
    destino = BytesIO()
    with ZipFile(destino, "w") as pacote:
        for nome, conteudo in partes.items():
            pacote.writestr(ZipInfo(nome), conteudo, ZIP_DEFLATED)
    return destino.getvalue()


def _coluna_modelo(
    nome_tabela: str,
    coluna: FlatColumn,
    *,
    ordenar_por: str | None = None,
) -> dict[str, object]:
    anotacoes = [{"name": "SummarizationSetBy", "value": "User"}]
    campo: dict[str, object] = {
        "name": coluna.nome,
        "dataType": TIPOS_MODELO[coluna.tipo],
        "sourceColumn": coluna.nome,
        "lineageTag": _id(f"{nome_tabela}/{coluna.nome}"),
        "summarizeBy": "none",
        "annotations": anotacoes,
    }
    if coluna.oculta:
        campo["isHidden"] = True
    if ordenar_por is not None:
        campo["sortByColumn"] = ordenar_por
    if coluna.tipo == "Date":
        campo["formatString"] = "Short Date"
        anotacoes.append({"name": "UnderlyingDateTimeDataType", "value": "Date"})
    return campo


def _coluna_ordem_modelo(nome_tabela: str, ordem: ColunaOrdemM) -> dict[str, object]:
    return {
        "name": ordem.nome,
        "dataType": "int64",
        "sourceColumn": ordem.nome,
        "lineageTag": _id(f"{nome_tabela}/{ordem.nome}"),
        "summarizeBy": "none",
        "isHidden": True,
        "annotations": [{"name": "SummarizationSetBy", "value": "User"}],
    }


def _medida_modelo(nome_tabela: str, medida: MedidaDAX) -> dict[str, object]:
    campo: dict[str, object] = {
        "name": medida.nome,
        "description": medida.descricao,
        "expression": medida.expressao,
        "lineageTag": _id(f"{nome_tabela}/Medida/{medida.nome}"),
    }
    if medida.formato is not None:
        campo["formatString"] = medida.formato
    return campo


def _hierarquia_modelo(
    tabela: TabelaModelo,
    hierarquia: tuple[str, ...],
) -> list[dict[str, object]]:
    if not hierarquia or tabela.nome != "Dados":
        return []
    presentes = {c.nome for c in tabela.colunas}
    if not all(col in presentes for col in hierarquia):
        return []
    return [
        {
            "name": "Território",
            "lineageTag": _id(f"{tabela.nome}/Hierarquia/Território"),
            "levels": [
                {
                    "name": _NOMES_HIERARQUIA.get(col, col),
                    "ordinal": idx,
                    "column": col,
                    "lineageTag": _id(f"{tabela.nome}/Hierarquia/Território/{col}"),
                }
                for idx, col in enumerate(hierarquia)
            ],
        }
    ]


def _tabela_modelo(
    plano: PlanoModelo,
    tabela: TabelaModelo,
    consulta: ConsultaM,
    ordens: tuple[ColunaOrdemM, ...],
) -> dict[str, object]:
    ordenar_por = {o.coluna_label: o.nome for o in ordens}
    colunas = [
        _coluna_modelo(tabela.nome, c, ordenar_por=ordenar_por.get(c.nome)) for c in tabela.colunas
    ]
    colunas.extend(_coluna_ordem_modelo(tabela.nome, o) for o in ordens)
    medidas = medidas_da_tabela(plano, tabela, ordens)
    definicao: dict[str, object] = {
        "name": tabela.nome,
        "lineageTag": _id(tabela.nome),
        "columns": colunas,
        "partitions": [
            {
                "name": tabela.nome,
                "mode": "import",
                "source": {"type": "m", "expression": list(consulta.linhas)},
            }
        ],
        "measures": [_medida_modelo(tabela.nome, m) for m in medidas],
        "annotations": consulta.anotacoes(),
    }
    hierarquias = _hierarquia_modelo(tabela, plano.hierarquia)
    if hierarquias:
        definicao["hierarchies"] = hierarquias
    return definicao


def _expressao_calendario(tabelas: tuple[TabelaModelo, ...]) -> str:
    if len(tabelas) == 1:
        nome = tabelas[0].nome
        return (
            f"CALENDAR(MIN({ref_coluna_dax(nome, 'periodo_inicio')}), "
            f"MAX({ref_coluna_dax(nome, 'periodo_fim')}))"
        )
    inicios = ", ".join(f"MIN({ref_coluna_dax(t.nome, 'periodo_inicio')})" for t in tabelas)
    fins = ", ".join(f"MAX({ref_coluna_dax(t.nome, 'periodo_fim')})" for t in tabelas)
    return (
        f"VAR _inicio = MINX({{{inicios}}}, [Value]) "
        f"VAR _fim = MAXX({{{fins}}}, [Value]) "
        "RETURN CALENDAR(_inicio, _fim)"
    )


def _calendario(tabelas: tuple[TabelaModelo, ...]) -> dict[str, object]:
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
        ("Semestre", "int64", "IF(MONTH([Date]) <= 6, 1, 2)"),
        ("Ano-semestre", "string", 'YEAR([Date]) & "-S" & IF(MONTH([Date]) <= 6, 1, 2)'),
        ("Trimestre", "int64", "QUARTER([Date])"),
        ("Ano-trimestre", "string", 'YEAR([Date]) & "-T" & QUARTER([Date])'),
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
                    "expression": _expressao_calendario(tabelas),
                },
            }
        ],
    }


def _tem_calendario(plano: PlanoModelo) -> bool:
    if plano.grao is None or not plano.tabelas:
        return False
    for tabela in plano.tabelas:
        datas = {c.nome for c in tabela.colunas if c.tipo == "Date"}
        if not {"periodo_inicio", "periodo_fim"} <= datas:
            return False
    return True


def _esquema(
    plano: PlanoModelo,
    parametro: ConsultaM,
    pares: tuple[tuple[TabelaModelo, ConsultaM, tuple[ColunaOrdemM, ...]], ...],
) -> dict[str, object]:
    tabelas_modelo = [_tabela_modelo(plano, t, c, o) for t, c, o in pares]
    relacoes: list[dict[str, object]] = []
    if _tem_calendario(plano):
        tabelas_modelo.append(_calendario(plano.tabelas))
        for tabela, _, _ in pares:
            relacoes.append(
                {
                    "name": _id(f"{tabela.nome}/periodo_inicio/Calendario/Date"),
                    "fromTable": tabela.nome,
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
    ordem_consultas = [parametro.nome, *(c.nome for _, c, _ in pares)]
    modelo: dict[str, object] = {
        "culture": "pt-BR",
        "sourceQueryCulture": "pt-BR",
        "defaultPowerBIDataSourceVersion": "powerBI_V3",
        "tables": tabelas_modelo,
        "relationships": relacoes,
        "expressions": [servidor],
        "annotations": [{"name": "PBI_QueryOrder", "value": _json(ordem_consultas)}],
    }
    if plano.limitacoes:
        modelo["description"] = " ".join(plano.limitacoes)
    return {
        "name": _id(
            f"{plano.release_id}/{plano.pedido.kpi_id}/{plano.pedido.level}/"
            f"{','.join(plano.pedido.dimensions)}/{plano.classe or 'sem_classe'}/"
            f"{plano.grao or 'sem_grao'}"
        ),
        "compatibilityLevel": 1550,
        "model": modelo,
    }


def _diagrama(plano: PlanoModelo, tem_calendario: bool) -> dict[str, object]:
    nome = "Todas as tabelas"
    nomes = [t.nome for t in plano.tabelas]
    if tem_calendario:
        nomes.append("Calendario")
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
                    for i, tabela in enumerate(nomes)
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
    linhas = [_XML, _TIPOS_XML, '<Default Extension="json" ContentType="" />']
    for nome in partes:
        tipo = "application/json" if nome in {"Settings", "Metadata", "UnappliedChanges"} else ""
        linhas.append(f'<Override PartName="/{nome}" ContentType="{tipo}" />')
    linhas.append("</Types>")
    return "".join(linhas).encode("utf-8-sig")


def gerar_pbit(plano: PlanoModelo, *, servidor: str) -> bytes:
    """Monta o ZIP determinístico do modelo, sem dados ou credenciais."""
    parametro = consulta_servidor(servidor)
    pares = tuple(
        (tabela, consulta_tabela(tabela, ordens := colunas_ordem_m(tabela)), ordens)
        for tabela in plano.tabelas
    )
    consultas = (parametro, *(c for _, c, _ in pares))
    tem_calendario = _tem_calendario(plano)

    documentos = {
        "UnappliedChanges": {
            "version": "1.0",
            "conceptualSchemaSettings": {},
            "queries": [c.alteracao(_id(c.nome)) for c in consultas],
            "queryGroups": [],
            "culture": "pt-BR",
            "firewallEnabled": True,
        },
        "DataModelSchema": _esquema(plano, parametro, pares),
        "DiagramLayout": _diagrama(plano, tem_calendario),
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
            # O Desktop recusa DataMashup junto com UnappliedChanges; modelos V3 levam só esta.
            "[Content_Types].xml": _manifesto(["Version", *partes]),
            **partes,
            _TEMA: _json({"name": "CY21SU11"}).encode("utf-8"),
        }
    )
