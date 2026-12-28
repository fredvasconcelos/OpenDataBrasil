"""Identificadores oficiais na serialização dos indicadores nativos por medida."""

from __future__ import annotations

import re
from collections.abc import Mapping


def official_variable_id(indicator: Mapping[str, object]) -> str | None:
    """Recupera a variável SIDRA do contrato D-R2 sem trocar a identidade interna.

    O capturador identifica cada medida por ``variavel_mcategoria`` e conserva a
    variável original nas observações. Catálogo, ficha e exportação devem citar o
    código oficial; somente o namespace e o conceito exatos desse contrato permitem
    retirar o sufixo. Outros indicadores conservam o identificador recebido.
    """
    value = indicator.get("source_variable_id")
    if value is None:
        return None
    variable = str(value)
    match = re.fullmatch(r"([0-9]+)_m[0-9]+", variable)
    table = str(indicator.get("source_table_id", ""))
    if (
        match is not None
        and table.isascii()
        and table.isdecimal()
        and indicator.get("dataset_id") == f"ibge-onda-t{table}"
        and indicator.get("indicator_id") == f"sidra_t{table}_v{variable}"
        and indicator.get("concept") == f"sidra_t{table}_v{match[1]}"
    ):
        return match[1]
    return variable
