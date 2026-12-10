"""Une catálogos nativos reconciliados, conservando identidades e contratos.

Suplementos da D-5 compartilham classificações com as básicas, mas têm datasets,
fatos e indicadores próprios. Uma classificação só pode acrescentar datasets;
qualquer outra divergência é recusada. Não altera Gold, valores ou regras de soma.
"""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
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


def main() -> None:
    """Grava em diretório novo somente depois de validar os dois catálogos unidos."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--acrescimo", type=Path, required=True)
    parser.add_argument("--saida", type=Path, required=True)
    parser.add_argument("--acrescentar-coordenadas", action="store_true")
    args = parser.parse_args()
    outputs = {}
    for name, merge in [("portal", merge_portal), ("semantic", merge_semantics)]:
        inputs = [
            json.loads((root / f"{name}.json").read_text()) for root in (args.base, args.acrescimo)
        ]
        outputs[name] = (
            merge_semantics(*inputs, append_coordinates=args.acrescentar_coordenadas)
            if name == "semantic"
            else merge(*inputs)
        )
    args.saida.mkdir(parents=True, exist_ok=False)
    for name, payload in outputs.items():
        (args.saida / f"{name}.json").write_text(json.dumps(payload, ensure_ascii=False) + "\n")
    report = {
        "base": str(args.base),
        "acrescimo": str(args.acrescimo),
        "indicators": len(outputs["semantic"]["indicators"]),
        "classifications": len(outputs["semantic"]["classifications"]),
        "themes": len(outputs["portal"]["themes"]),
    }
    (args.saida / "juntar-relatorio.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    )
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
