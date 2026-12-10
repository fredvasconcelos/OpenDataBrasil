"""Raízes oficiais independentes preservam valores e não inventam parentesco."""

import runpy
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from odb_common.storage import LakehouseLayout
from odb_lakehouse import DeltaReader, DeltaWriter, InProcessLock
from odb_modeling import model
from odb_semantics import Classification, SemanticCatalog


def fixture() -> tuple[dict[str, Any], SemanticCatalog, dict[str, Any]]:
    scripts = Path(__file__).resolve().parents[3] / "infrastructure/scripts"
    capture = runpy.run_path(str(scripts / "carga_sidra_contratos.py"))
    prepare = runpy.run_path(str(scripts / "preparar_onda_sidra.py"))
    descriptor = {
        "Id": 10,
        "Nome": "Municípios",
        "Pesquisa": "Teste",
        "TipoPeriodo": "Ano",
        "Variaveis": [
            {"Id": 1, "Nome": "Municípios", "Tipo": "Básica", "UnidadeMedida": "Unidades"}
        ],
        "Classificacoes": [
            {
                "Id": 2,
                "Nome": "Existência",
                "Categorias": [
                    {"Id": 99, "Nome": "Total geral de municípios", "NivelIdentacao": 0},
                    {"Id": 0, "Nome": "Total", "NivelIdentacao": 0},
                    {"Id": 1, "Nome": "Existem", "NivelIdentacao": 1},
                    {"Id": 2, "Nome": "Não existem", "NivelIdentacao": 1},
                ],
            }
        ],
    }
    return descriptor, capture["native_catalog"](descriptor), prepare


def test_fonte_com_duas_raizes_mantem_total_principal_e_nao_cria_particao() -> None:
    descriptor, original, prepare = fixture()
    corrected, evidence = prepare["restore_native_roots"](original, descriptor)
    before, after = original.classifications[0], corrected.classifications[0]
    assert after.total == before.total == "0"
    assert after.partitions == before.partitions
    assert after.roots == ("99",)
    assert after.depth("99") == 0
    assert after.partition_of("99") is None
    assert all(not part.summable for part in after.partitions)
    names = {f"t10c2:{c['Id']}": c["Nome"] for c in descriptor["Classificacoes"][0]["Categorias"]}
    old = model.build_dim_category(original, ["t10c2"], names)
    new = model.build_dim_category(corrected, ["t10c2"], names)
    assert_frame_equal(old, new.filter(pl.col("category_id") != "99"))
    root = new.filter(pl.col("category_id") == "99").row(0, named=True)
    assert root["name"] == "Total geral de municípios"
    assert root["parent_category_key"] is None
    assert root["partition_id"] is None
    assert not root["is_total"]
    assert evidence[0]["roots"][0]["NivelIdentacao"] == 0
    absent = model.build_dim_category(
        corrected, ["t10c2"], {k: v for k, v in names.items() if not k.endswith(":99")}
    )
    assert "99" not in absent["category_id"]


def test_empacotamento_nao_restaura_soma_de_respostas_nominais() -> None:
    descriptor, original, prepare = fixture()
    descriptor["Variaveis"][0]["PermiteSomaUnidadesTerritoriais"] = True
    scripts = Path(__file__).resolve().parents[3] / "infrastructure/scripts"
    capture = runpy.run_path(str(scripts / "carga_sidra_contratos.py"))
    nominal = capture["categorical_catalog"](original, {"1": {"Não": 0, "Sim": 1}})
    reviewed = prepare["review_additivity"](nominal, descriptor)
    indicator = reviewed.indicators[0]
    assert indicator.additivity == "non_additive"
    assert indicator.time_aggregation is None
    assert indicator.derived_levels == ()
    assert indicator.caveats == nominal.indicators[0].caveats
    assert reviewed.classifications == nominal.classifications
    # A restrição nominal não muda a regra das medidas quantitativas oficiais.
    assert prepare["review_additivity"](original, descriptor).indicators[0].additivity == "additive"


def test_nao_inventa_pai_para_categoria_omitida_com_indentacao() -> None:
    descriptor, catalog, prepare = fixture()
    descriptor["Classificacoes"][0]["Categorias"][0]["NivelIdentacao"] = 1
    with pytest.raises(ValueError, match="hierarquia oficial"):
        prepare["restore_native_roots"](catalog, descriptor)


@pytest.mark.parametrize("roots", [["99", "99"], ["0"], ["1"], ["bad:id"]])
def test_raizes_recusam_ciclo_duplicata_e_codigo_invalido(roots: list[str]) -> None:
    _, catalog, _ = fixture()
    data = catalog.classifications[0].model_dump(mode="json")
    data["roots"] = roots
    with pytest.raises(ValueError, match=r"t10c2: (categoria|código inválido|raízes repetidas)"):
        Classification.model_validate(data)


def test_corrige_rotulo_em_delta_nova_sem_alterar_original_ou_outras_linhas(tmp_path: Path) -> None:
    descriptor, original, prepare = fixture()
    corrected, _ = prepare["restore_native_roots"](original, descriptor)
    names = {f"t10c2:{c['Id']}": c["Nome"] for c in descriptor["Classificacoes"][0]["Categorias"]}
    oldcats = model.build_dim_category(original, ["t10c2"], names)
    newcats = model.build_dim_category(corrected, ["t10c2"], names)
    obs = pl.DataFrame({"breakdown_key": list(names)})
    old = model.build_dim_breakdown(obs, oldcats, original)
    writer = DeltaWriter(LakehouseLayout(tmp_path.as_uri()), InProcessLock())
    versions: dict[str, dict[str, Any]] = {}
    for name, frame in [("dim_breakdown", old), ("indicator_observation", obs)]:
        uri = (tmp_path / "gold" / name).as_uri()
        versions[name] = {
            "uri": uri,
            "delta_version": writer.write(uri, frame, run_id="original").version,
        }
    candidates = [{"table": "10", "versions": versions}]
    changes: list[dict[str, Any]] = []
    folder = tmp_path / "new-snapshot"
    folder.mkdir()
    sources, count = prepare["native_breakdown_sources"](
        DeltaReader(),
        candidates,
        [corrected],
        newcats,
        correction_folder=folder,
        corrections=changes,
    )
    assert count == 4
    assert len(changes) == 1
    assert changes[0]["key"] == "t10c2:99"
    assert changes[0]["old"]["label"] == "Total"
    assert "Total geral de municípios" in changes[0]["new"]["label"]
    assert_frame_equal(old, pl.read_delta(versions["dim_breakdown"]["uri"], version=0))
    new = pl.read_delta(sources[0]["uri"], version=0)
    assert_frame_equal(
        old.filter(pl.col("breakdown_key") != "t10c2:99").sort("breakdown_key"),
        new.filter(pl.col("breakdown_key") != "t10c2:99").sort("breakdown_key"),
    )
    assert sources[0]["original_uri"] == versions["dim_breakdown"]["uri"]
