"""Codificação nominal explícita, reversível e estável (ADR-0055)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

import polars as pl

from odb_processing.values import VALUE_DTYPE

ENCODING_CAVEAT_PREFIX = "Codificação nominal (ADR-0055): "
ORIGIN_CAVEAT_PREFIX = "Contrato nominal de origem (ADR-0055): "
SIGNIFICANCE_POLICY = "sidra-significance-95/1"
SIGNIFICANCE_SOURCE_POLICY = "sidra-significance-95-source/1"
SIGNIFICANCE_LABELS = {"A": 2, "Z": 3}
SIGNIFICANCE_MEANINGS = {
    "A": "Ausência de significância estatística a 95% de confiança",
    "Z": "Significância estatística a 95% de confiança",
}
_RESERVED = {"...", "..", "-", "X", "NA", "N/A"}
_BINARY = {"Não": 0, "Sim": 1}
_ABSENCE_TEXT = {
    "não se aplica",
    "nao se aplica",
    "não disponível",
    "não disponivel",
    "nao disponivel",
}


def validate_origin_contract(contract: Mapping[str, Any]) -> None:
    """Confere o contrato documentado de A/Z, sem calcular significância.

    A prova da nota e dos IDs é feita pelo adaptador SIDRA antes da captura.
    O contrato acompanha a Gold/exportação; letras de precisão não são liberadas.
    """
    expected = {
        "policy",
        "table_id",
        "variable_id",
        "variable_name",
        "comparison_variable_id",
        "comparison_variable_name",
        "comparison_unit",
        "descriptor_sha256",
        "notes_sha256",
        "confidence_level",
        "meanings",
    }
    if (
        not isinstance(contract, Mapping)
        or set(contract) != expected
        or contract.get("policy") not in {SIGNIFICANCE_POLICY, SIGNIFICANCE_SOURCE_POLICY}
        or contract.get("confidence_level") != "95%"
        or contract.get("meanings") != SIGNIFICANCE_MEANINGS
    ):
        raise ValueError("Contrato nominal de origem sem significado oficial comprovado")
    bound = contract["policy"] == SIGNIFICANCE_POLICY
    for key in ["table_id", "variable_id", *(["comparison_variable_id"] if bound else [])]:
        if not isinstance(contract[key], str) or not re.fullmatch(r"[0-9]{1,12}", contract[key]):
            raise ValueError("Contrato nominal exige IDs oficiais explícitos")
    for key in ["descriptor_sha256", "notes_sha256"]:
        if not isinstance(contract[key], str) or not re.fullmatch(r"[0-9a-f]{64}", contract[key]):
            raise ValueError("Contrato nominal exige hashes do descritor e da nota")
    names = ["variable_name", *(["comparison_variable_name", "comparison_unit"] if bound else [])]
    if any(not isinstance(contract[k], str) or not contract[k].strip() for k in names) or (
        bound and contract["variable_id"] == contract["comparison_variable_id"]
    ):
        raise ValueError("Contrato nominal exige variável de comparação e nomes da fonte")
    if not bound and any(
        contract[k] is not None
        for k in ["comparison_variable_id", "comparison_variable_name", "comparison_unit"]
    ):
        raise ValueError(
            "Contrato nominal sem vínculo quantitativo exige comparação não determinada"
        )


def validate_labels(
    labels: Mapping[str, int], *, origin_contract: Mapping[str, Any] | None = None
) -> None:
    """Recusa colisões, números e marcadores que exigem semântica própria."""
    if origin_contract is not None:
        validate_origin_contract(origin_contract)
        if dict(labels) != SIGNIFICANCE_LABELS:
            raise ValueError("Significância oficial exige dicionário fixo A = 2 e Z = 3")
    if not labels or len(set(labels.values())) != len(labels):
        raise ValueError("Dicionário nominal vazio ou com códigos repetidos")
    for label, code in labels.items():
        if (
            not isinstance(label, str)
            or not label.strip()
            or label != label.strip()
            or label in _RESERVED
            or label.casefold() in _ABSENCE_TEXT
            or (
                re.fullmatch(r"[A-Z]", label)
                and not (origin_contract is not None and label in SIGNIFICANCE_LABELS)
            )
            or re.fullmatch(r"-?\d+(?:\.\d+)?", label)
        ):
            raise ValueError(f"Rótulo {label!r} exige contrato próprio; não codificar ausência")
        if type(code) is not int or not 0 <= code < 10**25:
            raise ValueError("Código nominal deve ser inteiro não negativo compatível com Decimal")
        if label in _BINARY and code != _BINARY[label]:
            raise ValueError("Codificação binária exige Não = 0 e Sim = 1")


def extend_labels(
    observed: Iterable[str],
    previous: Mapping[str, int],
    *,
    origin_contract: Mapping[str, Any] | None = None,
) -> dict[str, int]:
    """Acrescenta rótulos sem reajustar códigos anteriores nem apagar categorias ausentes."""
    labels = dict(previous)
    if labels:
        validate_labels(labels, origin_contract=origin_contract)
    new = set(observed) - labels.keys()
    # Reservar 0/1 evita colisão quando Sim/Não só aparece numa remessa posterior.
    for label in sorted(new & _BINARY.keys()):
        labels[label] = _BINARY[label]
    code = max([1, *labels.values()]) + 1
    for label in sorted(new - _BINARY.keys()):
        labels[label] = code
        code += 1
    validate_labels(labels, origin_contract=origin_contract)
    return labels


def encode_values(
    frame: pl.DataFrame,
    dictionaries: Mapping[str, Mapping[str, int]],
    *,
    origin_contracts: Mapping[str, Mapping[str, Any]] | None = None,
) -> pl.DataFrame:
    """Codifica só variáveis contratadas; preserva value_raw e todos os estados especiais."""
    contracts = origin_contracts or {}
    if not set(contracts) <= dictionaries.keys():
        raise ValueError("Contrato nominal sem dicionário para a variável")
    result = frame
    available = set(frame["variable_id"].unique())
    for variable, labels in dictionaries.items():
        contract = contracts.get(variable)
        validate_labels(labels, origin_contract=contract)
        if contract is not None and contract["variable_id"] != variable:
            raise ValueError("Contrato nominal pertence a outra variável")
        if variable not in available:
            raise ValueError(f"Variável nominal {variable} ausente na Silver")
        selected = pl.col("variable_id") == variable
        raw = pl.col("value_raw")
        if contract is not None:
            # Fora de A/Z, só os marcadores de ausência/sigilo comprovados podem
            # permanecer. Outra letra não vira faixa de precisão por engano.
            special = (
                ((raw == "X") & (pl.col("value_status") == "suppressed"))
                | ((raw == "...") & (pl.col("value_status") == "not_available"))
                | ((raw == "..") & (pl.col("value_status") == "not_applicable"))
                | ((raw == "-") & (pl.col("value_status") == "true_zero") & (pl.col("value") == 0))
            )
            unknown = result.filter(
                selected & ~(raw.is_in(list(labels)) | special).fill_null(False)
            )
        else:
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


def read_encoding(
    caveats: Iterable[str], *, table_id: str | None, variable_id: str | None
) -> tuple[dict[str, int], dict[str, Any] | None] | None:
    """Lê o mesmo contrato nominal para a ficha e os formatos de exportação."""
    notes = list(caveats)
    encoded = [
        n.removeprefix(ENCODING_CAVEAT_PREFIX)
        for n in notes
        if n.startswith(ENCODING_CAVEAT_PREFIX)
    ]
    origins = [
        n.removeprefix(ORIGIN_CAVEAT_PREFIX) for n in notes if n.startswith(ORIGIN_CAVEAT_PREFIX)
    ]
    if len(encoded) > 1:
        raise ValueError("Indicador com mais de um dicionário nominal; revisar o release")
    if len(origins) > 1 or (origins and not encoded):
        raise ValueError("Contrato nominal de origem sem dicionário único; revisar o release")
    if not encoded:
        return None
    labels = json.loads(encoded[0])
    origin = json.loads(origins[0]) if origins else None
    if not isinstance(labels, dict) or (origin is not None and not isinstance(origin, dict)):
        raise ValueError("Contrato nominal com estrutura inválida; revisar o release")
    validate_labels(labels, origin_contract=origin)
    if origin is not None and (
        origin["table_id"] != str(table_id) or origin["variable_id"] != str(variable_id)
    ):
        raise ValueError("Contrato nominal de origem pertence a outro indicador")
    return labels, origin
