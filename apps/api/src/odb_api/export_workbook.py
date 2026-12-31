"""Planilhas do pacote (ADR-0068): Leia-me e tabelas rastreáveis, sem fórmulas de fonte.

``dados.xlsx``, ``modelo.xlsx`` e ``metadados.xlsx`` compartilham a capa e as abas de metadados.
"""

from __future__ import annotations

import io
import json
import re
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

import polars as pl
import xlsxwriter

# Importação mútua: ver a nota em export_package. Uso só dentro das funções.
from odb_api import export_package

NAVY = "#071D41"
BLUE = "#1351B4"
MAX_CELL = 32_767
MAX_ROWS = 1_048_575
MAX_ABA = 31
EXCERPT = 2_000
LONG_SHEET = "textos_longos"
LONG_COLUMNS = ["aba", "linha", "chave", "campo", "caracteres", "parte", "partes", "texto"]
COVER = "Leia-me"
SHEETS = {
    "dados": "As linhas exportadas.",
    "dicionario": "O que é cada coluna.",
    "categorias": "Códigos, rótulos e definições das categorias exportadas.",
    "fontes": "Fontes oficiais e licenças.",
    "metodos": "Como os números são obtidos e seus limites.",
    "proveniencia": "Release, tabelas de origem, filtros e pedido que refaz o arquivo.",
    "arquivos": "Arquivos de dados, tamanhos e SHA-256.",
    LONG_SHEET: "Íntegra dos textos que não cabem em uma célula do Excel.",
}
WIDE = {
    "afirmacao", "definicao", "descricao", "lacunas", "limites", "metodo", "sha256", "texto",
    "universo", "url", "valor", "valores",
}  # fmt: skip
WRAPPED = {"dicionario", "categorias", "proveniencia", "arquivos"}
MAX_URL = 2_079
COVER_CHARS = 100  # por linha, com folga, na largura das colunas B e C da aba Leia-me
COVER_LINES = 12  # por célula: a altura de uma linha do Excel vai só até 409 pontos


class WorkbookLimitError(ValueError):
    """Conteúdo não cabe em uma planilha sem perda."""


