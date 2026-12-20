"""Une catálogos nativos reconciliados, conservando identidades e contratos.

Suplementos da D-5 compartilham classificações com as básicas, mas têm datasets,
fatos e indicadores próprios. Uma classificação só pode acrescentar datasets;
qualquer outra divergência é recusada. Não altera Gold, valores ou regras de soma.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from odb_semantics.juntar import merge_portal, merge_records, merge_semantics

__all__ = ["merge_portal", "merge_records", "merge_semantics"]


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
