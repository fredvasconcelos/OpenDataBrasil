"""Congela candidatas nativas já reconciliadas num release local sem ativá-lo."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import resource
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import polars as pl
from polars.testing import assert_frame_equal
from sqlalchemy import Engine, text

from odb_catalog.db import make_engine
from odb_catalog.gold import PostgresGoldRegistry
from odb_catalog.ingestion import PostgresIngestionRegistry
from odb_catalog.migrate import upgrade
from odb_catalog.publication import PublicationService, TableVersion
from odb_catalog.silver import PostgresSilverRegistry
from odb_common.settings import Settings
from odb_common.storage import LakehouseLayout, Layer
from odb_ingestion import load_sources
from odb_ingestion.config import DatasetConfig
from odb_ingestion.connectors.sidra import SidraParams
from odb_ingestion.contract import PartitionState
from odb_ingestion.corpo import CorpoDivergenteError, abrir_corpo, caminho_corpo
from odb_ingestion.runner import ArtifactRecord
from odb_ingestion.sidra_batch import fingerprint, save_json
from odb_lakehouse.locking import InProcessLock
from odb_lakehouse.tables import DeltaReader, DeltaWriter
from odb_modeling import contracts, model
from odb_modeling.builder import GoldBuild, GoldTable
from odb_processing.categorical import ENCODING_CAVEAT_PREFIX
from odb_processing.contracts import SIDRA_OBSERVATION, Contract
from odb_processing.quality import (
    CheckResult,
    CheckStatus,
    check_contract,
    check_required,
    check_unique,
)
from odb_processing.silver import SilverInput, SilverRun
from odb_semantics import SemanticCatalog
from odb_semantics.portal import DimensionConfig, PortalConfig


def is_statistical_support(name: str) -> bool:
    """Mesmo critério nominal do inventário de 02/12; suporte não vira KPI autônomo."""
    return bool(
        re.search(
            r"coeficiente de varia|limite (?:inferior|superior)|intervalo de confian",
            name,
            re.IGNORECASE,
        )
    )


def require(condition: bool, message: str) -> None:
    """Impede publicação de pacote incoerente inclusive com Python otimizado."""
    if not condition:
        raise ValueError(message)


def source_variable(variable: str) -> str:
    """Variável de origem no SIDRA: sem o sufixo da categoria de medida (``28_m2538`` → ``28``).

    Na classificação de medida (ADR-0053, D-R2 caso 2), a variável do indicador junta a
    categoria; o descritor e o registro da fonte usam a de origem.
    """
    return re.sub(r"_m\d+$", "", variable)


def review_additivity(catalog: SemanticCatalog, descriptor: dict[str, Any]) -> SemanticCatalog:
    """Reproduz a aditividade oficial sem permitir somar códigos nominais (ADR-0055)."""
    variables = {str(v["Id"]): v for v in descriptor["Variaveis"]}
    data = catalog.model_dump(mode="json")
    for indicator in data["indicators"]:
        nominal = any(c.startswith(ENCODING_CAVEAT_PREFIX) for c in indicator["caveats"])
        indicator["additivity"] = (
            "additive"
            if not nominal
            and variables[source_variable(indicator["variable"])].get(
                "PermiteSomaUnidadesTerritoriais"
            )
            else "non_additive"
        )
        if nominal:
            indicator.update(time_aggregation=None, derived_levels=[])
    return SemanticCatalog.model_validate(data)


MEASURE = re.compile(r"_m(\d+)$")


def measure_dimension(descriptor: dict[str, Any], catalog: SemanticCatalog) -> str | None:
    """Nome da classificação de medida da candidata (ADR-0053, D-R2 caso 2), ou ``None``.

    É a classificação do descritor que saiu do catálogo e cujas categorias são os sufixos
    das variáveis dos indicadores.
    """
    suffixes = {m[1] for i in catalog.indicators if (m := MEASURE.search(i.variable))}
    if not suffixes:
        return None
    present = {c.id for c in catalog.classifications}
    found = [
        cl
        for cl in descriptor["Classificacoes"]
        if f"t{descriptor['Id']}c{cl['Id']}" not in present
        and suffixes <= {str(c["Id"]) for c in cl["Categorias"]}
    ]
    require(len(found) == 1, "Classificação de medida não identificada no descritor")
    return str(found[0]["Nome"])


def measure_view(silver: pl.DataFrame, dimension: str | None) -> pl.DataFrame:
    """A Silver como a modelagem a lê: a categoria de medida entra na variável.

    O mesmo tratamento do capturador; a Silver gravada não muda.
    """
    if dimension is None:
        return silver
    element = pl.element().struct.field("dimension")
    return silver.with_columns(
        (
            pl.col("variable_id")
            + pl.lit("_m")
            + pl.col("classifications")
            .list.eval(pl.element().filter(element == dimension).struct.field("category_id"))
            .list.first()
        ).alias("variable_id"),
        pl.col("classifications").list.eval(pl.element().filter(element != dimension)),
    )


def discover_candidates(out: Path, additional: Path | None = None) -> list[dict[str, Any]]:
    """Reutiliza Gold separada por caminhos explícitos, sem sobrescrever candidatas."""
    found = [
        {**json.loads(p.read_text()), "source_folder": str(p.parent)}
        for p in sorted(out.glob("t*/candidate.json"))
    ]
    if additional is None:
        return found
    paths = json.loads(additional.read_text())
    require(isinstance(paths, list) and bool(paths), "Lista adicional de candidatas vazia/inválida")
    tables = {c["table"] for c in found}
    for raw_path in paths:
        require(isinstance(raw_path, str), "Caminho adicional deve ser texto")
        path = Path(raw_path).resolve()
        require(
            path.is_relative_to(out.resolve()) and path.name == "candidate.json",
            "Candidata adicional fora da área de dados autorizada",
        )
        candidate = json.loads(path.read_text())
        require(
            candidate.get("state") == "gold_isolada_reconciliada",
            "Candidata adicional ainda não reconciliada",
        )
        require(
            candidate["table"] not in tables, "Tabela adicional duplicada ou já presente na raiz"
        )
        tables.add(candidate["table"])
        found.append({**candidate, "source_folder": str(path.parent)})
    return found


def assert_observations_exact(
    reader: DeltaReader,
    uri: str,
    version: int,
    sources: list[tuple[str, str, int]],
    keys: list[str],
) -> None:
    """Compara todas as linhas/colunas, limitando releitura e ordenação por dataset."""
    datasets = [dataset for dataset, _, _ in sources]
    require(len(datasets) == len(set(datasets)), "Dataset repetido nas fontes de observações")
    persisted = reader.scan(uri, version)
    observed = persisted.select("dataset_id").unique().collect()
    require(
        set(observed["dataset_id"]) == set(datasets), "Datasets persistidos divergem das fontes"
    )
    del observed
    for dataset, source_uri, source_version in sources:
        expected = reader.scan(source_uri, source_version).collect()
        require(set(expected["dataset_id"]) == {dataset}, "Fonte mistura datasets de observações")
        actual = persisted.filter(pl.col("dataset_id") == dataset).collect()
        assert_frame_equal(expected.sort(keys), actual.sort(keys))
        del expected, actual


def observation_summaries(
    frame: pl.DataFrame, *, include_breakdowns: bool = True
) -> dict[str, pl.DataFrame]:
    """Resumos de metadados; nenhuma observação/valor é criado ou alterado."""

    def compact(data: pl.DataFrame) -> pl.DataFrame:
        return pl.DataFrame(data.to_dict(as_series=False), schema=data.schema)

    summaries = {
        "stats": compact(model.indicator_stats(frame)),
        "periods": compact(frame.select("period").unique()),
        "geographies": compact(frame.select("geography_key").unique()),
        "presence": compact(
            frame.select("indicator_id", "breakdown_key")
            .unique()
            .with_columns(pl.col("breakdown_key").str.split("|"))
            .explode("breakdown_key", empty_as_null=False)
            .unique()
        ),
    }
    if include_breakdowns:
        summaries["breakdowns"] = compact(frame.select("breakdown_key").unique())
    return summaries


def restore_native_roots(
    catalog: SemanticCatalog, descriptor: dict[str, Any]
) -> tuple[SemanticCatalog, list[dict[str, Any]]]:
    """Raízes oficiais omitidas não viram filhas de outro Total."""
    data = catalog.model_dump(mode="json")
    evidence: list[dict[str, Any]] = []
    table = str(descriptor["Id"])
    for current, payload in zip(catalog.classifications, data["classifications"], strict=True):
        if not current.total_published:
            # Sem Total publicado (ADR-0053): o contrato fixou as categorias do topo; as
            # que ele deixou de fora (descontinuadas, D-R4) não têm observação nem raiz.
            continue
        source = next(
            c for c in descriptor["Classificacoes"] if current.id == f"t{table}c{c['Id']}"
        )
        known = set(current.ordered())
        missing = [c for c in source["Categorias"] if str(c["Id"]) not in known]
        require(
            all(c["NivelIdentacao"] == 0 for c in missing),
            "Categoria omitida exige hierarquia oficial própria",
        )
        if missing:
            payload["roots"] = [*current.roots, *(str(c["Id"]) for c in missing)]
            evidence.append(
                {
                    "table": table,
                    "classification": current.id,
                    "primary_total": current.total,
                    "roots": missing,
                }
            )
    return SemanticCatalog.model_validate(data), evidence


def write_observation_plan(plan_path: Path, folder: Path) -> None:
    """Grava em processo curto para liberar os buffers do sink antes da releitura."""
    started = time.monotonic()
    plan = json.loads(plan_path.read_text())
    layout = LakehouseLayout((folder / "lakehouse").as_uri())
    name = plan.get("table", "indicator_observation")
    require(name in {"indicator_observation", "dim_breakdown"}, "Tabela não permitida no plano")
    ct = getattr(contracts, name.upper())
    uri = layout.table_uri(Layer.GOLD, name)
    require(plan["uri"] == uri, "Destino da observação diverge do snapshot")
    reader = DeltaReader()

    def frames() -> Iterator[pl.DataFrame]:
        rows = 0
        for index, ref in enumerate(plan["sources"], start=1):
            scan = reader.scan(ref["uri"], ref["delta_version"])
            if name == "dim_breakdown" and ref.get("drop_none"):
                scan = scan.filter(pl.col("breakdown_key") != "none")
            for frame in scan.collect_batches(chunk_size=65_536, engine="streaming"):
                rows += frame.height
                yield frame
            if index % 32 == 0 or index == len(plan["sources"]):
                save_json(
                    folder / (name + "-write-progress.json"),
                    {
                        "table": name,
                        "sources_done": index,
                        "sources_total": len(plan["sources"]),
                        "rows": rows,
                        "elapsed_s": time.monotonic() - started,
                    },
                )

    DeltaWriter(layout, InProcessLock()).write_batches(
        uri,
        frames(),
        run_id=plan["run_id"],
        partition_by=ct.partition_by,
    )
    save_json(
        folder
        / (
            "stream-write-resource-usage.json"
            if name == "indicator_observation"
            else "breakdown-stream-write-resource-usage.json"
        ),
        {
            "elapsed_s": time.monotonic() - started,
            "process_max_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
            "sources": len(plan["sources"]),
            "version": reader.current_version(uri),
        },
    )


def stream_table(
    folder: Path, name: str, sources: list[dict[str, Any]], run: str
) -> tuple[str, int]:
    """Uma versão por tabela; processo de escrita termina antes da conferência."""
    uri = LakehouseLayout((folder / "lakehouse").as_uri()).table_uri(Layer.GOLD, name)
    reader = DeltaReader()
    if not reader.has_version(uri, 0):
        plan_path = folder / (
            "observation-sources.json"
            if name == "indicator_observation"
            else "breakdown-sources.json"
        )
        plan = {"uri": uri, "table": name, "run_id": run, "sources": sources}
        if plan_path.exists():
            require(json.loads(plan_path.read_text()) == plan, "Plano em fluxo foi alterado")
        else:
            save_json(plan_path, plan)
        subprocess.run(  # noqa: S603 - o próprio script, sem shell, com argumentos internos
            [
                sys.executable,
                "-I",
                str(Path(__file__).resolve()),
                "--out",
                str(folder.parent),
                "--root",
                str(folder.parent),
                "--snapshot",
                folder.name,
                "--write-observations-plan",
                str(plan_path),
            ],
            check=True,
        )
    require(reader.current_version(uri) == 0, "Tabela consolidada recebeu versão não prevista")
    return uri, 0


def native_breakdown_sources(
    reader: DeltaReader,
    candidates: list[dict[str, Any]],
    catalogs: list[SemanticCatalog],
    categories: pl.DataFrame,
    *,
    correction_folder: Path | None = None,
    corrections: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Equivalência nativa por tabela; namespaces provam a união sem duplicatas."""
    sources: list[dict[str, Any]] = []
    total = 0
    none_seen = False
    require(
        len({c["table"] for c in candidates}) == len(candidates), "Namespace de tabela repetido"
    )
    for candidate, catalog in zip(candidates, catalogs, strict=True):
        ref = candidate["versions"]["dim_breakdown"]
        local = reader.scan(ref["uri"], ref["delta_version"]).collect()
        ct = contracts.DIM_BREAKDOWN
        results = [check_contract(local, ct), check_required(local, ct), check_unique(local, ct)]
        require(all(c.status == CheckStatus.PASS for c in results), str(results))
        observed_ref = candidate["versions"]["indicator_observation"]
        observed = (
            reader.scan(observed_ref["uri"], observed_ref["delta_version"])
            .select("breakdown_key")
            .unique()
            .collect()
        )
        local_categories = categories.filter(
            pl.col("classification_id").is_in([c.id for c in catalog.classifications])
        )
        expected = model.build_dim_breakdown(observed, local_categories, catalog)
        ordered_expected, ordered_local = (
            expected.sort("breakdown_key"),
            local.sort("breakdown_key"),
        )
        if not ordered_expected.equals(ordered_local):
            roots = [f"{c.id}:{root}" for c in catalog.classifications for root in c.roots]
            require(bool(roots), "Diferença sem correção oficial em snapshot novo")
            if correction_folder is None:
                raise ValueError("Correção exige snapshot novo")
            assert_frame_equal(
                ordered_expected.select("breakdown_key"), ordered_local.select("breakdown_key")
            )
            affected = (
                pl.col("breakdown_key").str.split("|").list.set_intersection(roots).list.len() > 0
            )
            assert_frame_equal(ordered_expected.filter(~affected), ordered_local.filter(~affected))
            if corrections is not None:
                for before, after in zip(
                    ordered_local.filter(affected).to_dicts(),
                    ordered_expected.filter(affected).to_dicts(),
                    strict=True,
                ):
                    if before != after:
                        corrections.append(
                            {
                                "table": candidate["table"],
                                "key": before["breakdown_key"],
                                "old": before,
                                "new": after,
                                "reason": "Raiz oficial sem pai; nenhuma observação/valor alterado",
                            }
                        )
            layout = LakehouseLayout((correction_folder / "lakehouse").as_uri())
            corrected_uri = layout.table_uri(Layer.GOLD, "native_breakdown_t" + candidate["table"])
            if not reader.has_version(corrected_uri, 0):
                DeltaWriter(layout, InProcessLock()).write(
                    corrected_uri, expected, run_id="official-native-roots"
                )
            assert_frame_equal(
                expected.sort("breakdown_key"),
                reader.scan(corrected_uri, 0).sort("breakdown_key").collect(),
            )
            ref = {**ref, "uri": corrected_uri, "delta_version": 0, "original_uri": ref["uri"]}
            local = expected
        del ordered_expected, ordered_local
        del observed, expected, local_categories
        prefix = "t" + candidate["table"] + "c"
        require(
            local.filter(
                (pl.col("breakdown_key") != "none")
                & ~pl.col("breakdown_key").str.starts_with(prefix)
            ).is_empty(),
            "Namespace de cruzamento inválido",
        )
        has_none = "none" in local["breakdown_key"]
        drop_none = none_seen
        total += local.height - int(has_none and drop_none)
        sources.append({**ref, "prefix": prefix, "drop_none": drop_none})
        none_seen |= has_none
        del local
    return sources, total


