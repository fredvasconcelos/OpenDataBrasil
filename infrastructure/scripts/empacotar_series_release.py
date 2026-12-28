"""Empacota as séries unificadas de um release para a API (ADR-0052, U5 e U7).

Grava ``<destino>/<release_id>/series-unificadas.json`` (e o SHA-256 ao lado), ao lado do
índice de metadados. A API lê o arquivo do release que serve e recusa o de outro release.
O arquivo traz, por série, as fases, as medidas, a regra das categorias e o nome original
de cada categoria em cada fase (para o tooltip e a exportação). Nenhum valor entra aqui.

Uso (a partir da raiz do ops):
    python -I empacotar_series_release.py --series <series-unificadas.json> \
        --acrescimo <pasta do acréscimo> --destino data/logs/catalogo-camadas
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

SCHEMA = "odb-series-release/1"


def pacote(series: list[dict[str, Any]], release_id: str, series_sha: str) -> dict[str, Any]:
    """Só o que a API precisa: fases, medidas, regra e nomes originais por fase."""
    out = []
    for s in series:
        originais: dict[str, dict[str, str]] = {}
        for c in s["categorias"]:
            originais[c["key"]] = {m["tabela"]: m["nome"] for m in c["members"]}
        out.append(
            {
                "id": s["id"],
                "label": s["label"],
                "classificacao_id": s["classificacao_id"],
                "fases": [
                    {k: f[k] for k in ("tabela", "periodos", "regime", "quebra") if k in f}
                    for f in s["fases"]
                ],
                "medidas": [{"id": m["id"], "variaveis": m["variaveis"]} for m in s["medidas"]],
                "regra": {
                    k: s[k]
                    for k in (
                        "regra_categorias",
                        "classes_por_codigo",
                        "correspondencia",
                        "correspondencia_prova",
                        "nao_somar",
                    )
                    if k in s
                },
                "originais": originais,
            }
        )
    return {"schema": SCHEMA, "release_id": release_id, "series_sha256": series_sha, "series": out}


def main() -> None:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--series", type=Path, required=True)
    p.add_argument("--acrescimo", type=Path, required=True)
    p.add_argument("--destino", type=Path, required=True)
    p.add_argument(
        "--release-id",
        help="release que herda a Gold do acréscimo (ex.: uma integração posterior); "
        "padrão: o release do acréscimo",
    )
    a = p.parse_args()
    release = json.loads((a.acrescimo / "release.json").read_text())
    relatorio = json.loads((a.acrescimo / "relatorio.json").read_text())
    raw = a.series.read_bytes()
    series_sha = hashlib.sha256(raw).hexdigest()
    series = json.loads(raw)["series"]
    # O arquivo tem de ser o mesmo que gerou a Gold do release (mesmas séries e linhas).
    if set(relatorio["series"]) != {s["id"] for s in series}:
        raise SystemExit("séries diferentes das do acréscimo")
    for s in series:
        n = sum(1 for c in s["categorias"])
        if relatorio["series"][s["id"]]["dim_category"] != n:
            raise SystemExit(f"{s['id']}: {n} categorias, o acréscimo gravou outra quantidade")
    rid = a.release_id or release["release_id"]
    folder = a.destino / rid
    folder.mkdir(parents=True, exist_ok=True)
    body = json.dumps(pacote(series, rid, series_sha), ensure_ascii=False, sort_keys=True)
    target = folder / "series-unificadas.json"
    target.write_text(body, encoding="utf-8")
    digest = hashlib.sha256(body.encode()).hexdigest()
    (folder / "series-unificadas.json.sha256").write_text(f"{digest}  series-unificadas.json\n")
    print(json.dumps({"arquivo": str(target), "release_id": rid, "sha256": digest}))


if __name__ == "__main__":
    main()
