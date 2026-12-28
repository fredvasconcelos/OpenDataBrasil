"""Gera a tabela de unidades de exibição (ADR-0047, D2) a partir da revisão em CSV.

Entrada: ``docs/data_catalog/unidades-exibicao-2026-12-05/unidades.csv`` (92 unidades,
revisadas em 05/12/2026). Saídas:

- ``configs/catalog/unidades.toml``: a configuração versionada (fonte única);
- ``apps/portal/src/lib/unidades.json``: a cópia que o portal empacota. Um teste do portal
  confere a cópia com o TOML.

Só a exibição usa a tabela: dados, API e exportações ficam como a fonte (D1).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
from typing import Any

RULE_VERSION = "exibicao-valores/1"
ROOT = Path(__file__).resolve().parents[2]
CSV_PATH = ROOT / "docs/data_catalog/unidades-exibicao-2026-12-05/unidades.csv"
TOML_PATH = ROOT / "configs/catalog/unidades.toml"
PORTAL_PATH = ROOT / "apps/portal/src/lib/unidades.json"


def toml_str(value: str) -> str:
    """Texto TOML entre aspas, com as fugas necessárias."""
    return json.dumps(value, ensure_ascii=False)


def read_rows(path: Path) -> list[dict[str, Any]]:
    """Lê o CSV revisado e normaliza cada unidade."""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    with path.open(encoding="utf-8", newline="") as handle:
        for raw in csv.DictReader(handle):
            unit = raw["unidade_publicada"]
            if unit in seen:
                raise SystemExit(f"unidade repetida: {unit}")
            seen.add(unit)
            abbreviate = raw["abreviar"].strip()
            if abbreviate not in {"sim", "nunca"}:
                raise SystemExit(f"abreviar inválido em {unit}: {abbreviate!r}")
            factor = raw["fator"].strip()
            if abbreviate == "sim" and not factor:
                raise SystemExit(f"unidade abreviável sem fator: {unit}")
            rows.append(
                {
                    "publicada": unit,
                    "tipo": raw["tipo"].strip(),
                    "fator": int(factor) if factor else None,
                    "singular": raw["unidade_base_singular"].strip(),
                    "plural": raw["unidade_base_plural"].strip(),
                    "abreviar": abbreviate == "sim",
                    "observacao": raw["observacao"].strip(),
                }
            )
    return rows


def render_toml(rows: list[dict[str, Any]], digest: str) -> str:
    """Escreve a configuração em TOML, uma tabela por unidade."""
    lines = [
        "# Unidades de exibição (ADR-0047, D2). Gerado por",
        "# infrastructure/scripts/gerar_unidades_exibicao.py a partir de",
        "# docs/data_catalog/unidades-exibicao-2026-12-05/unidades.csv; não editar à mão.",
        "# Só a exibição usa esta tabela: dados, API e exportações ficam como a fonte (D1).",
        "versao = 1",
        f"regra = {toml_str(RULE_VERSION)}",
        f"origem_sha256 = {toml_str(digest)}",
        "",
    ]
    for row in rows:
        lines.append("[[unidades]]")
        lines.append(f"publicada = {toml_str(row['publicada'])}")
        lines.append(f"tipo = {toml_str(row['tipo'])}")
        if row["fator"] is not None:
            lines.append(f"fator = {row['fator']}")
        if row["singular"]:
            lines.append(f"singular = {toml_str(row['singular'])}")
            lines.append(f"plural = {toml_str(row['plural'])}")
        lines.append(f"abreviar = {'true' if row['abreviar'] else 'false'}")
        if row["observacao"]:
            lines.append(f"observacao = {toml_str(row['observacao'])}")
        lines.append("")
    return "\n".join(lines)


def portal_table(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Cópia enxuta para o portal: só as unidades que abreviam."""
    units = {
        row["publicada"]: {
            "tipo": row["tipo"],
            "fator": row["fator"],
            "singular": row["singular"],
            "plural": row["plural"],
        }
        for row in rows
        if row["abreviar"]
    }
    return {"regra": RULE_VERSION, "unidades": units}


def main() -> None:
    """Gera o TOML e a cópia do portal."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=CSV_PATH)
    parser.add_argument("--toml", type=Path, default=TOML_PATH)
    parser.add_argument("--portal", type=Path, default=PORTAL_PATH)
    args = parser.parse_args()
    data = args.csv.read_bytes()
    rows = read_rows(args.csv)
    args.toml.write_text(render_toml(rows, hashlib.sha256(data).hexdigest()), encoding="utf-8")
    args.portal.write_text(
        json.dumps(portal_table(rows), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    abbreviating = sum(1 for row in rows if row["abreviar"])
    print(json.dumps({"unidades": len(rows), "abreviam": abbreviating}, ensure_ascii=False))


if __name__ == "__main__":
    main()
