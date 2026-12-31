"""Planilha ``dados.xlsx`` do pacote (ADR-0068): abas, capa em células e textos longos."""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import replace
from datetime import date
from typing import Any

import polars as pl
import pytest

from odb_api import export_workbook
from odb_api.export_package import Capa, MetadadosPacote
from odb_api.export_workbook import WorkbookLimitError, render_workbook, render_workbook_tabelas

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
DATA = pl.DataFrame(
    {
        "territorio": ["=1+2", "Paraíba"],
        "c2_code": ["0015", "0016"],
        "periodo_inicio": [date(2022, 1, 1), None],
        "valor": [10, None],
        "status": ["valid", "suppressed"],
    }
)
CAPA = Capa(
    titulo="População de exemplo",
    subtitulo="Unidades da Federação · 2022",
    resumo=["Dados sintéticos do teste."],
    fonte="Instituto Fictício — tabela 1",
    licenca="Licença de teste",
    licenca_url="https://example.org/licenca",
    citacao="Instituto Fictício. Elaboração: Open Data Brasil.",
    release_id="abcdef1234567890",
    gerado_em="2026-12-30T21:40:10-03:00",
    filtros=[("Sexo", "Homens")],
    avisos=["Aviso sintético."],
    url_portal="https://example.org/painel",
)
PACOTE = MetadadosPacote(
    capa=CAPA,
    dicionario=[{"campo": "valor", "tipo": "inteiro (Int64)", "definicao": "Definição."}],
)
ABAS = [
    "Leia-me",
    "dados",
    "dicionario",
    "categorias",
    "fontes",
    "metodos",
    "proveniencia",
    "arquivos",
    "textos_longos",
]


def _aba(livro: bytes, nome: str) -> pl.DataFrame:
    return pl.read_excel(io.BytesIO(livro), sheet_name=nome, raise_if_empty=False)


def _xml(livro: bytes, membro: str) -> ET.Element:
    with zipfile.ZipFile(io.BytesIO(livro)) as archive:
        return ET.fromstring(archive.read(membro))  # noqa: S314 - XML gerado no teste


def _capa_em_texto(livro: bytes) -> str:
    aba = pl.read_excel(io.BytesIO(livro), sheet_name="Leia-me", has_header=False)
    return "\n".join(str(v) for linha in aba.rows() for v in linha if v is not None)


def test_abas_dados_e_celulas_vazias() -> None:
    livro = render_workbook(DATA, PACOTE)
    abas = _xml(livro, "xl/workbook.xml").findall("m:sheets/m:sheet", NS)
    assert [aba.attrib["name"] for aba in abas] == ABAS
    dados = _aba(livro, "dados")
    assert dados.columns == DATA.columns
    assert dados["territorio"].to_list() == ["=1+2", "Paraíba"]
    assert dados["c2_code"].cast(pl.String).to_list() == ["0015", "0016"]
    assert str(dados["periodo_inicio"][0]) == "2022-01-01"
    assert dados["valor"].to_list() == [10, None]
    assert not _xml(livro, "xl/worksheets/sheet2.xml").findall(".//m:f", NS)
    assert render_workbook(DATA, PACOTE) == livro


def test_aba_arquivos_descreve_a_propria_planilha_sem_hash() -> None:
    arquivos = _aba(render_workbook(DATA, PACOTE), "arquivos")
    assert arquivos["arquivo"].to_list() == ["dados.xlsx"]
    assert "SHA256SUMS.txt" in arquivos["descricao"][0]
    assert arquivos["bytes"].to_list() == [None]
    assert arquivos["sha256"].to_list() == [None]


def test_aba_vazia_mantem_cabecalho_e_filtro() -> None:
    folha = _xml(
        render_workbook(DATA, PACOTE), f"xl/worksheets/sheet{ABAS.index('fontes') + 1}.xml"
    )
    assert len(folha.findall("m:sheetData/m:row", NS)) == 1
    filtro = folha.find("m:autoFilter", NS)
    assert filtro is not None
    assert filtro.attrib["ref"] == "A1:G1"


