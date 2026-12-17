"""Leitura exata e rastreável dos XLSX do Sinesp (ADR-0059)."""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterator, Mapping
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation, localcontext
from pathlib import Path

import polars as pl

from odb_processing.contracts import LINEAGE, SINESP_SOURCE
from odb_processing.parsers import Lineage, ParseError

NAMESPACE = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS = {"s": NAMESPACE}
MEASURES = ("feminino", "masculino", "nao_informado", "total_vitima", "total", "total_peso")
TEXT_FIELDS = ("uf", "municipio", "evento", "agente", "arma", "faixa_etaria", "abrangencia")
COLUMNS = (
    "uf",
    "municipio",
    "evento",
    "data_referencia",
    "agente",
    "arma",
    "faixa_etaria",
    "feminino",
    "masculino",
    "nao_informado",
    "total_vitima",
    "total",
    "total_peso",
    "abrangencia",
)
QUANTUM = Decimal("0.0000000000001")


def numeric_cell(raw: str | None, *, weight: bool = False) -> Decimal | None:
    """Interpreta a célula sem float; peso usa 13 casas e desempate para o par.

    Arredondamento autorizado pelo mantenedor em 17/12/2026, preservando o literal
    original. A regra é aplicada por célula antes de qualquer consolidação.
    """
    if raw is None or raw == "":
        return None
    try:
        value = Decimal(raw)
        if not value.is_finite() or value < 0:
            raise InvalidOperation
        if not weight and value != value.to_integral_value():
            raise InvalidOperation
        with localcontext() as context:
            context.prec = 60
            rounded = value.quantize(QUANTUM, rounding=ROUND_HALF_EVEN)
        if rounded >= Decimal("1e25"):
            raise InvalidOperation
    except (InvalidOperation, ValueError) as exc:
        msg = f"Sinesp: valor inválido ou fora de Decimal(38,13): {raw!r}"
        raise ParseError(msg) from exc
    return rounded


def _cell(cell: ET.Element, shared: list[str]) -> tuple[str | None, str]:
    """Conserva o literal XML e o tipo publicado, sem executar fórmulas."""
    if cell.find("s:f", NS) is not None:
        msg = f"Sinesp: fórmula na célula {cell.get('r')}; conferir a fonte"
        raise ParseError(msg)
    kind = cell.get("t", "n")
    value = cell.find("s:v", NS)
    if kind == "inlineStr":
        text = "".join(node.text or "" for node in cell.findall(".//s:t", NS))
    elif kind == "s":
        try:
            text = shared[int(value.text or "")] if value is not None else ""
        except (ValueError, IndexError) as exc:
            msg = f"Sinesp: índice de texto inválido na célula {cell.get('r')}"
            raise ParseError(msg) from exc
    elif kind in ("n", "d", "str"):
        text = value.text or "" if value is not None else ""
    else:
        msg = f"Sinesp: tipo {kind!r} inesperado na célula {cell.get('r')}"
        raise ParseError(msg)
    return text if text != "" else None, kind


def _sheet(archive: zipfile.ZipFile) -> tuple[str, str, date, list[str]]:
    """Resolve a aba declarada e a época de datas sem confiar no nome físico do ZIP."""
    book = ET.fromstring(archive.read("xl/workbook.xml"))  # noqa: S314 — XML oficial conferido por SHA
    sheets = book.findall("s:sheets/s:sheet", NS)
    if len(sheets) != 1:
        msg = f"Sinesp: esperada uma aba anual, encontradas {len(sheets)}"
        raise ParseError(msg)
    relationships = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))  # noqa: S314
    targets = {node.get("Id"): node.get("Target", "") for node in relationships}
    sheet = sheets[0]
    target = targets[
        sheet.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
    ]
    member = target.lstrip("/") if target.startswith("/") else posixpath.normpath("xl/" + target)
    if not member.startswith("xl/worksheets/") or ".." in member.split("/"):
        msg = "Sinesp: caminho de aba inesperado no arquivo"
        raise ParseError(msg)
    prop = book.find("s:workbookPr", NS)
    epoch = (
        date(1904, 1, 1)
        if prop is not None and prop.get("date1904") in ("1", "true")
        else date(1899, 12, 30)
    )
    shared = []
    if "xl/sharedStrings.xml" in archive.namelist():
        strings = ET.fromstring(archive.read("xl/sharedStrings.xml"))  # noqa: S314
        shared = ["".join(t.text or "" for t in s.findall(".//s:t", NS)) for s in strings]
    return sheet.get("name", ""), member, epoch, shared


def _reference(raw: str | None, kind: str, epoch: date, year: str) -> date:
    """Valida a data mensal usando o serial XML exato ou a data ISO publicada."""
    try:
        if raw is None:
            raise ValueError
        if kind == "n":
            serial = Decimal(raw)
            if not serial.is_finite() or serial != serial.to_integral_value():
                raise ValueError
            result = epoch + timedelta(days=int(serial))
        else:
            result = datetime.fromisoformat(raw).date()
        if str(result.year) != year or result.day != 1:
            raise ValueError
    except (ValueError, InvalidOperation, OverflowError) as exc:
        msg = f"Sinesp: data mensal inválida para {year}: {raw!r}"
        raise ParseError(msg) from exc
    return result


