"""Poda de namespaces nativos mantém células e deixa catálogos curados no fluxo anterior."""

from dataclasses import replace

import duckdb
import pytest

from odb_semantics import IndicatorMeta, IndicatorQuery, meta_from_rows, plan_query


@pytest.fixture
def linha_nativa() -> dict[str, object]:
    return {
        "indicator_id": "sidra_t10_v1",
        "name": "Pessoas",
        "unit": "Pessoas",
        "additivity": "additive",
        "concept": "people",
        "available_levels": ["brasil"],
        "periods": ["2025"],
        "classification_ids": ["t10c1"],
        "caveats": [],
        "incompatible_with": [],
        "source_table_id": "10",
        "dataset_id": "ibge-onda-t10",
        "fact_table": "fact_onda_t10",
    }


def test_namespace_poda_apenas_metadados_da_fabrica_nativa(linha_nativa: dict[str, object]) -> None:
    row = linha_nativa
    assert meta_from_rows([row])["sidra_t10_v1"].native_breakdown_prefix == "t10c"
    percentual = {
        **row,
        "dataset_id": "ibge-onda-t10-percentuais",
        "fact_table": "fact_onda_t10_percentuais",
    }
    assert meta_from_rows([percentual])["sidra_t10_v1"].native_breakdown_prefix == "t10c"
    trocado = {**percentual, "fact_table": "fact_onda_t11_percentuais"}
    assert meta_from_rows([trocado])["sidra_t10_v1"].native_breakdown_prefix is None
    for key, value in [
        ("dataset_id", "curated"),
        ("fact_table", "fact_curated"),
        ("classification_ids", ["c1"]),
        ("indicator_id", "population"),
    ]:
        altered = {**row, key: value}
        assert next(iter(meta_from_rows([altered]).values())).native_breakdown_prefix is None


@pytest.mark.parametrize(
    ("sufixo_dataset", "sufixo_fato"),
    [("", ""), ("-percentuais", "_percentuais"), ("-nominais", "_nominais")],
)
def test_poda_kpi_com_medida(
    linha_nativa: dict[str, object], sufixo_dataset: str, sufixo_fato: str
) -> None:
    ident = "sidra_t10_v1_m23"
    metas = meta_from_rows(
        [
            {
                **linha_nativa,
                "indicator_id": ident,
                "dataset_id": f"ibge-onda-t10{sufixo_dataset}",
                "fact_table": f"fact_onda_t10{sufixo_fato}",
                "classification_ids": ["t10c1", "t10c2"],
            }
        ]
    )
    assert metas[ident].native_breakdown_prefix == "t10c"
    plan = plan_query(IndicatorQuery((ident,), "brasil"), metas)
    assert "WHERE breakdown_key = 'none' UNION ALL" in plan.sql_template
    assert plan.params["native_breakdown_low_0"] == "t10c"
    assert plan.params["native_breakdown_high_0"] == "t10d"


@pytest.mark.parametrize(
    ("sufixo", "classificacoes"),
    [
        ("_m23", ["t10c1", "t11c2"]),
        ("_m", ["t10c1"]),
        ("_mx1", ["t10c1"]),
        ("_m1_m2", ["t10c1"]),
    ],
)
def test_recusa_poda_com_medida_fora_do_contrato(
    linha_nativa: dict[str, object], sufixo: str, classificacoes: list[str]
) -> None:
    ident = f"sidra_t10_v1{sufixo}"
    row = {**linha_nativa, "indicator_id": ident, "classification_ids": classificacoes}
    assert meta_from_rows([row])[ident].native_breakdown_prefix is None


@pytest.mark.parametrize("ident", ["sidra_t10_v1", "sidra_t10_v1_m23"])
def test_poda_e_consulta_anterior_retornam_todas_colunas_iguais_incluindo_none(ident: str) -> None:
    connection = duckdb.connect()
    try:
        connection.execute(
            "CREATE TABLE obs(indicator_id VARCHAR,geography_key VARCHAR,level_id "
            "VARCHAR,period VARCHAR,breakdown_key VARCHAR,value "
            "DECIMAL(38,6),value_status VARCHAR,unit VARCHAR,source_table_id VARCHAR)"
        )
        connection.execute(
            "INSERT INTO obs VALUES (?, 'brasil:1','brasil','2025','t10c1:0',"
            "100,'observed','Pessoas','10'),(?, 'brasil:1','brasil','2025',"
            "'t10c1:1',0,'zero','Pessoas','10'),(?, 'brasil:1','brasil','2025',"
            "'none',NULL,'suppressed','Pessoas','10')",
            [ident, ident, ident],
        )
        connection.execute("CREATE TABLE geo(geography_key VARCHAR,name VARCHAR)")
        connection.execute("INSERT INTO geo VALUES ('brasil:1','Brasil')")
        connection.execute(
            "CREATE TABLE brk(breakdown_key VARCHAR,label "
            "VARCHAR,non_total_classifications VARCHAR[],category_keys VARCHAR[])"
        )
        connection.execute(
            "INSERT INTO brk VALUES ('none','Sem desagregação',[],[]),('t10c1:0','Total',"
            "[],['t10c1:0']),('t10c1:1','Grupo',['t10c1'],['t10c1:1']),('t100c1:1','Outra"
            " tabela',['t100c1'],['t100c1:1'])"
        )
        native = IndicatorMeta(
            ident,
            "Pessoas",
            "Pessoas",
            "additive",
            "people",
            ("brasil",),
            ("2025",),
            ("t10c1",),
            native_breakdown_prefix="t10c",
        )
        query = IndicatorQuery((ident,), "brasil", breakdown={"t10c1": None})
        results = []
        for meta in [replace(native, native_breakdown_prefix=None), native]:
            plan = plan_query(query, {ident: meta})
            sql = plan.sql_template
            for alias in plan.aliases:
                sql = sql.replace("{{" + alias + "}}", alias)
            results.append(connection.execute(sql, plan.params).fetchall())
        assert results[0] == results[1]
        assert len(results[1]) == 3
        assert not any(
            "native_breakdown" in key
            for key in plan_query(
                query, {ident: replace(native, native_breakdown_prefix=None)}
            ).params
        )
    finally:
        connection.close()


