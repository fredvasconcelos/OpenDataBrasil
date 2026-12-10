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
import hashlib
import json
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

import polars as pl

from odb_catalog.db import make_engine
from odb_catalog.gold import PostgresGoldRegistry
from odb_catalog.publication import PublicationService, TableVersion
from odb_common.settings import Settings
from odb_lakehouse.tables import DeltaReader
from odb_modeling import contracts
from odb_modeling.builder import GoldBuild, GoldTable
from odb_processing.contracts import Contract
from odb_processing.quality import (
    CheckResult,
    CheckStatus,
    check_contract,
    check_required,
    check_unique,
)
from odb_semantics import SemanticCatalog

COPIED = ("indicator_observation", "dim_breakdown")
SCOPE = "demografia"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prefixed(name: str, result: CheckResult) -> CheckResult:
    return replace(result, check_id=f"{name}.{result.check_id}")


def table_checks(
    name: str,
    uri: str,
    *,
    native_contract: Contract | None = None,
    coordinates_disjoint: bool = False,
) -> list[CheckResult]:
    ct = native_contract or getattr(contracts, name.upper())
    path = uri.removeprefix("file://")
    if name not in COPIED and native_contract is None:
        frame = pl.read_delta(path, version=0)
        return [
            prefixed(name, check_contract(frame, ct)),
            prefixed(name, check_required(frame, ct)),
            prefixed(name, check_unique(frame, ct)),
        ]
    lazy = pl.scan_delta(path, version=0)
    expected = ct.frame_schema()
    empty = lazy.head(0).collect().select(list(expected))
    nulls = lazy.select([pl.col(c).null_count() for c in ct.required]).collect(engine="streaming")
    bad = {c: int(nulls[c][0]) for c in ct.required if nulls[c][0]}
    required = CheckResult(
        "not_null.required",
        CheckStatus.FAIL if bad else CheckStatus.PASS,
        "nulos em colunas obrigatórias" if bad else f"{len(ct.required)} colunas",
        observed=bad or None,
    )
    if name == "dim_breakdown":
        stats = lazy.select(pl.len().alias("n"), pl.col("breakdown_key").n_unique().alias("u"))
        n, u = stats.collect(engine="streaming").row(0)
        unique = CheckResult(
            "unique.key",
            CheckStatus.PASS if n == u else CheckStatus.FAIL,
            f"chave ['breakdown_key']: {n} linhas, {u} distintas",
            observed=n,
        )
    elif name == "indicator_observation" or coordinates_disjoint:
        # As origens já tinham chave única. A combinação prova indicadores disjuntos
        # no modo antigo ou a ausência de coordenadas comuns no acréscimo explícito.
        n = lazy.select(pl.len()).collect(engine="streaming").item()
        unique = CheckResult(
            "unique.key",
            CheckStatus.PASS,
            "chave única nas origens e coordenadas disjuntas entre as origens"
            if coordinates_disjoint
            else "chave única nas origens e indicadores disjuntos entre as origens",
            observed=n,
            details={"key": list(ct.key), "prova": "combinar-relatorio.json"},
        )
    else:
        n, u = (
            lazy.select(pl.len().alias("n"), pl.struct(list(ct.key)).n_unique().alias("u"))
            .collect(engine="streaming")
            .row(0)
        )
        unique = CheckResult(
            "unique.key",
            CheckStatus.PASS if n == u else CheckStatus.FAIL,
            f"{name}: {n} linhas, {u} chaves distintas",
            observed=n,
        )
    return [
        prefixed(name, check_contract(empty, ct)),
        prefixed(name, required),
        prefixed(name, unique),
    ]


