"""Registra o release combinado (M1) no catálogo da revisão, sem ativar nada.

Lê o manifesto e as evidências de ``combinar_releases_sidra.py``, refaz as verificações
de contrato sobre as tabelas combinadas, grava o build Gold com a linhagem das duas
origens e cria o release (draft → validated) pelo ``PublicationService``. O escopo
ativo do catálogo não muda.

Uso (no contêiner, na rede do PostgreSQL da revisão):

    python -I registrar_release_combinado.py --evidencias /m --code-version <versão>
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from odb_catalog.db import make_engine
from odb_common.settings import Settings
from odb_orchestration.registro import (
    RegistroError,
    checagens_integracao,
    checagens_produzidas,
    checagens_tabela,
    registrar,
    sha256,
)
from odb_processing.contracts import Contract
from odb_processing.quality import CheckResult
from odb_semantics import SemanticCatalog

PRODUZIDAS = "file:///lakehouse/gold/combinado/"


def table_checks(
    name: str,
    uri: str,
    *,
    native_contract: Contract | None = None,
    coordinates_disjoint: bool = False,
) -> list[CheckResult]:
    """Checagens de uma tabela combinada, lida na versão 0 (gravada pela combinação)."""
    return checagens_tabela(
        name,
        uri,
        0,
        contrato_nativo=native_contract,
        coordenadas_disjuntas=coordinates_disjoint,
    )


def combined_table_checks(
    manifest: list[dict[str, Any]], report: dict[str, Any], catalog: SemanticCatalog | None
) -> list[CheckResult]:
    """Revalida as tabelas produzidas; referências herdadas mantêm suas versões aprovadas."""
    tabelas = report["tabelas"]
    try:
        return checagens_produzidas(
            manifest,
            {t["table_id"] for t in manifest if t["uri"].startswith(PRODUZIDAS)} & set(tabelas),
            disjuntas={n for n, v in tabelas.items() if v.get("coordenadas_disjuntas")},
            acrescimo=report.get("acrescimo_coordenadas", False),
            catalogo=catalog,
        )
    except RegistroError as exc:
        raise SystemExit(str(exc)) from exc


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--evidencias", required=True)
    p.add_argument("--code-version", required=True)
    p.add_argument("--semantica-onda", help="catálogo dos fatos nativos ampliados nesta combinação")
    p.add_argument("--release-curado", default="f1b77232-3f14-4e63-b943-82fed4fa2886")
    p.add_argument("--release-onda", default="a422cd33-0f45-425a-b3b4-26d33fa0f998")
    p.add_argument("--rotulo", default="combinado-m1", help="nome do build e do ator")
    p.add_argument("--plano", default="docs/development/plano-merge-sidra-integral.md (M1)")
    args = p.parse_args()
    evid = Path(args.evidencias)
    manifest = json.loads((evid / "manifesto-combinado.json").read_text())
    report = json.loads((evid / "combinar-relatorio.json").read_text())
    verification = json.loads((evid / "verificacao-combinado.json").read_text())
    pairs = json.loads((evid / "pares-d3.json").read_text())
    catalog = (
        SemanticCatalog.model_validate_json(Path(args.semantica_onda).read_text())
        if args.semantica_onda
        else None
    )
    tabelas = report["tabelas"]
    try:
        checks = combined_table_checks(manifest, report, catalog)
        checks += checagens_integracao(verification, pairs)
        out = registrar(
            make_engine(Settings()),
            manifest,
            checks,
            linhas={k: v.get("combinado") or v.get("rows") for k, v in tabelas.items()},
            rotulo=args.rotulo,
            code_version=args.code_version,
            entradas={
                "plano": args.plano,
                "release_curado": args.release_curado,
                "release_onda": args.release_onda,
                "manifesto_sha256": sha256(evid / "manifesto-combinado.json"),
                "relatorio_sha256": sha256(evid / "combinar-relatorio.json"),
                "script_sha256": sha256(evid / "combinar_releases_sidra.py"),
                "limits": (
                    "Combinação sem mudança de valores; famílias, % e rótulos nas fases seguintes."
                ),
            },
            impressao=sha256(evid / "manifesto-combinado.json"),
        )
    except RegistroError as exc:
        raise SystemExit(str(exc)) from exc
    (evid / "release-combinado.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(json.dumps(out, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
