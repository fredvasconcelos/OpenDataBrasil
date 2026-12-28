"""Confere o contador acumulado de linhas processadas (ADR-0048)."""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path

SCRIPT = Path(__file__).parents[3] / "infrastructure/scripts/contador_linhas.py"
SPEC = importlib.util.spec_from_file_location("contador_linhas", SCRIPT)
assert SPEC is not None
assert SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def commit(table: Path, version: int, *actions: dict[str, object]) -> None:
    log = table / "_delta_log"
    log.mkdir(parents=True, exist_ok=True)
    lines = "\n".join(json.dumps(a) for a in actions)
    (log / f"{version:020d}.json").write_text(lines + "\n", encoding="utf-8")


def add(rows: int | None) -> dict[str, object]:
    stats = None if rows is None else json.dumps({"numRecords": rows, "minValues": {}})
    return {"add": {"path": "part.parquet", "stats": stats}}


def info(rows: int, timestamp: int = 0) -> dict[str, object]:
    """Commits reais diferem ao menos pelo timestamp do commitInfo."""
    return {
        "commitInfo": {
            "timestamp": timestamp,
            "operation": "WRITE",
            "operationMetrics": {"num_added_rows": rows},
        }
    }


def test_soma_commits_por_camada_e_reprocessamento(tmp_path: Path) -> None:
    silver = tmp_path / "t1/lakehouse/silver/obs"
    gold = tmp_path / "t1/lakehouse/gold/fato"
    commit(silver, 0, info(10, 1), add(10))
    commit(silver, 1, info(10, 2), add(10))  # reescrita (outro commit) conta de novo
    commit(gold, 0, info(7), add(3), add(4))
    result = MODULE.scan(tmp_path)
    assert result["linhas_silver"] == 20
    assert result["linhas_gold"] == 7
    assert result["linhas_processadas"] == 27
    assert result["tabelas"] == 2
    assert result["commits"] == 3


def test_sem_estatistica_usa_commit_info_e_marca_quando_falta(tmp_path: Path) -> None:
    table = tmp_path / "gold/fato"
    commit(table, 0, info(9), add(None), add(None))
    commit(table, 1, add(None))
    result = MODULE.scan(tmp_path)
    assert result["linhas_gold"] == 9
    assert result["commits_sem_contagem"] == 1


def test_historico_incompleto_e_bronze_sem_hardlink_duplicado(tmp_path: Path) -> None:
    commit(tmp_path / "silver/obs", 5, add(1))
    bronze = tmp_path / "t1/bronze/abc"
    bronze.mkdir(parents=True)
    (bronze / "values.json").write_bytes(b"x" * 100)
    (bronze / "copia.json").hardlink_to(bronze / "values.json")
    result = MODULE.scan(tmp_path)
    assert result["tabelas_historico_incompleto"] == 1
    assert result["bronze_bytes"] == 100
    assert result["bronze_arquivos"] == 1


def test_texto_aproximado_arredonda_para_baixo() -> None:
    assert MODULE.approximate(1_299_999_999) == "1,2 bilhão"
    assert MODULE.approximate(2_050_000_000) == "2,0 bilhões"
    assert MODULE.approximate(823_000_000) == "823 milhões"
    assert MODULE.approximate(45_900_000) == "45 milhões"
    assert MODULE.approximate(9_999) == "9.999"


def test_resumo_publico_sem_caminhos(tmp_path: Path) -> None:
    commit(tmp_path / "gold/fato", 0, add(1_500_000))
    when = datetime(2026, 12, 5, tzinfo=UTC)
    report, public = MODULE.build([("principal", tmp_path)], when)
    assert public["linhas_processadas"] == 1_500_000
    assert public["texto"] == "mais de 1,5 milhão"
    assert str(tmp_path) not in json.dumps(report) + json.dumps(public)
    assert report["raizes"]["principal"]["linhas_gold"] == 1_500_000


def test_copia_de_pacote_nao_soma_de_novo(tmp_path: Path) -> None:
    original = tmp_path / "principal/gold/fato"
    commit(original, 0, info(5), add(5))
    commit(original, 1, info(6), add(6))
    copia = tmp_path / "pacote/gold/fato"
    (copia / "_delta_log").mkdir(parents=True)
    for arquivo in (original / "_delta_log").iterdir():
        (copia / "_delta_log" / arquivo.name).write_bytes(arquivo.read_bytes())
    commit(copia, 2, info(4), add(4))  # commit novo só no pacote conta
    report, _ = MODULE.build(
        [("principal", tmp_path / "principal"), ("pacote", tmp_path / "pacote")]
    )
    assert report["raizes"]["principal"]["linhas_gold"] == 11
    assert report["raizes"]["pacote"]["linhas_gold"] == 4
    assert report["raizes"]["pacote"]["commits_repetidos"] == 2
    assert report["total"]["linhas_processadas"] == 15


def test_numero_publico_nunca_diminui() -> None:
    atual = {"linhas_processadas": 90, "atualizado_em": "2026-12-06T00:00:00+00:00"}
    anterior = {"linhas_processadas": 100, "atualizado_em": "2026-12-05T00:00:00+00:00"}
    mantido = MODULE.keep_monotonic(atual, anterior)
    assert mantido["linhas_processadas"] == 100
    assert mantido["medicao_atual_menor"]["linhas_processadas"] == 90
    maior = {"linhas_processadas": 120, "atualizado_em": "2026-12-06T00:00:00+00:00"}
    assert MODULE.keep_monotonic(maior, anterior) is maior
    assert MODULE.keep_monotonic(maior, None) is maior