def assert_breakdowns_exact(
    reader: DeltaReader,
    uri: str,
    sources: list[dict[str, Any]],
    total: int,
    *,
    batch_rows: int = 500_000,
) -> None:
    """Compara todas as colunas em lotes de chaves, incluindo o único 'none'."""
    require(batch_rows > 0, "Lote de cruzamentos deve ser positivo")
    actual = reader.scan(uri, 0)
    require(actual.select(pl.len()).collect().item() == total, "Contagem de cruzamentos diverge")

    def compare_batch(frames: list[pl.DataFrame]) -> int:
        expected = pl.concat(frames)
        persisted = actual.filter(
            pl.col("breakdown_key").is_in(expected["breakdown_key"].to_list())
        ).collect()
        assert_frame_equal(expected.sort("breakdown_key"), persisted.sort("breakdown_key"))
        return expected.height

    pending: list[pl.DataFrame] = []
    pending_rows = 0
    checked = 0
    for ref in sources:
        expected = reader.scan(ref["uri"], ref["delta_version"]).collect()
        if ref["drop_none"]:
            expected = expected.filter(pl.col("breakdown_key") != "none")
        for piece in expected.iter_slices(batch_rows):
            if pending_rows + piece.height > batch_rows:
                checked += compare_batch(pending)
                pending.clear()
                pending_rows = 0
            pending.append(piece)
            pending_rows += piece.height
        del expected
    if pending:
        checked += compare_batch(pending)
    require(checked == total, "Fontes dos cruzamentos divergem da contagem consolidada")


