"""Testes do contrato de colunas do arquivo plano (seção 8.2)."""

from __future__ import annotations

import pytest

from odb_api.flat_schema import FlatColumn, flat_columns


@pytest.mark.parametrize(
    ("level", "dimensions", "totais", "esperado"),
    [
        ("municipio", (("sexosinesp", "Sexo"),), frozenset({"sexosinesp"}), 23),
        (
            "municipio",
            (("c2", "Sexo"), ("c287", "Idade")),
            frozenset({"c2", "c287"}),
            27,
        ),
        ("uf", (("sexosinesp", "Sexo"),), frozenset({"sexosinesp"}), 22),
        (
            "uf",
            (("c2", "Sexo"), ("c287", "Idade")),
            frozenset({"c2", "c287"}),
            26,
        ),
    ],
)
def test_contagens_da_secao_8_2(
    level: str,
    dimensions: tuple[tuple[str, str], ...],
    totais: frozenset[str],
    esperado: int,
) -> None:
    colunas = flat_columns(
        level=level,
        dimensions=dimensions,
        totais=totais,
        tipo_valor="Int64",
        serie_classification_id=None,
    )
    assert len(colunas) == esperado


def test_ordem_completa_municipal_com_duas_dimensoes() -> None:
    colunas = flat_columns(
        level="municipio",
        dimensions=(("c2", "Sexo"), ("c287", "Idade")),
        totais=frozenset({"c2", "c287"}),
        tipo_valor="Int64",
        serie_classification_id=None,
    )
    assert colunas == (
        FlatColumn("row_id", "UInt32", True),
        FlatColumn("geography_key", "String"),
        FlatColumn("territorio", "String"),
        FlatColumn("uf", "String"),
        FlatColumn("periodo", "String"),
        FlatColumn("Sexo", "String"),
        FlatColumn("Idade", "String"),
        FlatColumn("valor", "Int64"),
        FlatColumn("status", "String"),
        FlatColumn("unidade", "String"),
        FlatColumn("value_exact", "String", True),
        FlatColumn("source_table_id", "String", True),
        FlatColumn("c2_code", "String"),
        FlatColumn("c2_category_key", "String", True),
        FlatColumn("c287_code", "String"),
        FlatColumn("c287_category_key", "String", True),
        FlatColumn("block_id", "String", True),
        FlatColumn("kpi_id", "String", True),
        FlatColumn("indicator_id", "String", True),
        FlatColumn("release_id", "String", True),
        FlatColumn("c2_e_total", "Boolean"),
        FlatColumn("c287_e_total", "Boolean"),
        FlatColumn("periodo_inicio", "Date"),
        FlatColumn("periodo_fim", "Date"),
        FlatColumn("periodo_rotulo", "String"),
        FlatColumn("ano", "Int32"),
        FlatColumn("regiao", "String"),
    )


def test_colunas_de_serie_unificada() -> None:
    colunas = flat_columns(
        level="uf",
        dimensions=(("c2", "Sexo"), ("c81", "Produto")),
        totais=frozenset({"c81"}),
        tipo_valor="Float64",
        serie_classification_id="c81",
    )
    nomes = [c.nome for c in colunas]
    assert "fase" in nomes
    assert nomes.index("fase") == nomes.index("source_table_id") + 1
    assert "c81_nome_original" in nomes
    assert nomes.index("c81_nome_original") == nomes.index("c81_category_key") + 1
    assert "c2_nome_original" not in nomes
    assert FlatColumn("valor", "Float64") in colunas


def test_sem_e_total_quando_nao_ha_total() -> None:
    colunas = flat_columns(
        level="municipio",
        dimensions=(("c2", "Sexo"), ("c287", "Idade")),
        totais=frozenset(),
        tipo_valor="Int64",
        serie_classification_id=None,
    )
    nomes = [c.nome for c in colunas]
    assert not any(nome.endswith("_e_total") for nome in nomes)


def test_sem_detalhamento() -> None:
    colunas = flat_columns(
        level="brasil",
        dimensions=(),
        totais=frozenset(),
        tipo_valor="Float64",
        serie_classification_id=None,
    )
    nomes = [c.nome for c in colunas]
    assert nomes == [
        "row_id",
        "geography_key",
        "territorio",
        "uf",
        "periodo",
        "valor",
        "status",
        "unidade",
        "value_exact",
        "source_table_id",
        "block_id",
        "kpi_id",
        "indicator_id",
        "release_id",
        "periodo_inicio",
        "periodo_fim",
        "periodo_rotulo",
        "ano",
    ]


@pytest.mark.parametrize("level", ["brasil", "regiao", "uf", "mesorregiao"])
def test_regiao_so_no_nivel_municipal(level: str) -> None:
    colunas = flat_columns(
        level=level,
        dimensions=(("sexosinesp", "Sexo"),),
        totais=frozenset({"sexosinesp"}),
        tipo_valor="Int64",
        serie_classification_id=None,
    )
    assert "regiao" not in [c.nome for c in colunas]

    municipal = flat_columns(
        level="municipio",
        dimensions=(("sexosinesp", "Sexo"),),
        totais=frozenset({"sexosinesp"}),
        tipo_valor="Int64",
        serie_classification_id=None,
    )
    assert municipal[-1] == FlatColumn("regiao", "String")
