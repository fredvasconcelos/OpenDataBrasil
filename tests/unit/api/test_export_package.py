"""Pacote ZIP das exportações (ADR-0068): membros, hashes, capa em PDF e metadados."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import time
import zipfile
import zlib
from dataclasses import replace
from typing import Any

import polars as pl
import pytest

from odb_api.export_package import (
    CATEGORY_COLUMNS,
    DICTIONARY_COLUMNS,
    FILE_COLUMNS,
    METHOD_COLUMNS,
    PACKAGE_CONTRACT,
    SOURCE_COLUMNS,
    ArquivoPacote,
    Capa,
    MetadadosPacote,
    metadados_json,
    montar_pacote,
    render_leia_me,
    render_metadados_xlsx,
    tamanho_legivel,
)

CITACAO = "Instituto Fictício. Tabela 1. Elaboração: Open Data Brasil."
CAPA = Capa(
    titulo="População de exemplo",
    subtitulo="Unidades da Federação · 2022",
    resumo=["Dados sintéticos do teste."],
    fonte="Instituto Fictício — tabela 1",
    licenca="Licença de teste",
    licenca_url="https://example.org/licenca",
    citacao=CITACAO,
    release_id="abcdef1234567890",
    gerado_em="2026-12-30T21:40:10-03:00",
    filtros=[("Sexo", "Homens & <Mulheres>")],
)
META = MetadadosPacote(
    capa=CAPA,
    dicionario=[{"campo": "valor", "tipo": "inteiro (Int64)", "definicao": "Definição."}],
    proveniencia=[("Release", "abcdef1234567890")],
    extras={"release": {"release_id": "abcdef1234567890"}},
)
DADOS = [
    ArquivoPacote("fato.csv", b"valor\n1\n", "Tabela de fatos."),
    ArquivoPacote("parquet/fato.parquet", b"PAR1", "A mesma tabela em Parquet."),
]


def _capa(**mudancas: Any) -> MetadadosPacote:
    return replace(META, capa=replace(CAPA, **mudancas))


def _membros(pacote: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(pacote)) as archive:
        assert archive.testzip() is None
        return {nome: archive.read(nome) for nome in archive.namelist()}


def _literal(bruto: bytes) -> str:
    """Decodifica uma string literal de PDF (escapes octais, WinAnsi)."""
    texto = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), bruto)
    return re.sub(rb"\\(.)", rb"\1", texto).decode("cp1252")


def _texto_pdf(pdf: bytes) -> str:
    """Texto desenhado nas páginas, com espaços normalizados (sem depender do pypdf)."""
    partes = []
    for bruto in re.findall(rb"stream\r?\n(.*?)endstream", pdf, re.S):
        try:
            fluxo = zlib.decompress(base64.a85decode(bruto.strip().removesuffix(b"~>")))
        except (ValueError, zlib.error):
            continue
        partes += [_literal(t) for t in re.findall(rb"\(((?:\\.|[^\\()])*)\) Tj", fluxo)]
    return " ".join(" ".join(partes).split())


def _paginas(pdf: bytes) -> int:
    return len(re.findall(rb"/Type /Page\b", pdf))


def test_ordem_nomes_e_hashes_dos_membros() -> None:
    membros = _membros(montar_pacote(DADOS, META))
    assert list(membros) == [
        "LEIA-ME.pdf",
        "fato.csv",
        "parquet/fato.parquet",
        "metadados.xlsx",
        "metadados.json",
        "SHA256SUMS.txt",
    ]
    somas = membros.pop("SHA256SUMS.txt").decode()
    assert somas == "".join(
        f"{hashlib.sha256(conteudo).hexdigest()}  {nome}\n" for nome, conteudo in membros.items()
    )


def test_xlsx_de_metadados_omitido_quando_os_dados_ja_trazem_as_abas() -> None:
    dados = [ArquivoPacote("dados.xlsx", b"x", "Dados e metadados.")]
    membros = _membros(montar_pacote(dados, META, incluir_metadados_xlsx=False))
    assert list(membros) == ["LEIA-ME.pdf", "dados.xlsx", "metadados.json", "SHA256SUMS.txt"]
    assert "nas abas de dados.xlsx" in _texto_pdf(membros["LEIA-ME.pdf"])


def test_mesma_entrada_mesmos_bytes_e_data_em_utc(monkeypatch: pytest.MonkeyPatch) -> None:
    pacote = montar_pacote(DADOS, META)
    monkeypatch.setattr(time, "time", lambda: 2_000_000_000.0)  # outro dia, mesmos bytes
    assert montar_pacote(DADOS, META) == pacote
    with zipfile.ZipFile(io.BytesIO(pacote)) as archive:
        assert {i.date_time for i in archive.infolist()} == {(2026, 12, 31, 0, 40, 10)}
        assert {i.compress_type for i in archive.infolist()} == {zipfile.ZIP_DEFLATED}
        assert b"D:20261231004010+00'00'" in archive.read("LEIA-ME.pdf")


def test_data_sem_fuso_e_recusada() -> None:
    with pytest.raises(ValueError, match="sem fuso"):
        montar_pacote(DADOS, _capa(gerado_em="2026-12-30T21:40:10"))


@pytest.mark.parametrize(
    "nome",
    [
        "",
        "/etc/dados.csv",
        "../dados.csv",
        "parquet/../dados.csv",
        "parquet\\dados.csv",
        "C:dados.csv",
        "parquet//dados.csv",
        "parquet/",
        "dados\n.csv",
        "LEIA-ME.pdf",
        "metadados.xlsx",
        "Metadados.json",
        "SHA256SUMS.txt",
        "fato.csv",
        "FATO.csv",
    ],
)
def test_nomes_invalidos_reservados_ou_repetidos_sao_recusados(nome: str) -> None:
    with pytest.raises(ValueError, match=r"nome|caminho"):
        montar_pacote([*DADOS, ArquivoPacote(nome, b"", "x")], META)


def test_pdf_tem_propriedades_secoes_e_rodape() -> None:
    pdf = render_leia_me(META, DADOS)
    assert pdf.startswith(b"%PDF")
    assert b"/Lang (pt-BR)" in pdf
    assert b"/Author (Open Data Brasil)" in pdf
    titulo = re.search(rb"/Title \(((?:\\.|[^\\()])*)\)", pdf)
    assert titulo is not None
    bruto = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), titulo[1])
    bruto = re.sub(rb"\\(.)", rb"\1", bruto)
    codec = "utf-16" if bruto.startswith((b"\xfe\xff", b"\xff\xfe")) else "latin-1"
    assert bruto.decode(codec) == CAPA.titulo
    texto = _texto_pdf(pdf)
    for esperado in (
        CAPA.titulo,
        CAPA.subtitulo,
        CITACAO,
        "https://example.org/licenca",
        "30/12/2026 21:40 (horário de Brasília)",
        "Release abcdef12 ·",
        "Página 1 de 1",
        "parquet/fato.parquet",
        "8 bytes",
        "em metadados.xlsx",
    ):
        assert esperado in texto
    # Os sinais escapados saem em fragmentos próprios; aqui importa que nada se perca.
    assert "Homens&<Mulheres>" in "".join(texto.split())
    secoes = ("Como citar", "Fonte e licença", "Filtros aplicados", "Como usar", "Arquivos deste")
    posicoes = [texto.index(secao) for secao in secoes]
    assert posicoes == sorted(posicoes)
    assert "Avisos" not in texto
    assert b"/URI (https://example.org/licenca)" in pdf


def test_pdf_longo_quebra_em_paginas_sem_perder_texto() -> None:
    longo = " ".join(f"palavra{i}" for i in range(6_000))
    meta = _capa(citacao=longo, avisos=["x" * 5_000], filtros=[("Municípios", longo)])
    pdf = render_leia_me(meta, [ArquivoPacote("dados.csv", b"", longo)])
    total = _paginas(pdf)
    texto = _texto_pdf(pdf)
    assert total > 10
    assert f"Página {total} de {total}" in texto
    for i in (0, 3_000, 5_999):
        assert len(re.findall(rf"\bpalavra{i}\b", texto)) == 3


def test_pdf_troca_caractere_que_a_fonte_nao_desenha() -> None:
    texto = _texto_pdf(render_leia_me(_capa(resumo=["CO₂ e\x07 município"]), DADOS))
    assert "CO2 e município" in texto


@pytest.mark.parametrize(
    ("total", "esperado"),
    [
        (0, "0 bytes"),
        (1, "1 byte"),
        (1_023, "1.023 bytes"),
        (1_024, "1,0 KB"),
        (1_048_570, "1,0 MB"),
        (12_897_485, "12,3 MB"),
        (2_000 * 1024**3, "2.000,0 GB"),
    ],
)
def test_tamanho_legivel(total: int, esperado: str) -> None:
    assert tamanho_legivel(total) == esperado


def test_metadados_json_tem_o_contrato_e_os_extras_no_nivel_de_cima() -> None:
    bruto = metadados_json(META, DADOS)
    assert "População".encode() in bruto
    conteudo = json.loads(bruto)
    assert list(conteudo) == [
        "contrato",
        "capa",
        "dicionario",
        "categorias",
        "fontes",
        "metodos",
        "proveniencia",
        "arquivos",
        "release",
    ]
    assert conteudo["contrato"] == PACKAGE_CONTRACT
    assert conteudo["capa"]["filtros"] == [{"campo": "Sexo", "valor": "Homens & <Mulheres>"}]
    assert conteudo["capa"]["url_portal"] is None
    assert tuple(conteudo["dicionario"][0]) == DICTIONARY_COLUMNS
    assert conteudo["dicionario"][0]["valores"] is None
    assert conteudo["proveniencia"] == [{"campo": "Release", "valor": "abcdef1234567890"}]
    assert conteudo["arquivos"][0] == {
        "arquivo": "fato.csv",
        "descricao": "Tabela de fatos.",
        "bytes": 8,
        "sha256": hashlib.sha256(DADOS[0].conteudo).hexdigest(),
    }
    assert conteudo["release"] == {"release_id": "abcdef1234567890"}


def test_extras_nao_sobrescrevem_chaves_do_pacote() -> None:
    with pytest.raises(ValueError, match="fontes"):
        metadados_json(replace(META, extras={"fontes": []}), DADOS)


def test_metadados_xlsx_tem_abas_e_cabecalhos_do_contrato() -> None:
    livro = render_metadados_xlsx(META, DADOS)
    abas = pl.read_excel(io.BytesIO(livro), sheet_id=0, has_header=False, raise_if_empty=False)
    esperado = {
        "dicionario": DICTIONARY_COLUMNS,
        "categorias": CATEGORY_COLUMNS,
        "fontes": SOURCE_COLUMNS,
        "metodos": METHOD_COLUMNS,
        "proveniencia": ("campo", "valor"),
        "arquivos": FILE_COLUMNS,
    }
    assert list(abas) == ["Leia-me", *esperado, "textos_longos"]
    for aba, colunas in esperado.items():
        assert abas[aba].row(0) == colunas
    arquivos = pl.read_excel(io.BytesIO(livro), sheet_name="arquivos")
    assert arquivos["bytes"].to_list() == [8, 4]
    assert arquivos["sha256"][0] == hashlib.sha256(DADOS[0].conteudo).hexdigest()