def _text(value: Any) -> str:
    """Serializa estruturas e mantém códigos/decimais textuais."""
    if isinstance(value, (Mapping, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def _parts(text: str) -> list[str]:
    """Fatias de até MAX_CELL caracteres que, concatenadas, devolvem o texto."""
    return [text[i : i + MAX_CELL] for i in range(0, len(text), MAX_CELL)] or [""]


def _excerpt(text: str, sheet: str, row: int, column: str) -> str:
    """Trecho inicial com aviso de onde está a íntegra; cabe sempre numa célula."""
    size, limit = (f"{n:,}".replace(",", ".") for n in (len(text), MAX_CELL))
    return (
        f"{text[:EXCERPT]} […]\n\nTexto resumido: o original tem {size} caracteres"
        f" e o Excel aceita {limit} por célula. A íntegra está na aba {LONG_SHEET}"
        f" (aba {sheet}, linha {row + 1}, campo {column})."
    )


def _footer(gerado_em: str) -> str:
    return f"&L{export_package.SITE}&C{export_package.data_legivel(gerado_em)}&RPágina &P de &N"


def _table(
    book: Any,
    name: str,
    records: Sequence[Mapping[str, Any]] | pl.DataFrame,
    columns: Sequence[str],
    gerado_em: str,
    *,
    long_texts: list[dict[str, Any]] | None = None,
) -> None:
    """Escreve tabelas em A1; a marca fica fora das células tabulares.

    Um texto acima do limite da célula vira trecho com aviso, e a íntegra, em partes
    recomponíveis, entra em ``long_texts`` para a aba ``textos_longos``.
    """
    if len(records) > MAX_ROWS:
        raise WorkbookLimitError(f"a aba {name} excede o limite de linhas do Excel")
    sheet = book.add_worksheet(name)
    sheet.hide_gridlines(2)
    sheet.freeze_panes(1, 1)
    dados = isinstance(records, pl.DataFrame)
    sheet.set_tab_color(BLUE if dados else NAVY)
    sheet.set_landscape()
    sheet.fit_to_pages(1, 0)
    sheet.repeat_rows(0)
    sheet.set_header("&LGerado pelo Open Data Brasil")
    sheet.set_footer(_footer(gerado_em))
    header = book.add_format(
        {
            "bold": True,
            "font_color": "#FFFFFF",
            "bg_color": NAVY,
            "text_wrap": True,
            "valign": "vcenter",
        }
    )
    cell = book.add_format({"text_wrap": True, "valign": "top"}) if name in WRAPPED else None
    sheet.set_row(0, 35)
    for i, column in enumerate(columns):
        sheet.set_column(i, i, 48 if not dados and column in WIDE else 24)
        sheet.write_string(0, i, column, header)
    linhas = records.iter_rows(named=True) if isinstance(records, pl.DataFrame) else records
    for row, record in enumerate(linhas, 1):
        for col, column in enumerate(columns):
            value = record.get(column)
            if value is None:
                continue
            if isinstance(value, (bool, int, float)):
                sheet.write(row, col, value, cell)
            elif isinstance(value, Decimal) and column == "valor" and "value_exact" in columns:
                # Nas contas, o valor numérico tem uma cópia exata em texto.
                sheet.write_number(row, col, float(value), cell)
            else:
                text = _text(value)
                if len(text) > MAX_CELL:
                    if long_texts is None:
                        msg = f"campo {column} da aba {name} excede o limite do Excel"
                        raise WorkbookLimitError(msg)
                    parts = _parts(text)
                    key = record.get(columns[0])
                    long_texts.extend(
                        {
                            "aba": name,
                            "linha": row + 1,
                            "chave": None if key is None else _text(key),
                            "campo": column,
                            "caracteres": len(text),
                            "parte": i,
                            "partes": len(parts),
                            "texto": part,
                        }
                        for i, part in enumerate(parts, 1)
                    )
                    text = _excerpt(text, name, row, column)
                sheet.write_string(row, col, text, cell)
    # Uma tabela vazia não ganha uma observação fictícia. Mantém cabeçalho e filtro.
    if len(records):
        sheet.add_table(
            0,
            0,
            len(records),
            len(columns) - 1,
            {
                "name": "odb_" + name,
                "style": "Table Style Medium 2",
                "columns": [{"header": column, "header_format": header} for column in columns],
            },
        )
    else:
        sheet.autofilter(0, 0, 0, len(columns) - 1)


def _slices(text: str, size: int) -> list[str]:
    """Trechos da capa que cabem numa linha do Excel; quebra em espaço quando possível."""
    out: list[str] = []
    for paragraph in text.splitlines():
        rest = paragraph.strip()
        while len(rest) > size:
            cut = rest.rfind(" ", 1, size + 1)
            cut = cut if cut > 0 else size
            out.append(rest[:cut])
            rest = rest[cut:].lstrip()
        if rest:
            out.append(rest)
    return out or [""]


def _cover_formats(book: Any) -> list[Any]:
    """Formatos da capa: título, seção, corpo, rótulo, caixa da citação e link."""
    base = {"font_size": 11, "font_color": "#333333", "text_wrap": True, "valign": "top"}
    white = {"bg_color": NAVY, "font_color": "#FFFFFF", "text_wrap": True, "valign": "vcenter"}
    return [
        book.add_format({**white, "bold": True, "font_size": 20}),
        book.add_format({"font_size": 13, "font_color": NAVY, "bold": True}),
        book.add_format(base),
        book.add_format({**base, "bold": True}),
        book.add_format({**base, "border": 1, "border_color": BLUE}),
        book.add_format({**base, "font_color": BLUE, "underline": 1}),
    ]


def _cover(book: Any, capa: export_package.Capa, sheets: Sequence[str]) -> None:
    """Aba Leia-me: a mesma capa do PDF em células, com links para as outras abas."""
    sheet = book.add_worksheet(COVER)
    sheet.hide_gridlines(2)
    sheet.set_tab_color(BLUE)
    sheet.set_column(0, 0, 3)
    sheet.set_column(1, 1, 26)
    sheet.set_column(2, 2, 90)
    title, section, body, label, boxed, link = _cover_formats(book)
    row = 0

    def write(text: str, fmt: Any, *, head: str | None = None, chars: int = COVER_CHARS) -> None:
        """Escreve um texto em uma ou mais linhas, com altura que mostra tudo."""
        nonlocal row
        columns = chars if head is None else chars - 24
        for i, part in enumerate(_slices(text, columns * COVER_LINES)):
            lines = -(-len(part) // columns) or 1
            sheet.set_row(row, lines * fmt.font_size * 1.4 + 4)
            url = part.startswith(("https://", "http://")) and " " not in part
            url = url and len(part) <= MAX_URL
            if head is None:
                sheet.merge_range(row, 1, row, 2, "", fmt)
                sheet.write_string(row, 1, part, fmt)
            else:
                sheet.write_string(row, 1, head if i == 0 else "", label)
                if url:
                    sheet.write_url(row, 2, part, link, part)
                else:
                    sheet.write_string(row, 2, part, fmt)
            row += 1

    if export_package.LOGO.is_file():
        sheet.set_row(0, 54)
        sheet.insert_image(
            0,
            1,
            str(export_package.LOGO),
            {
                "x_scale": 0.3,
                "y_scale": 0.3,
                "y_offset": 8,
                "description": export_package.AUTOR,
            },
        )
        row = 1
    write(capa.titulo, title, chars=50)
    if capa.subtitulo:
        write(capa.subtitulo, label)
    for paragraph in capa.resumo:
        write(paragraph, body)
    for name, lines in export_package.secoes_capa(capa, "nas outras abas desta planilha"):
        row += 1
        write(name, section)
        for line in lines:
            text = f"• {line.texto}" if line.marcador else line.texto
            write(text, boxed if name == "Como citar" else body, head=line.rotulo)
    row += 1
    write("Abas desta planilha", section)
    for name in sheets:
        sheet.write_url(row, 1, f"internal:'{name}'!A1", link, name)
        sheet.write_string(row, 2, SHEETS.get(name, f"Tabela {name}."), body)
        row += 1
    sheet.set_header("&LGerado pelo Open Data Brasil")
    sheet.set_footer(_footer(capa.gerado_em))
    sheet.set_paper(9)
    sheet.print_area(0, 0, row - 1, 2)
    sheet.fit_to_pages(1, 0)


def render_book(
    pacote: export_package.MetadadosPacote,
    arquivos: Sequence[Mapping[str, Any]],
    data: pl.DataFrame | None = None,
) -> bytes:
    """Leia-me, dados (se houver) e as abas de metadados, com as colunas fixas do contrato."""
    return _render_book(pacote, arquivos, {"dados": data} if data is not None else {})


def _render_book(
    pacote: export_package.MetadadosPacote,
    arquivos: Sequence[Mapping[str, Any]],
    dados: Mapping[str, pl.DataFrame],
) -> bytes:
    capa = pacote.capa
    tables: list[tuple[str, Sequence[Mapping[str, Any]], Sequence[str]]] = [
        ("dicionario", pacote.dicionario, export_package.DICTIONARY_COLUMNS),
        ("categorias", pacote.categorias, export_package.CATEGORY_COLUMNS),
        ("fontes", pacote.fontes, export_package.SOURCE_COLUMNS),
        ("metodos", pacote.metodos, export_package.METHOD_COLUMNS),
        (
            "proveniencia",
            [{"campo": campo, "valor": valor} for campo, valor in pacote.proveniencia],
            ("campo", "valor"),
        ),
        ("arquivos", arquivos, export_package.FILE_COLUMNS),
    ]
    output = io.BytesIO()
    with xlsxwriter.Workbook(
        output, {"strings_to_formulas": False, "strings_to_urls": False}
    ) as book:
        book.set_properties(
            {
                "title": capa.titulo,
                "subject": capa.subtitulo,
                "author": export_package.AUTOR,
                "company": export_package.AUTOR,
                "created": export_package.instante_utc(capa.gerado_em),
            }
        )
        book.set_custom_property("contrato", export_package.PACKAGE_CONTRACT)
        book.set_custom_property("release_id", capa.release_id)
        _cover(book, capa, [*dados, *(name for name, _, _ in tables), LONG_SHEET])
        long_texts: list[dict[str, Any]] = []
        for aba, tabela in dados.items():
            _table(book, aba, tabela, tabela.columns, capa.gerado_em, long_texts=long_texts)
        for name, records, columns in tables:
            _table(book, name, records, columns, capa.gerado_em, long_texts=long_texts)
        # A aba existe sempre (estrutura estável para Power Query); vazia quando nada excede.
        _table(book, LONG_SHEET, long_texts, LONG_COLUMNS, capa.gerado_em)
    return output.getvalue()


def nomes_abas(tables: Mapping[str, pl.DataFrame]) -> dict[str, str]:
    """Preserva nomes curtos e resolve colisões sem depender da ordem das dimensões."""
    usados = {nome.casefold() for nome in (COVER, *SHEETS)}
    abas: dict[str, str] = {}
    for nome in sorted(tables, key=lambda n: (len(n), n)):
        base = re.sub(r"\W", "_", nome)
        aba = base[:MAX_ABA]
        indice = 1
        while aba.casefold() in usados:
            indice += 1
            sufixo = f"_{indice}"
            aba = base[: MAX_ABA - len(sufixo)] + sufixo
        usados.add(aba.casefold())
        abas[nome] = aba
    return {nome: abas[nome] for nome in tables}


def render_workbook_tabelas(
    tables: Mapping[str, pl.DataFrame], pacote: export_package.MetadadosPacote
) -> tuple[bytes, dict[str, str]]:
    """Gera modelo.xlsx e devolve também o nome da aba de cada tabela."""
    abas = nomes_abas(tables)
    dados = {
        abas[nome]: tables[nome] for nome in sorted(tables, key=lambda n: not n.startswith("fato_"))
    }
    proprio = {
        "arquivo": "modelo.xlsx",
        "descricao": "Esta planilha contém o fato, as dimensões e os metadados. "
        f"O SHA-256 está em {export_package.CHECKSUMS}.",
    }
    return _render_book(pacote, [proprio], dados), abas


def render_workbook(data: pl.DataFrame, pacote: export_package.MetadadosPacote) -> bytes:
    """``dados.xlsx`` completo: os dados e as mesmas abas de ``metadados.xlsx``.

    A aba ``arquivos`` descreve a própria planilha sem tamanho nem hash: um arquivo não pode
    conter o próprio SHA-256. O valor está em ``SHA256SUMS.txt``.
    """
    proprio = {
        "arquivo": "dados.xlsx",
        "descricao": "Esta planilha: dados e metadados. O SHA-256 está em "
        f"{export_package.CHECKSUMS}.",
    }
    return render_book(pacote, [proprio], data)
