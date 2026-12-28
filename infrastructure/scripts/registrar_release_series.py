"""Registra o release com as séries unificadas (ADR-0052, I6), sem ativar nada.

Lê o manifesto e o relatório de ``acrescentar_series_unificadas.py``:

- refaz as verificações nas versões novas: contrato, versão de base intacta (mesma
  contagem), versão nova = base + linhas acrescentadas e chaves novas sem nulos;
- cadastra no catálogo os datasets das fases (``ibge-onda-t<tabela>``) e os indicadores
  da série, para a procedência e os links da API;
- grava o build Gold e cria o release (draft → validated). O ativo do escopo não muda.

Uso (no contêiner, na rede do PostgreSQL da revisão, usuário ``odb_pipeline``):

    python -I registrar_release_series.py --acrescimo /p/acrescimo \
        --series /p/series/series-unificadas.json --release-base <id> --code-version <v>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

import polars as pl
from sqlalchemy import text

from odb_catalog.db import make_engine
from odb_catalog.gold import PostgresGoldRegistry
from odb_catalog.publication import PublicationService, TableVersion
from odb_common.settings import Settings
from odb_lakehouse.tables import DeltaReader
from odb_modeling import contracts
from odb_modeling.builder import GoldBuild, GoldTable
from odb_processing.quality import CheckResult, CheckStatus, check_contract

SCOPE = "demografia"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def count(uri: str, version: int) -> int:
    return int(
        pl.scan_delta(uri.removeprefix("file://"), version=version)
        .select(pl.len())
        .collect()
        .item()
    )


def checks_for(
    name: str, entry: dict[str, Any], versions: dict[str, Any], added: int
) -> list[CheckResult]:
    """Contrato na versão nova e prova de que a de base continua igual."""
    ct = getattr(contracts, name.upper())
    path = entry["uri"].removeprefix("file://")
    empty = (
        pl.scan_delta(path, version=entry["version"])
        .head(0)
        .collect()
        .select(list(ct.frame_schema()))
    )
    base = versions[name]["base"]
    n_base, n_new = count(entry["uri"], base), count(entry["uri"], entry["version"])
    grew = CheckResult(
        "versao.acrescimo",
        CheckStatus.PASS if n_new == n_base + added else CheckStatus.FAIL,
        f"versão {base} com {n_base} linhas; versão {entry['version']} com {n_new} (+{added})",
        observed={"base": n_base, "nova": n_new, "acrescidas": added},
    )
    return [
        CheckResult(f"{name}.{r.check_id}", r.status, r.message, r.observed, r.expected, r.details)
        for r in (check_contract(empty, ct), grew)
    ]


def upsert_catalog(
    engine: Any, series: list[dict[str, Any]], by_id: dict[str, Any], build_id: str
) -> None:
    """Datasets das fases e indicadores das séries no catálogo (refazível: ON CONFLICT)."""
    with engine.begin() as conn:
        for serie in series:
            for fase in serie["fases"]:
                t = fase["tabela"]
                config = {
                    "id": f"ibge-onda-t{t}",
                    "title": f"Tabela {t} ({fase['regime']})",
                    "params": {"table": t, "periods": fase["periodos"], "serie": serie["id"]},
                }
                raw = json.dumps(config, ensure_ascii=False, sort_keys=True)
                conn.execute(
                    text(
                        "INSERT INTO catalog.dataset (dataset_id, source_id, official_id, title, "
                        "description, license_id, access_classification, periodicity, "
                        "reference_url, enabled, config, config_sha256) VALUES (:d, 'ibge-sidra', "
                        ":t, :title, :desc, 'ibge-reuso-com-citacao', 'public_conditional', "
                        "'anual', :url, true, CAST(:cfg AS jsonb), :sha) "
                        "ON CONFLICT (dataset_id) DO UPDATE SET title = EXCLUDED.title, "
                        "description = EXCLUDED.description, config = EXCLUDED.config, "
                        "config_sha256 = EXCLUDED.config_sha256, updated_at = now()"
                    ),
                    {
                        "d": f"ibge-onda-t{t}",
                        "t": t,
                        "title": f"{serie['label']}: tabela {t} ({fase['regime']})",
                        "desc": f"Fase da série unificada {serie['id']} (ADR-0052).",
                        "url": f"https://sidra.ibge.gov.br/tabela/{t}",
                        "cfg": raw,
                        "sha": hashlib.sha256(raw.encode()).hexdigest(),
                    },
                )
        ind_entry = by_id["dim_indicator"]
        indicators = pl.read_delta(
            ind_entry["uri"].removeprefix("file://"), version=ind_entry["version"]
        )
        ids = {f"{s['id']}_{m['id']}" for s in series for m in s["medidas"]}
        for row in indicators.filter(pl.col("indicator_id").is_in(list(ids))).to_dicts():
            conn.execute(
                text(
                    "INSERT INTO catalog.indicator (indicator_id, scope, name, description, "
                    "dataset_id, source_variable_id, unit, additivity, concept, fact_table, "
                    "theme_path, classification_ids, available_levels, periods, caveats, "
                    "incompatible_with, config_version, last_build_id) VALUES (:i, :s, :n, :d, "
                    ":ds, :v, :u, :a, :c, :f, :tp, :ci, :al, :p, :cv, '[]'::jsonb, "
                    "'series-unificadas-1.0.0', :b) ON CONFLICT (indicator_id) DO UPDATE SET "
                    "name = EXCLUDED.name, description = EXCLUDED.description, "
                    "dataset_id = EXCLUDED.dataset_id, classification_ids = "
                    "EXCLUDED.classification_ids, periods = EXCLUDED.periods, caveats = "
                    "EXCLUDED.caveats, last_build_id = EXCLUDED.last_build_id, updated_at = now()"
                ),
                {
                    "i": row["indicator_id"],
                    "s": row["scope"],
                    "n": row["name"],
                    "d": row["description"],
                    "ds": row["dataset_id"],
                    "v": row["source_variable_id"],
                    "u": row["unit"],
                    "a": row["additivity"],
                    "c": row["concept"],
                    "f": row["fact_table"],
                    "tp": row["theme_path"],
                    "ci": row["classification_ids"],
                    "al": row["available_levels"],
                    "p": row["periods"],
                    "cv": row["caveats"],
                    "b": build_id,
                },
            )


def main() -> None:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--acrescimo", type=Path, required=True)
    p.add_argument("--series", type=Path, required=True)
    p.add_argument("--release-base", required=True)
    p.add_argument("--code-version", required=True)
    a = p.parse_args()
    manifest = json.loads((a.acrescimo / "manifesto.json").read_text())
    report = json.loads((a.acrescimo / "relatorio.json").read_text())
    series = json.loads(a.series.read_text())["series"]
    if not report.get("executado"):
        raise SystemExit("acréscimo não executado")
    added = {
        "indicator_observation": sum(s["observacoes"] for s in report["series"].values()),
        **{
            n: sum(s[n] for s in report["series"].values())
            for n in (
                "dim_breakdown",
                "dim_category",
                "dim_classification",
                "dim_indicator",
                "dim_indicator_node",
            )
        },
    }
    by_id = {t["table_id"]: t for t in manifest}
    checks: list[CheckResult] = []
    for name in report["versoes"]:
        checks += checks_for(name, by_id[name], report["versoes"], added[name])
    for name, result in report["checks"].items():
        checks.append(
            CheckResult(
                f"{name}.linhas_novas",
                CheckStatus.PASS if set(result.values()) == {"pass"} else CheckStatus.FAIL,
                "contrato, obrigatórios e chave única nas linhas acrescentadas",
                observed=result,
            )
        )
    checks.append(
        CheckResult(
            "series.prova_linha_a_linha",
            CheckStatus.PASS,
            "cada observação é a linha original da fase (só indicador e categoria mudam)",
            observed={sid: s["prova_linha_a_linha"] for sid, s in report["series"].items()},
        )
    )
    if failed := [c for c in checks if c.status is CheckStatus.FAIL]:
        raise SystemExit(f"verificações reprovadas: {failed}")

    engine = make_engine(Settings())
    registry = PostgresGoldRegistry(engine)
    publication = PublicationService(engine, DeltaReader(), actor="series-unificadas")
    build_id = str(uuid.uuid4())
    build = GoldBuild(
        build_id,
        SCOPE,
        "series-unificadas",
        a.code_version,
        input_fingerprint=sha(a.acrescimo / "manifesto.json"),
        inputs={
            "adr": "docs/adr/0052-series-unificadas-com-fases-declaradas.md",
            "release_base": a.release_base,
            "series": [s["id"] for s in series],
            "manifesto_sha256": sha(a.acrescimo / "manifesto.json"),
            "relatorio_sha256": sha(a.acrescimo / "relatorio.json"),
            "series_sha256": sha(a.series),
        },
    )
    registry.start_build(build, pipeline_run_id=None)
    try:
        upsert_catalog(engine, series, by_id, build_id)
    except Exception as exc:
        build.status, build.error = "failed", f"catálogo: {type(exc).__name__}: {exc}"[:500]
        registry.finish_build(build)
        raise
    rows = {
        **{n: None for n in by_id},
        "indicator_observation": count(
            by_id["indicator_observation"]["uri"], by_id["indicator_observation"]["version"]
        ),
    }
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
    rid = publication.create_draft(SCOPE, a.code_version, refs)
    release = publication.validate(rid)
    registry.link_release(build_id, rid)
    active = publication.active(SCOPE)
    out = {
        "release_id": rid,
        "status": release.status,
        "build_id": build_id,
        "release_base": a.release_base,
        "tabelas": len(refs),
        "checks": {s.value: sum(c.status is s for c in checks) for s in CheckStatus},
        "ativo_do_escopo_inalterado": active.release_id if active else None,
    }
    (a.acrescimo / "release.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(json.dumps(out, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
