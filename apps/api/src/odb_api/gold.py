"""Leitura da Gold publicada pela API (DuckDB sobre tabelas Delta fixadas).

Todas as consultas são templates fixos deste módulo ou do planejador
semântico (``odb_semantics.plan_query``), com valores em ``$parâmetros``. As
tabelas entram como ``{{alias}}`` e são resolvidas pelo release da requisição.

Cache (§10.8): metadados pequenos (indicadores, categorias) e as coleções de
geometria são guardados em memória com o ``release_id`` na chave. Um release
novo invalida tudo, porque as chaves mudam. O cache é descartável e nunca
substitui a Gold.
"""

from __future__ import annotations

import gzip
import json
import re
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, TypeVar

from odb_api import telemetry
from odb_api.release import ReleaseContext
from odb_query_engine import QueryResult, ReadEngine, ReadQuery
from odb_semantics import IndicatorMeta, QueryPlan, meta_from_rows

DIM_INDICATOR = "dim_indicator"
DIM_INDICATOR_NODE = "dim_indicator_node"
DIM_CATEGORY = "dim_category"
DIM_GEOGRAPHY = "dim_geography"
DIM_GEOMETRY = "dim_geometry"
BRIDGE = "bridge_geography_ancestor"

T = TypeVar("T")


class NotFoundError(LookupError):
    """Recurso inexistente no release."""


class _Lru:
    """Cache LRU pequeno e thread-safe."""

    def __init__(self, size: int) -> None:
        self._size = size
        self._data: OrderedDict[tuple[str, ...], Any] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple[str, ...], build: Callable[[], T]) -> T:
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                return self._data[key]  # type: ignore[no-any-return]
        value = build()
        with self._lock:
            self._data[key] = value
            while len(self._data) > self._size:
                self._data.popitem(last=False)
        return value


def rows(result: QueryResult) -> list[dict[str, Any]]:
    """Linhas como dicionários."""
    return [dict(zip(result.columns, r, strict=True)) for r in result.rows]


# Numeração de tópicos no início do nome ("2.1.2 ", "12.", "1 ") seguida de texto.
_OUTLINE = re.compile(r"^\s*\d+(?:\.\d+)*\.?\s*(?=[^\d\s.,%])")


def clean_label(name: str) -> str:
    """Nome de categoria sem a numeração de tópicos da fonte (DS 2.3.6).

    "2.1.2 Habitação" → "Habitação"; "1.Cereais e leguminosas" → "Cereais e
    leguminosas". Nomes que começam por número de verdade ("0 a 4 anos",
    "1 morador", "2022") ficam como estão.
    """
    cleaned = _OUTLINE.sub("", name, count=1)
    return cleaned if cleaned and cleaned != name and not _KEEP.match(name) else name


# Começos numéricos que fazem parte do nome (faixas, contagens, anos).
_KEEP = re.compile(
    r"^\s*\d+(?:[.,]\d+)?\s*(?:a|até|ou|e|anos?|m[eê]s|meses|semanas?|dias?|horas?|morador|moradores|"
    r"pessoas?|salários?|SM|%|kg|km|vezes|filhos?|cômodos?|banheiros?|dormitórios?)\b",
    re.IGNORECASE,
)


METADATA_INDEX_SCHEMA = "odb-indice-metadados/1"
METADATA_INDEX_FILE = "indice-metadados.json.gz"


def metadata_index_payload(
    release_id: str,
    coverage: Mapping[str, Mapping[str, Mapping[str, Any]]],
    observed: Mapping[str, Mapping[str, set[str]]],
    periods_by_level: Mapping[str, Mapping[str, list[str]]] | None = None,
) -> dict[str, Any]:
    """Índice em JSON estável: conjuntos viram listas ordenadas."""
    return {
        "periods_by_level": (
            None
            if periods_by_level is None
            else {i: dict(sorted(lv.items())) for i, lv in sorted(periods_by_level.items())}
        ),
        "schema": METADATA_INDEX_SCHEMA,
        "release_id": release_id,
        "coverage": {
            ind: {
                table: {
                    "levels": sorted(t["levels"]),
                    "periods": sorted(t["periods"]),
                    "classifications": {
                        c: sorted(v) for c, v in sorted(t["classifications"].items())
                    },
                    "detail_periods": {
                        c: {lv: sorted(p) for lv, p in sorted(levels.items())}
                        for c, levels in sorted(t["detail_periods"].items())
                    },
                }
                for table, t in sorted(tables.items())
            }
            for ind, tables in sorted(coverage.items())
        },
        "observed_categories": {
            ind: {c: sorted(keys) for c, keys in sorted(dims.items())}
            for ind, dims in sorted(observed.items())
        },
    }


