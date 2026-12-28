"""Catálogos grandes paginam sem alterar limites de consulta ou perder cobertura."""

from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any, cast

import duckdb
import pytest

from odb_api.gold import GoldGateway
from odb_api.release import ReleaseContext
from odb_query_engine import QueryResult, ReadEngine


class MetadataGold(GoldGateway):
    def __init__(self, indicators: int = 1, axes: int = 1, ceiling: int = 100_000) -> None:
        super().__init__(cast(ReadEngine, None))
        self.connection = duckdb.connect()
        self.indicator_count = indicators
        self.axes = axes
        self.ceiling = ceiling
        self.limits: list[int] = []
        self.connection.execute(
            "CREATE TABLE dim_category(category_key VARCHAR, classification_id VARCHAR, "
            "name VARCHAR, sort_order BIGINT, is_total BOOLEAN)"
        )
        self.connection.execute(
            "CREATE TABLE indicator_observation(indicator_id VARCHAR, source_table_id "
            "VARCHAR, level_id VARCHAR, period VARCHAR, breakdown_key VARCHAR, "
            "dataset_id VARCHAR DEFAULT 'd')"
        )

    def indicators(self, ctx: ReleaseContext) -> dict[str, dict[str, Any]]:
        return {
            f"i{n}": {"classification_ids": [f"c{a}" for a in range(self.axes)]}
            for n in range(self.indicator_count)
        }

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
        for alias, table in tables.items():
            sql = sql.replace("{{" + alias + "}}", table)
        limit = min(max_rows or self.ceiling, self.ceiling)
        self.limits.append(limit)
        cursor = self.connection.execute(sql, dict(params or {}))
        found = cursor.fetchall()
        return QueryResult(
            columns=[d[0] for d in cursor.description],
            rows=found[:limit],
            truncated=len(found) > limit,
            elapsed_ms=0,
            tables={},
        )


CTX = cast(ReleaseContext, SimpleNamespace(release_id="capacity"))


def test_coverage_exceeds_200000_groups_with_sources_levels_periods_and_cached_pages() -> None:
    gold = MetadataGold(7500, 6)
    try:
        gold.connection.execute(
            "INSERT INTO dim_category SELECT 'c'||a||':'||v, 'c'||a, 'Categoria', v, v=0 "
            "FROM range(6) t(a) CROSS JOIN range(2) x(v)"
        )
        total = "|".join(f"c{a}:0" for a in range(6))
        detail = "|".join(f"c{a}:1" for a in range(6))
        gold.connection.execute(
            "INSERT INTO indicator_observation(indicator_id,source_table_id,"
            "level_id,period,breakdown_key) SELECT 'i'||i, CAST(i AS VARCHAR), level, "
            "period, detail FROM range(7500) t(i) CROSS JOIN (VALUES "
            "('brasil'),('regiao'),('uf'),('municipio')) l(level) CROSS JOIN (VALUES "
            "('2022'),('2023')) p(period) CROSS JOIN (VALUES (?), (?)) d(detail)",
            [total, detail],
        )
        gold.connection.execute(
            "INSERT INTO indicator_observation(indicator_id,source_table_id,"
            "level_id,period,breakdown_key) VALUES ('i0','sibling','brasil','1991',?)",
            [detail],
        )
        result = gold.coverage(CTX)
        assert len(result) == 7500
        assert result["i7499"]["7499"]["levels"] == {"brasil", "regiao", "uf", "municipio"}
        assert result["i7499"]["7499"]["periods"] == {"2022", "2023"}
        assert len(result["i7499"]["7499"]["classifications"]) == 6
        assert result["i0"]["sibling"]["detail_periods"]["c5"]["brasil"] == {"1991"}
        assert all(
            result["i7499"]["7499"]["detail_periods"][f"c{a}"]["uf"] == {"2022", "2023"}
            for a in range(6)
        )
        calls = len(gold.limits)
        assert calls >= 4  # contagem + três páginas; teto de consulta preservado
        assert max(gold.limits) == 100_000
        assert gold.coverage(CTX) is result
        assert len(gold.limits) == calls
    finally:
        gold.connection.close()


def test_categories_exceed_100000_without_loss_or_query_ceiling_increase() -> None:
    gold = MetadataGold(ceiling=31_000)
    try:
        gold.connection.execute(
            "INSERT INTO dim_category SELECT 'c:'||n,'c','Categoria '||n,n,n=0 FROM "
            "range(100003) t(n)"
        )
        result = gold.categories(CTX)
        assert len(result) == 100003
        assert result["c:100002"]["official_name"] == "Categoria 100002"
        assert max(gold.limits) == 31_000
        assert len(gold.limits) >= 5
    finally:
        gold.connection.close()


def test_metadata_still_rejects_contract_bound_violation() -> None:
    gold = MetadataGold(axes=0)
    try:
        gold.connection.execute(
            "INSERT INTO dim_category VALUES ('c:0','c','Total',0,true),('c:1','c','Grupo',1,false)"
        )
        gold.connection.execute(
            "INSERT INTO indicator_observation(indicator_id,source_table_id,"
            "level_id,period,breakdown_key) VALUES "
            "('i0','t','brasil','2022','c:0'),('i0','t','brasil','2022','c:1')"
        )
        with pytest.raises(RuntimeError, match="limite calculado"):
            gold.coverage(CTX)
    finally:
        gold.connection.close()


def test_cobertura_une_periodos_do_mesmo_recorte_em_datasets_distintos() -> None:
    gold = MetadataGold(axes=1)
    try:
        gold.connection.execute("INSERT INTO dim_category VALUES ('c0:1','c0','Grupo',1,false)")
        data = [
            ("i0", "base", "brasil", str(2000 + n), key, f"d{n:02d}")
            for n in range(17)
            for key in ["none", "c0:1"]
        ]
        gold.connection.executemany("INSERT INTO indicator_observation VALUES (?,?,?,?,?,?)", data)
        result = gold.coverage(CTX)["i0"]["base"]
        assert result["periods"] == {str(y) for y in range(2000, 2017)}
        assert result["detail_periods"]["c0"]["brasil"] == result["periods"]
        assert result["classifications"] == {"c0": {"brasil"}}
    finally:
        gold.connection.close()


def test_agrupamento_isola_datasets_que_superam_orcamento_de_linhas() -> None:
    gold = MetadataGold()
    try:
        gold.connection.execute(
            "INSERT INTO indicator_observation SELECT 'i0','base','brasil','2022','none', d "
            "FROM range(300000) t(n) CROSS JOIN (VALUES ('a'),('b')) x(d)"
        )
        assert gold._dataset_batches(CTX) == [["a"], ["b"]]
    finally:
        gold.connection.close()
