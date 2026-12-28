"""Provas de origem, arredondamento e cruzamentos do Sinesp aprovado em 17/12."""

from __future__ import annotations

import hashlib
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

import polars as pl
import pytest

from odb_common.storage import LakehouseLayout
from odb_ingestion import load_sources
from odb_lakehouse import DeltaReader, DeltaWriter, InProcessLock
from odb_processing.contracts import SINESP_SOURCE
from odb_processing.parsers import Lineage, ParseError
from odb_processing.silver import SilverBuilder, SilverInput, SilverRun
from odb_processing.sinesp import COLUMNS, sinesp_observations
from odb_processing.sinesp_source import COLUMNS as SOURCE_COLUMNS
from odb_processing.sinesp_source import numeric_cell, source_batches
from tests.ingestion_support import TEST_SOURCES, InMemoryRegistry
from tests.silver_support import InMemorySilverRegistry
from tests.unit.processing.test_sinesp import LINEAGE, MUNICIPALITIES, RAW, UF_CODES


def _workbook(path: Path, rows: list[dict[str, str]], *, formula: bool = False) -> Lineage:
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    header = "".join(
        f'<c r="{chr(65 + i)}1" t="inlineStr"><is><t>{c}</t></is></c>'
        for i, c in enumerate(SOURCE_COLUMNS)
    )
    data = []
    for number, row in enumerate(rows, 2):
        cells = []
        for i, column in enumerate(SOURCE_COLUMNS):
            if column not in row:
                continue
            coord = f"{chr(65 + i)}{number}"
            if column in (
                "uf",
                "municipio",
                "evento",
                "agente",
                "arma",
                "faixa_etaria",
                "abrangencia",
            ):
                cell = f'<c r="{coord}" t="inlineStr"><is><t>{escape(row[column])}</t></is></c>'
            else:
                calc = "<f>1+1</f>" if formula and column == "total_vitima" else ""
                cell = f'<c r="{coord}" t="n">{calc}<v>{row[column]}</v></c>'
            cells.append(cell)
        data.append(f'<row r="{number}">{"".join(cells)}</row>')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "xl/workbook.xml",
            f"<workbook {ns} "
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="2023" r:id="rId1"/></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships><Relationship Id="rId1" '
            'Target="worksheets/sheet1.xml"/></Relationships>',
        )
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            f'<worksheet {ns}><sheetData><row r="1">{header}</row>'
            f"{''.join(data)}</sheetData></worksheet>",
        )
    now = datetime.now(UTC)
    return Lineage(
        "artefato",
        hashlib.sha256(path.read_bytes()).hexdigest(),
        "https://fonte.example/base.xlsx",
        now,
        "ingestao",
        "execucao",
        now,
    )


def _victim(**changes: str) -> dict[str, str]:
    return {
        "uf": "AC",
        "municipio": "RIO BRANCO",
        "evento": "Morte de Agente do Estado",
        "data_referencia": "44927",
        "agente": "Polícia Militar",
        "abrangencia": "Estadual",
        "feminino": "1",
        "masculino": "2",
        "nao_informado": "0",
        "total_vitima": "3",
    } | changes


def test_fonte_preserva_linha_literais_vazios_e_arredonda_sem_float(tmp_path: Path) -> None:
    path = tmp_path / "base.xlsx"
    line = _workbook(
        path,
        [
            _victim(),
            {
                "uf": "AC",
                "evento": "Apreensão de Cocaína",
                "data_referencia": "44927",
                "total_peso": "9.657999999999999",
                "abrangencia": "Estadual",
            },
        ],
    )
    batches = list(source_batches(path, year="2023", lineage=line, batch_size=1))
    assert len(batches) == 2
    out = pl.concat(batches)
    assert out.schema == SINESP_SOURCE.frame_schema()
    assert out["source_row"].to_list() == [2, 3]
    assert out["total_peso_raw"].to_list() == [None, "9.657999999999999"]
    assert out["total_peso"][1] == Decimal("9.6580000000000")
    assert out["rounded_fields"].to_list() == [[], ["total_peso"]]
    assert out["municipio"][1] is None
    assert out["feminino_raw"][1] is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1.12345678901235", "1.1234567890124"),
        ("1.12345678901245", "1.1234567890124"),
        ("0.00000000000005", "0"),
        ("0.00000000000015", "0.0000000000002"),
        ("73.76000000000001", "73.76"),
    ],
)
def test_arredondamento_peso_13_casas_empate_para_par(raw: str, expected: str) -> None:
    assert numeric_cell(raw, weight=True) == Decimal(expected)


