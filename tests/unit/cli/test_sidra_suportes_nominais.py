"""Suporte oficial A/Z: contrato por variável, namespace e códigos sem significado numérico."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import runpy
import sys
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from odb_api.exports import frame, metadata, render
from odb_api.kpis import Observation
from odb_api.schemas import ExportFormat, Provenance
from odb_processing.categorical import (
    ORIGIN_CAVEAT_PREFIX,
    SIGNIFICANCE_LABELS,
    SIGNIFICANCE_MEANINGS,
    SIGNIFICANCE_POLICY,
    SIGNIFICANCE_SOURCE_POLICY,
    encode_values,
    extend_labels,
)
from odb_processing.values import classify_sidra_values
from odb_semantics.query import meta_from_rows

ROOT = Path(__file__).resolve().parents[3]
CAPTURE = runpy.run_path(str(ROOT / "infrastructure/scripts/carga_sidra_contratos.py"))
JOIN = runpy.run_path(str(ROOT / "infrastructure/scripts/juntar_catalogos_sidra.py"))
LABELS = {"9130": dict(SIGNIFICANCE_LABELS)}
DECLARATIONS = {"9130": {"policy": SIGNIFICANCE_POLICY, "comparison_variable_id": "9402"}}


def descriptor() -> dict[str, Any]:
    """Forma mínima da 6468, com os IDs e o significado literal da nota oficial."""
    name = "Variação em relação ao trimestre anterior - Taxa de desocupação"
    return {
        "Id": 6468,
        "Nome": "Taxa de desocupação",
        "Pesquisa": "PNAD Contínua",
        "Assunto": "Trabalho",
        "TipoPeriodo": "Trimestre",
        "Nota": "Para as variáveis Situação da Variação: 'Z' indica significância estatística "
        "considerando 95% de confiança; 'A' indica ausência de significância estatística "
        "considerando 95% de confiança.",
        "Periodos": [{"Codigo": 202401, "Nome": "1º trimestre 2024"}],
        "NiveisTerritoriais": [{"Id": 1, "Nome": "Brasil", "QuantidadeUnidadesAtivas": 1}],
        "Variaveis": [
            {
                "Id": 9402,
                "Nome": name,
                "Tipo": "Básica",
                "UnidadeMedida": "Ponto percentual",
                "CasasDecimaisArmazenamento": 1,
            },
            {
                "Id": 9130,
                "Nome": "Situação da " + name,
                "Tipo": "Básica",
                "UnidadeMedida": "Nenhuma",
                "CasasDecimaisArmazenamento": 0,
                "PermiteSomaPeriodos": False,
                "PermiteSomaUnidadesTerritoriais": False,
            },
        ],
        "Classificacoes": [
            {
                "Id": 2,
                "Nome": "Sexo",
                "Categorias": [{"Id": 0, "Nome": "Total"}, {"Id": 5, "Nome": "Mulheres"}],
            }
        ],
    }


def origins(desc: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    return CAPTURE["nominal_origin_contracts"](desc or descriptor(), DECLARATIONS, "a" * 64, LABELS)  # type: ignore[no-any-return]


def test_codigo_de_suporte_preserva_raw_estados_e_variavel_numerica() -> None:
    source = pl.DataFrame(
        {"variable_id": ["9130"] * 5 + ["9402"], "value_raw": ["A", "Z", "X", "...", "..", "-0.5"]}
    )
    source = source.with_columns(*classify_sidra_values())
    result = encode_values(source, LABELS, origin_contracts=origins())
    assert result["value_raw"].to_list() == source["value_raw"].to_list()
    assert result["value"].to_list() == [Decimal(2), Decimal(3), None, None, None, Decimal("-.5")]
    assert result["value_status"].to_list() == [
        "valid",
        "valid",
        "suppressed",
        "not_available",
        "not_applicable",
        "valid",
    ]
    assert extend_labels(["Z"], SIGNIFICANCE_LABELS, origin_contract=origins()["9130"]) == (
        SIGNIFICANCE_LABELS
    )
    with pytest.raises(ValueError, match="Rótulo"):
        encode_values(source, LABELS)
    changed = source.with_columns(
        pl.when(pl.col("value_raw") == "A")
        .then(pl.lit("B"))
        .otherwise(pl.col("value_raw"))
        .alias("value_raw")
    )
    with pytest.raises(ValueError, match="fora do dicionário"):
        encode_values(changed, LABELS, origin_contracts=origins())


@pytest.mark.parametrize(
    "defect",
    [
        "nota",
        "unidade",
        "tipo",
        "soma",
        "periodos",
        "flag_ausente",
        "comparacao",
        "comparacao_textual",
        "variavel",
    ],
)
def test_significado_e_vinculo_precisam_estar_na_fonte(defect: str) -> None:
    desc = descriptor()
    variable = desc["Variaveis"][1]
    if defect == "nota":
        desc["Nota"] = "A e Z são faixas de precisão."
    elif defect == "unidade":
        variable["UnidadeMedida"] = "%"
    elif defect == "tipo":
        variable["Tipo"] = "Derivada"
    elif defect == "soma":
        variable["PermiteSomaUnidadesTerritoriais"] = True
    elif defect == "periodos":
        variable["PermiteSomaPeriodos"] = True
    elif defect == "flag_ausente":
        variable.pop("PermiteSomaPeriodos")
    elif defect == "comparacao":
        desc["Variaveis"][0]["Nome"] = "Outra medida"
    elif defect == "comparacao_textual":
        desc["Variaveis"][0]["UnidadeMedida"] = "Nenhuma"
    else:
        variable["Id"] = 9999
    with pytest.raises(ValueError, match=r"Nota oficial|Variáveis"):
        origins(desc)


@pytest.mark.parametrize("defect", ["hash", "significado", "codigo", "extra", "outra_variavel"])
def test_contrato_nao_libera_letras_genericas_ou_marcadores(defect: str) -> None:
    contract = origins()["9130"]
    labels = dict(SIGNIFICANCE_LABELS)
    if defect == "hash":
        contract["notes_sha256"] = "sem-prova"
    elif defect == "significado":
        contract["meanings"]["A"] = "Valor ausente"
    elif defect == "codigo":
        labels = {"A": 0, "Z": 1}
    elif defect == "extra":
        labels["X"] = 4
    else:
        contract["variable_id"] = "9402"
    source = pl.DataFrame({"variable_id": ["9130"], "value_raw": ["A"]})
    source = source.with_columns(*classify_sidra_values())
    with pytest.raises(ValueError, match=r"Contrato nominal|Significância oficial"):
        encode_values(source, {"9130": labels}, origin_contracts={"9130": contract})
    assert SIGNIFICANCE_MEANINGS["A"].startswith("Ausência de significância")


def test_namespace_nominal_conserva_fato_numerico_e_classificacao() -> None:
    desc = descriptor()
    original = copy.deepcopy(desc)
    numeric = CAPTURE["native_catalog"](CAPTURE["select_basic_variables"](desc, ["9402"]))
    nominal = CAPTURE["native_catalog"](
        CAPTURE["select_basic_variables"](desc, ["9130"]), nominal_only=True
    )
    nominal = CAPTURE["categorical_catalog"](nominal, LABELS, origin_contracts=origins())
    again = CAPTURE["categorical_catalog"](nominal, LABELS, origin_contracts=origins())
    assert nominal.model_dump(mode="json") == again.model_dump(mode="json")
    CAPTURE["check_pinned_catalog"](nominal, again)
    old_namespace = CAPTURE["categorical_catalog"](
        CAPTURE["native_catalog"](CAPTURE["select_basic_variables"](desc, ["9130"])),
        LABELS,
        origin_contracts=origins(),
    )
    with pytest.raises(ValueError, match="Contrato fixado"):
        CAPTURE["check_pinned_catalog"](old_namespace, nominal)
    merged = JOIN["merge_semantics"](
        numeric.model_dump(mode="json"), nominal.model_dump(mode="json")
    )
    assert desc == original
    assert [f["id"] for f in merged["facts"]] == ["fact_onda_t6468", "fact_onda_t6468_nominais"]
    assert merged["facts"][0] == numeric.model_dump(mode="json")["facts"][0]
    assert merged["classifications"][0]["datasets"] == [
        "ibge-onda-t6468",
        "ibge-onda-t6468-nominais",
    ]
    indicator = nominal.indicators[0]
    assert indicator.id == "sidra_t6468_v9130"
    assert indicator.dataset == "ibge-onda-t6468-nominais"
    assert indicator.additivity == "non_additive"
    assert indicator.time_aggregation is None
    assert indicator.derived_levels == ()
    assert any(n.startswith(ORIGIN_CAVEAT_PREFIX) for n in indicator.caveats)
    with pytest.raises(ValueError, match="contratos separados"):
        CAPTURE["native_catalog"](desc, nominal_only=True, percentages_only=True)


@pytest.fixture(params=[SIGNIFICANCE_POLICY, SIGNIFICANCE_SOURCE_POLICY])
def coded(
    tmp_path: Path, request: pytest.FixtureRequest
) -> tuple[pl.DataFrame, dict[str, Any], dict[str, Any]]:
    """Bronze, Silver e Gold reais em diretório isolado, sem rede."""
    desc = descriptor()
    selected = CAPTURE["select_basic_variables"](desc, ["9130"])
    catalog = CAPTURE["native_catalog"](selected, nominal_only=True)
    body = [
        {
            "NC": "Nível Territorial (Código)",
            "NN": "Nível Territorial",
            "MC": "Unidade de Medida (Código)",
            "MN": "Unidade de Medida",
            "V": "Valor",
            "D1C": "Brasil (Código)",
            "D1N": "Brasil",
            "D2C": "Variável (Código)",
            "D2N": "Variável",
            "D3C": "Trimestre (Código)",
            "D3N": "Trimestre",
            "D4C": "Sexo (Código)",
            "D4N": "Sexo",
        },
        *[
            {
                "NC": "1",
                "NN": "Brasil",
                "MC": "0",
                "MN": "Nenhuma",
                "V": value,
                "D1C": "1",
                "D1N": "Brasil",
                "D2C": "9130",
                "D2N": desc["Variaveis"][1]["Nome"],
                "D3C": "202401",
                "D3N": "1º trimestre 2024",
                "D4C": cat,
                "D4N": cat,
            }
            for cat, value in [("0", "A"), ("5", "Z")]
        ],
    ]
    raw = json.dumps(body).encode()
    source = tmp_path / "values.json"
    source.write_bytes(raw)
    contract = (
        origins()
        if request.param == SIGNIFICANCE_POLICY
        else CAPTURE["nominal_origin_contracts"](
            desc, {"9130": {"policy": SIGNIFICANCE_SOURCE_POLICY}}, "a" * 64, LABELS
        )
    )
    if request.param == SIGNIFICANCE_SOURCE_POLICY:
        assert contract["9130"]["comparison_variable_id"] is None
        assert contract["9130"]["comparison_variable_name"] is None
        assert contract["9130"]["comparison_unit"] is None
    CAPTURE["materialize"](
        desc,
        catalog,
        [
            {
                "raw_path": str(source),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "url": "https://apisidra.ibge.gov.br/values/t/6468/n1/all/v/9130/p/202401/c2/0,5",
                "retrieved_at": "2026-12-11T00:00:00+00:00",
            }
        ],
        tmp_path / "candidate",
        categorical_values=LABELS,
        origin_contracts=contract,
    )
    assert source.read_bytes() == raw
    gold = pl.read_delta(tmp_path / "candidate/lakehouse/gold/indicator_observation")
    ind = pl.read_delta(tmp_path / "candidate/lakehouse/gold/dim_indicator").to_dicts()[0]
    assert set(gold["value_raw"]) == {"A", "Z"}
    assert set(gold["value"]) == {Decimal(2), Decimal(3)}
    assert set(gold["value_status"]) == {"valid"}
    assert set(gold["dataset_id"]) == {"ibge-onda-t6468-nominais"}
    meta = meta_from_rows([ind])[ind["indicator_id"]]
    assert meta.native_breakdown_prefix == "t6468c"
    assert meta.additivity == "non_additive"
    dictionary = json.loads((tmp_path / "candidate/categorical-values.json").read_text())
    assert dictionary["origin_contracts"] == contract
    return gold, ind, contract["9130"]


@pytest.mark.parametrize("fmt", ["csv", "json", "parquet", "xlsx"])
def test_suporte_mantem_dicionario_origem_e_codigo_nos_quatro_formatos(
    coded: tuple[pl.DataFrame, dict[str, Any], dict[str, Any]], fmt: ExportFormat
) -> None:
    gold, ind, contract = coded
    data = frame(
        [
            Observation(
                "brasil:1", "Brasil", gold["period"][0], ("t6468c2:0",), Decimal(2), "valid"
            ),
            Observation(
                "brasil:1", "Brasil", gold["period"][0], ("t6468c2:5",), Decimal(3), "valid"
            ),
        ],
        dims=["t6468c2"],
        labels={"t6468c2": "Sexo"},
        category_names={"t6468c2:0": "Total", "t6468c2:5": "Mulheres"},
        ufs={},
        unit="Nenhuma",
    )
    meta = metadata(
        kpi={"kpi_id": ind["indicator_id"], "label": ind["name"]},
        indicator=ind,
        dataset={"source_id": "ibge"},
        filters={},
        provenance=Provenance(release_id="teste", tables=[]),
        rows=2,
        columns=data.schema,
    )
    content = render(data, meta, fmt)
    if fmt == "json":
        exported = json.loads(content)
        result = pl.DataFrame(exported["rows"])
        meta = exported["metadata"]
    elif fmt == "csv":
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            result = pl.read_csv(io.BytesIO(archive.read("dados.csv")), infer_schema=False)
            meta = json.loads(archive.read("metadados.json"))
    elif fmt == "parquet":
        result = pl.read_parquet(io.BytesIO(content))
        meta = json.loads(pl.read_parquet_metadata(io.BytesIO(content))["odb_metadata"])
    else:
        result = pl.read_excel(io.BytesIO(content), sheet_name="dados", infer_schema_length=None)
        rows = pl.read_excel(io.BytesIO(content), sheet_name="metadados", infer_schema_length=None)
        encoded = "".join(rows.filter(pl.col("campo") == "codificacao").sort("parte")["valor"])
        meta = {"codificacao": json.loads(encoded)}
    assert [str(v) for v in result["value_exact"]] == ["2", "3"]
    assert meta["codificacao"]["labels"] == SIGNIFICANCE_LABELS
    assert meta["codificacao"]["origin_contract"] == contract
    assert meta["codificacao"]["ordered"] is False
    assert meta["codificacao"]["aggregatable"] is False


def test_exportacao_recusa_contrato_atribuido_a_outra_variavel(
    coded: tuple[pl.DataFrame, dict[str, Any], dict[str, Any]],
) -> None:
    _, ind, _ = coded
    ind["source_variable_id"] = "9402"
    with pytest.raises(ValueError, match="outro indicador"):
        metadata(
            kpi={},
            indicator=ind,
            dataset=None,
            filters={},
            provenance=Provenance(release_id="teste", tables=[]),
            rows=0,
        )


@pytest.mark.parametrize("invalid", ["sem_selecao", "numerica_junto", "flag_textual"])
def test_planejamento_nominal_exige_selecao_completa_e_explicita(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, invalid: str
) -> None:
    desc = descriptor()
    raw = json.dumps(desc).encode()
    sha = hashlib.sha256(raw).hexdigest()
    (tmp_path / "descriptor.json").write_bytes(raw)
    folder = tmp_path / "data/logs/dimensionamento-sidra-20261202"
    folder.mkdir(parents=True)
    (folder / "indice-entradas-dimensionamento.json").write_text(
        json.dumps({"descriptor.json": {"sha256": sha, "bytes": len(raw)}})
    )
    config = tmp_path / "configs/catalog"
    config.mkdir(parents=True)
    (config / "tabelas-substituidas.toml").write_text('config_version="1.0.0"\n')
    snapshot = tmp_path / "docs/data_catalog/execucao-integral-sidra-2026-12-02"
    snapshot.mkdir(parents=True)
    (snapshot / "registro-tabelas.csv").write_text("tabela,sha256_descritor\n6468," + sha + "\n")
    contract = {
        "descriptor_sha256": sha,
        "notes_sha256": CAPTURE["fingerprint"](CAPTURE["official_notes"](desc)),
        "basic_variables": ["9130"],
        "nominal_only": True,
        "categorical_values": LABELS,
        "categorical_origin_policies": DECLARATIONS,
    }
    if invalid == "sem_selecao":
        contract.pop("basic_variables")
    elif invalid == "numerica_junto":
        contract["basic_variables"] = ["9130", "9402"]
    else:
        contract["nominal_only"] = "true"
    path = tmp_path / "review.json"
    path.write_text(json.dumps({"6468": contract}))
    out = tmp_path / "out"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "carga",
            "--root",
            str(tmp_path),
            "--out",
            str(out),
            "--reviewed-notes",
            str(path),
            "--tables",
            "6468",
        ],
    )
    CAPTURE["main"]()
    queue = json.loads((out / "queue.json").read_text())["6468"]
    assert queue["state"] == "impedido_contrato_ou_orcamento"
    assert "Suplemento nominal" in queue["reason"]


def test_contrato_da_variavel_nominal_nao_inventa_vinculo_quantitativo() -> None:
    desc = descriptor()
    desc["Variaveis"] = [desc["Variaveis"][1]]
    declaration = {"9130": {"policy": SIGNIFICANCE_SOURCE_POLICY}}
    contract = CAPTURE["nominal_origin_contracts"](desc, declaration, "a" * 64, LABELS)
    source = pl.DataFrame({"variable_id": ["9130"], "value_raw": ["Z"]}).with_columns(
        *classify_sidra_values()
    )
    result = encode_values(source, LABELS, origin_contracts=contract)
    assert result["value"].to_list() == [Decimal(3)]
    assert contract["9130"]["comparison_variable_id"] is None
    with pytest.raises(ValueError, match="origem não reconhecido"):
        CAPTURE["nominal_origin_contracts"](
            desc,
            {"9130": {"policy": SIGNIFICANCE_SOURCE_POLICY, "comparison_variable_id": "9402"}},
            "a" * 64,
            LABELS,
        )
    for key, value in [
        ("comparison_variable_id", "9402"),
        ("comparison_variable_name", "Comparação não comprovada"),
        ("comparison_unit", "Pessoas"),
    ]:
        invalid = copy.deepcopy(contract)
        invalid["9130"][key] = value
        with pytest.raises(ValueError, match="comparação não determinada"):
            encode_values(source, LABELS, origin_contracts=invalid)
    desc["Nota"] = "A e Z: significado não documentado"
    with pytest.raises(ValueError, match="Nota oficial"):
        CAPTURE["nominal_origin_contracts"](desc, declaration, "a" * 64, LABELS)


def test_zero_absoluto_literal_permanece_especial_sem_virar_categoria() -> None:
    source = pl.DataFrame({"variable_id": ["9130", "9130"], "value_raw": ["-", "A"]})
    source = source.with_columns(*classify_sidra_values())
    result = encode_values(source, LABELS, origin_contracts=origins())
    assert result["value_raw"].to_list() == ["-", "A"]
    assert result["value"].to_list() == [Decimal(0), Decimal(2)]
    assert result["value_status"].to_list() == ["true_zero", "valid"]
    assert LABELS["9130"] == {"A": 2, "Z": 3}
    for wrong in [
        source.with_columns(pl.lit("valid").alias("value_status")),
        source.with_columns(pl.lit(1).cast(pl.Decimal(38, 13)).alias("value")),
        source.with_columns(pl.lit("0").alias("value_raw")),
    ]:
        with pytest.raises(ValueError, match="fora do dicionário"):
            encode_values(wrong, LABELS, origin_contracts=origins())