def test_leia_me_traz_a_capa_e_links() -> None:
    livro = render_workbook(DATA, PACOTE)
    texto = _capa_em_texto(livro)
    for esperado in (
        CAPA.titulo,
        CAPA.subtitulo,
        "Como citar",
        CAPA.citacao,
        "Fonte e licença",
        "Filtros aplicados",
        "• Aviso sintético.",
        "nas outras abas desta planilha",
        "30/12/2026 21:40 (horário de Brasília)",
    ):
        assert esperado in texto
    links = _xml(livro, "xl/worksheets/sheet1.xml").findall("m:hyperlinks/m:hyperlink", NS)
    internos = [link.attrib["location"] for link in links if "location" in link.attrib]
    assert internos == [f"'{aba}'!A1" for aba in ABAS[1:]]
    with zipfile.ZipFile(io.BytesIO(livro)) as archive:
        externos = archive.read("xl/worksheets/_rels/sheet1.xml.rels").decode()
    assert "https://example.org/licenca" in externos
    assert "https://example.org/painel" in externos


@pytest.mark.parametrize("texto", ["palavra " * 6_000, "x" * 40_000])
def test_capa_longa_ocupa_varias_linhas_sem_cortar(texto: str) -> None:
    livro = render_workbook(DATA, replace(PACOTE, capa=replace(CAPA, avisos=[texto])))
    junto = "".join(_capa_em_texto(livro).split())
    assert "".join(texto.split()) in junto
    linhas = _xml(livro, "xl/worksheets/sheet1.xml").findall("m:sheetData/m:row", NS)
    assert max(float(linha.attrib.get("ht", 0)) for linha in linhas) <= 409


def test_texto_acima_do_limite_vai_a_textos_longos() -> None:
    longo = "Nota; com vírgulas, ação e =fórmula. " * 1_000
    fontes: list[dict[str, Any]] = [{"source_id": "s1", "afirmacao": longo}]
    livro = render_workbook(DATA, replace(PACOTE, fontes=fontes))
    celula = _aba(livro, "fontes")["afirmacao"][0]
    assert celula.startswith(longo[:2_000])
    assert "aba textos_longos (aba fontes, linha 2, campo afirmacao)" in celula
    partes = _aba(livro, "textos_longos").sort("parte")
    assert partes["chave"].to_list() == ["s1", "s1"]
    assert "".join(partes["texto"].to_list()) == longo


def test_linhas_acima_do_limite_do_excel(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(export_workbook, "MAX_ROWS", 1)
    with pytest.raises(WorkbookLimitError, match="aba dados"):
        render_workbook(DATA, PACOTE)


def test_modelo_tem_fato_primeiro_e_abas_unicas_com_links() -> None:
    prefixo = "dim_categoria_classificacao_muito_longa"
    tabelas = {
        prefixo + "_a": DATA.select("territorio"),
        prefixo + "_b": DATA.select("c2_code"),
        prefixo[:31]: DATA.select("status"),
        "fato_observacao": DATA,
    }
    livro, abas = render_workbook_tabelas(tabelas, PACOTE)
    assert abas[prefixo[:31]] == prefixo[:31]
    assert all(len(aba) <= 31 for aba in abas.values())
    assert len({aba.casefold() for aba in abas.values()}) == len(tabelas)
    assert render_workbook_tabelas(tabelas, PACOTE) == (livro, abas)
    assert render_workbook_tabelas(dict(reversed(tabelas.items())), PACOTE)[1] == abas
    dimensoes = [abas[nome] for nome in tabelas if nome != "fato_observacao"]
    esperadas = ["Leia-me", "fato_observacao", *dimensoes, *ABAS[2:]]
    folhas = _xml(livro, "xl/workbook.xml").findall("m:sheets/m:sheet", NS)
    assert [folha.attrib["name"] for folha in folhas] == esperadas
    links = _xml(livro, "xl/worksheets/sheet1.xml").findall("m:hyperlinks/m:hyperlink", NS)
    internos = [link.attrib["location"] for link in links if "location" in link.attrib]
    assert internos == [f"'{aba}'!A1" for aba in esperadas[1:]]
    assert _aba(livro, "arquivos")["arquivo"].to_list() == ["modelo.xlsx"]
    assert _aba(livro, abas[prefixo + "_b"])["c2_code"].to_list() == ["0015", "0016"]


def test_fato_acima_do_limite_real_do_excel() -> None:
    fato = pl.DataFrame({"row_id": pl.int_range(1, 1_048_577, eager=True)})
    with pytest.raises(WorkbookLimitError, match="aba fato_pagamento"):
        render_workbook_tabelas({"fato_pagamento": fato}, PACOTE)