def test_kpi_curado_nao_le_o_espaco_de_recortes_nativos() -> None:
    """Sem classificação "t<dígito>", o dim_breakdown é lido fora do espaço nativo."""
    connection = duckdb.connect()
    try:
        connection.execute(
            "CREATE TABLE obs(indicator_id VARCHAR,geography_key VARCHAR,level_id VARCHAR,"
            "period VARCHAR,breakdown_key VARCHAR,value DOUBLE,value_status VARCHAR,"
            "unit VARCHAR,source_table_id VARCHAR)"
        )
        connection.execute(
            "INSERT INTO obs VALUES ('pop','brasil:1','brasil','2022','none',10,'valid','P','1'),"
            "('pop','brasil:1','brasil','2022','c2:4',6,'valid','P','1'),"
            "('nat','brasil:1','brasil','2022','t9c2:4',6,'valid','P','9')"
        )
        connection.execute("CREATE TABLE geo(geography_key VARCHAR,name VARCHAR)")
        connection.execute("INSERT INTO geo VALUES ('brasil:1','Brasil')")
        connection.execute(
            "CREATE TABLE brk(breakdown_key VARCHAR,label VARCHAR,"
            "non_total_classifications VARCHAR[],category_keys VARCHAR[])"
        )
        connection.execute(
            "INSERT INTO brk VALUES ('none','Sem desagregação',[],[]),"
            "('c2:4','Homens',['c2'],['c2:4']),('t9c2:4','Homens',['t9c2'],['t9c2:4'])"
        )
        curated = IndicatorMeta(
            "pop", "Pop", "P", "additive", "people", ("brasil",), ("2022",), ("c2",)
        )
        native = replace(curated, indicator_id="nat", classification_ids=("t9c2",))
        for ident, meta, dims in [("pop", curated, {"c2": None}), ("nat", native, {"t9c2": None})]:
            plan = plan_query(IndicatorQuery((ident,), "brasil", breakdown=dims), {ident: meta})
            sql = plan.sql_template
            for alias in plan.aliases:
                sql = sql.replace("{{" + alias + "}}", alias)
            rows = connection.execute(sql, plan.params).fetchall()
            excluded = "breakdown_key >= 't:'" in plan.sql_template
            # Curado: poda o espaço nativo e mantém as próprias linhas. Nativo sem prefixo:
            # nunca é podado, senão perderia as linhas.
            assert excluded is (ident == "pop")
            assert len(rows) == (2 if ident == "pop" else 1)
    finally:
        connection.close()


def test_plano_nativo_restringe_a_dim_breakdown_no_join_sem_or() -> None:
    """A faixa de cada tabela entra num ramo próprio: o DuckDB poda os arquivos de cada um.

    Com "breakdown_key = 'none' OR (faixa)" no WHERE, a dim_breakdown era lida inteira
    (0,55 s por consulta do painel nativo; 0,2 s com os ramos em 07/12/2026).
    """
    metas = {
        f"sidra_t{t}_v1": IndicatorMeta(
            f"sidra_t{t}_v1",
            "Pessoas",
            "Pessoas",
            "additive",
            "people",
            ("brasil",),
            ("2025",),
            (f"t{t}c1",),
            native_breakdown_prefix=f"t{t}c",
        )
        for t in (10, 100)
    }
    plan = plan_query(IndicatorQuery(tuple(metas), "brasil"), metas)
    sql = plan.sql_template
    assert sql.count("UNION ALL") == 2  # "none" e uma faixa por tabela
    assert "b.breakdown_key = 'none' OR" not in sql
    assert plan.params["native_breakdown_low_0"] == "t100c"
    assert plan.params["native_breakdown_high_1"] == "t10d"
    connection = duckdb.connect()
    try:
        connection.execute(
            "CREATE TABLE obs AS SELECT * FROM (VALUES "
            "('sidra_t10_v1','brasil:1','brasil','2025','t10c1:0',1.0,'valid','P','10'),"
            "('sidra_t100_v1','brasil:1','brasil','2025','t100c1:0',2.0,'valid','P','100')"
            ") AS t(indicator_id, geography_key, level_id, period, breakdown_key, value, "
            "value_status, unit, source_table_id)"
        )
        connection.execute(
            "CREATE TABLE geo AS SELECT 'brasil:1' AS geography_key, 'Brasil' AS name"
        )
        connection.execute(
            "CREATE TABLE brk AS SELECT * FROM (VALUES "
            "('none','Sem desagregação',[]::VARCHAR[]),('t10c1:0','Total',[]::VARCHAR[]),"
            "('t100c1:0','Total',[]::VARCHAR[]),('t11c1:0','Outra',[]::VARCHAR[])"
            ") AS t(breakdown_key, label, non_total_classifications)"
        )
        for alias in plan.aliases:
            sql = sql.replace("{{" + alias + "}}", alias)
        rows = connection.execute(sql, plan.params).fetchall()
    finally:
        connection.close()
    assert [r[0] for r in rows] == ["sidra_t100_v1", "sidra_t10_v1"]
