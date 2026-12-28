"""União de catálogos nativos reconciliados (semantic.json e portal.json da onda).

Suplementos da D-5 compartilham classificações com as básicas, mas têm datasets,
fatos e indicadores próprios. Uma classificação só pode acrescentar datasets;
qualquer outra divergência é recusada. Não altera Gold, valores ou regras de soma.

Usada pela integração SIDRA (``juntar_catalogos_sidra.py``) e pelo orquestrador.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from odb_semantics import SemanticCatalog
from odb_semantics.capture_notes import merge_scope_notes
from odb_semantics.portal import PortalConfig


def merge_records(
    base: list[dict[str, Any]],
    additional: list[dict[str, Any]],
    *,
    context: str,
    dataset_union: bool = False,
    scope_union: bool = False,
) -> list[dict[str, Any]]:
    """Preserva a ordem e recusa um identificador comum com contrato diferente."""
    out = copy.deepcopy(base)
    by_id = {str(r.get("id", json.dumps(r, sort_keys=True))): r for r in out}
    if len(by_id) != len(out):
        raise ValueError(f"{context}: identificador repetido na base")
    for row in additional:
        key = str(row.get("id", json.dumps(row, sort_keys=True)))
        if key not in by_id:
            item = copy.deepcopy(row)
            by_id[key] = item
            out.append(item)
            continue
        previous = by_id[key]
        if dataset_union:
            a = {k: v for k, v in previous.items() if k != "datasets"}
            b = {k: v for k, v in row.items() if k != "datasets"}
            if a != b:
                raise ValueError(f"{context}.{key}: contrato de classificação divergente")
            previous["datasets"] = list(dict.fromkeys([*previous["datasets"], *row["datasets"]]))
        elif scope_union:
            a = {k: v for k, v in previous.items() if k != "caveats"}
            b = {k: v for k, v in row.items() if k != "caveats"}
            if a != b:
                raise ValueError(f"{context}.{key}: contrato divergente no acréscimo")
            previous["caveats"] = merge_scope_notes(previous["caveats"], row["caveats"])
        elif previous != row:
            raise ValueError(f"{context}.{key}: contrato divergente")
    return out


def merge_semantics(
    base: dict[str, Any], additional: dict[str, Any], *, append_coordinates: bool = False
) -> dict[str, Any]:
    """Une configurações semânticas; apenas datasets de classificações podem crescer."""
    out = copy.deepcopy(base)
    lists = {
        "classifications",
        "facts",
        "indicators",
        "pending_installation",
        "consistency",
        "geometry",
    }
    if set(base) != set(additional):
        raise ValueError("Catálogos semânticos com campos diferentes")
    for key, value in base.items():
        if key in lists:
            out[key] = merge_records(
                value,
                additional[key],
                context=key,
                dataset_union=key == "classifications",
                scope_union=append_coordinates and key == "indicators",
            )
        elif key == "content_sha256":
            out[key] = ""
        elif value != additional[key]:
            raise ValueError(f"Catálogos semânticos incompatíveis em {key}")
    return SemanticCatalog.model_validate(out).model_dump(mode="json")


def merge_portal(base: dict[str, Any], additional: dict[str, Any]) -> dict[str, Any]:
    """Acrescenta KPIs nas tabelas existentes, sem criar temas ou opções duplicadas."""
    out = copy.deepcopy(base)
    for key in set(base) | set(additional):
        if key not in {"themes", "dimension_order"} and base.get(key) != additional.get(key):
            raise ValueError(f"Configurações de portal incompatíveis em {key}")
    out["dimension_order"] = list(
        dict.fromkeys([*base["dimension_order"], *additional["dimension_order"]])
    )
    themes = {t["id"]: t for t in out["themes"]}
    for theme in additional["themes"]:
        if theme["id"] not in themes:
            new_theme = copy.deepcopy(theme)
            themes[theme["id"]] = new_theme
            out["themes"].append(new_theme)
            continue
        previous = themes[theme["id"]]
        if {k: v for k, v in previous.items() if k != "subthemes"} != {
            k: v for k, v in theme.items() if k != "subthemes"
        }:
            raise ValueError(f"Tema {theme['id']}: metadados divergentes")
        subthemes = {s["id"]: s for s in previous["subthemes"]}
        for sub in theme["subthemes"]:
            if sub["id"] not in subthemes:
                new_sub = copy.deepcopy(sub)
                subthemes[sub["id"]] = new_sub
                previous["subthemes"].append(new_sub)
                continue
            old_sub = subthemes[sub["id"]]
            if {k: v for k, v in old_sub.items() if k != "kpis"} != {
                k: v for k, v in sub.items() if k != "kpis"
            }:
                raise ValueError(f"Subtema {sub['id']}: metadados divergentes")
            old_sub["kpis"] = merge_records(
                old_sub["kpis"], sub["kpis"], context=f"kpis.{sub['id']}"
            )
    return PortalConfig.model_validate(out).model_dump(mode="json")