def unrecorded_checks(
    engine: Engine, identifier: str, checks: list[CheckResult], *, gold: bool = False
) -> list[CheckResult]:
    """Reentrega conserva checks iguais; qualquer diferença exige investigação."""
    sql = (
        "SELECT check_id,status,observed,expected,details "
        "FROM quality.gold_check_result WHERE build_id=:id"
        if gold
        else "SELECT check_id,status,observed,expected,details "
        "FROM quality.check_result WHERE run_id=:id"
    )
    with engine.connect() as conn:
        previous = {
            r["check_id"]: r
            for r in conn.execute(
                text(sql),
                {"id": identifier},
            ).mappings()
        }
    for check in checks:
        if check.check_id in previous:
            row = previous[check.check_id]
            require(
                (row["status"], row["observed"], row["expected"], row["details"])
                == (check.status.value, check.observed, check.expected, dict(check.details)),
                "Check registrado diverge da revalidação",
            )
    return [c for c in checks if c.check_id not in previous]


def _captura_conferida(checkpoint: Path) -> tuple[dict[str, Any], str]:
    """Conserva a identidade do original e aponta para o arquivo físico conferido."""
    entry = json.loads(checkpoint.read_text())
    try:
        abrir_corpo(checkpoint.parent, sha256_esperado=entry["sha256"])
    except CorpoDivergenteError as exc:
        raise ValueError("Bronze alterada no registro") from exc
    return entry, caminho_corpo(checkpoint.parent).as_uri()


