"""Entrada explícita de Gold separada preserva dados e recusa substituição implícita."""

from __future__ import annotations

import gzip
import hashlib
import json
import runpy
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from odb_common.storage import LakehouseLayout
from odb_lakehouse.locking import InProcessLock
from odb_lakehouse.tables import DeltaReader, DeltaWriter
from odb_modeling import model
from odb_semantics import SemanticCatalog, load_catalog
from tests.gold_support import curated_indicators


def test_registro_preserva_sha_original_e_localiza_gzip(tmp_path: Path) -> None:
    modulo = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/preparar_onda_sidra.py")
    )
    conferir = modulo["_captura_conferida"]
    corpo = tmp_path / "values.json.gz"
    original = b"[]\r\n"
    corpo.write_bytes(gzip.compress(original))
    manifesto = tmp_path / "capture.json"
    entrada = {"sha256": hashlib.sha256(original).hexdigest(), "stored_as": "gzip"}
    manifesto.write_text(json.dumps(entrada))
    assert conferir(manifesto) == (entrada, corpo.as_uri())
    corpo.write_bytes(gzip.compress(original.strip()))
    with pytest.raises(ValueError, match="Bronze alterada no registro"):
        conferir(manifesto)


def test_compact_metadata_preserves_dimensions_availability_and_global_node_order(
    tmp_path: Path,
) -> None:
    module = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/preparar_onda_sidra.py")
    )
    catalog = load_catalog(curated_indicators(tmp_path) / "demografia.toml")
    cats = model.build_dim_category(catalog, [c.id for c in catalog.classifications], {})
    frames = []
    for ind in catalog.indicators:
        keys = [
            key
            for cid in catalog.fact(ind.fact).classifications
            for key in cats.filter(pl.col("classification_id") == cid)["category_key"].head(2)
        ]
        frames.append(
            pl.DataFrame(
                {
                    "indicator_id": [ind.id] * 4,
                    "breakdown_key": ["|".join(keys) or "none", keys[-1] if keys else "none"] * 2,
                    "period": ["2022", "2025M02", "2025T1", "2025M02"],
                    "level_id": ["brasil", "uf", "brasil", "brasil"],
                    "geography_key": ["brasil:1", "uf:25", "brasil:1", "brasil:1"],
                }
            )
        )
    full = pl.concat(frames)
    parts = [module["observation_summaries"](frame) for frame in frames]
    summaries = {key: pl.concat([p[key] for p in parts]).unique() for key in parts[0]}
    comparisons: list[tuple[Any, str, tuple[Any, ...]]] = [
        (model.build_dim_breakdown, "breakdowns", (cats, catalog)),
        (model.build_dim_period, "periods", ()),
        (model.build_bridge_period_ancestor, "periods", ()),
    ]
    for function, key, args in comparisons:
        expected, actual = function(full, *args), function(summaries[key], *args)
        assert_frame_equal(expected, actual)
    assert_frame_equal(
        model.build_dim_indicator_node(catalog, full, cats),
        model.build_dim_indicator_node(catalog, summaries["presence"], cats),
    )
    datasets = {
        i.dataset: model.DatasetInfo(i.dataset, "fixture", "https://example.test", "fixture")
        for i in catalog.indicators
    }
    names = full.select("indicator_id", "period").with_columns(
        pl.col("indicator_id").alias("variable_name")
    )
    node_keys = model.indicator_node_keys(catalog)
    assert_frame_equal(
        model.build_dim_indicator(catalog, model.indicator_stats(full), names, datasets, node_keys),
        model.build_dim_indicator(catalog, summaries["stats"], names, datasets, node_keys),
    )
    assert set(summaries["geographies"]["geography_key"]) == set(full["geography_key"])


def loader() -> Any:
    return runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/preparar_onda_sidra.py")
    )["discover_candidates"]


