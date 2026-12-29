"""Contratos de leitura após OPTIMIZE entre delta-rs, DuckDB e Polars (§24.3)."""

import json
from itertools import pairwise
from pathlib import Path

import duckdb
import polars as pl
import pytest
from deltalake import DeltaTable, write_deltalake

from tests.contracts.delta_interop.conftest import make_frame

pytestmark = pytest.mark.interop


def _assert_optimize_commit(table_path: str, table: DeltaTable, previous_version: int) -> None:
    version = table.version()
    assert version == previous_version + 1
    previous = DeltaTable(table_path, version=previous_version)
    assert table.protocol() == previous.protocol()

    log = Path(table_path) / "_delta_log" / f"{version:020d}.json"
    actions = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [action["commitInfo"]["operation"] for action in actions if "commitInfo" in action] == [
        "OPTIMIZE"
    ]
    for kind in ("add", "remove"):
        file_actions = [action[kind] for action in actions if kind in action]
        assert file_actions
        assert all(action["dataChange"] is False for action in file_actions)


def test_compact_one_partition_preserves_duckdb_reads(
    table_path: str, duck: duckdb.DuckDBPyConnection
) -> None:
    for obs_id in range(1, 5):
        batch = pl.concat([make_frame([obs_id], uf="SP"), make_frame([10 + obs_id], uf="RJ")])
        write_deltalake(table_path, batch.to_arrow(), mode="append", partition_by=["uf"])

    table = DeltaTable(table_path)
    previous_version = table.version()
    sp_before = set(table.file_uris(file_pruning_predicate="uf = 'SP'"))
    rj_before = set(table.file_uris(file_pruning_predicate="uf = 'RJ'"))
    assert len(sp_before) > 1
    assert len(rj_before) > 1

    table.optimize.compact(partition_filters=[("uf", "=", "SP")])

    _assert_optimize_commit(table_path, table, previous_version)
    sp_after = set(table.file_uris(file_pruning_predicate="uf = 'SP'"))
    assert len(sp_after) == 1
    assert sp_after.isdisjoint(sp_before)
    assert set(table.file_uris(file_pruning_predicate="uf = 'RJ'")) == rj_before

    for version in (previous_version, table.version()):
        assert duck.execute(
            "SELECT uf, count(*), sum(obs_id) FROM delta_scan(?, version => ?) "
            "GROUP BY uf ORDER BY uf",
            [table_path, version],
        ).fetchall() == [("RJ", 4, 50), ("SP", 4, 10)]


def test_z_order_clusters_files_and_preserves_reads(
    table_path: str, duck: duckdb.DuckDBPyConnection
) -> None:
    expected = list(range(2048))
    keys = pl.Series("chave", expected).shuffle(seed=42)
    for offset in range(0, len(keys), 512):
        batch = keys.slice(offset, 512).to_frame()
        write_deltalake(table_path, batch.to_arrow(), mode="append")

    table = DeltaTable(table_path)
    previous_version = table.version()
    table.optimize.z_order(["chave"], target_size=8 * 1024)

    _assert_optimize_commit(table_path, table, previous_version)
    stats = table.get_add_actions(flatten=True)
    lower_bounds = stats.column("min.chave").to_pylist()
    upper_bounds = stats.column("max.chave").to_pylist()
    assert len(lower_bounds) > 1
    assert None not in lower_bounds
    assert None not in upper_bounds
    ranges = sorted(zip(lower_bounds, upper_bounds, strict=True))
    for (_, upper), (next_lower, _) in pairwise(ranges):
        assert upper < next_lower

    for version in (previous_version, table.version()):
        assert duck.execute(
            "SELECT chave FROM delta_scan(?, version => ?) ORDER BY chave", [table_path, version]
        ).fetchall() == [(key,) for key in expected]
        actual = pl.scan_delta(table_path, version=version).sort("chave").collect()
        assert actual["chave"].to_list() == expected