def _record(
    values: Mapping[str, str | None],
    types: Mapping[str, str],
    *,
    year: str,
    sheet: str,
    row: int,
    epoch: date,
) -> dict[str, object]:
    """Normaliza uma linha sem perder campos vazios, medidas ou seus tipos originais."""
    if not values.get("evento") or not values.get("uf"):
        msg = f"Sinesp: linha {row} com conteúdo sem evento/UF; conferir a fonte"
        raise ParseError(msg)
    reference = _reference(
        values.get("data_referencia"), types.get("data_referencia", "n"), epoch, year
    )
    out: dict[str, object] = {field: values.get(field) for field in TEXT_FIELDS}
    out.update(
        source_year=year,
        source_sheet=sheet,
        source_row=row,
        data_referencia=reference,
        data_referencia_raw=values.get("data_referencia"),
        cell_types=json.dumps(types, ensure_ascii=False, sort_keys=True),
    )
    rounded = []
    for field in MEASURES:
        raw = values.get(field)
        value = numeric_cell(raw, weight=field == "total_peso")
        out[field] = value
        out[field + "_raw"] = raw
        if raw is not None and value != Decimal(raw):
            rounded.append(field)
    out["rounded_fields"] = rounded
    sexes = [out[field] for field in MEASURES[:4]]
    if all(isinstance(value, Decimal) for value in sexes) and (
        sum((Decimal(str(value)) for value in sexes[:3]), Decimal(0)) != sexes[3]
    ):
        msg = f"Sinesp: sexos divergem do total de vítimas na linha {row}"
        raise ParseError(msg)
    return out


def _row_cells(node: ET.Element, row: int, shared: list[str]) -> dict[str, tuple[str | None, str]]:
    """Confere a identidade das células antes de interpretar os valores da linha."""
    cells = {}
    for cell in node:
        reference = re.fullmatch(r"([A-Z]+)([0-9]+)", cell.get("r", ""))
        if reference is None or int(reference[2]) != row or reference[1] in cells:
            msg = f"Sinesp: coordenada de célula inválida ou repetida na linha {row}"
            raise ParseError(msg)
        cells[reference[1]] = _cell(cell, shared)
    return cells


def source_batches(  # noqa: PLR0912 — validações independentes do formato e das linhas do XLSX
    path: Path,
    *,
    year: str,
    lineage: Lineage,
    batch_size: int = 20_000,
) -> Iterator[pl.DataFrame]:
    """Entrega a Silver canônica em lotes, conferindo SHA e identidade de cada linha."""
    if batch_size < 1:
        msg = "Sinesp: tamanho do lote precisa ser positivo"
        raise ValueError(msg)
    with path.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    if checksum != lineage.bronze_checksum_sha256:
        msg = f"Sinesp: SHA-256 divergente no arquivo {path.name}"
        raise ParseError(msg)
    with zipfile.ZipFile(path) as archive:
        sheet, member, epoch, shared = _sheet(archive)
        batch: list[dict[str, object]] = []
        header: dict[str, str] | None = None
        last_row = 0
        with archive.open(member) as stream:
            parser = ET.iterparse(stream, events=("start", "end"))  # noqa: S314
            parent: ET.Element | None = None
            for action, node in parser:
                if action == "start" and node.tag == f"{{{NAMESPACE}}}sheetData":
                    parent = node
                if action != "end" or node.tag != f"{{{NAMESPACE}}}row":
                    continue
                row = int(node.get("r", "0"))
                if row <= last_row:
                    msg = "Sinesp: números de linha repetidos ou fora de ordem"
                    raise ParseError(msg)
                last_row = row
                cells = _row_cells(node, row, shared)
                if header is None:
                    if tuple(value for value, _ in cells.values()) != COLUMNS:
                        msg = "Sinesp: cabeçalho diferente das 14 colunas contratadas"
                        raise ParseError(msg)
                    header = {col: str(value) for col, (value, _) in cells.items()}
                elif any(value is not None for value, _ in cells.values()):
                    if set(cells) - set(header):
                        msg = f"Sinesp: coluna adicional na linha {row}"
                        raise ParseError(msg)
                    values = {header[col]: value for col, (value, _) in cells.items()}
                    types = {header[col]: kind for col, (_, kind) in cells.items()}
                    batch.append(
                        _record(values, types, year=year, sheet=sheet, row=row, epoch=epoch)
                    )
                if parent is not None:
                    parent.clear()
                if len(batch) >= batch_size:
                    yield _frame(batch, lineage)
                    batch = []
        if header is None:
            msg = "Sinesp: aba sem cabeçalho"
            raise ParseError(msg)
        if batch:
            yield _frame(batch, lineage)


def _frame(rows: list[dict[str, object]], lineage: Lineage) -> pl.DataFrame:
    """Aplica schema e linhagem ao lote sem inferir tipo dos números."""
    schema = {k: v for k, v in SINESP_SOURCE.schema.items() if k not in LINEAGE}
    return (
        pl.DataFrame(rows, schema=schema)
        .with_columns(*lineage.columns())
        .select(SINESP_SOURCE.frame_schema().names())
        .cast(SINESP_SOURCE.frame_schema())
    )