@pytest.mark.parametrize("raw", ["NaN", "Infinity", "-1", "1e25", "1,5"])
def test_valor_invalido_nao_vira_zero(raw: str) -> None:
    with pytest.raises(ParseError):
        numeric_cell(raw, weight=True)
    assert numeric_cell(None) is None


def test_contagem_fracionaria_e_formula_sao_recusadas(tmp_path: Path) -> None:
    with pytest.raises(ParseError):
        numeric_cell("1.5")
    path = tmp_path / "formula.xlsx"
    lineage = _workbook(path, [_victim()], formula=True)
    with pytest.raises(ParseError, match="fórmula"):
        list(source_batches(path, year="2023", lineage=lineage))


def test_fonte_recusa_sha_ano_e_identidade_de_vitimas_divergentes(tmp_path: Path) -> None:
    path = tmp_path / "base.xlsx"
    lineage = _workbook(path, [_victim(total_vitima="4")])
    with pytest.raises(ParseError, match="sexos divergem"):
        list(source_batches(path, year="2023", lineage=lineage))
    with pytest.raises(ParseError, match="data mensal"):
        list(source_batches(path, year="2022", lineage=lineage))
    path.write_bytes(path.read_bytes() + b"alterado")
    with pytest.raises(ParseError, match="SHA-256"):
        list(source_batches(path, year="2023", lineage=lineage))


def test_detalhe_conjunto_nao_cruza_marginais_nem_duplica_total(tmp_path: Path) -> None:
    path = tmp_path / "base.xlsx"
    lineage = _workbook(
        path,
        [
            _victim(),
            _victim(
                agente="PF",
                abrangencia="Polícia Federal",
                feminino="0",
                masculino="5",
                total_vitima="5",
            ),
        ],
    )
    raw = pl.DataFrame(
        [
            _victim(),
            _victim(
                agente="PF",
                abrangencia="Polícia Federal",
                feminino="0",
                masculino="5",
                total_vitima="5",
            ),
        ]
    )
    raw = raw.with_columns(
        pl.lit(None, dtype=pl.String).alias("arma"),
        pl.lit(None, dtype=pl.String).alias("faixa_etaria"),
        pl.lit(None, dtype=pl.String).alias("total_peso"),
        pl.lit(None, dtype=pl.Int64).alias("total"),
        pl.date(2023, 1, 1).alias("data_referencia"),
    ).cast(pl.Schema(COLUMNS))
    out, _ = sinesp_observations(
        raw,
        year="2023",
        uf_codes={"AC": "12"},
        municipalities={("AC", "RIO BRANCO"): "1200401"},
        table_id="SINESP-VDE-2023",
        lineage=lineage,
        joint=True,
    )
    uf = out.filter(pl.col("territorial_level") == "3")
    cells = {r["classification_key"]: r["value"] for r in uf.iter_rows(named=True)}
    assert cells["Abrangência=T;Agente=T;Sexo=T"] == 8
    assert cells["Abrangência=estadual;Agente=policia-militar;Sexo=feminino"] == 1
    assert cells["Abrangência=policia-federal;Agente=pf;Sexo=masculino"] == 5
    assert "Abrangência=estadual;Agente=pf;Sexo=masculino" not in cells
    assert uf.select(pl.struct("classification_key").n_unique()).item() == uf.height


def test_total_preenchido_nao_imputa_sexo_ausente(tmp_path: Path) -> None:
    path = tmp_path / "base.xlsx"
    row = _victim()
    del row["masculino"]
    lineage = _workbook(path, [row])
    out = pl.concat(source_batches(path, year="2023", lineage=lineage))
    assert out["total_vitima"][0] == 3
    assert out["masculino"][0] is None


def test_pipeline_grava_origem_delta_e_vincula_pesos_sem_perder_literal(tmp_path: Path) -> None:
    path = tmp_path / "base.xlsx"
    lineage = _workbook(
        path,
        [
            {
                "uf": "AC",
                "evento": "Apreensão de Cocaína",
                "data_referencia": "44927",
                "total_peso": "73.76000000000001",
                "abrangencia": "Estadual",
            }
        ],
    )
    layout = LakehouseLayout((tmp_path / "lake").as_uri())
    builder = SilverBuilder(
        load_sources(TEST_SOURCES),
        layout,
        DeltaWriter(layout, InProcessLock()),
        InMemorySilverRegistry(InMemoryRegistry()),
    )
    item = SilverInput(
        "arquivo",
        lineage.bronze_artifact_id,
        lineage.ingestion_id,
        path.as_uri(),
        lineage.bronze_checksum_sha256,
        lineage.source_url,
        lineage.retrieved_at,
        "2023",
    )
    run = SilverRun("run-teste", "sinesp-2023", "", "sidra_observation", "2.0.0", "teste")
    raw, info = builder._sinesp_canonical(item, "2023", run, lineage.processed_at)
    assert info["rows"] == 1
    assert info["rounded_weights"] == 1
    source = DeltaReader().scan(str(info["uri"]), int(str(info["delta_version"]))).collect()
    assert source["total_peso_raw"][0] == "73.76000000000001"
    assert source["total_peso"][0] == Decimal("73.76")
    assert raw["total_peso"][0] == "73.76000000000001"