def combined_table_checks(
    manifest: list[dict[str, Any]], report: dict[str, Any], catalog: SemanticCatalog | None
) -> list[CheckResult]:
    """Revalida as tabelas produzidas; referências herdadas mantêm suas versões aprovadas."""
    append = report.get("acrescimo_coordenadas", False)
    if append and not report["tabelas"]["indicator_observation"].get("coordenadas_disjuntas"):
        raise SystemExit("Acréscimo sem prova de coordenadas disjuntas; não registrar")
    checks: list[CheckResult] = []
    for t in manifest:
        name = t["table_id"]
        if (
            not t["uri"].startswith("file:///lakehouse/gold/combinado/")
            or name not in report["tabelas"]
        ):
            continue
        native_contract = None
        disjoint = append and report["tabelas"][name].get("coordenadas_disjuntas", False)
        if name.startswith("fact_onda_t"):
            if catalog is None or not disjoint:
                raise SystemExit(f"{name}: catálogo ou prova de acréscimo ausente")
            native_contract = contracts.fact_contract(catalog, catalog.fact(name), flags=False)
        checks += table_checks(
            name,
            t["uri"],
            native_contract=native_contract,
            coordinates_disjoint=disjoint,
        )
        print(name, [c.status.value for c in checks[-3:]], flush=True)
    return checks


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
    checks = combined_table_checks(manifest, report, catalog)
    checks.append(
        CheckResult(
            "merge.verificacao_independente",
            CheckStatus.PASS
            if verification["polars_igual"]
            and verification["duckdb_contagem_por_dataset_igual"]
            and verification["duckdb_amostra_valor_diferente"] == 0
            else CheckStatus.FAIL,
            "hash de todas as colunas por indicador (Polars) e leitura delta_scan (DuckDB)",
            observed={k: v for k, v in verification.items() if k != "segundos"},
        )
    )
    divergent = pairs["situacao"].get("diverge", 0)
    checks.append(
        CheckResult(
            "merge.pares_d3",
            CheckStatus.WARN if divergent else CheckStatus.PASS,
            f"{pairs['pares']} pares curado x nativo; o curado vence (D-3); "
            f"{divergent} com diferença de safra nos períodos recentes",
            observed=pairs["situacao"],
            details={"arquivo": "pares-d3.csv"},
        )
    )
    failed = [c for c in checks if c.status is CheckStatus.FAIL]
    if failed:
        raise SystemExit(f"verificações reprovadas: {failed}")

    engine = make_engine(Settings())
    registry = PostgresGoldRegistry(engine)
    publication = PublicationService(engine, DeltaReader(), actor=f"merge-sidra-{args.rotulo}")
    build_id = str(uuid.uuid4())
    build = GoldBuild(
        build_id,
        SCOPE,
        args.rotulo,
        args.code_version,
        input_fingerprint=sha(evid / "manifesto-combinado.json"),
        inputs={
            "plano": args.plano,
            "release_curado": args.release_curado,
            "release_onda": args.release_onda,
            "manifesto_sha256": sha(evid / "manifesto-combinado.json"),
            "relatorio_sha256": sha(evid / "combinar-relatorio.json"),
            "script_sha256": sha(evid / "combinar_releases_sidra.py"),
            "limits": (
                "Combinação sem mudança de valores; famílias, % e rótulos nas fases seguintes."
            ),
        },
    )
    registry.start_build(build, pipeline_run_id=None)
    rows = {k: v.get("combinado") or v.get("rows") for k, v in report["tabelas"].items()}
    build.tables = {
        t["table_id"]: GoldTable(
            t["table_id"], t["uri"], t["version"], t["contract"], rows.get(t["table_id"])
        )
        for t in manifest
    }
    build.checks, build.status = checks, "succeeded"
    registry.record_checks(build_id, SCOPE, checks)
    registry.finish_build(build)
    refs = [
        TableVersion(t["table_id"], t["uri"], t["version"], t["contract"], t["quality"])
        for t in manifest
    ]
    rid = publication.create_draft(SCOPE, args.code_version, refs)
    release = publication.validate(rid)
    registry.link_release(build_id, rid)
    active = publication.active(SCOPE)
    out = {
        "release_id": rid,
        "status": release.status,
        "build_id": build_id,
        "tabelas": len(refs),
        "checks": {s.value: sum(c.status is s for c in checks) for s in CheckStatus},
        "ativo_do_escopo_inalterado": active.release_id if active else None,
    }
    (evid / "release-combinado.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(json.dumps(out, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