@pytest.mark.parametrize("defect", [None, "local_label", "missing", "persisted_label", "namespace"])
def test_native_breakdown_union_preserves_every_column_and_single_none(
    tmp_path: Path,
    defect: str | None,
) -> None:
    script = Path(__file__).resolve().parents[3] / "infrastructure/scripts"
    module = runpy.run_path(str(script / "preparar_onda_sidra.py"))
    capture = runpy.run_path(str(script / "carga_sidra_contratos.py"))
    catalogs = []
    frames = []
    candidates = []
    writer = DeltaWriter(LakehouseLayout(tmp_path.as_uri()), InProcessLock())
    for tid, classified in [("1", True), ("11", True), ("2", False), ("3", False)]:
        catalog = capture["native_catalog"](
            {
                "Id": int(tid),
                "Nome": "Fixture",
                "Pesquisa": "Teste",
                "TipoPeriodo": "Ano",
                "Variaveis": [
                    {"Id": 1, "Nome": "Pessoas", "Tipo": "Básica", "UnidadeMedida": "Pessoas"}
                ],
                "Classificacoes": [
                    {
                        "Id": 2,
                        "Nome": "Classe",
                        "Categorias": [{"Id": 0, "Nome": "Total"}, {"Id": 1, "Nome": "Grupo"}],
                    }
                ]
                if classified
                else [],
            }
        )
        cats = model.build_dim_category(catalog, [c.id for c in catalog.classifications], {})
        observed = pl.DataFrame(
            {"breakdown_key": [f"t{tid}c2:0", f"t{tid}c2:1"] if classified else ["none"]}
        )
        frame = model.build_dim_breakdown(observed, cats, catalog)
        frames.append(frame)
        if defect == "local_label" and tid == "1":
            frame = frame.with_columns(pl.lit("errado").alias("label"))
        versions = {}
        for name, data in [("dim_breakdown", frame), ("indicator_observation", observed)]:
            uri = (tmp_path / "gold" / (name + tid)).as_uri()
            versions[name] = {
                "uri": uri,
                "delta_version": writer.write(uri, data, run_id=tid).version,
            }
        catalogs.append(catalog)
        candidates.append({"table": tid, "versions": versions})
    global_catalog = SemanticCatalog(
        config_version="test",
        scope="demografia",
        classifications=tuple(c for cat in catalogs for c in cat.classifications),
        facts=tuple(f for cat in catalogs for f in cat.facts),
        indicators=tuple(i for cat in catalogs for i in cat.indicators),
    )
    cats = model.build_dim_category(
        global_catalog, [c.id for c in global_catalog.classifications], {}
    )
    if defect == "namespace":
        candidates[1]["table"] = "1"
    if defect in {"namespace", "local_label"}:
        with pytest.raises((ValueError, AssertionError)):
            module["native_breakdown_sources"](DeltaReader(), candidates, catalogs, cats)
        return
    sources, count = module["native_breakdown_sources"](DeltaReader(), candidates, catalogs, cats)
    assert count == 5
    folder = tmp_path / "snapshot"
    folder.mkdir()
    uri = (folder / "lakehouse/gold/dim_breakdown").as_uri()
    plan = folder / "breakdown-sources.json"
    plan.write_text(
        json.dumps({"table": "dim_breakdown", "uri": uri, "run_id": "union", "sources": sources})
    )
    module["write_observation_plan"](plan, folder)
    expected = pl.concat(frames).unique("breakdown_key").sort("breakdown_key")
    assert_frame_equal(expected, pl.read_delta(uri, version=0).sort("breakdown_key"))
    if defect:
        changed = (
            expected.head(4)
            if defect == "missing"
            else expected.with_columns(pl.lit("errado").alias("label"))
        )
        # Snapshot independente defeituoso: a prova deve rejeitar perda ou alteração.
        uri = (tmp_path / "gold" / "defective").as_uri()
        writer.write(uri, changed, run_id="defective")
        with pytest.raises((ValueError, AssertionError)):
            module["assert_breakdowns_exact"](DeltaReader(), uri, sources, count, batch_rows=2)
    else:
        module["assert_breakdowns_exact"](DeltaReader(), uri, sources, count, batch_rows=2)


@pytest.mark.parametrize("bad_destination", [False, True])
def test_stream_plan_preserves_pinned_sources_and_rejects_another_snapshot(
    tmp_path: Path,
    bad_destination: bool,
) -> None:
    module = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/preparar_onda_sidra.py")
    )
    writer = DeltaWriter(LakehouseLayout(tmp_path.as_uri()), InProcessLock())
    sources = []
    frames = []
    for dataset in ["a", "b"]:
        frame = pl.DataFrame({"dataset_id": [dataset], "value_raw": ["X"]})
        uri = (tmp_path / "gold" / ("source_" + dataset)).as_uri()
        sources.append(
            {"uri": uri, "delta_version": writer.write(uri, frame, run_id=dataset).version}
        )
        writer.write(uri, frame.with_columns(pl.lit("9").alias("value_raw")), run_id="future")
        frames.append(frame)
    folder = tmp_path / "snapshot"
    folder.mkdir()
    uri = (folder / "lakehouse/gold/indicator_observation").as_uri()
    plan = folder / "observation-sources.json"
    plan.write_text(
        json.dumps(
            {
                "uri": uri + "_other" if bad_destination else uri,
                "run_id": "stream",
                "sources": sources,
            }
        )
    )
    if bad_destination:
        with pytest.raises(ValueError, match="Destino"):
            module["write_observation_plan"](plan, folder)
        assert not (folder / "lakehouse").exists()
    else:
        module["write_observation_plan"](plan, folder)
        assert_frame_equal(pl.concat(frames), pl.read_delta(uri, version=0).sort("dataset_id"))
        assert json.loads((folder / "stream-write-resource-usage.json").read_text())["version"] == 0


