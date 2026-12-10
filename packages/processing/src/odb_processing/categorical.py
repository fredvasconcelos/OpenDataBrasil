"""Codificação nominal explícita, reversível e estável (ADR-0055)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

import polars as pl

from odb_processing.values import VALUE_DTYPE

ENCODING_CAVEAT_PREFIX = "Codificação nominal (ADR-0055): "
_RESERVED = {"...", "..", "-", "X", "NA", "N/A"}
_BINARY = {"Não": 0, "Sim": 1}
_ABSENCE_TEXT = {
    "não se aplica",
    "nao se aplica",
    "não disponível",
    "não disponivel",
    "nao disponivel",
}


def validate_labels(labels: Mapping[str, int]) -> None:
    """Recusa colisões, números e marcadores que exigem semântica própria."""
    if not labels or len(set(labels.values())) != len(labels):
        raise ValueError("Dicionário nominal vazio ou com códigos repetidos")
    for label, code in labels.items():
        if (
            not isinstance(label, str)
            or not label.strip()
            or label != label.strip()
            or label in _RESERVED
            or label.casefold() in _ABSENCE_TEXT
            or re.fullmatch(r"[A-Z]|-?\d+(?:\.\d+)?", label)
        ):
            raise ValueError(f"Rótulo {label!r} exige contrato próprio; não codificar ausência")
        if type(code) is not int or not 0 <= code < 10**25:
            raise ValueError("Código nominal deve ser inteiro não negativo compatível com Decimal")
        if label in _BINARY and code != _BINARY[label]:
            raise ValueError("Codificação binária exige Não = 0 e Sim = 1")


def extend_labels(observed: Iterable[str], previous: Mapping[str, int]) -> dict[str, int]:
    """Acrescenta rótulos sem reajustar códigos anteriores nem apagar categorias ausentes."""
    labels = dict(previous)
    if labels:
        validate_labels(labels)
    new = set(observed) - labels.keys()
    # Reservar 0/1 evita colisão quando Sim/Não só aparece numa remessa posterior.
    for label in sorted(new & _BINARY.keys()):
        labels[label] = _BINARY[label]
    code = max([1, *labels.values()]) + 1
    for label in sorted(new - _BINARY.keys()):
        labels[label] = code
        code += 1
    validate_labels(labels)
    return labels


def encode_values(
    frame: pl.DataFrame, dictionaries: Mapping[str, Mapping[str, int]]
) -> pl.DataFrame:
    """Codifica só variáveis contratadas; preserva value_raw e todos os estados especiais."""
    result = frame
    available = set(frame["variable_id"].unique())
    for variable, labels in dictionaries.items():
        validate_labels(labels)
        if variable not in available:
            raise ValueError(f"Variável nominal {variable} ausente na Silver")
        selected = pl.col("variable_id") == variable
        raw = pl.col("value_raw")
        unknown = result.filter(
            selected
            & pl.col("value_status").is_in(["valid", "rounded_zero", "conversion_error"])
            & ~raw.is_in(list(labels))
        )
        if unknown.height:
            raise ValueError(
                f"Variável {variable}: rótulos fora do dicionário fixado; revisar contrato"
            )
        encoded = selected & raw.is_in(list(labels))
        result = result.with_columns(
            pl.when(encoded)
            .then(raw.replace_strict(dict(labels), default=None, return_dtype=VALUE_DTYPE))
            .otherwise(pl.col("value"))
            .alias("value"),
            pl.when(encoded)
            .then(pl.lit("valid"))
            .otherwise(pl.col("value_status"))
            .alias("value_status"),
            pl.when(encoded)
            .then(pl.lit(0, dtype=pl.Int8))
            .otherwise(pl.col("value_decimals"))
            .alias("value_decimals"),
        )
    return result