SERIES_FILE = "series-unificadas.json"
SERIES_SCHEMA = "odb-series-release/1"


def read_series_index(path: Path, release_id: str) -> dict[str, dict[str, Any]]:
    """Séries unificadas do release (ADR-0052), por indicador.

    Gerado na Fábrica (``empacotar_series_release.py``). Cada indicador traz a série, as
    fases que publicam a sua variável e os nomes originais das categorias em cada fase.
    Um arquivo de outro release ou formato é recusado (§17.4).
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("schema") != SERIES_SCHEMA or payload.get("release_id") != release_id:
        msg = f"séries unificadas de outro release ou formato: {path}"
        raise RuntimeError(msg)
    out: dict[str, dict[str, Any]] = {}
    for serie in payload["series"]:
        for medida in serie["medidas"]:
            out[f"{serie['id']}_{medida['id']}"] = {
                "serie": serie["id"],
                "label": serie["label"],
                "classification_id": serie["classificacao_id"],
                "fases": [f for f in serie["fases"] if f["tabela"] in medida["variaveis"]],
                "originais": serie["originais"],
                "regra": serie.get("regra", {}),
            }
    return out


def read_metadata_index(path: Path, release_id: str) -> dict[str, Any]:
    """Lê o índice da Fábrica e devolve os mesmos tipos que a API calcularia.

    Um índice de outro release ou de outro formato é recusado: a consulta nunca
    mistura releases (§17.4).
    """
    payload = json.loads(gzip.decompress(path.read_bytes()))
    if payload.get("schema") != METADATA_INDEX_SCHEMA or payload.get("release_id") != release_id:
        msg = f"índice de metadados de outro release ou formato: {path}"
        raise RuntimeError(msg)
    return {
        "periods_by_level": payload.get("periods_by_level"),
        "coverage": {
            ind: {
                table: {
                    "levels": set(t["levels"]),
                    "periods": set(t["periods"]),
                    "classifications": {c: set(v) for c, v in t["classifications"].items()},
                    "detail_periods": {
                        c: {lv: set(p) for lv, p in levels.items()}
                        for c, levels in t["detail_periods"].items()
                    },
                }
                for table, t in tables.items()
            }
            for ind, tables in payload["coverage"].items()
        },
        "observed_categories": {
            ind: {c: set(keys) for c, keys in dims.items()}
            for ind, dims in payload["observed_categories"].items()
        },
    }


class GoldGateway:
    """Consultas à Gold do release resolvido."""

    def __init__(
        self,
        engine: ReadEngine,
        *,
        geometry_cache_size: int = 8,
        metadata_index_dir: Path | None = None,
    ) -> None:
        """Recebe o motor de leitura (restrito à raiz Gold).

        ``metadata_index_dir`` aponta para os índices de metadados gerados na Fábrica
        (``<dir>/<release_id>/indice-metadados.json.gz``). Sem o arquivo do release, os
        índices são calculados na primeira consulta, como antes.
        """
        self._engine = engine
        self._metadata_index_dir = metadata_index_dir
        self._preloaded: dict[str, dict[str, Any] | None] = {}
        self._series: dict[str, dict[str, dict[str, Any]]] = {}
        self._preload_lock = threading.Lock()
        self._meta = _Lru(16)
        self._geometry = _Lru(geometry_cache_size)
        self._geometry_build_lock = threading.Lock()
        self._coverage_meta = _Lru(64)

    # ------------------------------------------------------------- execução

    def execute(
        self,
        ctx: ReleaseContext,
        sql: str,
        tables: Mapping[str, str],
        params: Mapping[str, Any] | None = None,
        *,
        max_rows: int | None = None,
        for_export: bool = False,
    ) -> QueryResult:
        """Executa um template com tabelas do release (com span e métrica OpenTelemetry)."""
        with telemetry.duckdb_span(tables, ctx.release_id) as span:
            result = self._engine.execute(
                ReadQuery(
                    sql,
                    {alias: ctx.pinned(table) for alias, table in tables.items()},
                    params=dict(params or {}),
                    max_rows=max_rows,
                    purpose="export" if for_export else "query",
                )
            )
            span.set_attribute("odb.rows", len(result.rows))
            span.set_attribute("odb.truncated", result.truncated)
        telemetry.record_query(
            tables, result.elapsed_ms / 1000, len(result.rows), truncated=result.truncated
        )
        return result

    def run_plan(
        self, ctx: ReleaseContext, plan: QueryPlan, *, max_rows: int, for_export: bool = False
    ) -> QueryResult:
        """Executa um plano do planejador semântico."""
        return self.execute(
            ctx,
            plan.sql_template,
            plan.aliases,
            plan.params,
            max_rows=max_rows,
            for_export=for_export,
        )

    # ------------------------------------------------------------- metadados

    def count_plan(
        self, ctx: ReleaseContext, plan: QueryPlan, *, total_categories: Sequence[str] = ()
    ) -> int:
        """Conta a saída real do plano sem transportar valores ao Python (Plano D, D4).

        Dimensões filtradas fora do pivot voltam ao Total após a leitura; aplicamos
        exatamente a mesma seleção aqui. Lacunas não são preenchidas nem estimadas.
        """
        params = dict(plan.params)
        conditions = []
        for i, category in enumerate(total_categories):
            key = f"pivot_total_{i}"
            conditions.append(f"strpos('|' || breakdown_key || '|', ${key}) > 0")
            params[key] = f"|{category}|"
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        result = self.execute(
            ctx,
            f"SELECT count(*) FROM ({plan.sql_template}) AS pivot_count{where}",
            plan.aliases,
            params,
            max_rows=1,
        )
        return int(result.rows[0][0])

    def _metadata_rows(
        self,
        ctx: ReleaseContext,
        sql: str,
        tables: Mapping[str, str],
        *,
        bound: int,
        params: Mapping[str, Any] | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Páginas internas estáveis, sem ampliar os limites de consultas públicas."""
        offset = 0
        page_size = 100_000
        while True:
            result = self.execute(
                ctx,
                sql + " LIMIT $odb_meta_limit OFFSET $odb_meta_offset",
                tables,
                {**(params or {}), "odb_meta_limit": page_size, "odb_meta_offset": offset},
                max_rows=page_size,
            )
            count = len(result.rows)
            offset += count
            if offset > bound:
                raise RuntimeError("Índice de metadados excedeu o limite calculado do release")
            yield from rows(result)
            if not result.truncated and count < page_size:
                return
            if not count:
                raise RuntimeError("Página de metadados vazia com truncamento")

    def indicators(self, ctx: ReleaseContext) -> dict[str, dict[str, Any]]:
        """``dim_indicator`` do release, por identificador."""

        def build() -> dict[str, dict[str, Any]]:
            result = self.execute(
                ctx, "SELECT * FROM {{ind}} ORDER BY node_key", {"ind": DIM_INDICATOR}
            )
            return {r["indicator_id"]: r for r in rows(result)}

        return self._meta.get((ctx.release_id, "indicators"), build)

    def indicator_meta(self, ctx: ReleaseContext) -> dict[str, IndicatorMeta]:
        """Metadados para o planejador semântico."""
        return self._meta.get(
            (ctx.release_id, "indicator_meta"),
            lambda: meta_from_rows(list(self.indicators(ctx).values())),
        )

    def periods_by_level(self, ctx: ReleaseContext) -> dict[str, dict[str, list[str]]]:
        """Períodos efetivamente publicados por indicador e nível territorial.

        Séries Censo + PNAD e edições da POF têm coberturas diferentes. O índice
        pequeno fica no cache do release; os valores continuam só na Gold Delta.
        """

        def build() -> dict[str, dict[str, list[str]]]:
            result = self.execute(
                ctx,
                "SELECT indicator_id, level_id, array_agg(DISTINCT period ORDER BY period) "
                "AS periods FROM {{obs}} GROUP BY indicator_id, level_id",
                {"obs": "indicator_observation"},
                max_rows=100_000,
            )
            if result.truncated:
                msg = "Índice de períodos por nível excedeu o limite de metadados do release"
                raise RuntimeError(msg)
            out: dict[str, dict[str, list[str]]] = {}
            for row in rows(result):
                out.setdefault(row["indicator_id"], {})[row["level_id"]] = row["periods"]
            return out

        pre = self._precomputed(ctx)
        if pre is not None and pre.get("periods_by_level") is not None:
            return pre["periods_by_level"]  # type: ignore[no-any-return]
        return self._meta.get((ctx.release_id, "periods_by_level"), build)

    def categories(self, ctx: ReleaseContext) -> dict[str, dict[str, Any]]:
        """``dim_category`` do release, por chave de categoria."""

        def build() -> dict[str, dict[str, Any]]:
            count = self.execute(
                ctx, "SELECT COUNT(*) AS n FROM {{cat}}", {"cat": DIM_CATEGORY}, max_rows=1
            )
            limit = max(1, int(count.rows[0][0]))
            metadata = self._metadata_rows(
                ctx,
                "SELECT * FROM {{cat}} ORDER BY classification_id, sort_order, category_key",
                {"cat": DIM_CATEGORY},
                bound=limit,
            )
            # Rótulo limpo para leitura (DS 2.3.6): sem a numeração da fonte ("2.1.2
            # Habitação" → "Habitação"); a hierarquia aparece pelo recuo. O nome oficial
            # fica em ``official_name``.
            out = {
                r["category_key"]: {
                    **r,
                    "official_name": r["name"],
                    "name": clean_label(str(r["name"])),
                }
                for r in metadata
            }
            if len(out) != int(count.rows[0][0]):
                raise RuntimeError("Catálogo de categorias diverge da contagem do release")
            return out

        return self._meta.get((ctx.release_id, "categories"), build)

    def coverage(self, ctx: ReleaseContext) -> dict[str, dict[str, dict[str, Any]]]:
        """O que cada tabela de origem traz a cada indicador, como está no release.

        Indicador → tabela de origem (``source_table_id``) → ``levels`` e ``periods``
        publicados e ``classifications``: classificação com categorias além do Total →
        níveis em que aparecem. Mostra as tabelas-irmãs de um KPI (cada detalhe vem de
        uma tabela SIDRA) e os níveis em que um detalhe existe de fato (DS 2.9).
        Índice por release, guardado no cache de metadados.
        """

        def build() -> dict[str, dict[str, dict[str, Any]]]:
            cohorts = self.execute(
                ctx,
                "SELECT COUNT(*) AS n FROM (SELECT DISTINCT indicator_id, source_table_id, "
                "level_id FROM {{obs}})",
                {"obs": "indicator_observation"},
                max_rows=1,
            )
            max_axes = max(
                (len(i["classification_ids"]) for i in self.indicators(ctx).values()),
                default=0,
            )
            # Cada indicador/fonte/nível gera no máximo um grupo por eixo e um
            # grupo sem classificação (Total/none). Períodos ficam nas listas.
            limit = max(1, int(cohorts.rows[0][0]) * (max_axes + 1))
            out: dict[str, dict[str, dict[str, Any]]] = {}
            seen: set[tuple[str, str, str | None, str]] = set()
            for batch in self._dataset_batches(ctx):
                metadata = self._metadata_rows(
                    ctx,
                    "WITH k AS (SELECT DISTINCT indicator_id, source_table_id, level_id, period, "
                    "breakdown_key FROM {{obs}} WHERE "
                    "dataset_id = ANY(CAST($metadata_datasets AS VARCHAR[])) "
                    "OR (dataset_id IS NULL AND $metadata_null)), "
                    "p AS (SELECT indicator_id, source_table_id, level_id, period, "
                    "unnest(string_split(breakdown_key, '|')) AS part FROM k) "
                    "SELECT p.indicator_id, p.source_table_id, c.classification_id, p.level_id, "
                    "list(DISTINCT p.level_id ORDER BY p.level_id) AS levels, "
                    "list(DISTINCT p.period ORDER BY p.period) AS periods "
                    "FROM p LEFT JOIN {{cat}} AS c ON c.category_key = p.part AND NOT c.is_total "
                    "GROUP BY ALL ORDER BY p.indicator_id, p.source_table_id, c.classification_id, "
                    "p.level_id",
                    {"obs": "indicator_observation", "cat": DIM_CATEGORY},
                    bound=limit,
                    params={
                        "metadata_datasets": [d for d in batch if d is not None],
                        "metadata_null": None in batch,
                    },
                )
                for row in metadata:
                    seen.add(
                        (
                            row["indicator_id"],
                            str(row["source_table_id"]),
                            row["classification_id"],
                            row["level_id"],
                        )
                    )
                    if len(seen) > limit:
                        raise RuntimeError(
                            "Índice de metadados excedeu o limite calculado do release"
                        )
                    table = out.setdefault(row["indicator_id"], {}).setdefault(
                        str(row["source_table_id"]),
                        {
                            "levels": set(),
                            "periods": set(),
                            "classifications": {},
                            "detail_periods": {},
                        },
                    )
                    table["levels"].update(row["levels"])
                    table["periods"].update(row["periods"])
                    if row["classification_id"] is not None:
                        table["classifications"].setdefault(row["classification_id"], set()).update(
                            row["levels"]
                        )
                        table["detail_periods"].setdefault(row["classification_id"], {}).setdefault(
                            row["level_id"], set()
                        ).update(row["periods"])
            return out

        pre = self._precomputed(ctx)
        if pre is not None:
            return pre["coverage"]  # type: ignore[no-any-return]
        return self._meta.get((ctx.release_id, "coverage"), build)

    def reference_counts(
        self, ctx: ReleaseContext, level: str, within: str | None
    ) -> list[dict[str, Any]]:
        """Conta só territórios da referência fixada; o chamador verifica o ano.

        A dimensão atual não tem validade histórica por unidade. Esta contagem não
        pode ser usada para outro ano nem para os recortes especiais do SIDRA.
        """

        def build() -> list[dict[str, Any]]:
            result = self.execute(
                ctx,
                "SELECT g.reference, count(*) AS territories FROM {{geo}} g "
                "WHERE g.in_reference AND g.level_id = $level AND "
                "($within IS NULL OR g.geography_key = $within OR g.geography_key IN "
                "(SELECT geography_key FROM {{anc}} WHERE ancestor_key = $within)) "
                "GROUP BY g.reference ORDER BY g.reference",
                {"geo": DIM_GEOGRAPHY, "anc": BRIDGE},
                {"level": level, "within": within},
            )
            if result.truncated:
                raise RuntimeError("Referência territorial truncada; rever o limite de metadados")
            return rows(result)

        return self._coverage_meta.get((ctx.release_id, "reference", level, within or ""), build)

    def partitions(self, ctx: ReleaseContext) -> dict[str, list[str]]:
        """Partições publicadas por classificação."""
        out: dict[str, list[str]] = {}
        for cat in self.categories(ctx).values():
            pid = cat.get("partition_id")
            if pid and pid not in out.setdefault(cat["classification_id"], []):
                out[cat["classification_id"]].append(pid)
        return out

    def partition_categories(
        self, ctx: ReleaseContext, classification_id: str, partition_id: str
    ) -> list[dict[str, Any]]:
        """Categorias de uma partição, na ordem oficial."""
        return [
            c
            for c in self.classification_categories(ctx, classification_id)
            if c["partition_id"] == partition_id
        ]

    def classification_categories(
        self, ctx: ReleaseContext, classification_id: str
    ) -> list[dict[str, Any]]:
        """Índice por classificação, preservando a ordem e os registros da Gold."""

        def build() -> dict[str, list[dict[str, Any]]]:
            index: dict[str, list[dict[str, Any]]] = {}
            for category in self.categories(ctx).values():
                index.setdefault(category["classification_id"], []).append(category)
            return index

        index = self._meta.get((ctx.release_id, "categories_by_classification"), build)
        return index.get(classification_id, [])

    def _dataset_batches(self, ctx: ReleaseContext) -> list[list[str | None]]:
        """Limita linhas de origem por consulta; um dataset grande fica sozinho."""

        def build() -> list[list[str | None]]:
            index_limit = 100_000
            dataset_limit = 16
            row_limit = 500_000
            datasets = self.execute(
                ctx,
                "SELECT dataset_id, COUNT(*) AS row_count FROM {{obs}} "
                "GROUP BY dataset_id ORDER BY dataset_id NULLS FIRST",
                {"obs": "indicator_observation"},
                max_rows=index_limit,
            )
            if datasets.truncated:
                raise RuntimeError("índice de datasets excedeu o limite de metadados")
            batches: list[list[str | None]] = []
            batch: list[str | None] = []
            batch_rows = 0
            for row in rows(datasets):
                count = int(row["row_count"])
                if batch and (len(batch) == dataset_limit or batch_rows + count > row_limit):
                    batches.append(batch)
                    batch, batch_rows = [], 0
                batch.append(None if row["dataset_id"] is None else str(row["dataset_id"]))
                batch_rows += count
            if batch:
                batches.append(batch)
            return batches

        return self._meta.get((ctx.release_id, "dataset_batches"), build)

    def observed_category_keys(
        self, ctx: ReleaseContext, indicator_id: str, classification_id: str
    ) -> set[str]:
        """Categorias presentes no indicador; não certifica completude por recorte."""

        def build() -> dict[str, dict[str, set[str]]]:
            # O DISTINCT global de coordenadas excede 1 GiB antes de produzir o índice.
            # dataset_id particiona a observação; unir conjuntos preserva inclusive
            # indicadores de séries que apareçam em mais de um dataset.
            indicator_limit = 100_000
            category_limit = 10_000
            index: dict[str, dict[str, set[str]]] = {}
            for batch in self._dataset_batches(ctx):
                result = self.execute(
                    ctx,
                    "WITH k AS (SELECT DISTINCT indicator_id, breakdown_key FROM {{obs}} "
                    "WHERE dataset_id = ANY(CAST($observed_datasets AS VARCHAR[])) "
                    "OR (dataset_id IS NULL AND $observed_null)), "
                    "p AS (SELECT indicator_id, unnest(string_split(breakdown_key, '|')) AS part "
                    "FROM k) SELECT indicator_id, list(DISTINCT part) AS category_keys "
                    "FROM p WHERE part <> 'none' GROUP BY indicator_id",
                    {"obs": "indicator_observation"},
                    {
                        "observed_datasets": [d for d in batch if d is not None],
                        "observed_null": None in batch,
                    },
                    max_rows=indicator_limit,
                )
                if result.truncated:
                    raise RuntimeError(
                        "índice de categorias observadas excedeu o limite de metadados"
                    )
                for row in rows(result):
                    dimensions = index.setdefault(row["indicator_id"], {})
                    for key in row["category_keys"]:
                        dimensions.setdefault(key.split(":", 1)[0], set()).add(key)
                    if len(index) > indicator_limit:
                        raise RuntimeError(
                            "índice de categorias observadas excedeu o limite de metadados"
                        )
                    if any(len(keys) > category_limit for keys in dimensions.values()):
                        raise RuntimeError("categorias observadas excederam o limite de metadados")
            return index

        pre = self._precomputed(ctx)
        index = (
            pre["observed_categories"]
            if pre is not None
            else self._meta.get((ctx.release_id, "observed_categories"), build)
        )
        return index.get(indicator_id, {}).get(classification_id, set())

    # ------------------------------------------- índice de metadados da Fábrica

    def metadata_index(self, ctx: ReleaseContext) -> dict[str, Any]:
        """Índice pesado do release (cobertura e categorias observadas), serializável.

        Gerado na Fábrica pelo empacotamento (``gerar_indice_metadados.py``) com as
        mesmas funções que a API usaria na primeira consulta.
        """
        self.observed_category_keys(ctx, "", "")
        observed: dict[str, dict[str, set[str]]] = self._meta.get(
            (ctx.release_id, "observed_categories"), dict
        )
        return metadata_index_payload(
            ctx.release_id, self.coverage(ctx), observed, self.periods_by_level(ctx)
        )

    def _precomputed(self, ctx: ReleaseContext) -> dict[str, Any] | None:
        if self._metadata_index_dir is None:
            return None
        rid = ctx.release_id
        with self._preload_lock:
            if rid not in self._preloaded:
                path = self._metadata_index_dir / rid / METADATA_INDEX_FILE
                self._preloaded[rid] = read_metadata_index(path, rid) if path.is_file() else None
            return self._preloaded[rid]

    def series(self, ctx: ReleaseContext) -> dict[str, dict[str, Any]]:
        """Séries unificadas do release, por indicador (vazio sem o arquivo da Fábrica)."""
        if self._metadata_index_dir is None:
            return {}
        rid = ctx.release_id
        with self._preload_lock:
            if rid not in self._series:
                path = self._metadata_index_dir / rid / SERIES_FILE
                self._series[rid] = read_series_index(path, rid) if path.is_file() else {}
            return self._series[rid]

    def total_category(self, ctx: ReleaseContext, classification_id: str) -> dict[str, Any]:
        """Categoria Total de uma classificação."""
        for c in self.classification_categories(ctx, classification_id):
            if c["is_total"]:
                return c
        msg = f"classificação sem Total no release: {classification_id}"
        raise NotFoundError(msg)

    def tree(
        self,
        ctx: ReleaseContext,
        *,
        parent: str | None = None,
        limit: int = 50_000,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """Página da árvore temática da Gold (``dim_indicator_node``) e o total de nós.

        Com ``parent``, só os filhos diretos desse nó. O total conta todos os nós do
        filtro, não só os da página: sem ele, um corte parecia a árvore inteira.
        """
        where = "WHERE parent_key = $parent " if parent is not None else ""
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if parent is not None:
            params["parent"] = parent
        result = self.execute(
            ctx,
            "SELECT node_key, parent_key, node_type, label, depth, indicator_id, "
            "classification_id, category_key, count(*) OVER () AS _total FROM {{nodes}} "
            + where
            + "ORDER BY sort_order, node_key LIMIT $limit OFFSET $offset",
            {"nodes": DIM_INDICATOR_NODE},
            params,
            max_rows=limit,
        )
        found = rows(result)
        if found:
            return [{k: v for k, v in r.items() if k != "_total"} for r in found], int(
                found[0]["_total"]
            )
        if offset == 0:
            return [], 0
        count = self.execute(
            ctx,
            "SELECT count(*) AS n FROM {{nodes}} " + where,
            {"nodes": DIM_INDICATOR_NODE},
            {"parent": parent} if parent is not None else None,
            max_rows=1,
        )
        return [], int(rows(count)[0]["n"])

    # ------------------------------------------------------------- territórios

    def geography(self, ctx: ReleaseContext, key: str) -> dict[str, Any]:
        """Um território da ``dim_geography``."""
        result = self.execute(
            ctx,
            "SELECT * FROM {{geo}} WHERE geography_key = $key",
            {"geo": DIM_GEOGRAPHY},
            {"key": key},
            max_rows=1,
        )
        found = rows(result)
        if not found:
            msg = f"território inexistente no release: {key}"
            raise NotFoundError(msg)
        return found[0]

    def search_geographies(
        self,
        ctx: ReleaseContext,
        *,
        text: str | None,
        levels: Sequence[str],
        within: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Busca por nome (sem acentos e sem caixa), nível e recorte."""
        where = ["1 = 1"]
        params: dict[str, Any] = {}
        tables = {"geo": DIM_GEOGRAPHY}
        if text:
            where.append("strip_accents(lower(g.name)) LIKE '%' || strip_accents(lower($q)) || '%'")
            params["q"] = text
        if levels:
            where.append("g.level_id = ANY(CAST($levels AS VARCHAR[]))")
            params["levels"] = list(levels)
        if within:
            where.append(
                "EXISTS (SELECT 1 FROM {{anc}} AS a WHERE a.geography_key = g.geography_key "
                "AND a.ancestor_key = $within)"
            )
            params["within"] = within
            tables["anc"] = BRIDGE
        sql = (
            "SELECT g.geography_key, g.level_id, g.level_name, g.territory_code, g.name, "
            "g.uf_abbreviation, g.parent_key FROM {{geo}} AS g WHERE "
            + " AND ".join(where)
            + " ORDER BY g.level_rank, length(g.name), g.name"
        )
        return rows(self.execute(ctx, sql, tables, params, max_rows=limit))

    def geography_counts(self, ctx: ReleaseContext, within: str | None) -> dict[str, int]:
        """Conta os territórios reais por nível no recorte, uma vez por release (D6)."""
        if within:
            self.geography(ctx, within)

        def build() -> dict[str, int]:
            tables = {"geo": DIM_GEOGRAPHY}
            params: dict[str, Any] = {}
            where = ""
            if within:
                where = (
                    " WHERE EXISTS (SELECT 1 FROM {{anc}} AS a "
                    "WHERE a.geography_key = g.geography_key AND a.ancestor_key = $within)"
                )
                tables["anc"] = BRIDGE
                params["within"] = within
            result = self.execute(
                ctx,
                "SELECT g.level_id, count(*) FROM {{geo}} AS g" + where + " GROUP BY g.level_id",
                tables,
                params,
            )
            return {str(row[0]): int(row[1]) for row in result.rows}

        return self._meta.get((ctx.release_id, "geography_counts", within or ""), build)

    def ancestors(self, ctx: ReleaseContext, key: str) -> list[dict[str, Any]]:
        """Ancestrais de um território (do mais próximo ao Brasil)."""
        result = self.execute(
            ctx,
            "SELECT a.ancestor_key, a.ancestor_level, a.distance, g.name FROM {{anc}} AS a "
            "JOIN {{geo}} AS g ON g.geography_key = a.ancestor_key "
            "WHERE a.geography_key = $key AND a.distance > 0 ORDER BY a.distance",
            {"anc": BRIDGE, "geo": DIM_GEOGRAPHY},
            {"key": key},
            max_rows=100,
        )
        return rows(result)

    def geography_hierarchy(self, ctx: ReleaseContext, keys: Sequence[str]) -> list[dict[str, Any]]:
        """Territórios com todos os ancestrais (inclusive o próprio), para o pacote BI.

        Uma linha por par (território, ancestral), com nível, posição e nome do ancestral.
        Só os territórios pedidos: a dimensão do pacote nunca leva a ``dim_geography``
        inteira.
        """
        if not keys:
            return []
        result = self.execute(
            ctx,
            "SELECT g.geography_key, g.level_id, g.level_name, g.level_rank, "
            "g.territory_code, g.name, g.parent_key, g.uf_abbreviation, "
            "a.ancestor_key, a.ancestor_level, a.distance, ga.level_rank AS ancestor_rank, "
            "ga.level_name AS ancestor_level_name, ga.name AS ancestor_name, "
            "ga.territory_code AS ancestor_code "
            "FROM {{geo}} AS g "
            "LEFT JOIN {{anc}} AS a ON a.geography_key = g.geography_key "
            "LEFT JOIN {{geo}} AS ga ON ga.geography_key = a.ancestor_key "
            "WHERE g.geography_key = ANY(CAST($keys AS VARCHAR[])) "
            "ORDER BY g.level_rank, g.geography_key, a.distance",
            {"geo": DIM_GEOGRAPHY, "anc": BRIDGE},
            {"keys": sorted(set(keys))},
            max_rows=50 * len(set(keys)) + 100,
        )
        if result.truncated:
            msg = "Hierarquia territorial do pacote BI excedeu o limite de leitura"
            raise RuntimeError(msg)
        return rows(result)

    def geometry_levels(self, ctx: ReleaseContext) -> list[str]:
        """Níveis com geometria no release."""
        if not ctx.has(DIM_GEOMETRY):
            return []

        def build() -> list[str]:
            result = self.execute(
                ctx,
                "SELECT DISTINCT level_id FROM {{gm}} ORDER BY level_id",
                {"gm": DIM_GEOMETRY},
            )
            return [r[0] for r in result.rows]

        return self._meta.get((ctx.release_id, "geometry_levels"), build)

    def geometry_collection(self, ctx: ReleaseContext, level: str, within: str | None) -> bytes:
        """``FeatureCollection`` GeoJSON do nível (opcionalmente dentro de um recorte)."""
        return self.geometry_payload(ctx, level, within, compressed=False)

    def geometry_payload(
        self, ctx: ReleaseContext, level: str, within: str | None, *, compressed: bool
    ) -> bytes:
        """GeoJSON e gzip reutilizáveis por release, nível e recorte (Plano D, D3)."""
        if level not in self.geometry_levels(ctx):
            msg = f"nível sem geometria no release: {level}"
            raise NotFoundError(msg)

        def build() -> tuple[bytes, bytes]:
            tables = {"gm": DIM_GEOMETRY, "geo": DIM_GEOGRAPHY}
            where = "m.level_id = $level"
            params: dict[str, Any] = {"level": level}
            if within:
                where += (
                    " AND EXISTS (SELECT 1 FROM {{anc}} AS a WHERE a.geography_key = "
                    "m.geography_key AND a.ancestor_key = $within)"
                )
                params["within"] = within
                tables["anc"] = BRIDGE
            result = self.execute(
                ctx,
                "SELECT m.geography_key, g.name, g.uf_abbreviation, m.geometry_geojson, "
                "m.derivation, m.reference_year FROM {{gm}} AS m "
                "JOIN {{geo}} AS g ON g.geography_key = m.geography_key "
                f"WHERE {where} ORDER BY m.geography_key",
                tables,
                params,
                max_rows=20_000,
            )
            # A geometria já está em GeoJSON na Gold: é inserida sem reserializar.
            features = ",".join(
                '{"type":"Feature","id":'
                + json.dumps(r["geography_key"])
                + ',"properties":'
                + json.dumps({"name": r["name"], "uf": r["uf_abbreviation"]}, ensure_ascii=False)
                + ',"geometry":'
                + r["geometry_geojson"]
                + "}"
                for r in rows(result)
            )
            meta = json.dumps({"release_id": ctx.release_id, "level": level, "within": within})
            body = (
                '{"type":"FeatureCollection","metadata":' + meta + ',"features":[' + features + "]}"
            ).encode()
            return body, gzip.compress(body, compresslevel=6, mtime=0)

        # Uma malha municipal custa CPU: pedidos simultâneos também reutilizam a primeira
        # montagem e compressão, sem guardar cópia oficial fora da Gold (§10.8).
        with self._geometry_build_lock:
            payload = self._geometry.get((ctx.release_id, "geometry", level, within or ""), build)
        return payload[1 if compressed else 0]
