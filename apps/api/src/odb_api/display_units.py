"""Escala de exibição das unidades nos metadados (ADR-0047, D8.2 e D8.3).

A tabela vem de ``configs/catalog/unidades.toml`` (D2), gerada a partir da revisão de
05/12/2026. A API e as exportações **não** convertem nem abreviam valores (D1): estes blocos
só descrevem o que o portal faz na tela, para quem consome os dados saber a regra.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

RULE_VERSION = "exibicao-valores/1"
RULE_TEXT = (
    "Só na tela: o valor publicado é multiplicado pelo fator da unidade e abreviado em mil, "
    "milhão, bilhão ou trilhão, com até 3 algarismos significativos e sem mais precisão do "
    "que a fonte publicou; eixos, legendas e tabelas usam uma escala única."
)
UNCHANGED = "Os valores deste arquivo não foram convertidos nem abreviados."


def load_display_units(path: str | Path | None) -> dict[str, dict[str, Any]]:
    """Unidades por nome publicado; sem arquivo, mapa vazio (a API segue sem o bloco)."""
    if not path or not Path(path).exists():
        return {}
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    return {unit["publicada"]: unit for unit in data.get("unidades", [])}


def display_block(unit: str, units: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    """Bloco ``display`` da API e do catálogo (D8.2); ``None`` para unidade sem entrada."""
    entry = units.get(unit)
    if entry is None:
        return None
    return {
        "unit_published": unit,
        "unit_base": entry.get("plural"),
        "factor": entry.get("fator"),
        "kind": entry["tipo"],
        "abbreviate": bool(entry["abreviar"]),
        "rule_version": RULE_VERSION,
    }


def export_block(unit: str, display: Mapping[str, Any] | None) -> dict[str, Any]:
    """Campos de exibição das exportações (D8.3), com a declaração de valor integral."""
    if display is None:
        return {
            "unidade_publicada": unit,
            "fator_unidade": None,
            "unidade_base": None,
            "tipo_unidade": None,
            "abreviacao_na_exibicao": "não",
            "regra_exibicao": f"{RULE_VERSION} (ADR-0047): unidade sem entrada na tabela; "
            "exibida como publicada.",
            "declaracao": UNCHANGED,
        }
    abbreviate = bool(display["abbreviate"])
    return {
        "unidade_publicada": display["unit_published"],
        "fator_unidade": display["factor"],
        "unidade_base": display["unit_base"],
        "tipo_unidade": display["kind"],
        "abreviacao_na_exibicao": "sim" if abbreviate else "não",
        "regra_exibicao": f"{RULE_VERSION} (ADR-0047): "
        + (RULE_TEXT if abbreviate else "exibida como publicada, sem conversão nem abreviação."),
        "declaracao": UNCHANGED,
    }


# Definições do dicionário de campos para o bloco ``exibicao`` dos metadados.
EXPORT_FIELDS: dict[str, str] = {
    "exibicao.unidade_publicada": "Unidade como a fonte publicou (ex.: Mil pessoas).",
    "exibicao.fator_unidade": "Multiplicador da unidade publicada (Mil pessoas = 1000).",
    "exibicao.unidade_base": "Unidade base depois do fator (ex.: pessoas).",
    "exibicao.tipo_unidade": "Tipo da unidade na tabela de exibição (quantidade, moeda…).",
    "exibicao.abreviacao_na_exibicao": "Se o portal abrevia o valor na tela (sim/não).",
    "exibicao.regra_exibicao": "Regra de exibição e sua versão (ADR-0047).",
    "exibicao.declaracao": "Garantia de que o arquivo traz o valor integral, sem conversão.",
}