def candidate(folder: Path, table: str, state: str = "gold_isolada_reconciliada") -> Path:
    folder.mkdir(parents=True)
    path = folder / "candidate.json"
    path.write_text(json.dumps({"table": table, "state": state, "build_id": "fixado"}))
    return path


def test_gold_separada_so_entra_por_lista_explicita_e_nao_e_copiada(tmp_path: Path) -> None:
    first = candidate(tmp_path / "t1", "1")
    extra = candidate(tmp_path / "staging56/t2", "2")
    original = extra.read_bytes()
    discover = loader()
    default = discover(tmp_path)
    assert [c["table"] for c in default] == ["1"]
    manifest = tmp_path / "sources.json"
    manifest.write_text(json.dumps([str(extra)]))
    merged = discover(tmp_path, manifest)
    assert merged[:1] == default
    assert [c["table"] for c in merged] == ["1", "2"]
    assert merged[1]["source_folder"] == str(extra.parent)
    assert extra.read_bytes() == original
    assert first.exists()
    assert not (tmp_path / "t2").exists()


@pytest.mark.parametrize("defect", ["duplicada", "repete_raiz", "incompleta", "fora", "vazia"])
def test_gold_adicional_recusa_ambiguidade_e_caminho_externo(tmp_path: Path, defect: str) -> None:
    out = tmp_path / "out"
    candidate(out / "t1", "1")
    extra = candidate(
        (tmp_path / "fora" if defect == "fora" else out / "staging56/t2"),
        "1" if defect == "repete_raiz" else "2",
        "capturando" if defect == "incompleta" else "gold_isolada_reconciliada",
    )
    paths = [] if defect == "vazia" else [str(extra)] * (2 if defect == "duplicada" else 1)
    manifest = out / "sources.json"
    manifest.write_text(json.dumps(paths))
    with pytest.raises(ValueError, match=r"Candidata adicional|Lista adicional|Tabela adicional"):
        loader()(out, manifest)


@pytest.mark.parametrize("defect", [None, "valor", "unidade", "duplicada", "dataset_extra"])
def test_releitura_por_dataset_compara_todas_colunas_e_recusa_linhas_extras(
    tmp_path: Path, defect: str | None
) -> None:
    module = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "infrastructure/scripts/preparar_onda_sidra.py")
    )
    writer = DeltaWriter(LakehouseLayout(tmp_path.as_uri()), InProcessLock())
    sources = []
    frames = []
    for dataset in ["a", "b"]:
        frame = pl.DataFrame(
            {
                "dataset_id": [dataset, dataset],
                "row_id": [1, 2],
                "value_raw": ["0", "X"],
                "unit": ["Pessoas", "Pessoas"],
            }
        )
        uri = (tmp_path / "gold" / ("source_" + dataset)).as_uri()
        version = writer.write(uri, frame, run_id="source_" + dataset).version
        sources.append((dataset, uri, version))
        frames.append(frame)
    combined = pl.concat(frames)
    if defect == "valor":
        combined = combined.with_columns(
            pl.when(pl.col("row_id") == 1)
            .then(pl.lit("1"))
            .otherwise(pl.col("value_raw"))
            .alias("value_raw")
        )
    elif defect == "unidade":
        combined = combined.with_columns(pl.lit("Reais").alias("unit"))
    elif defect == "duplicada":
        combined = pl.concat([combined, combined.head(1)])
    elif defect == "dataset_extra":
        combined = pl.concat(
            [combined, combined.head(1).with_columns(pl.lit("c").alias("dataset_id"))]
        )
    uri = (tmp_path / "gold" / "combined").as_uri()
    version = writer.write(uri, combined, run_id="combined", partition_by=["dataset_id"]).version
    compare = module["assert_observations_exact"]
    if defect:
        with pytest.raises((AssertionError, ValueError)):
            compare(DeltaReader(), uri, version, sources, ["dataset_id", "row_id"])
    else:
        compare(DeltaReader(), uri, version, sources, ["dataset_id", "row_id"])
        # A fonte pode ter versão posterior; a prova continua presa à versão declarada.
        writer.write(
            sources[0][1],
            frames[0].with_columns(pl.lit("9").alias("value_raw")),
            run_id="source_a_future",
        )
        compare(DeltaReader(), uri, version, sources, ["dataset_id", "row_id"])
