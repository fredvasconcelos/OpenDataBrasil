"""Testes estruturais e semânticos do gerador genérico de modelos Power BI (.pbit)."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Callable
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from odb_api.powerbi import PlanoModelo, TabelaModelo, gerar_pbit, planejar_modelo
from odb_api.powerbi.consultas import colunas_ordem_m
from odb_api.powerbi.escapes import (
    escapar_coluna_dax,
    escapar_identificador_m,
    escapar_tabela_dax,
    escapar_texto_dax,
    escapar_texto_m,
    ref_coluna_dax,
    validar_servidor,
)
from odb_api.powerbi.planejamento import colunas_do_recorte
from odb_semantics.bi import (
    BiDimensao,
    BiKpiMetadata,
    ConferenciaIndicador,
    ConferenciaNivel,
    FlatRequest,
    RecorteBi,
)

CAMINHO_SCRIPT = (
    Path(__file__).resolve().parents[3] / "infrastructure/scripts/powerbi/gerar_pbit.py"
)
SPEC = importlib.util.spec_from_file_location("demo_gerar_pbit", CAMINHO_SCRIPT)
assert SPEC is not None
assert SPEC.loader is not None
demo = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = demo
SPEC.loader.exec_module(demo)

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
TERMOS_CREDENCIAL = (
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
)
SERVIDOR = "http://127.0.0.1:8010"
type Documentos = dict[str, Any]

# Fixtures sintéticas alinhadas às seções 4.4 e 12.1 do contrato.
CONFERE = ConferenciaIndicador(classe="soma_confere", niveis={})
DIVERGE = ConferenciaIndicador(
    classe="soma_diverge",
    niveis={
        "uf": ConferenciaNivel(
            linhas_comparadas=2,
            linhas_iguais=1,
            diferenca_liquida="-1",
            diferenca_absoluta="1",
            oficiais_indisponiveis_com_valor_municipal=0,
            linhas_municipais_incompletas=1,
        )
    },
)
NAO_SOMAVEL = ConferenciaIndicador(classe="nao_somavel", niveis={})
SEM_MUNICIPIO = ConferenciaIndicador(classe="sem_municipio", niveis={})
SEM_COMPARACAO = ConferenciaIndicador(classe=None, niveis={})


def _resolver_padrao(base: RecorteBi) -> Callable[[str, FlatRequest], RecorteBi]:
    def _resolver(release_id: str, pedido: FlatRequest) -> RecorteBi:
        assert release_id == base.release_id
        if pedido.level not in base.metadata.levels:
            raise ValueError(f"nível ausente: {pedido.level}")
        return replace(base, publico=pedido, nativo=pedido)

    return _resolver


def _abrir_documentos(conteudo: bytes) -> Documentos:
    with ZipFile(BytesIO(conteudo)) as pacote:
        return {nome: json.loads(pacote.read(nome).decode("utf-16-le")) for nome in DOCUMENTOS}


def _verificar_zip_base(conteudo: bytes) -> None:
    with ZipFile(BytesIO(conteudo)) as pacote:
        assert pacote.testzip() is None
        assert sorted(pacote.namelist()) == sorted(PARTES)
        assert "DataMashup" not in pacote.namelist()
        assert all(parte.compress_type == ZIP_DEFLATED for parte in pacote.infolist())
        raiz = ElementTree.fromstring(pacote.read(MANIFESTO))  # noqa: S314
        espaco = "{http://schemas.openxmlformats.org/package/2006/content-types}"
        assert raiz.tag == f"{espaco}Types"
        tipos = {
            item.attrib["PartName"]: item.attrib["ContentType"]
            for item in raiz.findall(f"{espaco}Override")
        }
        assert set(tipos) == {f"/{nome}" for nome in PARTES - {MANIFESTO, TEMA}}
        assert tipos["/UnappliedChanges"] == "application/json"
        assert tipos["/Settings"] == tipos["/Metadata"] == "application/json"
        assert json.loads(pacote.read(TEMA))["name"] == "CY21SU11"
        assert pacote.read("Version") == "1.30".encode("utf-16-le")
        for nome in DOCUMENTOS:
            assert pacote.read(nome).startswith(b"{\x00")


def _verificar_sem_credenciais(conteudo: bytes) -> None:
    with ZipFile(BytesIO(conteudo)) as pacote:
        for nome in pacote.namelist():
            codificacao = "utf-8-sig" if nome in {MANIFESTO, TEMA} else "utf-16-le"
            texto = pacote.read(nome).decode(codificacao).casefold()
            for termo in TERMOS_CREDENCIAL:
                assert termo not in texto, f"Termo sensível {termo!r} encontrado em {nome}"


def _verificar_consultas_sincronizadas(docs: Documentos) -> None:
    esquema = docs["DataModelSchema"]["model"]
    (servidor,) = esquema["expressions"]
    alteracoes = docs["UnappliedChanges"]
    assert alteracoes["firewallEnabled"] is True
    assert alteracoes["culture"] == esquema["sourceQueryCulture"] == esquema["culture"] == "pt-BR"
    parametro, *consultas_tabela = alteracoes["queries"]
    assert parametro["name"] == servidor["name"] == "Servidor"
    assert parametro["text"] == [servidor["expression"]]
    assert parametro["loadAsTableDisabled"] is True
    assert parametro["lineageTag"] == servidor["lineageTag"]

    tabelas_m = [t for t in esquema["tables"] if t["partitions"][0]["source"]["type"] == "m"]
    assert len(consultas_tabela) == len(tabelas_m)
    ordem = json.loads(
        next(a["value"] for a in esquema["annotations"] if a["name"] == "PBI_QueryOrder")
    )
    assert ordem == ["Servidor", *(t["name"] for t in tabelas_m)]
    for consulta, tabela in zip(consultas_tabela, tabelas_m, strict=True):
        assert consulta["name"] == tabela["name"]
        assert consulta["lineageTag"] == tabela["lineageTag"]
        assert consulta["isDirectQuery"] is False
        assert consulta["text"] == tabela["partitions"][0]["source"]["expression"]
        anotacoes = {a["name"]: a["value"] for a in tabela["annotations"]}
        assert consulta["navigationStepName"] == anotacoes["PBI_NavigationStepName"] == "Navigation"
        assert consulta["resultType"] == anotacoes["PBI_ResultType"] == "Table"


def _plano_sinesp() -> PlanoModelo:
    return planejar_modelo(demo.SINESP, resolver=_resolver_padrao(demo.SINESP))


def _plano_populacao() -> PlanoModelo:
    return planejar_modelo(demo.POPULACAO, resolver=_resolver_padrao(demo.POPULACAO))


@pytest.fixture(scope="module")
def pacote_sinesp() -> bytes:
    return gerar_pbit(_plano_sinesp(), servidor=SERVIDOR)


@pytest.fixture(scope="module")
def pacote_populacao() -> bytes:
    return gerar_pbit(_plano_populacao(), servidor=SERVIDOR)


def test_sinesp_regressao_estrutural_soma_diverge(pacote_sinesp: bytes) -> None:
    plano = _plano_sinesp()
    assert isinstance(plano, PlanoModelo)
    assert plano.classe == "soma_diverge"
    assert plano.grao == "mes"
    assert plano.comparar_oficiais is True
    assert plano.hierarquia == ("regiao", "uf", "territorio")
    assert [t.nome for t in plano.tabelas] == ["Dados", "OficialUF", "OficialBrasil"]
    assert [t.consulta.level for t in plano.tabelas] == ["municipio", "uf", "brasil"]
    # Contrato da seção 8.2: 23 colunas municipais, 22 em UF e Brasil.
    assert [len(t.colunas) for t in plano.tabelas] == [23, 22, 22]

    assert pacote_sinesp == gerar_pbit(plano, servidor=SERVIDOR)
    _verificar_zip_base(pacote_sinesp)
    _verificar_sem_credenciais(pacote_sinesp)

    docs = _abrir_documentos(pacote_sinesp)
    _verificar_consultas_sincronizadas(docs)
    modelo = docs["DataModelSchema"]["model"]
    assert docs["DataModelSchema"]["compatibilityLevel"] >= 1550
    assert modelo["defaultPowerBIDataSourceVersion"] == "powerBI_V3"
    assert [t["name"] for t in modelo["tables"]] == [
        "Dados",
        "OficialUF",
        "OficialBrasil",
        "Calendario",
    ]
    assert len(modelo["relationships"]) == 3
    for rel in modelo["relationships"]:
        assert rel["fromColumn"] == "periodo_inicio"
        assert rel["toTable"] == "Calendario"
        assert rel["toColumn"] == "Date"
        assert (rel["fromCardinality"], rel["toCardinality"]) == ("many", "one")

    dados = modelo["tables"][0]
    (hierarquia,) = dados["hierarchies"]
    assert [n["column"] for n in hierarquia["levels"]] == ["regiao", "uf", "territorio"]
    assert "hierarchies" not in modelo["tables"][1]
    assert "hierarchies" not in modelo["tables"][2]

    (diagrama,) = docs["DiagramLayout"]["diagrams"]
    assert {no["nodeIndex"] for no in diagrama["nodes"]} == {
        "Dados",
        "OficialUF",
        "OficialBrasil",
        "Calendario",
    }
    (pagina,) = docs["Report/Layout"]["sections"]
    assert pagina["displayName"] == "Visão geral"
    assert pagina["visualContainers"] == []


def test_sinesp_colunas_consulta_m_e_medidas(pacote_sinesp: bytes) -> None:
    docs = _abrir_documentos(pacote_sinesp)
    dados = docs["DataModelSchema"]["model"]["tables"][0]
    colunas = {c["name"]: c for c in dados["columns"]}
    assert len(colunas) == 24
    assert colunas["regiao"]["dataType"] == "string"
    assert colunas["Sexo"]["sortByColumn"] == "_ordem_sexosinesp"
    ordem = colunas["_ordem_sexosinesp"]
    assert "type" not in ordem
    assert ordem["sourceColumn"] == "_ordem_sexosinesp"
    assert ordem["dataType"] == "int64"
    assert ordem["isHidden"] is True
    for c in dados["columns"]:
        assert c["summarizeBy"] == "none"

    fonte = "\n".join(dados["partitions"][0]["source"]["expression"])
    assert "Parquet.Document(Binary.Buffer(Web.Contents(Servidor, [" in fonte
    assert 'RelativePath = "api/v1/kpis/sinesp_homicidio_doloso/dados.parquet",' in fonte
    assert 'Query = [level = "municipio", dimensions = "sexosinesp"]' in fonte
    assert 'Table.AddColumn(Fonte, "_ordem_sexosinesp"' in fonte
    assert '#"sexosinesp:masculino" = 1' in fonte
    assert '#"sexosinesp:feminino" = 2' in fonte
    assert '#"sexosinesp:nao-informado" = 3' in fonte
    assert '#"sexosinesp:T" = 4' in fonte

    medidas = {m["name"]: m for m in dados["measures"]}
    assert set(medidas) == {
        "Total oficial",
        "Soma das categorias",
        "Municípios com registro",
        "Oficial UF",
        "Oficial Brasil",
        "Diferença para o oficial",
    }
    for medida in medidas.values():
        assert medida["description"].strip()
    assert '{"valid", "true_zero", "rounded_zero"}' in medidas["Total oficial"]["expression"]
    assert "MAX(Dados[periodo_inicio])" not in medidas["Total oficial"]["expression"]
    assert "Dados[sexosinesp_e_total] = TRUE()" in medidas["Total oficial"]["expression"]
    assert "Dados[sexosinesp_e_total] = FALSE()" in medidas["Soma das categorias"]["expression"]
    assert "BLANK()" in medidas["Diferença para o oficial"]["expression"]
    assert "Oficial UF" in medidas["Diferença para o oficial"]["expression"]
    assert "Oficial Brasil" in medidas["Diferença para o oficial"]["expression"]
    assert "Dados[regiao]" in medidas["Diferença para o oficial"]["expression"]
    assert "Crescimento desde 2010" not in medidas


def test_populacao_regressao_estrutural_soma_confere_estoque(pacote_populacao: bytes) -> None:
    plano = _plano_populacao()
    assert plano.classe == "soma_confere"
    assert plano.grao == "ano"
    assert plano.comparar_oficiais is False
    assert plano.hierarquia == ("regiao", "uf", "territorio")
    assert [t.nome for t in plano.tabelas] == ["Dados"]
    # Contrato da seção 8.2: 27 colunas municipais para c2,c287.
    assert len(plano.tabelas[0].colunas) == 27

    assert pacote_populacao == gerar_pbit(plano, servidor=SERVIDOR)
    _verificar_zip_base(pacote_populacao)
    _verificar_sem_credenciais(pacote_populacao)

    docs = _abrir_documentos(pacote_populacao)
    _verificar_consultas_sincronizadas(docs)
    modelo = docs["DataModelSchema"]["model"]
    assert [t["name"] for t in modelo["tables"]] == ["Dados", "Calendario"]
    (rel,) = modelo["relationships"]
    assert (rel["fromTable"], rel["fromColumn"]) == ("Dados", "periodo_inicio")
    assert (rel["toTable"], rel["toColumn"]) == ("Calendario", "Date")

    dados = modelo["tables"][0]
    colunas = {c["name"]: c for c in dados["columns"]}
    assert len(colunas) == 29
    assert colunas["Sexo"]["sortByColumn"] == "_ordem_c2"
    assert colunas["Idade"]["sortByColumn"] == "_ordem_c287"
    for nome_ordem in ("_ordem_c2", "_ordem_c287"):
        ordem = colunas[nome_ordem]
        assert "type" not in ordem
        assert ordem["sourceColumn"] == nome_ordem
        assert ordem["dataType"] == "int64"
        assert ordem["isHidden"] is True

    fonte = "\n".join(dados["partitions"][0]["source"]["expression"])
    assert "populacao_sexo_idade/dados.parquet" in fonte
    assert 'Query = [level = "municipio", dimensions = "c2,c287"]' in fonte
    assert "Text.BeforeDelimiter" not in fonte
    # Ordem vem de sort_order (1, 19, ..., 133) e Total por último (134).
    assert '#"c287:93070" = 1, #"c287:93084" = 19' in fonte
    assert '#"c287:6653" = 133, #"c287:100362" = 134' in fonte
    assert '#"c2:4" = 1, #"c2:5" = 2, #"c2:6794" = 3' in fonte

    medidas = {m["name"]: m for m in dados["measures"]}
    assert set(medidas) == {"Total oficial", "Soma das categorias", "Municípios com registro"}
    for medida in medidas.values():
        assert "VAR _ultimo = MAX(Dados[periodo_inicio])" in medida["expression"]
        assert "Dados[periodo_inicio] = _ultimo" in medida["expression"]
        assert '{"valid", "true_zero", "rounded_zero"}' in medida["expression"]
    # O último período é selecionado ANTES de filtrar status (não recua para período anterior).
    expr_total = medidas["Total oficial"]["expression"]
    assert expr_total.index("MAX(Dados[periodo_inicio])") < expr_total.index("status")
    # Medidas analíticas próprias ficam fora do gerador genérico.
    for proibida in ("População", "Crescimento desde 2010", "Mulheres (%)", "60 anos ou mais (%)"):
        assert proibida not in medidas


@pytest.mark.parametrize(
    ("conferencia", "classe_esperada"),
    [
        (NAO_SOMAVEL, "nao_somavel"),
        (SEM_MUNICIPIO, "sem_municipio"),
        (SEM_COMPARACAO, None),
    ],
)
def test_classes_simples_usam_nivel_pedido_sem_hierarquia(
    conferencia: ConferenciaIndicador,
    classe_esperada: str | None,
) -> None:
    pedido = FlatRequest(
        kpi_id="sinesp_homicidio_doloso",
        level="uf",
        dimensions=("sexosinesp",),
    )
    recorte = replace(demo.SINESP, publico=pedido, nativo=pedido, conferencia=conferencia)
    plano = planejar_modelo(recorte, resolver=_resolver_padrao(recorte))
    assert plano.classe == classe_esperada
    assert [t.nome for t in plano.tabelas] == ["Dados"]
    assert plano.tabelas[0].consulta.level == "uf"
    assert plano.hierarquia == ()
    assert plano.comparar_oficiais is False
    docs = _abrir_documentos(gerar_pbit(plano, servidor=SERVIDOR))
    dados = docs["DataModelSchema"]["model"]["tables"][0]
    assert "hierarchies" not in dados
    assert "regiao" not in {c["name"] for c in dados["columns"]}


def test_soma_confere_troca_para_municipio_ou_faz_fallback() -> None:
    pedido_uf = FlatRequest(
        kpi_id="populacao_sexo_idade",
        level="uf",
        dimensions=("c2", "c287"),
    )
    recorte_uf = replace(demo.POPULACAO, publico=pedido_uf, nativo=pedido_uf, conferencia=CONFERE)
    plano = planejar_modelo(recorte_uf, resolver=_resolver_padrao(recorte_uf))
    assert [t.consulta.level for t in plano.tabelas] == ["municipio"]
    assert plano.hierarquia == ("regiao", "uf", "territorio")
    assert plano.limitacoes == ()

    def _recusar_municipio(_release: str, _pedido: FlatRequest) -> RecorteBi:
        raise ValueError("município indisponível")

    fallback = planejar_modelo(recorte_uf, resolver=_recusar_municipio)
    assert fallback.classe == "soma_confere"
    assert [t.consulta.level for t in fallback.tabelas] == ["uf"]
    assert fallback.hierarquia == ()
    assert fallback.comparar_oficiais is False
    assert fallback.limitacoes
    docs = _abrir_documentos(gerar_pbit(fallback, servidor=SERVIDOR))
    assert fallback.limitacoes[0] in docs["DataModelSchema"]["model"]["description"]


def test_soma_diverge_faz_fallback_com_within_ou_incompatibilidade() -> None:
    pedido_within = replace(demo.SINESP.publico, within="uf:29")
    recorte_within = replace(demo.SINESP, publico=pedido_within, nativo=pedido_within)
    plano_within = planejar_modelo(recorte_within, resolver=_resolver_padrao(recorte_within))
    assert plano_within.classe == "soma_diverge"
    assert plano_within.comparar_oficiais is False
    assert [t.nome for t in plano_within.tabelas] == ["Dados"]
    assert plano_within.tabelas[0].consulta.within == "uf:29"
    assert plano_within.hierarquia == ("regiao", "uf", "territorio")
    assert "within" in plano_within.limitacoes[0]

    # Família que trocaria o indicador de origem ao resolver Brasil.
    base_sinesp: RecorteBi = demo.SINESP

    def _troca_indicador(release_id: str, pedido: FlatRequest) -> RecorteBi:
        if pedido.level == "brasil":
            meta_outra = replace(demo.META_SINESP, indicator_id="outro_indicador")
            return replace(base_sinesp, publico=pedido, nativo=pedido, metadata=meta_outra)
        return replace(base_sinesp, publico=pedido, nativo=pedido)

    plano_familia = planejar_modelo(demo.SINESP, resolver=_troca_indicador)
    assert plano_familia.comparar_oficiais is False
    assert "indicador" in plano_familia.limitacoes[0]

    # Período ausente no nível Brasil.
    meta_periodo = replace(
        demo.META_SINESP,
        periods_by_level={
            "municipio": ("2024M01", "2024M02"),
            "uf": ("2024M01", "2024M02"),
            "brasil": ("2024M01",),
            "regiao": ("2024M01",),
        },
    )
    pedido_p = replace(demo.SINESP.publico, periods=("2024M01", "2024M02"))
    recorte_p = replace(demo.SINESP, publico=pedido_p, nativo=pedido_p, metadata=meta_periodo)
    plano_p = planejar_modelo(recorte_p, resolver=_resolver_padrao(recorte_p))
    assert plano_p.comparar_oficiais is False
    assert "períodos" in plano_p.limitacoes[0]

    # Cruzamento indisponível no nível UF.
    meta_cruz = replace(demo.META_SINESP, crossed_levels=("municipio",))
    pedido_cruz = replace(demo.SINESP.publico, dimensions=("sexosinesp", "abrangsinesp"))
    recorte_cruz = replace(demo.SINESP, publico=pedido_cruz, nativo=pedido_cruz, metadata=meta_cruz)
    plano_cruz = planejar_modelo(recorte_cruz, resolver=_resolver_padrao(recorte_cruz))
    assert plano_cruz.comparar_oficiais is False
    assert "cruzamento" in plano_cruz.limitacoes[0]


def test_nao_aditivo_sem_soma_categorias_e_sem_total_publicado() -> None:
    dim_sem_total = BiDimensao(
        classification_id="faixa",
        label="Faixa",
        partition_id="principal",
        total_category_key=None,
        categories={"faixa:a": 1, "faixa:b": 2},
        explorable_categories={},
        parent_category_key={},
        levels=(),
        sum_categories=False,
        total_published=False,
    )
    meta_na: BiKpiMetadata = replace(
        demo.META_SINESP,
        additivity="non_additive",
        time_aggregation="mean",
        regra_temporal="last",
        dimensions=(dim_sem_total,),
        exclusive_dimensions=False,
        crossed=(),
        tipo_valor="Float64",
    )
    pedido = FlatRequest(kpi_id="taxa_exemplo", level="municipio", dimensions=("faixa",))
    recorte = RecorteBi(
        release_id="rel-1",
        publico=pedido,
        nativo=pedido,
        metadata=meta_na,
        conferencia=NAO_SOMAVEL,
    )
    plano = planejar_modelo(recorte, resolver=_resolver_padrao(recorte))
    docs = _abrir_documentos(gerar_pbit(plano, servidor=SERVIDOR))
    medidas = {m["name"]: m for m in docs["DataModelSchema"]["model"]["tables"][0]["measures"]}
    assert set(medidas) == {"Valor"}
    assert "HASONEVALUE(Dados[geography_key])" in medidas["Valor"]["expression"]
    assert "HASONEVALUE(Dados[faixa_category_key])" in medidas["Valor"]["expression"]
    assert "MAX(Dados[periodo_inicio])" in medidas["Valor"]["expression"]
    assert medidas["Valor"]["formatString"] == "#,0.00"

    # Aditivo com sum_categories=False omite "Soma das categorias".
    dim_no_sum = replace(demo.META_SINESP.dimensions[0], sum_categories=False)
    meta_no_sum = replace(demo.META_SINESP, dimensions=(dim_no_sum,))
    rec_no_sum = replace(demo.SINESP, metadata=meta_no_sum, conferencia=CONFERE)
    docs_no_sum = _abrir_documentos(
        gerar_pbit(
            planejar_modelo(rec_no_sum, resolver=_resolver_padrao(rec_no_sum)), servidor=SERVIDOR
        )
    )
    medidas_no_sum = {
        m["name"] for m in docs_no_sum["DataModelSchema"]["model"]["tables"][0]["measures"]
    }
    assert medidas_no_sum == {"Total oficial", "Municípios com registro"}

    # Aditivo com total_published=False omite "Total oficial" e "Municípios com registro".
    meta_no_total = replace(
        demo.META_SINESP,
        dimensions=(dim_sem_total,),
        exclusive_dimensions=False,
        crossed=(),
    )
    pedido_nt = FlatRequest(kpi_id="kpi_sem_total", level="municipio", dimensions=("faixa",))
    rec_no_total = RecorteBi(
        release_id="rel-1",
        publico=pedido_nt,
        nativo=pedido_nt,
        metadata=meta_no_total,
        conferencia=CONFERE,
    )
    docs_nt = _abrir_documentos(
        gerar_pbit(
            planejar_modelo(rec_no_total, resolver=_resolver_padrao(rec_no_total)),
            servidor=SERVIDOR,
        )
    )
    medidas_nt = {m["name"] for m in docs_nt["DataModelSchema"]["model"]["tables"][0]["measures"]}
    assert medidas_nt == {"Valor"}


def test_regra_last_com_grao_mais_amplo_expande_periodos_e_omite_grain() -> None:
    meta = replace(
        demo.META_SINESP,
        time_aggregation="last",
        regra_temporal="last",
        time_grains=("mes", "trimestre", "semestre", "ano"),
        periods_by_level={
            nivel: ("2023M12", "2024M01", "2024M02") for nivel in demo.META_SINESP.levels
        },
    )
    pedido = FlatRequest(
        kpi_id="sinesp_homicidio_doloso",
        level="municipio",
        dimensions=("sexosinesp",),
        grain="ano",
        periods=("2024",),
    )
    recorte = replace(
        demo.SINESP, publico=pedido, nativo=pedido, metadata=meta, conferencia=CONFERE
    )
    plano = planejar_modelo(recorte, resolver=_resolver_padrao(recorte))
    assert plano.grao == "ano"
    consulta = plano.tabelas[0].consulta
    assert consulta.grain is None
    assert consulta.periods == ("2024M01", "2024M02")

    # Para regra_temporal == "sum", mantém o grão solicitado na consulta.
    pedido_sum = replace(demo.SINESP.publico, grain="ano")
    recorte_sum = replace(demo.SINESP, publico=pedido_sum, nativo=pedido_sum, conferencia=CONFERE)
    plano_sum = planejar_modelo(recorte_sum, resolver=_resolver_padrao(recorte_sum))
    assert plano_sum.tabelas[0].consulta.grain == "ano"


def test_correcao_serie_unificada_ordem_dimensoes_e_sem_dimensoes() -> None:
    # Correção força Float64 e série unificada acrescenta fase e <dim>_nome_original.
    meta_serie = replace(demo.META_SINESP, serie_classification_id="sexosinesp")
    pedido_corr = FlatRequest(
        kpi_id="sinesp_homicidio_doloso",
        level="municipio",
        dimensions=("abrangsinesp", "sexosinesp"),
        correction="ipca",
    )
    recorte = replace(
        demo.SINESP,
        publico=pedido_corr,
        nativo=pedido_corr,
        metadata=meta_serie,
        conferencia=CONFERE,
    )
    colunas = colunas_do_recorte(recorte)
    por_nome = {c.nome: c for c in colunas}
    assert por_nome["valor"].tipo == "Float64"
    assert "fase" in por_nome
    assert "sexosinesp_nome_original" in por_nome
    # Ordem das dimensões segue meta.dimensions (sexosinesp antes de abrangsinesp).
    plano = planejar_modelo(recorte, resolver=_resolver_padrao(recorte))
    assert plano.tabelas[0].consulta.dimensions == ("sexosinesp", "abrangsinesp")
    docs = _abrir_documentos(gerar_pbit(plano, servidor=SERVIDOR))
    fonte = "\n".join(
        docs["DataModelSchema"]["model"]["tables"][0]["partitions"][0]["source"]["expression"]
    )
    assert 'correction = "ipca"' in fonte
    assert 'dimensions = "sexosinesp,abrangsinesp"' in fonte

    # Sem dimensões: sem _e_total, sem coluna de ordem e sem "Soma das categorias".
    pedido_sem = FlatRequest(kpi_id="sinesp_homicidio_doloso", level="municipio")
    rec_sem = replace(demo.SINESP, publico=pedido_sem, nativo=pedido_sem, conferencia=CONFERE)
    plano_sem = planejar_modelo(rec_sem, resolver=_resolver_padrao(rec_sem))
    docs_sem = _abrir_documentos(gerar_pbit(plano_sem, servidor=SERVIDOR))
    dados_sem = docs_sem["DataModelSchema"]["model"]["tables"][0]
    fonte_sem = "\n".join(dados_sem["partitions"][0]["source"]["expression"])
    assert "dimensions" not in fonte_sem
    assert "Table.AddColumn" not in fonte_sem
    assert {m["name"] for m in dados_sem["measures"]} == {
        "Total oficial",
        "Municípios com registro",
    }


def test_explorable_categories_e_colisao_nome_ordem() -> None:
    dim = BiDimensao(
        classification_id="cat",
        label="_ordem_cat",
        partition_id="principal",
        total_category_key="cat:T",
        categories={"cat:a": 10},
        explorable_categories={"cat:extra": 2, "cat:a": 99},
        parent_category_key={},
        levels=(),
        sum_categories=True,
        total_published=True,
    )
    meta = replace(demo.META_SINESP, dimensions=(dim,), exclusive_dimensions=False, crossed=())
    pedido = FlatRequest(kpi_id="kpi_teste", level="municipio", dimensions=("cat",))
    recorte = RecorteBi("rel-1", pedido, pedido, meta, CONFERE)
    tabela = TabelaModelo("Dados", recorte, pedido, colunas_do_recorte(recorte))
    (ordem,) = colunas_ordem_m(tabela)
    assert ordem.nome == "_ordem_cat_1"
    # categories prevalece sobre explorable_categories; Total vem após o maior sort_order.
    assert ordem.mapa_ordem == (("cat:extra", 2), ("cat:a", 10), ("cat:T", 11))
    assert ordem.ordem_nula == 12


def test_escapes_m_dax_e_validacao_servidor() -> None:
    assert escapar_texto_m('a "b"\n#c\r\t') == '"a ""b""#(lf)#(#)c#(cr)#(tab)"'
    assert escapar_identificador_m('c287:93070 "x"') == '#"c287:93070 ""x"""'
    assert escapar_texto_dax('Total "geral"') == '"Total ""geral"""'
    assert escapar_tabela_dax("Dados") == "Dados"
    assert escapar_tabela_dax("Minha 'Tabela'") == "'Minha ''Tabela'''"
    assert escapar_coluna_dax("A]B") == "[A]]B]"
    assert ref_coluna_dax("Tabela 1", "Col]X") == "'Tabela 1'[Col]]X]"

    assert validar_servidor("https://api.opendatabrasil.org/") == "https://api.opendatabrasil.org"
    assert validar_servidor("http://127.0.0.1:8010") == "http://127.0.0.1:8010"
    for invalido in (
        "",
        "ftp://api.opendatabrasil.org",
        "https://user:pass@api.opendatabrasil.org",
        "https://api.opendatabrasil.org/caminho",
        "https://api.opendatabrasil.org?token=abc",
        "https://api.opendatabrasil.org#frag",
        "https://api.opendatabrasil.org\n",
    ):
        with pytest.raises(ValueError, match="servidor"):
            validar_servidor(invalido)

    # Identificadores inválidos são recusados antes de entrar em literais M.
    pedido_ruim = replace(demo.SINESP.publico, kpi_id='sinesp";evil')
    recorte_ruim = replace(demo.SINESP, publico=pedido_ruim, nativo=pedido_ruim)
    with pytest.raises(ValueError, match="kpi_id"):
        gerar_pbit(
            planejar_modelo(recorte_ruim, resolver=_resolver_padrao(recorte_ruim)),
            servidor=SERVIDOR,
        )


def test_cli_demo_gera_dois_pbit_em_tmp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    saidas = {}
    for nome in ("sinesp", "populacao"):
        destino = tmp_path / f"{nome}.pbit"
        monkeypatch.setattr(
            sys, "argv", ["gerar_pbit.py", "--recorte", nome, "--saida", str(destino)]
        )
        demo.main()
        assert f"Modelo gerado em {destino}" in capsys.readouterr().out
        conteudo = destino.read_bytes()
        _verificar_zip_base(conteudo)
        _verificar_sem_credenciais(conteudo)
        saidas[nome] = conteudo

    assert saidas["sinesp"] == demo.gerar_exemplo("sinesp")
    assert saidas["populacao"] == demo.gerar_exemplo("populacao")