def register_lineage(
    out: Path, candidate: dict[str, Any], catalog: SemanticCatalog, engine: Engine
) -> None:
    """Registra os originais conferidos e a transformação nativa sem copiar os bytes."""
    folder = Path(candidate.get("source_folder", str(out / ("t" + candidate["table"]))))
    dataset, run_id = catalog.facts[0].dataset, candidate["build_id"]
    ingestion, registry = PostgresIngestionRegistry(engine), PostgresSilverRegistry(engine)
    with engine.connect() as conn:
        started = conn.execute(
            text("SELECT 1 FROM operations.ingestion WHERE ingestion_id=:id"), {"id": run_id}
        ).scalar()
    if not started:
        ingestion.start_ingestion(
            run_id,
            dataset,
            None,
            {"snapshot": "onda-sidra", "recorte": "Básicas inteiras; ver plano persistido"},
        )
    ingestion.save_plan(run_id, json.loads((folder / "plan.json").read_text()))
    inputs, watermark = [], {}
    for checkpoint in sorted((folder / "bronze").glob("*/capture.json")):
        entry, uri = _captura_conferida(checkpoint)
        aid = str(uuid5(NAMESPACE_URL, entry["url"] + entry["sha256"]))
        at = datetime.fromisoformat(entry["retrieved_at"])
        key = entry["partition_sha256"]
        with engine.connect() as conn:
            existing = conn.execute(
                text(
                    "SELECT checksum_sha256 FROM operations.bronze_artifact WHERE artifact_id=:id"
                ),
                {"id": aid},
            ).scalar()
        if existing:
            require(existing == entry["sha256"], "Artefato diverge do catálogo")
        else:
            # Tabelas oficiais distintas podem publicar bytes idênticos. Preservar
            # a URL desta captura e apontar o original armazenado pelo contrato nativo.
            with engine.connect() as conn:
                stored = conn.execute(
                    text(
                        "SELECT artifact_id FROM operations.bronze_artifact "
                        "WHERE checksum_sha256=:sha AND ingestion_status='stored'"
                    ),
                    {"sha": entry["sha256"]},
                ).scalar()
            ingestion.record_artifact(
                ArtifactRecord(
                    aid,
                    run_id,
                    dataset,
                    key,
                    entry["url"],
                    at,
                    "reused" if stored else "stored",
                    "ibge-reuso-com-citacao",
                    "public_conditional",
                    reused_from=str(stored) if stored else None,
                    http_status=entry["http_status"],
                    content_type="application/json",
                    file_size_bytes=entry["bytes"],
                    checksum_sha256=entry["sha256"],
                    storage_uri=uri,
                    reference_period=entry["partition"]["period"],
                    response_headers=entry["headers"],
                    validation={
                        "rows": entry["rows"],
                        "coordenadas": "retângulo completo conferido",
                    },
                )
            )
        watermark[key] = (PartitionState(checksum_sha256=entry["sha256"]), aid)
        inputs.append(
            SilverInput(
                key,
                aid,
                run_id,
                uri,
                entry["sha256"],
                entry["url"],
                at,
                entry["partition"]["period"],
            )
        )
    ingestion.update_watermark(dataset, watermark)
    ingestion.finish_ingestion(
        run_id, "succeeded", {"rows": candidate["rows"], "artifacts": len(inputs)}, None
    )
    ref = candidate["versions"]["sidra_observation"]
    run = SilverRun(
        run_id,
        dataset,
        ref["uri"],
        SIDRA_OBSERVATION.name,
        SIDRA_OBSERVATION.version,
        Settings().code_version,
        input_fingerprint=fingerprint([i.checksum_sha256 for i in inputs]),
    )
    with engine.connect() as conn:
        started = conn.execute(
            text("SELECT 1 FROM operations.transformation_run WHERE run_id=:id"), {"id": run_id}
        ).scalar()
    if not started:
        registry.start_run(run, pipeline_run_id=None, inputs=inputs)
    frame = DeltaReader().scan(ref["uri"], ref["delta_version"]).collect()
    run.rows, run.delta_version, run.status = frame.height, ref["delta_version"], "succeeded"
    run.checks = [
        check_contract(frame, SIDRA_OBSERVATION),
        check_required(frame, SIDRA_OBSERVATION),
        check_unique(frame, SIDRA_OBSERVATION),
    ]
    require(all(c.status == CheckStatus.PASS for c in run.checks), "Silver inválida no registro")
    new_checks = unrecorded_checks(engine, run_id, run.checks)
    if new_checks:
        registry.record_checks(run_id, dataset, new_checks)
    registry.finish_run(run)


