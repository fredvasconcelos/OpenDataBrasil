"""Construção da camada Silver (§9).

Fluxo de ``SilverBuilder.build(dataset_id)``:

1. resolve as entradas pelo watermark: o último estado válido de cada
   partição, com o artefato Bronze ``stored`` que contém os bytes;
2. confere o SHA-256 de cada arquivo Bronze antes de ler;
3. calcula uma impressão digital (checksums + versão do contrato + parâmetros).
   Se for igual à da última execução bem-sucedida, a execução termina
   ``skipped`` e **nenhuma versão Delta nova é criada**;
4. transforma (Polars) e roda as verificações de qualidade. Um ``fail``
   bloqueia a escrita;
5. compara o schema da tabela existente com o contrato. Uma mudança
   incompatível bloqueia;
6. substitui por inteiro a partição lógica do dataset (``replace_where``),
   para que linhas removidas pela fonte também saiam da Silver.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

import polars as pl
from deltalake import DeltaTable

from odb_common.logging import log_context
from odb_common.storage import LakehouseLayout, Layer, uri_to_local_path
from odb_ingestion.bronze import sha256_file
from odb_ingestion.config import ConfigError, DatasetConfig, SourceCatalog
from odb_ingestion.connectors.http_periodic import CsvContract, HttpPeriodicConnector
from odb_ingestion.connectors.sidra import SidraConnector, SidraParams, shared_table_partition
from odb_ingestion.corpo import NOMES_CORPO, abrir_artefato, abrir_corpo, tamanho_artefato
from odb_lakehouse import DeltaReader, DeltaWriter
from odb_processing import contas
from odb_processing.contas_layout import (
    CNAE_COLUMNS,
    EXECUTION_COLUMNS,
    EXECUTION_VALUES,
    LEGAL_ENTITY_COLUMNS,
    NATURE_COLUMNS,
    PAYMENT_COLUMNS,
    SIOP_ACTION_COLUMNS,
    SIOP_PLAN_COLUMNS,
    TRANSFER_COLUMNS,
)
from odb_processing.contracts import (
    CGU_BUDGET_EXECUTION,
    CGU_LEGAL_ENTITY,
    CGU_RECIPIENT_PAYMENT,
    CGU_TRANSFER,
    DTB_MUNICIPALITY,
    SIAFI_MUNICIPALITY,
    SIDRA_OBSERVATION,
    SINESP_SOURCE,
    SIOP_BUDGET_ACTION,
    SIOP_BUDGET_PLAN,
    TERRITORIAL_MESH,
    TESOURO_FPM_MUNICIPALITY,
    Contract,
    SchemaChange,
    compare_schema,
)
from odb_processing.datasus import (
    SIM_FIELDS,
    UF_CODES,
    dbc_record_count,
    read_dbc,
    residence_uf,
    sim_deaths,
)
from odb_processing.parsers import (
    Lineage,
    MeshSpec,
    ParseError,
    extract_member,
    parse_dtb_municipalities,
    parse_sidra,
    parse_territorial_mesh,
)
from odb_processing.quality import (
    CheckResult,
    CheckStatus,
    blocking,
    contas_checks,
    dtb_checks,
    mesh_checks,
    sidra_checks,
    sim_checks,
    sinesp_checks,
)
from odb_processing.sinesp import (
    COLUMNS as SINESP_COLUMNS,
)
from odb_processing.sinesp import (
    Unavailable,
    VdeReport,
    load_coverage,
    normalize_name,
    read_vde,
    sinesp_observations,
)
from odb_processing.sinesp_source import source_batches

logger = logging.getLogger(__name__)

# Bronze SIDRA acima disto (soma dos arquivos de um dataset) vira Silver em lotes de
# períodos. ~1 GB de JSON ocupa de 3 a 4 GB como DataFrame.
BATCH_BYTES = 1_000_000_000
_PERIOD = re.compile(r"-p(?P<period>[0-9A-Za-z]+)")


def _bronze_bytes(inputs: Sequence[SilverInput]) -> int:
    """Dimensiona o lote pelo JSON original mesmo quando o corpo está em gzip."""
    total = 0
    for item in inputs:
        path = Path(uri_to_local_path(item.storage_uri))
        if path.name in NOMES_CORPO:
            total += int(json.loads((path.parent / "capture.json").read_bytes())["bytes"])
        elif not path.is_file() and path.with_name(f"{path.name}.gz").is_file():
            total += tamanho_artefato(path)
        else:
            total += path.stat().st_size
    return total


def _ler_sidra(item: SilverInput) -> bytes:
    """Lê uma captura de lote (com manifesto) ou um artefato SIDRA (original ou ``.gz``)."""
    path = Path(uri_to_local_path(item.storage_uri))
    if path.name in NOMES_CORPO:
        return abrir_corpo(path.parent, sha256_esperado=item.checksum_sha256)
    return abrir_artefato(path, sha256_esperado=item.checksum_sha256)


def _period_of(item: SilverInput) -> str:
    """Período da partição ("n1n2n3n6-p2022-xc58" → "2022"); sem ele, um grupo só."""
    found = _PERIOD.search(item.partition_key)
    return found["period"] if found else (item.reference_period or "")


def _period_batches(inputs: Sequence[SilverInput], limit: int) -> list[list[SilverInput]]:
    """Lotes de períodos inteiros (todas as partições de um período juntas), até ``limit``
    bytes de Bronze por lote; um período maior que o limite vira um lote sozinho."""
    by_period: dict[str, list[SilverInput]] = {}
    for item in inputs:
        by_period.setdefault(_period_of(item), []).append(item)
    batches: list[list[SilverInput]] = []
    current: list[SilverInput] = []
    size = 0
    for period in sorted(by_period):
        items = by_period[period]
        weight = _bronze_bytes(items)
        if current and size + weight > limit:
            batches.append(current)
            current, size = [], 0
        current.extend(items)
        size += weight
    if current:
        batches.append(current)
    return batches


def merge_checks(checks: Sequence[CheckResult]) -> list[CheckResult]:
    """Junta as verificações dos lotes: por ``check_id``, o pior estado e a mensagem dele."""
    order = {CheckStatus.PASS: 0, CheckStatus.WARN: 1, CheckStatus.FAIL: 2}
    merged: dict[str, CheckResult] = {}
    counts: dict[str, int] = {}
    for check in checks:
        counts[check.check_id] = counts.get(check.check_id, 0) + 1
        kept = merged.get(check.check_id)
        if kept is None or order[check.status] > order[kept.status]:
            merged[check.check_id] = check
    return [
        replace(c, details={**c.details, "lotes": counts[c.check_id]})
        if counts[c.check_id] > 1
        else c
        for c in merged.values()
    ]


RunStatus = Literal["succeeded", "skipped", "failed"]
_SIM_FILE = re.compile(r"DO(?P<uf>[A-Za-z]{2})(?P<year>\d{4})\.dbc", re.IGNORECASE)

CONTRACT_BY_TRANSFORMER = {
    "sidra_observation": SIDRA_OBSERVATION,
    # Agregados do SIM por município, no mesmo contrato de observação do SIDRA.
    "datasus_sim_do": SIDRA_OBSERVATION,
    # SINESP VDE (MJSP): município x evento x mês, no mesmo contrato (ADR-0012).
    "sinesp_vde": SIDRA_OBSERVATION,
    "dtb_municipality": DTB_MUNICIPALITY,
    "territorial_mesh": TERRITORIAL_MESH,
    # Contas públicas (ADR-0030 a 0035): três lentes mensais e os cadastros de apoio.
    "cgu_transfer": CGU_TRANSFER,
    "cgu_recipient_payment": CGU_RECIPIENT_PAYMENT,
    "cgu_budget_execution": CGU_BUDGET_EXECUTION,
    "siafi_municipality": SIAFI_MUNICIPALITY,
    "cgu_legal_entity": CGU_LEGAL_ENTITY,
    "siop_budget_action": SIOP_BUDGET_ACTION,
    "siop_budget_plan": SIOP_BUDGET_PLAN,
    # Segunda fonte da lente A: FPM por município do Tesouro (ADR-0038).
    "tesouro_fpm_municipality": TESOURO_FPM_MUNICIPALITY,
}

# Lentes mensais: colunas da fonte, formato do período no arquivo e colunas de valor.
_MONTHLY: dict[str, tuple[tuple[tuple[str, str], ...], str, tuple[str, ...]]] = {
    "cgu_transfer": (TRANSFER_COLUMNS, "aaaamm", ("value",)),
    "cgu_recipient_payment": (PAYMENT_COLUMNS, "mm/aaaa", ("value",)),
    "cgu_budget_execution": (
        EXECUTION_COLUMNS,
        "aaaa/mm",
        tuple(name for _, name in EXECUTION_VALUES),
    ),
}
_CONTAS_TABLES = frozenset(
    {"siafi_municipality", "cgu_legal_entity", "siop_budget_action", "siop_budget_plan"}
)


class SilverBuildError(RuntimeError):
    """Falha que impede a construção da Silver."""


@dataclass(frozen=True, slots=True)
class SilverInput:
    """Artefato Bronze vigente de uma partição."""

    partition_key: str
    artifact_id: str
    ingestion_id: str
    storage_uri: str
    checksum_sha256: str
    source_url: str
    retrieved_at: datetime
    reference_period: str | None


@dataclass(frozen=True, slots=True)
class PreviousRun:
    """Última execução bem-sucedida de um dataset."""

    run_id: str
    input_fingerprint: str
    target_uri: str
    delta_version: int | None


class SilverRegistry(Protocol):
    """Persistência de entradas, execuções e resultados (implementação: ``odb_catalog.silver``)."""

    def current_inputs(self, dataset_id: str) -> list[SilverInput]:
        """Artefatos Bronze vigentes (watermark), apontando para os bytes ``stored``."""
        ...

    def last_success(self, dataset_id: str) -> PreviousRun | None:
        """Última execução Silver ``succeeded`` ou ``skipped`` com versão Delta."""
        ...

    def start_run(
        self, run: SilverRun, *, pipeline_run_id: str | None, inputs: Sequence[SilverInput]
    ) -> None:
        """Registra a execução como ``running``."""
        ...

    def finish_run(self, run: SilverRun) -> None:
        """Finaliza a execução com estado, versão e estatísticas."""
        ...

    def record_checks(self, run_id: str, dataset_id: str, results: Sequence[CheckResult]) -> None:
        """Grava os resultados de qualidade."""
        ...


@dataclass(frozen=True)
class SimReport:
    """Conferências do SIM: contagens por ano (UFs x DOBR) e residentes de outra UF por arquivo."""

    counts: dict[str, dict[str, int | None]]
    other_uf: dict[str, dict[str, int]]


@dataclass
class SilverRun:
    """Estado e resultado de uma execução Silver."""

    run_id: str
    dataset_id: str
    target_uri: str
    contract: str
    contract_version: str
    code_version: str
    input_fingerprint: str = ""
    status: RunStatus | Literal["running"] = "running"
    delta_version: int | None = None
    rows: int = 0
    checks: list[CheckResult] = field(default_factory=list)
    error: str | None = None

    def stats(self) -> dict[str, Any]:
        """Estatísticas da execução."""
        counts: dict[str, int] = {}
        for c in self.checks:
            counts[c.status.value] = counts.get(c.status.value, 0) + 1
        return {"rows": self.rows, "checks": counts}


class SilverBuilder:
    """Constrói tabelas Silver a partir dos artefatos Bronze vigentes."""

    def __init__(
        self,
        catalog: SourceCatalog,
        layout: LakehouseLayout,
        writer: DeltaWriter,
        registry: SilverRegistry,
        *,
        code_version: str = "unknown",
        config_dir: Path | None = None,
    ) -> None:
        """Recebe o catálogo de fontes, o lakehouse, o escritor Delta e o registro.

        ``config_dir`` é o diretório das fontes (``configs/sources``), base dos arquivos
        auxiliares citados na configuração Silver (ex.: ``coverage_file``).
        """
        self._catalog = catalog
        self._layout = layout
        self._writer = writer
        self._registry = registry
        self._code_version = code_version
        self._config_dir = config_dir
        self._reader = DeltaReader()

    # ------------------------------------------------------------- configuração

    def transformer(self, dataset: DatasetConfig) -> str:
        """Transformação Silver declarada para o dataset."""
        name = dataset.silver.get("transformer")
        if name not in CONTRACT_BY_TRANSFORMER:
            msg = f"{dataset.id}: transformação Silver ausente ou desconhecida: {name!r}"
            raise SilverBuildError(msg)
        return str(name)

    def contract_for(self, dataset: DatasetConfig) -> Contract:
        """Contrato da tabela de destino."""
        return CONTRACT_BY_TRANSFORMER[self.transformer(dataset)]

    def target_uri(self, dataset: DatasetConfig) -> str:
        """URI da tabela Silver do dataset."""
        institution = self._catalog.source_institution[dataset.source]
        return self._layout.table_uri(Layer.SILVER, institution, self.contract_for(dataset).name)

    def build_order(self, dataset_ids: Sequence[str]) -> list[str]:
        """Referências antes das tabelas que dependem delas (chaves ``*_reference``).

        Em camadas: primeiro o que não depende de nenhum dataset pedido; dentro da camada,
        quem não declara referência vem antes (a ordem anterior, só com a DTB).
        """
        requested = list(dict.fromkeys(dataset_ids))
        refs = {d: self._references(self._catalog.dataset(d)) for d in requested}
        pending = {d: set(refs[d].values()) & set(requested) for d in requested}
        order: list[str] = []
        while len(order) < len(requested):
            ready = [d for d in requested if d not in order and pending[d] <= set(order)]
            if not ready:
                msg = f"dependências circulares na Silver: {sorted(set(requested) - set(order))}"
                raise SilverBuildError(msg)
            order.extend(sorted(ready, key=lambda d: bool(refs[d])))
        return order

    @staticmethod
    def _references(dataset: DatasetConfig) -> dict[str, str]:
        """Datasets referenciados na configuração Silver (``territorial_reference`` etc.)."""
        return {k: str(v) for k, v in dataset.silver.items() if k.endswith("_reference")}

    # ------------------------------------------------------------- execução

    def build_many(
        self, dataset_ids: Sequence[str], *, pipeline_run_id: str | None = None, force: bool = False
    ) -> list[SilverRun]:
        """Constrói cada dataset de forma isolada, na ordem de dependência."""
        return [
            self.build(d, pipeline_run_id=pipeline_run_id, force=force)
            for d in self.build_order(dataset_ids)
        ]

    def build(
        self, dataset_id: str, *, pipeline_run_id: str | None = None, force: bool = False
    ) -> SilverRun:
        """Constrói a Silver de um dataset. Erros são registrados no ``SilverRun``."""
        dataset = self._catalog.dataset(dataset_id)
        contract = self.contract_for(dataset)
        run = SilverRun(
            run_id=str(uuid.uuid4()),
            dataset_id=dataset_id,
            target_uri=self.target_uri(dataset),
            contract=contract.name,
            contract_version=contract.version,
            code_version=self._code_version,
        )
        inputs = self._inputs(dataset)
        run.input_fingerprint = self._fingerprint(dataset, contract, inputs)
        self._registry.start_run(run, pipeline_run_id=pipeline_run_id, inputs=inputs)
        with log_context(silver_run_id=run.run_id, dataset_id=dataset_id):
            try:
                self._execute(dataset, contract, inputs, run, force=force)
            except Exception as exc:
                run.status = "failed"
                run.error = f"{type(exc).__name__}: {exc}"
                logger.exception("silver build failed")
            finally:
                if run.checks:
                    self._registry.record_checks(run.run_id, dataset_id, run.checks)
                self._registry.finish_run(run)
        return run

    def _inputs(self, dataset: DatasetConfig) -> list[SilverInput]:
        inputs = self._registry.current_inputs(dataset.id)
        if self.transformer(dataset) == "sidra_observation":
            # Só as partições da configuração atual (níveis e divisão por variável).
            params = SidraConnector.params(dataset)
            pattern = params.partition_pattern()
            start = params.period_start or ""
            if params.group_periods_by_year:
                start = start[:4]
            inputs = [
                i
                for i in inputs
                if (match := pattern.fullmatch(i.partition_key)) and match["period"] >= start
            ]
            connector = SidraConnector(self._catalog.sources[dataset.source], [dataset])
            preferred = connector.preferred_partitions(
                dataset.id, {item.partition_key: item.source_url for item in inputs}
            )
            inputs = [item for item in inputs if item.partition_key in preferred]
        return sorted(inputs, key=lambda i: i.partition_key)

    def _fingerprint(
        self, dataset: DatasetConfig, contract: Contract, inputs: Sequence[SilverInput]
    ) -> str:
        payload = {
            "contract": f"{contract.name}:{contract.version}",
            "silver": dataset.silver,
            "inputs": [(i.partition_key, i.checksum_sha256) for i in inputs],
            # Arquivo auxiliar (tabela de cobertura): mudar o conteúdo refaz a Silver.
            "coverage": self._coverage(dataset)[1],
        }
        # Dois cortes dentro do mesmo ano reutilizam o mesmo arquivo Bronze.
        # O limite também precisa invalidar o resultado, não apenas a lista de inputs.
        if dataset.params.get("period_start") is not None:
            payload["period_start"] = dataset.params["period_start"]
        if self.transformer(dataset) in _MONTHLY:
            # Território e classe dependem das referências: uma versão nova refaz a Silver.
            payload["references"] = self._reference_versions(dataset)
            payload["recipient_class"] = contas.RECIPIENT_CLASS_VERSION
        elif self.transformer(dataset) == "tesouro_fpm_municipality":
            payload["references"] = self._reference_versions(dataset)
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def _execute(
        self,
        dataset: DatasetConfig,
        contract: Contract,
        inputs: Sequence[SilverInput],
        run: SilverRun,
        *,
        force: bool,
    ) -> None:
        if not inputs:
            msg = f"nenhum artefato Bronze vigente para {dataset.id}; execute a ingestão"
            raise SilverBuildError(msg)
        previous = self._registry.last_success(dataset.id)
        if (
            not force
            and previous is not None
            and previous.input_fingerprint == run.input_fingerprint
            and previous.delta_version is not None
            and self._reader.has_version(run.target_uri, previous.delta_version)
        ):
            run.status = "skipped"
            run.delta_version = previous.delta_version
            logger.info("silver unchanged", extra={"delta_version": previous.delta_version})
            return
        transformer = self.transformer(dataset)
        for item in inputs:
            path = Path(uri_to_local_path(item.storage_uri))
            if transformer == "sidra_observation" and (
                path.name in NOMES_CORPO
                or (not path.is_file() and path.with_name(f"{path.name}.gz").is_file())
            ):
                # O SHA do catálogo é do original. Conferi-lo na leitura, antes do parser.
                continue
            if not path.is_file() or sha256_file(path) != item.checksum_sha256:
                msg = f"artefato Bronze ausente ou corrompido: {item.storage_uri}"
                raise SilverBuildError(msg)

        processed_at = datetime.now(UTC)
        if transformer in _MONTHLY or (
            transformer == "sidra_observation" and _bronze_bytes(inputs) > BATCH_BYTES
        ):
            # Em lotes, com memória limitada: meses das contas públicas; Bronze SIDRA grande
            # (detalhe municipal).
            if transformer in _MONTHLY:
                self._contas_monthly(dataset, contract, inputs, run, processed_at, force=force)
            else:
                self._sidra_in_batches(dataset, contract, inputs, run, processed_at)
            return
        frame, partition = self._transform(dataset, contract, inputs, run, processed_at)
        run.rows = frame.height

        failures = blocking(run.checks)
        if failures:
            msg = "verificações bloqueantes falharam: " + ", ".join(c.check_id for c in failures)
            raise SilverBuildError(msg)

        evolve = self._schema_evolution(run.target_uri, contract)
        result = self._writer.write(
            run.target_uri,
            frame,
            run_id=run.run_id,
            mode="overwrite",
            partition_by=list(contract.partition_by),
            replace_where=partition,
            evolve_schema=evolve,
        )
        run.delta_version = result.version
        run.status = "succeeded"

    def _transform(
        self,
        dataset: DatasetConfig,
        contract: Contract,
        inputs: Sequence[SilverInput],
        run: SilverRun,
        processed_at: datetime,
    ) -> tuple[pl.DataFrame, Mapping[str, str | tuple[str, ...]]]:
        """Quadro Silver e verificações de um build sem lotes (preenche ``run.checks``)."""
        transformer = self.transformer(dataset)
        partition: Mapping[str, str | tuple[str, ...]]
        if transformer == "sidra_observation":
            frame, partition = self._sidra_frame(dataset, inputs, run, processed_at)
            run.checks = sidra_checks(
                frame,
                contract,
                dataset.silver.get("additive_variables", {}),
                *self._reference(dataset),
            )
        elif transformer == "datasus_sim_do":
            reference_ids, reference_label = self._reference(dataset)
            frame, partition, sim_report = self._sim_frame(
                dataset, inputs, run, processed_at, reference_ids
            )
            # Sem reconciliação entre níveis: a UF inclui óbitos de município ignorado.
            run.checks = [
                *sidra_checks(frame, contract, {}, reference_ids, reference_label),
                *sim_checks(sim_report.counts, sim_report.other_uf),
            ]
        elif transformer == "sinesp_vde":
            reference_ids, reference_label = self._reference(dataset)
            frame, partition, report = self._sinesp_frame(dataset, inputs, run, processed_at)
            # Sem reconciliação entre níveis: a UF inclui linhas sem município.
            run.checks = [
                *sidra_checks(frame, contract, {}, reference_ids, reference_label),
                *sinesp_checks(report),
            ]
        elif transformer in _CONTAS_TABLES:
            frame, partition, records = self._contas_table(dataset, inputs, run, processed_at)
            run.checks = contas_checks(frame, contract, records=records)
        elif transformer == "tesouro_fpm_municipality":
            frame, records = self._fpm_frame(dataset, inputs, run, processed_at)
            partition = {"dataset_id": dataset.id}
            run.checks = contas_checks(
                frame,
                contract,
                records=records,
                value_columns=("value",),
                max_unresolved_territory=0,
            )
        elif transformer == "territorial_mesh":
            frame, partition = self._mesh_frame(dataset, inputs, run, processed_at)
            reference_ids, reference_label = self._reference(dataset)
            expected = dataset.silver.get("expected_count")
            run.checks = mesh_checks(
                frame,
                contract,
                expected_count=None if expected is None else int(expected),
                reference_ids=reference_ids,
                reference_label=reference_label,
            )
        else:
            frame, partition = self._dtb_frame(dataset, inputs, run, processed_at)
            run.checks = dtb_checks(frame, contract)
        return frame, partition

    def _sidra_in_batches(
        self,
        dataset: DatasetConfig,
        contract: Contract,
        inputs: Sequence[SilverInput],
        run: SilverRun,
        processed_at: datetime,
    ) -> None:
        """Silver SIDRA em lotes de períodos (Bronze acima de ``BATCH_BYTES``).

        A 5457 com o detalhe municipal tem ~8 GB de JSON: inteira na memória, passa dos
        24 GB do worker. Aqui:

        1. cada lote (períodos inteiros, até ~``BATCH_BYTES`` de Bronze) é lido,
           verificado e guardado em Parquet temporário (``/lakehouse/tmp/silver``);
        2. só com todas as verificações aprovadas, cada lote substitui os seus períodos
           (``replace_where`` com ``period IN (...)``: troca atômica por lote);
        3. os períodos que a fonte deixou de publicar saem da Silver (sem irmãos na
           tabela; com irmãos, a limpeza fica para o build sem lotes).

        Uma falha na etapa 2 deixa alguns anos novos e outros da versão anterior, cada
        um completo; a execução fica ``failed`` e o próximo build refaz tudo.
        """
        batches = _period_batches(inputs, BATCH_BYTES)
        reference = self._reference(dataset)
        additive = dataset.silver.get("additive_variables", {})
        scratch = Path(uri_to_local_path(self._layout.root_uri)) / "tmp" / "silver" / run.run_id
        scratch.mkdir(parents=True, exist_ok=True)
        try:
            checks: list[CheckResult] = []
            partitions: list[Mapping[str, str | tuple[str, ...]]] = []
            periods: set[str] = set()
            rows = 0
            for i, batch in enumerate(batches):
                frame, partition = self._sidra_frame(dataset, batch, run, processed_at)
                checks.extend(sidra_checks(frame, contract, additive, *reference))
                rows += frame.height
                found = sorted(str(p) for p in frame.get_column("period").unique().to_list())
                periods.update(found)
                partitions.append({**partition, "period": tuple(found)})
                frame.write_parquet(scratch / f"lote-{i:04d}.parquet")
                del frame
                logger.info(
                    "silver batch checked",
                    extra={"batch": i + 1, "batches": len(batches), "periods": len(found)},
                )
            run.rows = rows
            run.checks = merge_checks(checks)
            failures = blocking(run.checks)
            if failures:
                msg = "verificações bloqueantes falharam: " + ", ".join(
                    c.check_id for c in failures
                )
                raise SilverBuildError(msg)
            evolve = self._schema_evolution(run.target_uri, contract)
            result = None
            for i, partition in enumerate(partitions):
                frame = pl.read_parquet(scratch / f"lote-{i:04d}.parquet")
                result = self._writer.write(
                    run.target_uri,
                    frame,
                    run_id=run.run_id,
                    mode="overwrite",
                    partition_by=list(contract.partition_by),
                    replace_where=partition,
                    evolve_schema=evolve,
                )
                evolve = False
                del frame
            params = SidraConnector.params(dataset)
            if not SidraConnector.siblings(self._catalog, dataset):
                cleaned = self._writer.delete_where(
                    run.target_uri,
                    keep={"table_id": params.table},
                    drop_outside=("period", "IN", sorted(periods)),
                    run_id=run.run_id,
                )
                result = cleaned or result
            if result is not None:
                run.delta_version = result.version
            run.status = "succeeded"
        finally:
            for part in scratch.glob("lote-*.parquet"):
                part.unlink()
            scratch.rmdir()

    def _schema_evolution(self, target_uri: str, contract: Contract) -> bool:
        """Compara o schema existente com o contrato; bloqueia mudança incompatível."""
        if not DeltaTable.is_deltatable(target_uri):
            return False
        existing = pl.scan_delta(target_uri).collect_schema()
        comparison = compare_schema(existing, contract)
        if comparison.change is SchemaChange.INCOMPATIBLE:
            msg = f"mudança de schema incompatível: {list(comparison.details)}"
            raise SilverBuildError(msg)
        return comparison.change is SchemaChange.COMPATIBLE_ADDITION

    def _lineage(self, item: SilverInput, run: SilverRun, processed_at: datetime) -> Lineage:
        return Lineage(
            bronze_artifact_id=item.artifact_id,
            bronze_checksum_sha256=item.checksum_sha256,
            source_url=item.source_url,
            retrieved_at=item.retrieved_at,
            ingestion_id=item.ingestion_id,
            silver_run_id=run.run_id,
            processed_at=processed_at,
        )

    def _sidra_frame(
        self,
        dataset: DatasetConfig,
        inputs: Sequence[SilverInput],
        run: SilverRun,
        processed_at: datetime,
    ) -> tuple[pl.DataFrame, Mapping[str, str | tuple[str, ...]]]:
        params = SidraConnector.params(dataset)
        frames = [
            parse_sidra(
                _ler_sidra(item),
                table_id=params.table,
                lineage=self._lineage(item, run, processed_at),
                territory_dim=params.territory_dimension,
                variable_dim=params.variable_dimension,
                period_dim=params.period_dimension,
            )
            for item in inputs
        ]
        frame = pl.concat(frames)
        if params.period_start is not None:
            # Um arquivo anual anterior à restrição pode conter trimestres fora dela.
            # Preservamos o Bronze e aplicamos o limite às observações da Silver.
            frame = frame.filter(pl.col("period") >= params.period_start)
        return frame, self._sidra_partition(dataset, params, frame)

    def _sidra_partition(
        self, dataset: DatasetConfig, params: SidraParams, frame: pl.DataFrame
    ) -> dict[str, str | tuple[str, ...]]:
        """Partição lógica do dataset: a tabela e, se outro dataset pede a mesma, o recorte.

        Sem o recorte, o build de um KPI por categoria (mel na tabela 74) apagaria as
        linhas dos outros (leite, lã), porque ``replace_where`` troca a partição inteira.
        """
        partition: dict[str, str | tuple[str, ...]] = {"table_id": params.table}
        siblings = SidraConnector.siblings(self._catalog, dataset)
        try:
            columns = shared_table_partition(dataset.id, params, siblings)
        except ConfigError as exc:
            raise SilverBuildError(str(exc)) from exc
        for column in columns:
            values = sorted(str(v) for v in frame.get_column(column).unique().to_list())
            partition[column] = values[0] if len(values) == 1 else tuple(values)
        return partition

    def _sim_frame(
        self,
        dataset: DatasetConfig,
        inputs: Sequence[SilverInput],
        run: SilverRun,
        processed_at: datetime,
        reference_ids: set[str] | None,
    ) -> tuple[pl.DataFrame, dict[str, str], SimReport]:
        """Arquivos ``DO<UF><ano>.dbc`` do SIM → óbitos por município, UF e Brasil (marginais).

        Cada ano é montado inteiro antes de agregar, porque a UF de residência vem do
        código do município, não do arquivo (``residence_uf``): o residente de Tocantins
        registrado no arquivo de Goiás conta em Tocantins. A linha de cada UF aponta para
        o arquivo da própria UF; os registros vindos de outro arquivo ficam na verificação
        ``sim.other_uf_residents``.

        A pasta também traz ``DOBR<ano>.dbc``, o arquivo nacional: ele repete os registros
        das UFs e não entra na soma. A contagem dele confere a soma das UFs; quando confere,
        o nível Brasil (soma de todos os registros do ano) aponta para ele.
        """
        if not reference_ids:
            msg = f"{dataset.id}: o SIM exige a DTB na Silver (códigos de 6 para 7 dígitos)"
            raise SilverBuildError(msg)
        municipalities = {code[:6]: code for code in reference_ids}
        table_id = str(dataset.silver.get("table_id", "SIM-DORES"))
        by_year: dict[str, dict[str, SilverInput]] = {}
        for item in inputs:
            m = _SIM_FILE.fullmatch(item.partition_key)
            if m is None:
                msg = f"arquivo fora do padrão DO<UF><ano>.dbc: {item.partition_key}"
                raise SilverBuildError(msg)
            by_year.setdefault(m["year"], {})[m["uf"].upper()] = item

        frames = []
        counts: dict[str, dict[str, int | None]] = {}
        other_uf: dict[str, dict[str, int]] = {}
        for year, files in sorted(by_year.items()):
            national_item = files.pop("BR", None)
            parts = []
            for uf, item in sorted(files.items()):
                records = residence_uf(
                    read_dbc(Path(uri_to_local_path(item.storage_uri)), SIM_FIELDS), uf
                )
                moved = records.filter(pl.col("res_uf") != uf)
                if moved.height:
                    other_uf[item.partition_key] = dict(
                        moved.group_by("res_uf").len().sort("res_uf").iter_rows()
                    )
                parts.append(records)
            records = pl.concat(parts)
            for key, group in records.partition_by("res_uf", as_dict=True).items():
                res = str(key[0])
                if res not in files:
                    msg = f"{year}: residentes de {res} sem o arquivo DO{res}{year}.dbc"
                    raise SilverBuildError(msg)
                frames.append(
                    sim_deaths(
                        group.drop("res_uf"),
                        uf=res,
                        year=year,
                        municipalities=municipalities,
                        table_id=table_id,
                        lineage=self._lineage(files[res], run, processed_at),
                    )
                )
            national = (
                None
                if national_item is None
                else dbc_record_count(Path(uri_to_local_path(national_item.storage_uri)))
            )
            counts[year] = {"states": records.height, "national": national}
            if national_item is not None and national == records.height:
                frames.append(
                    sim_deaths(
                        records.drop("res_uf"),
                        uf="BR",
                        year=year,
                        municipalities=municipalities,
                        table_id=table_id,
                        lineage=self._lineage(national_item, run, processed_at),
                    )
                )
        return pl.concat(frames), {"table_id": table_id}, SimReport(counts, other_uf)

    def _sinesp_frame(
        self,
        dataset: DatasetConfig,
        inputs: Sequence[SilverInput],
        run: SilverRun,
        processed_at: datetime,
    ) -> tuple[pl.DataFrame, dict[str, str], VdeReport]:
        """Planilha anual → observações; o modo conjunto conserva a fonte canônica."""
        if len(inputs) != 1:
            msg = f"SINESP VDE espera 1 planilha vigente, encontradas {len(inputs)}"
            raise SilverBuildError(msg)
        item = inputs[0]
        year = item.reference_period
        if not year:
            msg = f"{dataset.id}: planilha do SINESP VDE sem período de referência"
            raise SilverBuildError(msg)
        names = self._municipality_names(dataset)
        # Uma partição por ano: os datasets são anuais e a escrita substitui a partição.
        table_id = f"{dataset.silver.get('table_id', 'SINESP-VDE')}-{year}"
        mode = dataset.silver.get("observation_mode", "marginal")
        if mode not in ("marginal", "joint"):
            msg = f"{dataset.id}: observation_mode inválido: {mode!r}"
            raise SilverBuildError(msg)
        joint = mode == "joint"
        canonical: dict[str, object] = {}
        if joint:
            raw, canonical = self._sinesp_canonical(item, year, run, processed_at)
        else:
            raw = read_vde(Path(uri_to_local_path(item.storage_uri)))
        frame, report = sinesp_observations(
            raw,
            year=year,
            uf_codes=UF_CODES,
            municipalities=names,
            table_id=table_id,
            lineage=self._lineage(item, run, processed_at),
            unavailable=self._coverage(dataset)[0],
            joint=joint,
        )
        report.canonical_source = canonical
        return frame, {"table_id": table_id}, report

    def _sinesp_canonical(
        self,
        item: SilverInput,
        year: str,
        run: SilverRun,
        processed_at: datetime,
    ) -> tuple[pl.DataFrame, dict[str, object]]:
        """Grava a origem em um commit isolado antes de produzir suas projeções.

        Falha posterior preserva a origem desta tentativa, sem publicá-la. Cada
        execução usa URI própria; a referência fica no resultado de qualidade.
        """
        uri = self._layout.table_uri(Layer.SILVER, "mjsp", "sinesp_source", run.run_id)
        counts = {"rows": 0, "rounded_weights": 0}

        def batches() -> Iterator[pl.DataFrame]:
            for frame in source_batches(
                Path(uri_to_local_path(item.storage_uri)),
                year=year,
                lineage=self._lineage(item, run, processed_at),
            ):
                counts["rows"] += frame.height
                counts["rounded_weights"] += int(frame["rounded_fields"].list.len().sum())
                yield frame

        result = self._writer.write_batches(
            uri,
            batches(),
            run_id=run.run_id,
            partition_by=SINESP_SOURCE.partition_by,
        )
        raw = (
            self._reader.scan(uri, result.version)
            .select(
                *[pl.col(c) for c in SINESP_COLUMNS if c != "total_peso"],
                # A observação identifica também zero resultante do arredondamento.
                pl.col("total_peso_raw").alias("total_peso"),
            )
            .collect(engine="streaming")
        )
        details: dict[str, object] = {
            "uri": uri,
            "delta_version": result.version,
            "contract": SINESP_SOURCE.name,
            "contract_version": SINESP_SOURCE.version,
            "rounding": "ROUND_HALF_EVEN",
            "decimal_places": 13,
            **counts,
        }
        return raw, details

    def _coverage(self, dataset: DatasetConfig) -> tuple[list[Unavailable], str | None]:
        """Tabela de cobertura do dataset (``coverage_file``), se houver, e o seu SHA-256."""
        name = dataset.silver.get("coverage_file")
        if not name:
            return [], None
        if self._config_dir is None:
            msg = f"{dataset.id}: coverage_file exige o diretório de configuração das fontes"
            raise SilverBuildError(msg)
        path = self._config_dir / str(name)
        if not path.is_file():
            msg = f"{dataset.id}: tabela de cobertura não encontrada: {path}"
            raise SilverBuildError(msg)
        return load_coverage(path)

    def _municipality_names(self, dataset: DatasetConfig) -> dict[tuple[str, str], str]:
        """(sigla da UF, nome normalizado) → código IBGE, da DTB vigente na Silver.

        Inclui ``aliases`` da configuração Silver (grafias antigas publicadas pela fonte),
        sempre apontando para um código que existe na DTB.
        """
        ref_id = dataset.silver.get("territorial_reference")
        if not ref_id:
            msg = f"{dataset.id}: o SINESP VDE exige a DTB (casamento por nome)"
            raise SilverBuildError(msg)
        ref = self._catalog.dataset(str(ref_id))
        previous = self._registry.last_success(ref.id)
        if previous is None or previous.delta_version is None:
            msg = f"{dataset.id}: DTB sem Silver vigente; construa {ref.id} antes"
            raise SilverBuildError(msg)
        dtb = (
            self._reader.scan(self.target_uri(ref), previous.delta_version)
            .select("reference_year", "uf_id", "municipality_id", "municipality_name")
            .collect()
        )
        dtb = dtb.filter(pl.col("reference_year") == dtb["reference_year"].max())
        sigla = {code: uf for uf, code in UF_CODES.items()}
        names: dict[tuple[str, str], str] = {}
        for row in dtb.iter_rows(named=True):
            names[(sigla[str(row["uf_id"])], normalize_name(str(row["municipality_name"])))] = str(
                row["municipality_id"]
            )
        codes = set(names.values())
        for alias, code in dict(dataset.silver.get("aliases", {})).items():
            uf, _, name = str(alias).partition("/")
            if str(code) not in codes:
                msg = f"{dataset.id}: alias {alias} aponta para código fora da DTB: {code}"
                raise SilverBuildError(msg)
            names[(uf, normalize_name(name))] = str(code)
        return names

    def _dtb_frame(
        self,
        dataset: DatasetConfig,
        inputs: Sequence[SilverInput],
        run: SilverRun,
        processed_at: datetime,
    ) -> tuple[pl.DataFrame, Mapping[str, str | tuple[str, ...]]]:
        if len(inputs) != 1:
            msg = f"DTB espera 1 artefato vigente, encontrados {len(inputs)}"
            raise SilverBuildError(msg)
        item = inputs[0]
        reference_year = item.reference_period
        if not reference_year:
            msg = "artefato da DTB sem período de referência"
            raise SilverBuildError(msg)
        member, content = extract_member(
            Path(uri_to_local_path(item.storage_uri)), str(dataset.silver["member"])
        )
        frame = parse_dtb_municipalities(
            content,
            member=member,
            reference_year=reference_year,
            lineage=self._lineage(item, run, processed_at),
        )
        return frame, {"reference_year": reference_year}

    def _mesh_frame(
        self,
        dataset: DatasetConfig,
        inputs: Sequence[SilverInput],
        run: SilverRun,
        processed_at: datetime,
    ) -> tuple[pl.DataFrame, Mapping[str, str | tuple[str, ...]]]:
        if len(inputs) != 1:
            msg = f"malha espera 1 artefato vigente, encontrados {len(inputs)}"
            raise SilverBuildError(msg)
        item = inputs[0]
        if not item.reference_period:
            msg = f"{dataset.id}: artefato da malha sem período de referência"
            raise SilverBuildError(msg)
        cfg = dataset.silver
        try:
            spec = MeshSpec(
                dataset_id=dataset.id,
                member=str(cfg["member"]),
                level_id=str(cfg["level"]),
                code_field=str(cfg["code_field"]),
                name_field=str(cfg["name_field"]),
                uf_field=None if cfg.get("uf_field") is None else str(cfg["uf_field"]),
            )
        except KeyError as exc:
            msg = f"{dataset.id}: configuração Silver da malha incompleta: {exc}"
            raise SilverBuildError(msg) from exc
        frame = parse_territorial_mesh(
            Path(uri_to_local_path(item.storage_uri)),
            spec,
            reference_year=item.reference_period,
            lineage=self._lineage(item, run, processed_at),
        )
        return frame, {"dataset_id": dataset.id}

    # ------------------------------------------------------------- contas públicas

    def _reference_versions(self, dataset: DatasetConfig) -> dict[str, int | None]:
        """Versão Delta vigente de cada referência declarada (``None`` se ainda não há)."""
        out: dict[str, int | None] = {}
        for ref_id in self._references(dataset).values():
            previous = self._registry.last_success(ref_id)
            out[ref_id] = None if previous is None else previous.delta_version
        return out

    def _reference_scan(self, dataset: DatasetConfig, key: str) -> tuple[pl.LazyFrame, str]:
        """Silver vigente da referência ``key``, com o rótulo ``id@vN`` da versão lida."""
        ref_id = self._references(dataset).get(key)
        if ref_id is None:
            msg = f"{dataset.id}: configuração Silver sem {key}"
            raise SilverBuildError(msg)
        ref = self._catalog.dataset(ref_id)
        previous = self._registry.last_success(ref.id)
        if previous is None or previous.delta_version is None:
            msg = f"{dataset.id}: construa antes a Silver de {ref.id} ({key})"
            raise SilverBuildError(msg)
        scan = self._reader.scan(self.target_uri(ref), previous.delta_version)
        return scan, f"{ref.id}@v{previous.delta_version}"

    def _territory_refs(
        self, dataset: DatasetConfig
    ) -> tuple[pl.DataFrame, pl.DataFrame, list[str]]:
        """DTB (ano mais recente) e TABMUN vigentes, com os rótulos ``id@vN`` lidos."""
        dtb_scan, dtb_label = self._reference_scan(dataset, "territorial_reference")
        dtb = (
            dtb_scan.select("reference_year", "municipality_id", "municipality_name", "uf_id")
            .filter(pl.col("reference_year") == pl.col("reference_year").max())
            .collect()
        )
        tab_scan, tab_label = self._reference_scan(dataset, "siafi_reference")
        return dtb, tab_scan.collect(), [dtb_label, tab_label]

    def _fpm_frame(
        self,
        dataset: DatasetConfig,
        inputs: Sequence[SilverInput],
        run: SilverRun,
        processed_at: datetime,
    ) -> tuple[pl.DataFrame, int]:
        """FPM do Tesouro (ADR-0038): o artefato vigente inteiro, com o município IBGE."""
        if len(inputs) != 1:
            msg = f"{dataset.id}: esperado um artefato vigente, há {len(inputs)}"
            raise SilverBuildError(msg)
        item = inputs[0]
        dtb, tabmun, labels = self._territory_refs(dataset)
        refs = contas.ContasRefs(
            tabmun=tabmun,
            names=contas.municipality_names(dtb, tabmun),
            legal_entities=pl.DataFrame(),
            label=";".join(labels),
        )
        content = Path(uri_to_local_path(item.storage_uri)).read_bytes()
        try:
            table = contas.parse_fpm_municipality(content, name=dataset.id)
            frame = contas.fpm_frame(
                table,
                refs=refs,
                dataset_id=dataset.id,
                lineage=self._lineage(item, run, processed_at),
                schema=self.contract_for(dataset).frame_schema(),
            )
        except ParseError as exc:
            msg = f"{dataset.id}: {exc}"
            raise SilverBuildError(msg) from exc
        return frame, table.records

    def _contas_refs(self, dataset: DatasetConfig) -> contas.ContasRefs:
        """DTB, TABMUN e cadastro PJ vigentes, para território e classe do favorecido."""
        dtb, tabmun, (dtb_label, tab_label) = self._territory_refs(dataset)
        pj_scan, pj_label = self._reference_scan(dataset, "legal_entity_reference")
        entities = (
            pj_scan.select("snapshot", "recipient_code", "legal_nature_code", "cnae_code")
            .filter(pl.col("snapshot") == pl.col("snapshot").max())
            .drop("snapshot")
            .collect()
        )
        entries = dataset.silver.get("territory_corrections", [])
        if entries and self.transformer(dataset) != "cgu_transfer":
            # Só a lente A resolve por SIAFI; em outra lente a lista seria ignorada.
            msg = f"{dataset.id}: territory_corrections só vale para cgu_transfer"
            raise SilverBuildError(msg)
        try:
            corrections = contas.territory_corrections(
                entries, dtb.get_column("municipality_id").to_list()
            )
        except ParseError as exc:
            msg = f"{dataset.id}: {exc}"
            raise SilverBuildError(msg) from exc
        labels = [
            dtb_label,
            tab_label,
            pj_label,
            # A versão da regra de classe entra no estado: mudar a regra refaz os meses.
            f"recipient_class@{contas.RECIPIENT_CLASS_VERSION}",
        ]
        if entries:
            # Idem para as correções aprovadas de território (ADR-0032).
            digest = hashlib.sha256(
                json.dumps(entries, sort_keys=True, ensure_ascii=False).encode()
            ).hexdigest()[:12]
            labels.append(f"territory_corrections@{digest}")
        return contas.ContasRefs(
            tabmun=tabmun,
            names=contas.municipality_names(dtb, tabmun),
            legal_entities=entities,
            label=";".join(labels),
            corrections=corrections,
        )

    @staticmethod
    def _csv_contract(dataset: DatasetConfig, member_suffix: str = "") -> CsvContract:
        """Contrato de cabeçalho declarado na ingestão (membro, codificação, separador)."""
        params = HttpPeriodicConnector.params(dataset)
        found = [c for c in params.csv if c.member.endswith(member_suffix)]
        if len(found) != 1:
            msg = f"{dataset.id}: contrato csv {member_suffix!r} ausente ou ambíguo"
            raise SilverBuildError(msg)
        return found[0]

    @staticmethod
    def _read_source(
        item: SilverInput,
        csv_contract: CsvContract,
        columns: Sequence[tuple[str, str]],
    ) -> contas.SourceTable:
        """CSV do artefato Bronze (membro do ZIP ou o próprio arquivo), sem transformar."""
        path = Path(uri_to_local_path(item.storage_uri))
        if csv_contract.member:
            name, content = extract_member(
                path, csv_contract.member.replace("{period}", item.partition_key)
            )
        else:
            name, content = path.name, path.read_bytes()
        return contas.read_source_csv(
            content,
            columns,
            encoding=csv_contract.encoding,
            delimiter=csv_contract.delimiter,
            name=name,
        )

    def _contas_table(
        self,
        dataset: DatasetConfig,
        inputs: Sequence[SilverInput],
        run: SilverRun,
        processed_at: datetime,
    ) -> tuple[pl.DataFrame, Mapping[str, str | tuple[str, ...]], int]:
        """Cadastros de apoio: TABMUN, cadastro PJ e cadastros do SIOP."""
        transformer = self.transformer(dataset)
        schema = self.contract_for(dataset).frame_schema()
        frames: list[pl.DataFrame] = []
        records = 0
        for item in inputs:
            lineage = self._lineage(item, run, processed_at)
            if transformer == "siafi_municipality":
                content = Path(uri_to_local_path(item.storage_uri)).read_bytes()
                table = contas.parse_tabmun(content, lineage, dataset.id)
                frames.append(contas.tabmun_frame(table, schema=schema))
            elif transformer == "cgu_legal_entity":
                entities = self._read_source(
                    item, self._csv_contract(dataset, "_CNPJ.csv"), LEGAL_ENTITY_COLUMNS
                )
                cnae = self._read_source(
                    item, self._csv_contract(dataset, "_CNAE.csv"), CNAE_COLUMNS
                )
                natures = self._read_source(
                    item, self._csv_contract(dataset, "_NaturezaJuridica.csv"), NATURE_COLUMNS
                )
                frames.append(
                    contas.legal_entity_frame(
                        entities,
                        cnae,
                        natures,
                        snapshot=item.partition_key,
                        lineage=lineage,
                        schema=schema,
                    )
                )
                table = entities
            else:
                columns = (
                    SIOP_ACTION_COLUMNS
                    if transformer == "siop_budget_action"
                    else SIOP_PLAN_COLUMNS
                )
                table = self._read_source(item, self._csv_contract(dataset), columns)
                years = set(table.frame["fiscal_year"].unique().to_list())
                if years != {item.partition_key}:
                    msg = (
                        f"{dataset.id}: exercício {sorted(years)} "
                        f"no arquivo de {item.partition_key}"
                    )
                    raise SilverBuildError(msg)
                frames.append(contas.siop_frame(table, columns, lineage=lineage, schema=schema))
            records += table.records
        frame = pl.concat(frames)
        keys = tuple(i.partition_key for i in inputs)
        partition: dict[str, str | tuple[str, ...]]
        if transformer == "siafi_municipality":
            partition = {"dataset_id": dataset.id}
        elif transformer == "cgu_legal_entity":
            partition = {"snapshot": keys}
        else:
            partition = {"fiscal_year": keys}
        return frame, partition, records

    def _monthly_state(self, target_uri: str) -> dict[str, tuple[str, str]]:
        """Mês → (checksum Bronze, referências) já gravados na Silver; vazio sem tabela."""
        if not DeltaTable.is_deltatable(target_uri):
            return {}
        scan = pl.scan_delta(target_uri)
        has_refs = "derivation_refs" in scan.collect_schema()
        refs = pl.col("derivation_refs") if has_refs else pl.lit("")
        state = (
            scan.select("period", "bronze_checksum_sha256", refs.fill_null("").alias("refs"))
            .unique()
            .collect()
        )
        out: dict[str, tuple[str, str]] = {}
        for period, checksum, label in state.iter_rows():
            # Dois estados no mesmo mês (não esperado) forçam a reescrita.
            out[period] = ("", "") if period in out else (checksum, label)
        return out

    def _contas_monthly(
        self,
        dataset: DatasetConfig,
        contract: Contract,
        inputs: Sequence[SilverInput],
        run: SilverRun,
        processed_at: datetime,
        *,
        force: bool,
    ) -> None:
        """Lentes mensais: só os meses com Bronze ou referência nova são relidos (ADR-0030).

        A CGU regera o mês corrente todos os dias. Reescrever o histórico inteiro a cada
        atualização seria desnecessário: o estado gravado (checksum Bronze + versões das
        referências) decide quais meses mudam. Como em ``_sidra_in_batches``, cada mês é
        verificado e guardado em Parquet temporário; só com tudo aprovado os meses
        substituem os anteriores (``replace_where`` por mês). Meses fora da configuração
        saem da Silver.
        """
        refs = (
            None
            if self.transformer(dataset) == "cgu_budget_execution"
            else self._contas_refs(dataset)
        )
        state = self._monthly_state(run.target_uri)
        label = refs.label if refs is not None else ""
        todo = [
            i for i in inputs if force or state.get(i.partition_key) != (i.checksum_sha256, label)
        ]
        scratch = Path(uri_to_local_path(self._layout.root_uri)) / "tmp" / "silver" / run.run_id
        scratch.mkdir(parents=True, exist_ok=True)
        try:
            checks: list[CheckResult] = []
            sums: dict[str, dict[str, str]] = {}
            for item in todo:
                month_checks, sums[item.partition_key] = self._contas_month(
                    dataset,
                    item,
                    contract=contract,
                    refs=refs,
                    run=run,
                    processed_at=processed_at,
                    scratch=scratch,
                )
                checks.extend(month_checks)
            run.checks = merge_checks(checks)
            run.checks.append(
                CheckResult(
                    "incremental.months",
                    CheckStatus.PASS,
                    f"{len(todo)} de {len(inputs)} meses relidos",
                    observed=len(todo),
                    details={"meses": [i.partition_key for i in todo], "somas": sums},
                )
            )
            failures = blocking(run.checks)
            if failures:
                msg = "verificações bloqueantes falharam: " + ", ".join(
                    c.check_id for c in failures
                )
                raise SilverBuildError(msg)
            self._replace_months(contract, todo, inputs, run, scratch)
            run.status = "succeeded"
        finally:
            for part in scratch.glob("*.parquet"):
                part.unlink()
            scratch.rmdir()

    def _contas_month(
        self,
        dataset: DatasetConfig,
        item: SilverInput,
        *,
        contract: Contract,
        refs: contas.ContasRefs | None,
        run: SilverRun,
        processed_at: datetime,
        scratch: Path,
    ) -> tuple[list[CheckResult], dict[str, str]]:
        """Lê, deriva e verifica um mês; grava em Parquet temporário. Devolve checks e somas."""
        transformer = self.transformer(dataset)
        columns, period_kind, value_columns = _MONTHLY[transformer]
        period = item.partition_key
        schema = contract.frame_schema()
        table = self._read_source(item, self._csv_contract(dataset), columns)
        lineage = self._lineage(item, run, processed_at)
        if refs is None:
            frame = contas.execution_frame(table, period=period, lineage=lineage, schema=schema)
        elif transformer == "cgu_transfer":
            frame = contas.transfer_frame(
                table, period=period, refs=refs, lineage=lineage, schema=schema
            )
        else:
            frame = contas.payment_frame(
                table, period=period, refs=refs, lineage=lineage, schema=schema
            )
        checks = contas_checks(
            frame,
            contract,
            records=table.records,
            value_columns=value_columns,
            period=period,
            period_expr=contas.period_from_raw("period_raw", period_kind),
            source_columns=[name for _, name in columns],
            max_unresolved_territory=int(dataset.silver.get("max_unresolved_territory", 0)),
        )
        sums = {c: str(frame.select(pl.col(c).sum()).item()) for c in value_columns}
        run.rows += frame.height
        frame.write_parquet(scratch / f"{period}.parquet")
        logger.info("silver month checked", extra={"period": period, "rows": frame.height})
        return checks, sums

    def _replace_months(
        self,
        contract: Contract,
        todo: Sequence[SilverInput],
        inputs: Sequence[SilverInput],
        run: SilverRun,
        scratch: Path,
    ) -> None:
        """Substitui cada mês aprovado e tira da Silver os meses fora da configuração."""
        evolve = self._schema_evolution(run.target_uri, contract)
        result = None
        for item in todo:
            frame = pl.read_parquet(scratch / f"{item.partition_key}.parquet")
            result = self._writer.write(
                run.target_uri,
                frame,
                run_id=run.run_id,
                mode="overwrite",
                partition_by=list(contract.partition_by),
                replace_where={"period": item.partition_key},
                evolve_schema=evolve,
            )
            evolve = False
            del frame
        if DeltaTable.is_deltatable(run.target_uri):
            cleaned = self._writer.delete_where(
                run.target_uri,
                keep={},
                drop_outside=("period", "IN", [i.partition_key for i in inputs]),
                run_id=run.run_id,
            )
            result = cleaned or result
        run.delta_version = (
            result.version if result is not None else self._reader.current_version(run.target_uri)
        )

    def _reference(self, dataset: DatasetConfig) -> tuple[set[str] | None, str]:
        """Códigos de município da referência territorial, na versão Silver vigente."""
        ref_id = dataset.silver.get("territorial_reference")
        if not ref_id:
            return None, "sem referência"
        ref = self._catalog.dataset(str(ref_id))
        previous = self._registry.last_success(ref.id)
        uri = self.target_uri(ref)
        if previous is None or previous.delta_version is None:
            return None, ref.id
        frame = (
            self._reader.scan(uri, previous.delta_version)
            .select("reference_year", "municipality_id")
            .collect()
        )
        latest = str(frame["reference_year"].max())
        ids = set(frame.filter(pl.col("reference_year") == latest)["municipality_id"].to_list())
        return ids, f"{ref.id} {latest} (Delta v{previous.delta_version})"


def results_to_json(results: Sequence[CheckResult]) -> list[Mapping[str, Any]]:
    """Representação serializável dos resultados."""
    return [
        {
            "check_id": r.check_id,
            "status": r.status.value,
            "message": r.message,
            "observed": r.observed,
            "expected": r.expected,
            "details": dict(r.details),
        }
        for r in results
    ]
