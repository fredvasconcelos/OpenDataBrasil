"""Índice nativo respeita cada indicador e release, sem consultas por dimensão."""

from __future__ import annotations

from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any, cast

import duckdb
import pytest

from odb_api.gold import GoldGateway
from odb_api.release import ReleaseContext
from odb_query_engine import QueryResult, ReadEngine


class IndexedGold(GoldGateway):
    def __init__(self) -> None:
        super().__init__(cast(ReadEngine, None))
        self.connection = duckdb.connect()
        self.connection.execute(
            "CREATE TABLE observations(indicator_id VARCHAR, breakdown_key VARCHAR, "
            "dataset_id VARCHAR DEFAULT 'd')"
        )
        self.calls = 0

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
        self.calls += 1
        result = self.connection.execute(sql.replace("{{obs}}", "observations"), dict(params or {}))
        return QueryResult(
            columns=[d[0] for d in result.description],
            rows=result.fetchall(),
            truncated=False,
            elapsed_ms=0,
            tables={},
        )


def test_indice_preserva_evidencia_por_indicador_e_release() -> None:
    gold = IndexedGold()
    source = [(f"i{n}", f"c1:{n % 3}|c2:{n}") for n in range(24)]
    source += [source[0], ("sem_detalhe", "none")]
    gold.connection.executemany(
        "INSERT INTO observations(indicator_id, breakdown_key) VALUES (?, ?)", source
    )
    a = cast(ReleaseContext, SimpleNamespace(release_id="a"))
    b = cast(ReleaseContext, SimpleNamespace(release_id="b"))
    try:
        for indicator, _ in source:
            for dimension in ("c1", "c2", "ausente"):
                expected = {
                    key
                    for ident, detail in source
                    if ident == indicator
                    for key in detail.split("|")
                    if key.startswith(dimension + ":")
                }
                assert gold.observed_category_keys(a, indicator, dimension) == expected
        assert gold.calls == 2
        assert gold.observed_category_keys(a, "inexistente", "c1") == set()
        gold.connection.execute(
            "INSERT INTO observations(indicator_id, breakdown_key) VALUES ('i0', 'c1:999')"
        )
        assert gold.observed_category_keys(b, "i0", "c1") == {"c1:0", "c1:999"}
        assert gold.observed_category_keys(a, "i0", "c1") == {"c1:0"}
        assert gold.calls == 4
    finally:
        gold.connection.close()


def test_indice_recusa_truncamento(monkeypatch: pytest.MonkeyPatch) -> None:
    gold = IndexedGold()
    monkeypatch.setattr(
        gold,
        "execute",
        lambda *_args, **_kw: QueryResult(
            columns=[],
            rows=[],
            truncated=True,
            elapsed_ms=0,
            tables={},
        ),
    )
    try:
        with pytest.raises(RuntimeError, match="limite de metadados"):
            gold.observed_category_keys(
                cast(ReleaseContext, SimpleNamespace(release_id="a")), "i", "c"
            )
    finally:
        gold.connection.close()


def test_indice_une_datasets_nulos_repetidos_e_nomes_com_aspas() -> None:
    gold = IndexedGold()
    source = [
        ("i", "c:1|x:8", "a"),
        ("i", "c:2", "b"),
        ("i", "c:1", "b"),
        ("i", "c:3", None),
        ("i", "c:4", "x' OR TRUE --"),
        ("outro", "c:9", "b"),
    ]
    gold.connection.executemany("INSERT INTO observations VALUES (?, ?, ?)", source)
    ctx = cast(ReleaseContext, SimpleNamespace(release_id="a"))
    try:
        assert gold.observed_category_keys(ctx, "i", "c") == {"c:1", "c:2", "c:3", "c:4"}
        assert gold.observed_category_keys(ctx, "i", "x") == {"x:8"}
        assert gold.observed_category_keys(ctx, "outro", "c") == {"c:9"}
        assert gold.calls == 2
    finally:
        gold.connection.close()


def test_limite_de_categorias_vale_para_uniao_dos_datasets() -> None:
    gold = IndexedGold()
    source = [("i", f"c:{n}", f"d{n % 17:02d}") for n in range(10001)]
    gold.connection.executemany("INSERT INTO observations VALUES (?, ?, ?)", source)
    try:
        with pytest.raises(RuntimeError, match="categorias observadas excederam"):
            gold.observed_category_keys(
                cast(ReleaseContext, SimpleNamespace(release_id="a")), "i", "c"
            )
    finally:
        gold.connection.close()