def test_peso_positivo_arredondado_a_zero_preserva_estado(tmp_path: Path) -> None:
    path = tmp_path / "base.xlsx"
    lineage = _workbook(path, [_victim()])
    row: dict[str, object] = dict.fromkeys(COLUMNS)
    row.update(
        uf="AC",
        municipio="NÃO INFORMADO",
        evento="Apreensão de Cocaína",
        data_referencia=date(2023, 1, 1),
        total_peso="0.00000000000005",
        abrangencia="Estadual",
    )
    raw = pl.DataFrame([row], schema=COLUMNS)
    out, _ = sinesp_observations(
        raw,
        year="2023",
        uf_codes={"AC": "12"},
        municipalities={},
        table_id="SINESP-VDE-2023",
        lineage=lineage,
        joint=True,
    )
    assert set(out["value_status"]) == {"rounded_zero"}
    assert set(out["value"]) == {Decimal(0)}


def test_detalhe_federal_vazio_e_nao_aplicavel_sem_alterar_total_legado() -> None:
    out, _ = sinesp_observations(
        RAW,
        year="2023",
        uf_codes=UF_CODES,
        municipalities=MUNICIPALITIES,
        table_id="SINESP-VDE-2023",
        lineage=LINEAGE,
        joint=True,
    )
    cells = out.filter(
        (pl.col("territorial_level") == "3")
        & (pl.col("territory_id") == "35")
        & (pl.col("variable_id") == "roubo-de-veiculo")
    )
    total = cells.filter(pl.col("classification_key") == "Abrangência=T").row(0, named=True)
    federal = cells.filter(pl.col("classification_key") == "Abrangência=policia-federal").row(
        0, named=True
    )
    assert total["value"] == 10
    assert federal["value"] is None
    assert federal["value_status"] == "not_applicable"


def test_uf_so_com_federal_vazio_conserva_detalhe_sem_criar_total() -> None:
    row: dict[str, object] = dict.fromkeys(COLUMNS)
    row.update(
        uf="ES",
        municipio="NÃO INFORMADO",
        evento="Roubo de veículo",
        data_referencia=date(2023, 1, 1),
        abrangencia="Polícia Federal",
    )
    raw = pl.concat([RAW, pl.DataFrame([row], schema=COLUMNS)])
    out, _ = sinesp_observations(
        raw,
        year="2023",
        uf_codes={**UF_CODES, "ES": "32"},
        municipalities=MUNICIPALITIES,
        table_id="SINESP-VDE-2023",
        lineage=LINEAGE,
        joint=True,
    )
    cells = out.filter(
        (pl.col("territorial_level") == "3")
        & (pl.col("territory_id") == "32")
        & (pl.col("variable_id") == "roubo-de-veiculo")
    )
    assert cells["classification_key"].to_list() == ["Abrangência=policia-federal"]
    assert cells["value_status"].to_list() == ["not_applicable"]
    total = out.filter(
        (pl.col("territorial_level") == "1")
        & (pl.col("variable_id") == "roubo-de-veiculo")
        & (pl.col("classification_key") == "Abrangência=T")
    )
    assert total["value"].to_list() == [Decimal(10)]


def test_linha_sem_vitimas_nao_invalida_sexo_de_outras_linhas(tmp_path: Path) -> None:
    path = tmp_path / "zero.xlsx"
    lineage = _workbook(
        path,
        [
            _victim(),
            {
                k: v
                for k, v in _victim(municipio="NÃO INFORMADO", total_vitima="0").items()
                if k not in {"feminino", "masculino", "nao_informado"}
            },
        ],
    )
    source = pl.concat(source_batches(path, year="2023", lineage=lineage))
    assert source["masculino"].null_count() == 1
    raw = source.select([pl.col(c).cast(dtype) for c, dtype in COLUMNS.items()])
    out, _ = sinesp_observations(
        raw,
        year="2023",
        uf_codes={"AC": "12"},
        municipalities={("AC", "RIO BRANCO"): "1200401"},
        table_id="SINESP-VDE-2023",
        lineage=lineage,
        joint=True,
    )
    uf = out.filter(pl.col("territorial_level") == "3")
    male = uf.filter(pl.col("classification_key") == "Abrangência=T;Agente=T;Sexo=masculino")
    assert male["value"][0] == 2
    assert source["masculino"].null_count() == 1