def main() -> None:  # noqa: PLR0912, PLR0915 - congelamento e registro transacional explícitos
    """Cria snapshot imutável; mudanças posteriores exigem outro diretório."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--write-observations-plan", type=Path, help=argparse.SUPPRESS)
    parser.add_argument(
        "--include-candidates-file",
        type=Path,
        help="Lista JSON explícita de candidate.json em Gold separada dentro de --out",
    )
    args = parser.parse_args()
    folder = args.out / args.snapshot
    if args.write_observations_plan:
        require(
            args.write_observations_plan
            in {folder / "observation-sources.json", folder / "breakdown-sources.json"},
            "Plano fora do snapshot",
        )
        write_observation_plan(args.write_observations_plan, folder)
        return
    folder.mkdir(parents=True, exist_ok=True)
    cfg = Settings()
    if cfg.pg_database != "odb_sidra_onda":
        raise ValueError("Este script só escreve no catálogo de revisão odb_sidra_onda")
    engine = make_engine(cfg)
    publication = PublicationService(engine, DeltaReader(), actor="onda-sidra-local")
    if (folder / "release.json").exists():
        release = json.loads((folder / "release.json").read_text())
        require(
            publication.get(release["release_id"]).status == "validated", "Release não validado"
        )
        require(publication.active("demografia") is None, "Escopo isolado já possui ativo")
        print(json.dumps({"reused": True, **release}))
        return
    with engine.begin() as conn:
        for role in ["odb_pipeline", "odb_reader", "odb_metrics_writer", "odb_metrics_reader"]:
            if not conn.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname=:r"), {"r": role}
            ).scalar():
                conn.execute(text("CREATE ROLE " + role))
    upgrade(cfg.postgres_url())
    require(publication.active("demografia") is None, "Escopo isolado já possui ativo")
    discovered = discover_candidates(args.out, args.include_candidates_file)
    selected_candidates: dict[str, dict[str, Any]] = {}
    for candidate in discovered:
        previous = selected_candidates.get(candidate["table"])
        if previous is not None:
            require(
                candidate.get("scope_priority", 0) != previous.get("scope_priority", 0),
                "Duas candidatas sem prioridade de substituição",
            )
            if candidate.get("scope_priority", 0) < previous.get("scope_priority", 0):
                continue
        selected_candidates[candidate["table"]] = candidate
    candidates = [selected_candidates[t] for t in sorted(selected_candidates, key=int)]
    inputs_file = folder / "inputs.json"
    if inputs_file.exists():
        pinned_candidates = json.loads(inputs_file.read_text())
        for candidate in pinned_candidates:
            current = json.loads((Path(candidate["source_folder"]) / "candidate.json").read_text())
            require(current["build_id"] == candidate["build_id"], "Entrada fixada foi alterada")
        candidates = pinned_candidates
    else:
        save_json(inputs_file, candidates)
    if not candidates:
        raise ValueError("Nenhuma candidata validada disponível")
    catalogs = [
        SemanticCatalog.model_validate_json(
            (Path(c["source_folder"]) / "semantic.json").read_text()
        )
        for c in candidates
    ]
    # A candidata de dados restringia consultas por prudência. No manifesto de
    # revisão, a aditividade territorial deve reproduzir o descritor oficial,
    # como no gerador vigente; isso não calcula nenhum agregado novo.
    raw_index = json.loads(
        (
            args.root
            / "data/logs/dimensionamento-sidra-20261202/indice-entradas-dimensionamento.json"
        ).read_text()
    )
    paths_by_hash = {r["sha256"]: p for p, r in raw_index.items()}
    reviewed = []
    root_evidence: dict[str, Any] = {"classifications": [], "breakdowns": [], "source_calls": 0}
    descriptors_by_table: dict[str, Any] = {}
    for candidate, cat in zip(candidates, catalogs, strict=True):
        plan = json.loads((Path(candidate["source_folder"]) / "plan.json").read_text())
        checksum = plan["partitions"][0]["descriptor_sha256"]
        raw = (args.root / paths_by_hash[checksum]).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == checksum, "Descritor alterado na revisão")
        desc = json.loads(raw)
        descriptors_by_table[candidate["table"]] = desc
        corrected, restored = restore_native_roots(review_additivity(cat, desc), desc)
        root_evidence["classifications"].extend(
            {**entry, "descriptor_sha256": checksum} for entry in restored
        )
        reviewed.append(corrected)
    catalogs = reviewed
    catalog = SemanticCatalog(
        config_version="sidra-onda-1",
        scope="demografia",
        classifications=tuple(cl for cat in catalogs for cl in cat.classifications),
        facts=tuple(f for cat in catalogs for f in cat.facts),
        indicators=tuple(i for cat in catalogs for i in cat.indicators),
    )
    reader = DeltaReader()
    observation_rows = sum(c["rows"] for c in candidates)
    metadata_parts: dict[str, list[pl.DataFrame]] = {
        k: [] for k in ["stats", "periods", "geographies", "presence"]
    }
    validated_rows = 0
    all_indicator_ids: set[str] = set()
    for candidate, local_catalog in zip(candidates, catalogs, strict=True):
        ref = candidate["versions"]["indicator_observation"]
        observed = reader.scan(ref["uri"], ref["delta_version"]).collect()
        ct = contracts.INDICATOR_OBSERVATION
        results = [
            check_contract(observed, ct),
            check_required(observed, ct),
            check_unique(observed, ct),
        ]
        require(all(c.status == CheckStatus.PASS for c in results), str(results))
        ids = {i.id for i in local_catalog.indicators}
        require(set(observed["indicator_id"]) == ids, "Indicadores da fonte divergem do catálogo")
        require(not all_indicator_ids.intersection(ids), "Indicadores repetidos entre datasets")
        all_indicator_ids.update(ids)
        require(observed.height == candidate["rows"], "Contagem da observação local diverge")
        validated_rows += observed.height
        for key, metadata_summary in observation_summaries(
            observed, include_breakdowns=False
        ).items():
            metadata_parts[key].append(metadata_summary)
        del observed
        save_json(
            folder / "prepare-progress.json",
            {"phase": "metadata", "table": candidate["table"], "rows": validated_rows},
        )
    require(validated_rows == observation_rows, "Contagem global de observações diverge")
    metadata = {
        k: pl.concat(v).unique() if k != "stats" else pl.concat(v)
        for k, v in metadata_parts.items()
    }
    del metadata_parts
    datasets = {
        i.dataset: model.DatasetInfo(
            i.dataset,
            c["table"],
            f"https://sidra.ibge.gov.br/tabela/{c['table']}",
            "ibge-reuso-com-citacao",
        )
        for c, cat in zip(candidates, catalogs, strict=True)
        for i in cat.indicators
    }
    # As classificações têm namespace por tabela. Preparar seus resumos locais
    # evita o enorme plano by_dataset de toda a Silver e mantém as mesmas regras nativas.
    category_labels: dict[str, str] = {}
    variable_name_frames: list[pl.DataFrame] = []
    selected_rows = 0
    for candidate, local_catalog in zip(candidates, catalogs, strict=True):
        silver_ref = candidate["versions"]["sidra_observation"]
        local_silver = measure_view(
            reader.scan(silver_ref["uri"], silver_ref["delta_version"]).collect(),
            measure_dimension(descriptors_by_table[candidate["table"]], local_catalog),
        )
        selected = model.select_silver(
            local_silver, model.indicator_map(local_catalog, datasets), local_catalog
        )
        require(selected.height == candidate["rows"], "Contagem local diverge da candidata")
        selected_rows += selected.height
        category_labels.update(model.category_names(selected, local_catalog))
        names = selected.select("indicator_id", "period", "variable_name").unique()
        # unique/select podem manter os buffers de texto da Silver inteira vivos.
        variable_name_frames.append(
            pl.DataFrame(names.to_dict(as_series=False), schema=names.schema)
        )
        del names
        del selected, local_silver
    require(selected_rows == observation_rows, "Contagem diverge ao combinar tabelas")
    variable_names = pl.concat(variable_name_frames)
    del variable_name_frames
    run = str(
        uuid5(
            NAMESPACE_URL,
            fingerprint([[c["build_id"] for c in candidates], catalog.model_dump(mode="json")]),
        )
    )
    layout = LakehouseLayout((folder / "lakehouse").as_uri())
    writer = DeltaWriter(layout, InProcessLock())
    checks: list[CheckResult] = []
    refs: list[TableVersion] = []
    gold_tables: dict[str, GoldTable] = {}

    # Unicidade global decorre de chaves locais únicas e indicadores disjuntos.
    ct = contracts.INDICATOR_OBSERVATION
    require("indicator_id" in ct.key, "Prova de unicidade exige indicador na chave")
    empty = pl.DataFrame(schema=ct.frame_schema())
    checks.extend(
        [
            replace(check_contract(empty, ct), check_id="indicator_observation.schema.contract"),
            replace(check_required(empty, ct), check_id="indicator_observation.not_null.required"),
            CheckResult(
                "indicator_observation.unique.key",
                CheckStatus.PASS,
                "Chaves locais únicas e indicadores disjuntos",
                observed=observation_rows,
            ),
        ]
    )
    (folder / "lakehouse/gold").mkdir(parents=True, exist_ok=True)
    observation_uri, observation_version = stream_table(
        folder,
        "indicator_observation",
        [c["versions"]["indicator_observation"] for c in candidates],
        run,
    )
    save_json(
        folder / "prepare-progress.json",
        {"phase": "checking_observations", "rows": observation_rows},
    )
    assert_observations_exact(
        reader,
        observation_uri,
        observation_version,
        [
            (
                cat.facts[0].dataset,
                c["versions"]["indicator_observation"]["uri"],
                c["versions"]["indicator_observation"]["delta_version"],
            )
            for c, cat in zip(candidates, catalogs, strict=True)
        ],
        list(ct.key),
    )
    refs.append(
        TableVersion("indicator_observation", observation_uri, observation_version, ct.version)
    )
    gold_tables["indicator_observation"] = GoldTable(
        "indicator_observation", observation_uri, observation_version, ct.version, observation_rows
    )
    save_json(
        folder / "prepare-progress.json",
        {"phase": "writing_dimensions_and_facts", "rows": observation_rows},
    )

    def persist(name: str, frame: pl.DataFrame, ct: Contract) -> None:
        """Qualidade, reentrega e releitura integral antes de registrar publicação."""
        batch = [check_contract(frame, ct), check_required(frame, ct), check_unique(frame, ct)]
        require(all(c.status == CheckStatus.PASS for c in batch), str(batch))
        checks.extend(replace(c, check_id=name + "." + c.check_id) for c in batch)
        uri = layout.table_uri(Layer.GOLD, name)
        path = folder / "lakehouse/gold" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        version = (
            reader.current_version(uri)
            if path.exists()
            else writer.write(uri, frame, run_id=run, partition_by=ct.partition_by).version
        )
        assert_frame_equal(
            frame.sort(list(ct.key)), reader.scan(uri, version).collect().sort(list(ct.key))
        )
        refs.append(TableVersion(name, uri, version, ct.version))
        gold_tables[name] = GoldTable(name, uri, version, ct.version, frame.height)

    cids = [cl.id for cl in catalog.classifications]
    cats = model.build_dim_category(catalog, cids, category_labels)
    save_json(folder / "prepare-progress.json", {"phase": "checking_native_breakdowns"})
    breakdown_sources, breakdown_rows = native_breakdown_sources(
        reader,
        candidates,
        catalogs,
        cats,
        correction_folder=folder,
        corrections=root_evidence["breakdowns"],
    )
    save_json(folder / "native-root-corrections.json", root_evidence)
    save_json(
        folder / "prepare-progress.json", {"phase": "writing_breakdowns", "rows": breakdown_rows}
    )
    breakdown_uri, breakdown_version = stream_table(folder, "dim_breakdown", breakdown_sources, run)
    save_json(
        folder / "prepare-progress.json", {"phase": "checking_breakdowns", "rows": breakdown_rows}
    )
    assert_breakdowns_exact(reader, breakdown_uri, breakdown_sources, breakdown_rows)
    ct = contracts.DIM_BREAKDOWN
    empty = pl.DataFrame(schema=ct.frame_schema())
    checks.extend(
        [
            replace(check_contract(empty, ct), check_id="dim_breakdown.schema.contract"),
            replace(check_required(empty, ct), check_id="dim_breakdown.not_null.required"),
            CheckResult(
                "dim_breakdown.unique.key",
                CheckStatus.PASS,
                "Namespaces locais disjuntos; none único",
                observed=breakdown_rows,
            ),
        ]
    )
    refs.append(TableVersion("dim_breakdown", breakdown_uri, breakdown_version, ct.version))
    gold_tables["dim_breakdown"] = GoldTable(
        "dim_breakdown", breakdown_uri, breakdown_version, ct.version, breakdown_rows
    )
    save_json(folder / "prepare-progress.json", {"phase": "writing_dimensions"})
    dimensions = {
        "dim_classification": model.build_dim_classification(catalog, cids),
        "dim_category": cats,
        "dim_period": model.build_dim_period(metadata["periods"]),
        "bridge_period_ancestor": model.build_bridge_period_ancestor(metadata["periods"]),
        "dim_indicator_node": model.build_dim_indicator_node(catalog, metadata["presence"], cats),
        "dim_indicator": model.build_dim_indicator(
            catalog,
            metadata["stats"],
            variable_names,
            datasets,
            model.indicator_node_keys(catalog),
        ),
    }
    for name, frame in dimensions.items():
        persist(name, frame, getattr(contracts, name.upper()))
    for candidate, cat in zip(candidates, catalogs, strict=True):
        for fact in cat.facts:
            ref = candidate["versions"][fact.id]
            frame = reader.scan(ref["uri"], ref["delta_version"]).collect()
            ct = contracts.fact_contract(cat, fact, flags=False)
            persist(fact.id, frame, ct)
            save_json(
                folder / "prepare-progress.json",
                {
                    "phase": "writing_facts",
                    "table": candidate["table"],
                    "fact": fact.id,
                    "tables_written": len(gold_tables),
                },
            )
    # Referência já servida: uso para IDs/nomes/geometrias, sem alegar
    # harmonização histórica dos valores das pesquisas antigas.
    geo_root = args.root / "data/logs/operacional-10457-20261202/lakehouse/gold"
    for name in ["dim_geography", "bridge_geography_ancestor", "dim_geometry"]:
        frame = pl.read_delta(geo_root / name, version=0)
        persist(name, frame, getattr(contracts, name.upper()))
    geo = pl.read_delta(folder / "lakehouse/gold/dim_geography")
    require(
        metadata["geographies"]
        .unique()
        .join(geo.select("geography_key"), on="geography_key", how="anti")
        .is_empty(),
        "Referência territorial não cobre os códigos nativos",
    )
    save_json(
        folder / "prepare-progress.json",
        {"phase": "registering_catalog", "tables_written": len(gold_tables)},
    )
    sources = load_sources("/app/configs/sources")
    base = sources.datasets["ibge-sidra-10457"]
    for candidate, cat in zip(candidates, catalogs, strict=True):
        plans = json.loads((Path(candidate["source_folder"]) / "plan.json").read_text())[
            "partitions"
        ]
        first = plans[0]
        parameters = {
            "table": candidate["table"],
            "variables": list(dict.fromkeys(source_variable(i.variable) for i in cat.indicators)),
            "territorial_levels": ["n" + n[0] for n in first["levels"]],
            "period_discovery_level": "n" + first["levels"][0][0],
            "classifications": {
                "c" + c[0]: ",".join(
                    dict.fromkeys(
                        cat
                        for p in plans
                        for cl in p["classifications"]
                        if cl[0] == c[0]
                        for cat in cl[2]
                    )
                )
                for c in first["classifications"]
            },
            "periods": list(dict.fromkeys(y for p in plans for y in p["period"].split(","))),
            "estimated_values_per_period": 40000,
            "max_rows": 40000,
            "min_rows": 1,
            "refresh_recent_periods": 0,
        }
        if len(plans) > len(parameters["periods"]) and first["classifications"]:
            widest = max(
                parameters["classifications"],
                key=lambda c: len(parameters["classifications"][c].split(",")),
            )
            parameters["split_by_classification"] = [widest]
        kind = descriptors_by_table[candidate["table"]]["TipoPeriodo"]
        parameters["period_type"] = {"Ano": "ano", "Mês": "mes", "Trimestre": "trimestre"}[kind]
        SidraParams.model_validate(parameters)
        sources.datasets[cat.facts[0].dataset] = DatasetConfig.model_validate(
            {
                **base.model_dump(mode="json"),
                "id": cat.facts[0].dataset,
                "official_id": candidate["table"],
                "title": cat.facts[0].description,
                "description": "Captura nativa em revisão; planos e manifestos por tabela.",
                "periodicity": {"Ano": "anual", "Mês": "mensal", "Trimestre": "trimestral"}[kind],
                "reference_url": f"https://sidra.ibge.gov.br/tabela/{candidate['table']}",
                "params": parameters,
            }
        )
    PostgresIngestionRegistry(engine).sync_catalog(sources)
    for candidate, cat in zip(candidates, catalogs, strict=True):
        register_lineage(args.out, candidate, cat, engine)
    registry = PostgresGoldRegistry(engine)
    build = GoldBuild(
        run,
        "demografia",
        catalog.config_version,
        cfg.code_version,
        input_fingerprint=fingerprint(
            [[c["build_id"] for c in candidates], catalog.model_dump(mode="json")]
        ),
        inputs={
            "table_builds": [c["build_id"] for c in candidates],
            "source_manifests": [str(Path(c["source_folder"]) / "plan.json") for c in candidates],
            "limits": "Referência DTB 2025; sem harmonização histórica. Fichas pendentes.",
        },
    )
    with engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM operations.gold_build WHERE build_id=:id"), {"id": run}
        ).scalar()
    if not exists:
        registry.start_build(build, pipeline_run_id=None)
    build.tables, build.checks, build.status = gold_tables, checks, "succeeded"
    new_checks = unrecorded_checks(engine, run, checks, gold=True)
    if new_checks:
        registry.record_checks(run, "demografia", new_checks)
    registry.sync_indicators("demografia", catalog.config_version, run, dimensions["dim_indicator"])
    registry.finish_build(build)
    rid = publication.create_draft("demografia", cfg.code_version, refs)
    publication.validate(rid)
    registry.link_release(run, rid)
    require(publication.active("demografia") is None, "Escopo isolado já possui ativo")
    save_json(
        folder / "variable-roles.json",
        {
            i.id: "suporte_estatistico" if is_statistical_support(i.name) else "medida_nativa"
            for i in catalog.indicators
        },
    )
    observed_partitions = set(
        cats.select("classification_id", "partition_id").drop_nulls().unique().iter_rows()
    )
    themes: dict[str, Any] = {}
    for c, cat in zip(candidates, catalogs, strict=True):
        standalone = [i for i in cat.indicators if not is_statistical_support(i.name)]
        if not standalone:
            continue
        subject, _research = cat.indicators[0].path
        theme_id = model.slug(subject).replace("-", "_")
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", theme_id):
            # Só o identificador interno é limitado; o título oficial fica inteiro.
            prefix = theme_id if re.match(r"[a-z]", theme_id) else "t_" + theme_id
            theme_id = prefix[:55] + "_" + hashlib.sha256(subject.encode()).hexdigest()[:8]
        sub_id = "t" + c["table"]
        themes.setdefault(theme_id, {"id": theme_id, "label": subject, "subthemes": []})
        dimensions_config = [
            {
                "classification": cl.id,
                "partition": cl.partitions[0].id,
                "label": cl.name,
                "levels": c.get("classification_levels", {}).get(cl.id, []),
                "native_categories": True,
                "sum_categories": False,
                # Sem Total publicado (ADR-0053, D-R2 caso 3): sempre detalhada.
                **({} if cl.total_published else {"total_published": False}),
                **(
                    {"share_basis": "none"} if "share_basis" in DimensionConfig.model_fields else {}
                ),
            }
            for cl in cat.classifications
            if cl.partitions and (cl.id, cl.partitions[0].id) in observed_partitions
        ]
        themes[theme_id]["subthemes"].append(
            {
                "id": sub_id,
                "label": cat.facts[0].description,
                "kpis": [
                    {
                        "id": i.id,
                        "label": i.name,
                        "indicator": i.id,
                        "category_shares": False,
                        "dimensions": dimensions_config,
                    }
                    for i in standalone
                ],
            }
        )
    portal = PortalConfig.model_validate(
        {
            "config_version": catalog.config_version,
            "scope": "demografia",
            "dimension_order": cids,
            "themes": list(themes.values()),
        }
    )
    save_json(folder / "portal.json", portal.model_dump(mode="json"))
    save_json(folder / "semantic.json", catalog.model_dump(mode="json"))
    summary = {
        "release_id": rid,
        "status": publication.get(rid).status,
        "active": False,
        "tables": [c["table"] for c in candidates],
        "indicators": len(catalog.indicators),
        "portal_indicators": sum(
            len(sub["kpis"]) for theme in themes.values() for sub in theme["subthemes"]
        ),
        "support_indicators": sum(is_statistical_support(i.name) for i in catalog.indicators),
        "rows": observation_rows,
        "checks": len(checks),
        "snapshot": args.snapshot,
        "limits": "Básicas nativas em revisão; demais recortes e derivações pendentes.",
    }
    save_json(folder / "release.json", summary)
    print(json.dumps(summary, ensure_ascii=False))
    engine.dispose()


if __name__ == "__main__":
    main()
