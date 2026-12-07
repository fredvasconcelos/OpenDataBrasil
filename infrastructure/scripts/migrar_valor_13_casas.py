"""Migra as tabelas Delta para o valor com 13 casas decimais (ADR-0053, D-R1).

Cada tabela com coluna ``decimal(38, 6)`` ganha uma versão nova, regravada por lotes, com
essas colunas em ``decimal(38, 13)``. A conversão só acrescenta casas: nenhum valor muda.
As versões anteriores continuam legíveis, e os releases que as fixaram não mudam.

Antes de seguir para a próxima tabela, confere na versão nova a contagem de linhas e, em
cada coluna migrada, nulos, soma, mínimo e máximo, contra a versão anterior. Sem
``--executar``, só lista o plano.

Uso (com nada mais escrevendo no lakehouse):
    python -I migrar_valor_13_casas.py --raiz /lakehouse --camada gold [--prefixo contas] \
        --relatorio migracao.json [--executar]
"""

from __future__ import annotations

import argparse
import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import polars as pl
import pyarrow as pa
from deltalake import DeltaTable

from odb_common.storage import LakehouseLayout
from odb_lakehouse.locking import InProcessLock
from odb_lakehouse.tables import DeltaWriter
from odb_processing.values import VALUE_DTYPE

OLD = (38, 6)
BATCH_ROWS = 500_000


def tables(root: Path, layer: str, prefix: str | None) -> list[Path]:
    """Pastas de tabelas Delta da camada, em ordem."""
    base = root / layer / (prefix or "")
    return sorted(p.parent for p in base.rglob("_delta_log") if p.is_dir())


def old_columns(uri: str) -> list[str]:
    """Colunas ``decimal(38, 6)`` da versão atual."""
    schema = pa.schema(DeltaTable(uri).schema().to_arrow())
    return [
        f.name
        for f in schema
        if pa.types.is_decimal(f.type) and (f.type.precision, f.type.scale) == OLD
    ]


def batches(uri: str, version: int, columns: list[str]) -> Iterator[pl.DataFrame]:
    """A versão anterior em lotes, com as colunas antigas no tipo novo."""
    dataset = DeltaTable(uri, version=version).to_pyarrow_dataset()
    for batch in dataset.to_batches(batch_size=BATCH_ROWS):
        frame = pl.from_arrow(batch)
        assert isinstance(frame, pl.DataFrame)  # noqa: S101 - RecordBatch vira DataFrame
        yield frame.with_columns(pl.col(c).cast(VALUE_DTYPE) for c in columns)


def stats(uri: str, version: int, columns: list[str]) -> dict[str, Any]:
    """Contagem e, por coluna migrada, nulos, soma, mínimo e máximo (no tipo novo)."""
    lazy = pl.scan_delta(uri, version=version)
    exprs: list[pl.Expr] = [pl.len().alias("_linhas")]
    for c in columns:
        col = pl.col(c).cast(VALUE_DTYPE)
        exprs += [
            col.null_count().alias(f"{c}.nulos"),
            col.sum().alias(f"{c}.soma"),
            col.min().alias(f"{c}.min"),
            col.max().alias(f"{c}.max"),
        ]
    row = lazy.select(exprs).collect().row(0, named=True)
    return {k: str(v) for k, v in row.items()}


def migrate(writer: DeltaWriter, uri: str, columns: list[str]) -> dict[str, Any]:
    """Regrava uma tabela e confere a versão nova contra a anterior."""
    before = DeltaTable(uri).version()
    expected = stats(uri, before, columns)
    run = str(uuid.uuid4())
    result = writer.rewrite_batches(uri, batches(uri, before, columns), run_id=run)
    got = stats(uri, result.version, columns)
    if got != expected:
        msg = f"{uri}: versão {result.version} diverge da {before}: {expected} != {got}"
        raise SystemExit(msg)
    schema = pa.schema(DeltaTable(uri).schema().to_arrow())
    if any(
        (schema.field(c).type.precision, schema.field(c).type.scale) != (38, 13) for c in columns
    ):
        raise SystemExit(f"{uri}: tipo novo não gravado")
    return {"versao_anterior": before, "versao_nova": result.version, "conferencia": got}


def main() -> None:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--raiz", type=Path, required=True, help="raiz local do lakehouse")
    p.add_argument("--camada", choices=["silver", "gold"], required=True)
    p.add_argument("--prefixo", help="subpasta da camada (ex.: contas, demografia)")
    p.add_argument("--relatorio", type=Path, required=True)
    p.add_argument("--executar", action="store_true")
    a = p.parse_args()
    layout = LakehouseLayout(a.raiz.resolve().as_uri())
    writer = DeltaWriter(layout, InProcessLock())
    report: list[dict[str, Any]] = []
    for folder in tables(a.raiz, a.camada, a.prefixo):
        uri = folder.resolve().as_uri()
        columns = old_columns(uri)
        item: dict[str, Any] = {"tabela": str(folder.relative_to(a.raiz)), "colunas": columns}
        if columns and a.executar:
            item |= migrate(writer, uri, columns)
        report.append(item)
        a.relatorio.write_text(json.dumps(report, ensure_ascii=False, indent=1))
        print(json.dumps(item, ensure_ascii=False), flush=True)
    pending = sum(1 for r in report if r["colunas"] and "versao_nova" not in r)
    print(json.dumps({"tabelas": len(report), "pendentes": pending, "executar": a.executar}))


if __name__ == "__main__":
    main()
