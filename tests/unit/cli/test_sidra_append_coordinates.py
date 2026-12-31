"""Acréscimos conservam identidades, células e linhagem; sobreposição é recusada."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import runpy
from decimal import Decimal
from pathlib import Path
from typing import Any

import deltalake as dl
import polars as pl
import pytest
from polars.testing import assert_frame_equal

from odb_modeling import contracts
from odb_processing.quality import CheckStatus
from odb_semantics import SemanticCatalog
from odb_semantics.capture_notes import merge_scope_notes

SCRIPTS = Path(__file__).resolve().parents[3] / "infrastructure/scripts"
MERGE = runpy.run_path(str(SCRIPTS / "combinar_releases_sidra.py"))
CAPTURE = runpy.run_path(str(SCRIPTS / "carga_sidra_contratos.py"))
PREPARE = runpy.run_path(str(SCRIPTS / "registrar_release_combinado.py"))
CATALOG = runpy.run_path(str(SCRIPTS / "juntar_catalogos_sidra.py"))


def descriptor(variable: int = 1) -> dict[str, Any]:
    return {
        "Id": 10,
        "Nome": "Volume",
        "Pesquisa": "Teste",
        "TipoPeriodo": "Ano",
        "Variaveis": [
            {
                "Id": variable,
                "Nome": "Volume",
                "Tipo": "Básica",
                "UnidadeMedida": "Hectômetros cúbicos",
            }
        ],
        "Classificacoes": [],
    }


def materialize(
    folder: Path, level: str, *, variable: int = 1, first_value: str = "0.0000000000001"
) -> tuple[dict[str, Any], SemanticCatalog]:
    desc = descriptor(variable)
    data = CAPTURE["native_catalog"](desc).model_dump(mode="json")
    data["indicators"][0]["caveats"].append(
        "Escopo nacional nativo: 2020 a 2021, 2 períodos publicados. "
        "Demais níveis pendentes; sem harmonização territorial."
        if level == "1"
        else "Escopo nativo: Grande Região: 5 unidades; 2020 a 2021, 2 períodos publicados. "
        "Demais níveis pendentes; sem harmonização territorial."
    )
    catalog = SemanticCatalog.model_validate(data)
    header = {
        "NC": "Nível Territorial (Código)",
        "NN": "Nível Territorial",
        "MC": "Unidade de Medida (Código)",
        "MN": "Unidade de Medida",
        "V": "Valor",
        "D1C": "Território (Código)",
        "D1N": "Território",
        "D2C": "Variável (Código)",
        "D2N": "Variável",
        "D3C": "Ano (Código)",
        "D3N": "Ano",
    }
    rows = [
        {
            "NC": level,
            "NN": "Brasil" if level == "1" else "Grande Região",
            "MC": "1",
            "MN": "Hectômetros cúbicos",
            "V": value,
            "D1C": "1",
            "D1N": "Brasil" if level == "1" else "Norte",
            "D2C": str(variable),
            "D2N": "Volume",
            "D3C": period,
            "D3N": period,
        }
        for period, value in [("2020", first_value), ("2021", "X" if level == "1" else "-")]
    ]
    raw = json.dumps([header, *rows]).encode()
    source = folder / "values.json"
    folder.mkdir()
    source.write_bytes(raw)
    sha = hashlib.sha256(raw).hexdigest()
    (folder / "capture.json").write_text(json.dumps({"sha256": sha}))
    result = CAPTURE["materialize"](
        desc,
        catalog,
        [
            {
                "raw_path": str(source),
                "sha256": sha,
                "url": f"https://apisidra.ibge.gov.br/values/t/10/n{level}/all/v/{variable}",
                "retrieved_at": "2026-12-10T00:00:00+00:00",
            }
        ],
        folder / "candidate",
    )
    return {
        name: {
            "uri": ref["uri"],
            "version": ref["delta_version"],
            "contract": ref["contract_version"],
            "quality": "passed",
        }
        for name, ref in result["versions"].items()
        if ref["layer"] == "gold"
    }, catalog


def options(tmp_path: Path, append: bool = True) -> argparse.Namespace:
    return argparse.Namespace(
        saida=str(tmp_path / "combined"),
        saida_uri=str(tmp_path / "combined"),
        onda_raiz=None,
        append_coordinates=append,
        curado_combinado=True,
    )


def read(refs: dict[str, Any], name: str) -> pl.DataFrame:
    return pl.read_delta(refs[name]["uri"], version=refs[name]["version"])


def test_une_coordenadas_novas_preservando_todas_as_colunas_e_versoes(tmp_path: Path) -> None:
    base, _ = materialize(tmp_path / "base", "1")
    extra, catalog = materialize(tmp_path / "extra", "2")
    args = options(tmp_path)
    report = MERGE["combine_observation"](base, extra, args, tmp_path)
    assert (
        report["rows"],
        report["datasets"],
        report["indicators"],
        report["indicadores_comuns"],
    ) == (4, 1, 1, 1)
    original = read(base, "indicator_observation")
    additional = read(extra, "indicator_observation")
    actual = pl.read_delta(Path(args.saida) / "indicator_observation").select(original.columns)
    keys = list(contracts.INDICATOR_OBSERVATION.key)
    assert_frame_equal(actual.sort(keys), pl.concat([original, additional]).sort(keys))
    ref, info = MERGE["combine_fact"]("fact_onda_t10", base, extra, args, catalog)
    assert info["rows"] == 4
    assert info["coordenadas_disjuntas"]
    fact_base = read(base, "fact_onda_t10")
    fact_extra = read(extra, "fact_onda_t10")
    fact = pl.read_delta(ref["uri"]).select(fact_base.columns)
    fact_keys = ["geography_key", "period"]
    assert_frame_equal(fact.sort(fact_keys), pl.concat([fact_base, fact_extra]).sort(fact_keys))
    assert_frame_equal(read(base, "indicator_observation"), original)
    assert dl.DeltaTable(base["indicator_observation"]["uri"]).version() == 0
    ct = contracts.fact_contract(catalog, catalog.facts[0], flags=False)
    assert all(
        r.status is CheckStatus.PASS
        for r in PREPARE["table_checks"](
            "fact_onda_t10", ref["uri"], native_contract=ct, coordinates_disjoint=True
        )
    )


def test_modo_antigo_continua_recusando_dataset_repetido(tmp_path: Path) -> None:
    base, _ = materialize(tmp_path / "base", "1")
    extra, _ = materialize(tmp_path / "extra", "2")
    with pytest.raises(MERGE["MergeError"], match="Datasets nos dois lados"):
        MERGE["combine_observation"](base, extra, options(tmp_path, False), tmp_path)
    assert not (tmp_path / "combined").exists()


def test_recusa_mesma_coordenada_mesmo_quando_valor_e_igual(tmp_path: Path) -> None:
    base, catalog = materialize(tmp_path / "base", "1")
    with pytest.raises(MERGE["MergeError"], match="coordenadas já presentes"):
        MERGE["combine_observation"](base, base, options(tmp_path), tmp_path)
    with pytest.raises(MERGE["MergeError"], match="coordenadas já presentes"):
        MERGE["combine_fact"]("fact_onda_t10", base, base, options(tmp_path), catalog)
    assert not (tmp_path / "combined").exists()


def test_recusa_troca_do_dataset_de_indicador_existente(tmp_path: Path) -> None:
    base, _ = materialize(tmp_path / "base", "1")
    extra, _ = materialize(tmp_path / "extra", "2")
    target = tmp_path / "other-dataset"
    read(extra, "indicator_observation").with_columns(
        pl.lit("outro").alias("dataset_id")
    ).write_delta(str(target), delta_write_options={"partition_by": ["dataset_id"]})
    extra["indicator_observation"]["uri"] = target.as_uri()
    with pytest.raises(MERGE["MergeError"], match="dataset diferente"):
        MERGE["combine_observation"](base, extra, options(tmp_path), tmp_path)


def test_fato_com_medidas_diferentes_nao_ganha_schema_por_inferencia(tmp_path: Path) -> None:
    base, _ = materialize(tmp_path / "base", "1")
    extra, catalog = materialize(tmp_path / "extra", "2", variable=2)
    with pytest.raises(MERGE["MergeError"], match="schema incompatível"):
        MERGE["combine_fact"]("fact_onda_t10", base, extra, options(tmp_path), catalog)


def test_fato_legado_so_eleva_seis_casas_com_opcao_explicita(tmp_path: Path) -> None:
    base, _ = materialize(tmp_path / "base", "1", first_value="0.123456")
    extra, catalog = materialize(tmp_path / "extra", "2")
    legacy_path = tmp_path / "legacy"
    original = read(base, "fact_onda_t10").with_columns(pl.col("v1").cast(pl.Decimal(38, 6)))
    original.write_delta(str(legacy_path))
    base["fact_onda_t10"]["uri"] = legacy_path.as_uri()
    args = options(tmp_path)
    with pytest.raises(MERGE["MergeError"], match="schema incompatível"):
        MERGE["combine_fact"]("fact_onda_t10", base, extra, args, catalog)
    args.upgrade_legacy_precision = True
    ref, report = MERGE["combine_fact"]("fact_onda_t10", base, extra, args, catalog)
    expected = pl.concat(
        [
            original.with_columns(pl.col("v1").cast(pl.Decimal(38, 13))),
            read(extra, "fact_onda_t10").select(original.columns),
        ]
    )
    actual = pl.read_delta(ref["uri"]).select(original.columns)
    assert_frame_equal(
        actual.sort("geography_key", "period"), expected.sort("geography_key", "period")
    )
    assert report["precisao_legada_elevada"] == ["v1"]
    assert report["indicadores_legados_reconciliados"] == ["sidra_t10_v1"]
    assert_frame_equal(read(base, "fact_onda_t10"), original)
    assert dl.DeltaTable(str(legacy_path)).version() == 0


def test_fato_legado_de_outra_escala_continua_recusado(tmp_path: Path) -> None:
    base, _ = materialize(tmp_path / "base", "1", first_value="0.12345")
    extra, catalog = materialize(tmp_path / "extra", "2")
    target = tmp_path / "unsupported"
    read(base, "fact_onda_t10").with_columns(pl.col("v1").cast(pl.Decimal(38, 5))).write_delta(
        str(target)
    )
    base["fact_onda_t10"]["uri"] = target.as_uri()
    args = options(tmp_path)
    args.upgrade_legacy_precision = True
    with pytest.raises(MERGE["MergeError"], match="schema incompatível"):
        MERGE["combine_fact"]("fact_onda_t10", base, extra, args, catalog)


def test_fato_legado_divergente_da_observacao_nao_e_promovido(tmp_path: Path) -> None:
    base, _ = materialize(tmp_path / "base", "1", first_value="0.1234567")
    extra, catalog = materialize(tmp_path / "extra", "2")
    target = tmp_path / "rounded"
    read(base, "fact_onda_t10").with_columns(pl.col("v1").cast(pl.Decimal(38, 6))).write_delta(
        str(target)
    )
    base["fact_onda_t10"]["uri"] = target.as_uri()
    args = options(tmp_path)
    args.upgrade_legacy_precision = True
    with pytest.raises(MERGE["MergeError"], match="valor legado diverge"):
        MERGE["combine_fact"]("fact_onda_t10", base, extra, args, catalog)
    assert not (tmp_path / "combined").exists()


@pytest.mark.parametrize("defeito", [None, "troca", "ausente", "repetida", "extra"])
def test_reconciliacao_legada_compara_cada_categoria_sem_usar_totais(
    tmp_path: Path, defeito: str | None
) -> None:
    desc = descriptor()
    desc["Classificacoes"] = [
        {
            "Id": 2,
            "Nome": "Sexo",
            "Categorias": [
                {"Id": 0, "Nome": "Total", "NivelIdentacao": 0},
                {"Id": 4, "Nome": "Masculino", "NivelIdentacao": 1},
                {"Id": 5, "Nome": "Feminino", "NivelIdentacao": 1},
            ],
        }
    ]
    catalog = CAPTURE["native_catalog"](desc)
    facts = pl.DataFrame(
        {
            "geography_key": ["brasil:1", "brasil:1"],
            "period": ["2020", "2020"],
            "t10c2_key": ["t10c2:4", "t10c2:5"],
            "v1": [Decimal("1.123456"), Decimal("2.123456")],
        },
        schema_overrides={"v1": pl.Decimal(38, 6)},
    )
    observation = facts.select(
        "geography_key",
        "period",
        pl.col("t10c2_key").alias("breakdown_key"),
        pl.col("v1").cast(pl.Decimal(38, 13)).alias("value"),
    ).with_columns(
        pl.lit("ibge-onda-t10").alias("dataset_id"), pl.lit("sidra_t10_v1").alias("indicator_id")
    )
    if defeito == "troca":
        # A soma continua igual; trocar as categorias deve impedir a promoção.
        observation = observation.with_columns(pl.col("value").reverse())
    elif defeito == "ausente":
        observation = observation.with_columns(pl.lit("none").alias("breakdown_key"))
    elif defeito == "repetida":
        observation = pl.concat([observation, observation.head(1)])
    elif defeito == "extra":
        observation = observation.with_columns(
            (pl.col("breakdown_key") + "|t10c9:99").alias("breakdown_key")
        )
    target = tmp_path / "observations"
    observation.write_delta(str(target))
    refs = {"indicator_observation": {"uri": target.as_uri(), "version": 0}}
    upgraded = facts.lazy().with_columns(pl.col("v1").cast(pl.Decimal(38, 13)))
    if defeito:
        with pytest.raises(MERGE["MergeError"]):
            MERGE["check_legacy_values"]("fact_onda_t10", refs, upgraded, catalog, ["v1"])
    else:
        assert MERGE["check_legacy_values"]("fact_onda_t10", refs, upgraded, catalog, ["v1"]) == [
            "sidra_t10_v1"
        ]


def test_cobertura_cresce_sem_mudar_identidade_notas_ou_unidade(tmp_path: Path) -> None:
    base, _ = materialize(tmp_path / "base", "1")
    extra, _ = materialize(tmp_path / "extra", "2")
    a, b = read(base, "dim_indicator"), read(extra, "dim_indicator")
    out = MERGE["combine_indicator_metadata"](a, b).row(0, named=True)
    assert out["available_levels"] == ["brasil", "regiao"]
    assert out["observation_count"] == 4
    assert out["periods"] == ["2020", "2021"]
    assert out["unit"] == "Hectômetros cúbicos"
    assert all("Demais níveis pendentes" not in c for c in out["caveats"])
    assert sum(c.startswith("Recorte publicado") for c in out["caveats"]) == 2
    with pytest.raises(MERGE["MergeError"], match="unidade ou método"):
        MERGE["combine_indicator_metadata"](a, b.with_columns(pl.lit("Litros").alias("unit")))
    with pytest.raises(ValueError, match="Notas metodológicas"):
        MERGE["combine_indicator_metadata"](
            a,
            b.with_columns(pl.concat_list("caveats", pl.lit("Nova metodologia")).alias("caveats")),
        )


def test_catalogo_so_concilia_escopos_com_opcao_explicita() -> None:
    base = CAPTURE["native_catalog"](descriptor()).model_dump(mode="json")
    extra = copy.deepcopy(base)
    base["indicators"][0]["caveats"].append(
        "Escopo nacional nativo: 2020. Demais níveis pendentes; sem harmonização."
    )
    extra["indicators"][0]["caveats"].append(
        "Escopo nativo: Grande Região; 2020. Demais níveis pendentes; sem harmonização."
    )
    with pytest.raises(ValueError, match="contrato divergente"):
        CATALOG["merge_semantics"](base, extra)
    result = CATALOG["merge_semantics"](base, extra, append_coordinates=True)
    assert len(result["indicators"]) == 1
    assert result["indicators"][0]["caveats"] == merge_scope_notes(
        base["indicators"][0]["caveats"], extra["indicators"][0]["caveats"]
    )


def test_registro_recusa_acrescimo_sem_prova_e_nao_revalida_fato_herdado() -> None:
    with pytest.raises(SystemExit, match="sem prova"):
        PREPARE["combined_table_checks"](
            [], {"acrescimo_coordenadas": True, "tabelas": {"indicator_observation": {}}}, None
        )
    assert (
        PREPARE["combined_table_checks"](
            [
                {
                    "table_id": "fact_onda_t10",
                    "uri": "file:///lakehouse/gold/combinado/anterior/fact_onda_t10",
                }
            ],
            {"tabelas": {}},
            None,
        )
        == []
    )
