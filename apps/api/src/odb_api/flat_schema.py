"""Contrato das colunas do arquivo plano por endereço."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from odb_semantics.bi import TipoValor

TipoColuna = Literal[
    "UInt32",
    "Int32",
    "Int64",
    "Float64",
    "String",
    "Boolean",
    "Date",
]


@dataclass(frozen=True, slots=True)
class FlatColumn:
    """Coluna lógica do arquivo plano."""

    nome: str
    tipo: TipoColuna
    oculta: bool = False


def flat_columns(
    *,
    level: str,
    dimensions: tuple[tuple[str, str], ...],
    totais: frozenset[str],
    tipo_valor: TipoValor,
    serie_classification_id: str | None,
) -> tuple[FlatColumn, ...]:
    """Descreve as colunas na ordem do arquivo plano."""
    c = FlatColumn

    out = [
        c("row_id", "UInt32", True),
        c("geography_key", "String"),
        c("territorio", "String"),
        c("uf", "String"),
        c("periodo", "String"),
    ]

    out.extend(c(label, "String") for _, label in dimensions)

    out.extend(
        (
            c("valor", tipo_valor),
            c("status", "String"),
            c("unidade", "String"),
            c("value_exact", "String", True),
            c("source_table_id", "String", True),
        )
    )

    if serie_classification_id is not None:
        out.append(c("fase", "String"))

    for dim, _ in dimensions:
        out.extend(
            (
                c(f"{dim}_code", "String"),
                c(f"{dim}_category_key", "String", True),
            )
        )
        if dim == serie_classification_id:
            out.append(c(f"{dim}_nome_original", "String"))

    out.extend(
        c(nome, "String", True) for nome in ("block_id", "kpi_id", "indicator_id", "release_id")
    )

    out.extend(c(f"{dim}_e_total", "Boolean") for dim, _ in dimensions if dim in totais)

    out.extend(
        (
            c("periodo_inicio", "Date"),
            c("periodo_fim", "Date"),
            c("periodo_rotulo", "String"),
            c("ano", "Int32"),
        )
    )

    if level == "municipio":
        out.append(c("regiao", "String"))

    return tuple(out)
