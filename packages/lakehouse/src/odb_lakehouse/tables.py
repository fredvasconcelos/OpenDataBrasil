"""Escrita e leitura de tabelas Delta (caminho oficial: Polars + delta-rs).

Regras impostas aqui:

* toda escrita passa pela validação de schema e protocolo, pelo lock de escrita
  da tabela e pela checagem de disco;
* cada commit registra ``odb.run_id`` e ``odb.operation`` no ``commitInfo``,
  para linhagem;
* a leitura exige versão explícita. Não há "leia a mais recente" implícito no
  caminho de consumo, e a versão vem do manifesto de publicação.

Escritas recebem ``pl.DataFrame`` materializado. Para volumes acima da memória,
a evolução prevista é ``LazyFrame.sink_delta`` ou escrita em lotes, a avaliar
na Fase 3 com benchmarks.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import polars as pl
import pyarrow as pa
from deltalake import CommitProperties, DeltaTable, write_deltalake

from odb_common.storage import LakehouseLayout, Layer, StorageError, uri_to_local_path
from odb_lakehouse.disk import ensure_capacity
from odb_lakehouse.locking import TableWriteLock
from odb_lakehouse.protocol import validate_schema, validate_table

WriteMode = Literal["error", "append", "overwrite"]
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_WRITABLE_LAYERS = frozenset({Layer.SILVER, Layer.GOLD, Layer.TMP})


class TableWriteError(RuntimeError):
    """Escrita rejeitada por regra da plataforma."""


@dataclass(frozen=True, slots=True)
class WriteResult:
    """Resultado de um commit Delta."""

    table_uri: str
    version: int
    operation: str
    run_id: str
    metrics: dict[str, Any]


def _commit_properties(run_id: str, operation: str) -> CommitProperties:
    return CommitProperties(custom_metadata={"odb.run_id": run_id, "odb.operation": operation})


def _check_identifiers(names: Sequence[str], what: str) -> None:
    bad = [n for n in names if not _IDENTIFIER.fullmatch(n)]
    if bad:
        msg = f"{what} com nome inválido (use snake_case minúsculo): {bad}"
        raise TableWriteError(msg)


# Tipo do valor antes e depois da ADR-0053 (D-R1). O vigente é o ``VALUE_DTYPE`` do
# processamento; aqui só a conversão de leitura, sem depender daquele pacote.
LEGACY_DECIMAL = pl.Decimal(38, 6)
CURRENT_DECIMAL = pl.Decimal(38, 13)


def _decimal_scales(schema: pa.Schema) -> dict[str, tuple[int, int]]:
    return {f.name: (f.type.precision, f.type.scale) for f in schema if pa.types.is_decimal(f.type)}


def scale_mismatch(table_uri: str, frame: pl.DataFrame | pl.Schema) -> list[str]:
    """Colunas decimais cuja escala no quadro difere da gravada na tabela (ADR-0053)."""
    if not DeltaTable.is_deltatable(table_uri):
        return []
    stored = _decimal_scales(pa.schema(DeltaTable(table_uri).schema().to_arrow()))
    schema = frame if isinstance(frame, pl.Schema) else frame.schema
    out = []
    for name, dtype in schema.items():
        if (
            isinstance(dtype, pl.Decimal)
            and name in stored
            and stored[name] != (dtype.precision, dtype.scale)
        ):
            out.append(f"{name}: {stored[name]} → ({dtype.precision}, {dtype.scale})")
    return out


class DeltaWriter:
    """Escritor único das camadas Silver, Gold e temporária."""

    def __init__(
        self,
        layout: LakehouseLayout,
        lock: TableWriteLock,
        *,
        disk_warn_percent: int = 80,
        disk_block_percent: int = 90,
    ) -> None:
        """Associa o escritor a um lakehouse e a uma implementação de lock."""
        self._layout = layout
        self._lock = lock
        self._disk_warn = disk_warn_percent
        self._disk_block = disk_block_percent

    def _preflight(self, table_uri: str, frame: pl.DataFrame) -> None:
        try:
            layer = self._layout.layer_of(table_uri)
        except StorageError as exc:
            raise TableWriteError(str(exc)) from exc
        if layer not in _WRITABLE_LAYERS:
            msg = f"camada {layer.value} não aceita tabelas Delta: {table_uri}"
            raise TableWriteError(msg)
        _check_identifiers(frame.columns, "colunas")
        validate_schema(frame.schema)
        ensure_capacity(
            uri_to_local_path(self._layout.layer_uri(layer)), self._disk_warn, self._disk_block
        )

    def _committed(self, table_uri: str, operation: str, run_id: str) -> WriteResult:
        table = DeltaTable(table_uri)
        validate_table(table)
        last = table.history(1)[0]
        if last.get("odb.run_id") != run_id:  # pragma: no cover - violação do lock
            msg = f"último commit de {table_uri} não pertence à execução {run_id}"
            raise TableWriteError(msg)
        return WriteResult(
            table_uri=table_uri,
            version=table.version(),
            operation=operation,
            run_id=run_id,
            metrics=dict(last.get("operationMetrics", {})),
        )

    def write_batches(
        self,
        table_uri: str,
        frames: Iterable[pl.DataFrame],
        *,
        run_id: str,
        partition_by: Sequence[str] = (),
    ) -> WriteResult:
        """Consome lotes sequenciais em um commit, sem abrir todas as fontes juntas."""
        iterator = iter(frames)
        first = next(iterator, None)
        if first is None:
            raise TableWriteError("Escrita em lotes exige ao menos um quadro com schema")
        self._preflight(table_uri, first.head(0))
        _check_identifiers(partition_by, "colunas de partição")
        expected = first.schema
        arrow_schema = first.to_arrow().schema

        def batches() -> Iterable[pa.RecordBatch]:
            yield from first.to_arrow().to_batches()
            for frame in iterator:
                if frame.schema != expected:
                    raise TableWriteError("Schema do lote diverge do primeiro quadro")
                yield from frame.to_arrow().to_batches()

        with self._lock.hold(table_uri):
            if DeltaTable.is_deltatable(table_uri):
                raise TableWriteError("Tabela em fluxo já existe; reutilize sua versão explícita")
            stream = pa.RecordBatchReader.from_batches(arrow_schema, batches())
            write_deltalake(
                table_uri,
                stream,
                mode="error",
                partition_by=list(partition_by),
                target_file_size=16 * 1024**2,
                commit_properties=_commit_properties(run_id, "write:error"),
            )
            return self._committed(table_uri, "write:error", run_id)

    def rewrite_batches(
        self,
        table_uri: str,
        frames: Iterable[pl.DataFrame],
        *,
        run_id: str,
    ) -> WriteResult:
        """Regrava a tabela inteira por lotes numa versão nova, com troca de schema.

        Para migrações pedidas pelo operador (ADR-0053: valor com 13 casas). O
        particionamento continua o mesmo; as versões anteriores seguem legíveis por versão,
        e os releases que as fixaram não mudam.
        """
        iterator = iter(frames)
        first = next(iterator, None)
        if first is None:
            raise TableWriteError("Regravação em lotes exige ao menos um quadro com schema")
        self._preflight(table_uri, first.head(0))
        expected = first.schema
        arrow_schema = first.to_arrow().schema

        def batches() -> Iterable[pa.RecordBatch]:
            yield from first.to_arrow().to_batches()
            for frame in iterator:
                if frame.schema != expected:
                    raise TableWriteError("Schema do lote diverge do primeiro quadro")
                yield from frame.to_arrow().to_batches()

        with self._lock.hold(table_uri):
            if not DeltaTable.is_deltatable(table_uri):
                raise TableWriteError("Regravação exige tabela existente")
            current = DeltaTable(table_uri)
            validate_table(current)
            parts = list(current.metadata().partition_columns)
            stream = pa.RecordBatchReader.from_batches(arrow_schema, batches())
            write_deltalake(
                table_uri,
                stream,
                mode="overwrite",
                schema_mode="overwrite",
                partition_by=parts or None,
                target_file_size=16 * 1024**2,
                commit_properties=_commit_properties(run_id, "write:rewrite"),
            )
            return self._committed(table_uri, "write:rewrite", run_id)

    def write_lazy(
        self,
        table_uri: str,
        frame: pl.LazyFrame,
        *,
        run_id: str,
        partition_by: Sequence[str] = (),
    ) -> WriteResult:
        """Cria uma tabela em fluxo, em um commit, sem coletar o quadro inteiro."""
        schema = frame.collect_schema()
        self._preflight(table_uri, pl.DataFrame(schema=schema))
        _check_identifiers(partition_by, "colunas de partição")
        with self._lock.hold(table_uri):
            if DeltaTable.is_deltatable(table_uri):
                raise TableWriteError("Tabela em fluxo já existe; reutilize sua versão explícita")
            frame.sink_delta(
                table_uri,
                mode="error",
                engine="streaming",
                delta_write_options={
                    "partition_by": list(partition_by),
                    "commit_properties": _commit_properties(run_id, "write:error"),
                    "target_file_size": 16 * 1024**2,
                },
            )
            return self._committed(table_uri, "write:error", run_id)

    def write(
        self,
        table_uri: str,
        frame: pl.DataFrame,
        *,
        run_id: str,
        mode: WriteMode = "append",
        partition_by: Sequence[str] | None = None,
        evolve_schema: bool = False,
        replace_where: Mapping[str, str | tuple[str, ...]] | None = None,
        overwrite_schema: bool = False,
    ) -> WriteResult:
        """Grava ``frame`` com o modo indicado e devolve a nova versão.

        ``evolve_schema=True`` permite apenas acrescentar colunas (``schema_mode
        = merge``). Remoção ou troca de tipo continua bloqueada pelo delta-rs.

        ``overwrite_schema=True`` (exige ``mode="overwrite"``) troca o schema da tabela
        inteira (``schema_mode = overwrite``). Só para pedidos explícitos do operador
        (``odb gold build --reset-schema``): as versões anteriores continuam legíveis por
        versão, e os releases que as fixaram não mudam.

        ``replace_where`` (exige ``mode="overwrite"``) substitui apenas as linhas
        que satisfazem as igualdades informadas, por exemplo
        ``{"table_id": "6579"}``. Linhas que deixaram de existir na fonte são
        removidas, o que um merge não faz. Todas as linhas de ``frame`` precisam
        satisfazer o predicado.
        """
        self._preflight(table_uri, frame)
        if not overwrite_schema and (changed_scale := scale_mismatch(table_uri, frame)):
            msg = (
                f"{table_uri}: escala decimal diferente da gravada ({'; '.join(changed_scale)}). "
                "Migre a tabela antes (ADR-0053): "
                "infrastructure/scripts/migrar_valor_13_casas.py"
            )
            raise TableWriteError(msg)
        predicate = None
        if replace_where is not None:
            predicate = self._replace_predicate(frame, replace_where, mode)
        with self._lock.hold(table_uri):
            exists = DeltaTable.is_deltatable(table_uri)
            repartition = False
            if exists:
                current = DeltaTable(table_uri)
                validate_table(current)
                current_parts = list(current.metadata().partition_columns)
                repartition = (
                    partition_by is not None
                    and list(partition_by) != current_parts
                    and overwrite_schema
                    and mode == "overwrite"
                )
                changed = partition_by is not None and list(partition_by) != current_parts
                if changed and not repartition:
                    msg = (
                        f"particionamento {list(partition_by or [])} difere do existente "
                        f"{current_parts} em {table_uri}"
                    )
                    raise TableWriteError(msg)
            elif mode == "append":
                mode = "error"  # primeira escrita cria a tabela
            options: dict[str, Any] = {
                "commit_properties": _commit_properties(run_id, f"write:{mode}")
            }
            if partition_by and (not exists or repartition):
                # Troca de particionamento só com a troca de schema pedida pelo operador
                # (``--reset-schema``) e a tabela inteira sobrescrita; as versões
                # anteriores continuam legíveis por versão.
                _check_identifiers(partition_by, "colunas de partição")
                options["partition_by"] = list(partition_by)
            if overwrite_schema:
                if mode != "overwrite":
                    msg = "overwrite_schema exige mode='overwrite'"
                    raise TableWriteError(msg)
                options["schema_mode"] = "overwrite"
            elif evolve_schema:
                options["schema_mode"] = "merge"
            operation = f"write:{mode}"
            if predicate is not None and exists:
                options["predicate"] = predicate
                operation = "write:replace_where"
                options["commit_properties"] = _commit_properties(run_id, operation)
            elif predicate is not None:
                mode = "error"  # primeira escrita cria a tabela
            frame.write_delta(table_uri, mode=mode, delta_write_options=options)
            return self._committed(table_uri, operation, run_id)

    @staticmethod
    def _replace_predicate(
        frame: pl.DataFrame, replace_where: Mapping[str, str | tuple[str, ...]], mode: WriteMode
    ) -> str:
        if mode != "overwrite":
            msg = "replace_where exige mode='overwrite'"
            raise TableWriteError(msg)
        if not replace_where:
            msg = "replace_where exige ao menos uma coluna"
            raise TableWriteError(msg)
        _check_identifiers(list(replace_where), "colunas de replace_where")

        def quoted(value: str) -> str:
            return "'" + value.replace("'", "''") + "'"

        parts = []
        for column, value in replace_where.items():
            if column not in frame.columns:
                msg = f"coluna de replace_where ausente no lote: {column}"
                raise TableWriteError(msg)
            values = (value,) if isinstance(value, str) else tuple(value)
            if not values:
                msg = f"replace_where sem valores em {column}"
                raise TableWriteError(msg)
            outside = frame.filter(~pl.col(column).cast(pl.String).is_in(list(values))).height
            if outside:
                msg = f"{outside} linhas do lote não satisfazem {column} em {values!r}"
                raise TableWriteError(msg)
            if len(values) == 1:
                parts.append(f"{column} = {quoted(values[0])}")
            else:
                parts.append(f"{column} IN ({', '.join(quoted(v) for v in values)})")
        return " AND ".join(parts)

    def delete_where(
        self,
        table_uri: str,
        *,
        keep: Mapping[str, str],
        drop_outside: tuple[str, str, Sequence[str]],
        run_id: str,
    ) -> WriteResult | None:
        """Apaga as linhas de ``keep`` (igualdades) cujo ``drop_outside`` não está na lista.

        Ex.: ``keep={"table_id": "5457"}``, ``drop_outside=("period", "IN", periods)``: tira
        da Silver os períodos que a fonte deixou de publicar, depois de uma escrita em lotes.
        Sem linhas a apagar, não cria versão nova (devolve ``None``).
        """
        column, _, values = drop_outside
        _check_identifiers([*keep, column], "colunas de delete_where")
        if not values:
            msg = "delete_where exige ao menos um valor a manter"
            raise TableWriteError(msg)

        def quoted(value: str) -> str:
            return "'" + str(value).replace("'", "''") + "'"

        predicate = " AND ".join(
            [
                *(f"{col} = {quoted(val)}" for col, val in keep.items()),
                f"{column} NOT IN ({', '.join(quoted(v) for v in values)})",
            ]
        )
        with self._lock.hold(table_uri):
            table = DeltaTable(table_uri)
            validate_table(table)
            metrics = table.delete(
                predicate, commit_properties=_commit_properties(run_id, "delete")
            )
            if not int(metrics.get("num_deleted_rows", 0) or 0):
                return None
            return self._committed(table_uri, "delete", run_id)

    def merge(
        self,
        table_uri: str,
        frame: pl.DataFrame,
        *,
        keys: Sequence[str],
        run_id: str,
    ) -> WriteResult:
        """Upsert por chave de negócio em tabela existente.

        Exige chaves não nulas e únicas no lote de origem. Linhas da tabela que
        não aparecem no lote permanecem inalteradas. Não há exclusão por merge.
        """
        self._preflight(table_uri, frame)
        if changed_scale := scale_mismatch(table_uri, frame):
            msg = (
                f"{table_uri}: escala decimal diferente da gravada ({'; '.join(changed_scale)}). "
                "Migre a tabela antes (ADR-0053)"
            )
            raise TableWriteError(msg)
        if not keys:
            msg = "merge exige ao menos uma coluna de chave"
            raise TableWriteError(msg)
        _check_identifiers(keys, "chaves")
        missing = [k for k in keys if k not in frame.columns]
        if missing:
            msg = f"chaves ausentes no lote: {missing}"
            raise TableWriteError(msg)
        key_frame = frame.select(keys)
        if key_frame.null_count().sum_horizontal().item() > 0:
            msg = "chaves de merge contêm nulos"
            raise TableWriteError(msg)
        if key_frame.is_duplicated().any():
            msg = f"chaves de merge duplicadas no lote: {list(keys)}"
            raise TableWriteError(msg)

        with self._lock.hold(table_uri):
            if not DeltaTable.is_deltatable(table_uri):
                msg = f"merge exige tabela existente: {table_uri}"
                raise TableWriteError(msg)
            table = DeltaTable(table_uri)
            validate_table(table)
            target_columns = [f.name for f in table.schema().fields]
            if sorted(target_columns) != sorted(frame.columns):
                msg = f"colunas do lote {frame.columns} diferem da tabela {target_columns}"
                raise TableWriteError(msg)
            predicate = " AND ".join(f't."{k}" = s."{k}"' for k in keys)
            (
                table.merge(
                    source=frame.to_arrow(),
                    predicate=predicate,
                    source_alias="s",
                    target_alias="t",
                    commit_properties=_commit_properties(run_id, "merge"),
                )
                .when_matched_update_all()
                .when_not_matched_insert_all()
                .execute()
            )
            return self._committed(table_uri, "merge", run_id)


class DeltaReader:
    """Leitura de tabelas Delta em versões explícitas."""

    def current_version(self, table_uri: str) -> int:
        """Versão mais recente registrada no log (uso interno de engenharia)."""
        return DeltaTable(table_uri).version()

    def has_version(self, table_uri: str, version: int) -> bool:
        """Indica se a versão pode ser carregada, isto é, se ainda não foi removida por limpeza."""
        if version < 0 or not DeltaTable.is_deltatable(table_uri):
            return False
        try:
            DeltaTable(table_uri, version=version)
        except Exception:
            return False
        return True

    def scan(self, table_uri: str, version: int) -> pl.LazyFrame:
        """``LazyFrame`` de uma versão fixada, com o valor no tipo vigente.

        Versões gravadas antes da ADR-0053 têm o valor em ``decimal(38, 6)``; a leitura as
        entrega em ``decimal(38, 13)``, sem perda, para que pipelines e conferências vejam
        um só tipo. A tabela gravada não muda.
        """
        if version < 0:
            msg = f"versão inválida: {version}"
            raise ValueError(msg)
        lazy = pl.scan_delta(table_uri, version=version)
        legacy = [n for n, dt in lazy.collect_schema().items() if dt == LEGACY_DECIMAL]
        if legacy:
            lazy = lazy.with_columns(pl.col(n).cast(CURRENT_DECIMAL) for n in legacy)
        return lazy

    def history(self, table_uri: str, limit: int | None = None) -> list[dict[str, Any]]:
        """Histórico de commits, do mais recente para o mais antigo."""
        return list(DeltaTable(table_uri).history(limit))
