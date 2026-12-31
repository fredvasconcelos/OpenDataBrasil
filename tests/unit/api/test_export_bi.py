"""Pacote BI (ADR-0065): fato e dimensões equivalentes à exportação plana."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from odb_api import contas, export_bi
from odb_api.export_package import Capa, MetadadosPacote
from odb_api.exports import concat, frame, tag
from odb_api.kpis import Observation
from odb_processing.values import VALUE_DTYPE
from odb_semantics.query import TIME_AGGREGATION_STATUS
from tests.unit.api.test_api import stack  # noqa: F401 - fixture da Gold de teste
from tests.unit.api.test_export_package import _texto_pdf

PAYLOAD = {"kpi_id": "populacao_residente", "level": "uf", "dimensions": ["c86", "c2"]}
BASE_FILES = {
    "fato_observacao",
    "dim_indicador",
    "dim_territorio",
    "dim_periodo",
    "dim_desagregacao",
    "dim_status_valor",
}


def _package(content: bytes) -> tuple[dict[str, pl.DataFrame], dict[str, Any], zipfile.ZipFile]:
    archive = zipfile.ZipFile(io.BytesIO(content))
    meta = json.loads(archive.read("metadados.json"))
    tables = {}
    for nome in meta["pacote_bi"]["tabelas"]:
        if "modelo.xlsx" in archive.namelist():
            tables[nome] = pl.read_excel(
                archive.read("modelo.xlsx"), sheet_name=nome, raise_if_empty=False
            )
        elif f"{nome}.parquet" in archive.namelist():
            tables[nome] = pl.read_parquet(archive.read(f"{nome}.parquet"))
        else:
            # O CSV não distingue códigos, números e datas. Preserve os tipos do dicionário.
            tipos: dict[str, pl.DataType | type[pl.DataType]] = {}
            for linha in meta["dicionario"]:
                tabela, _, coluna = linha["campo"].partition(".")
                if tabela == nome:
                    tipo = linha["tipo"]
                    if tipo.startswith("decimal (Decimal"):
                        tipos[coluna] = VALUE_DTYPE
                    elif tipo.startswith("texto"):
                        tipos[coluna] = pl.String
                    elif tipo.startswith("lógico"):
                        tipos[coluna] = pl.Boolean
            tables[nome] = pl.read_csv(
                archive.read(f"{nome}.csv"), schema_overrides=tipos, try_parse_dates=True
            )
    return tables, meta, archive


def _assert_integrity(tables: dict[str, pl.DataFrame], relations: list[dict[str, str]]) -> None:
    for rel in relations:
        dst = tables[rel["para_tabela"]]
        key = rel["para_coluna"]
        assert dst.get_column(key).is_unique().all(), rel
        src = tables[rel["de_tabela"]].get_column(rel["de_coluna"]).drop_nulls()
        missing = set(src.to_list()) - set(dst.get_column(key).to_list())
        assert not missing, (rel, sorted(missing)[:5])


def _assert_package(content: bytes, data_names: Sequence[str]) -> zipfile.ZipFile:
    """Ordem dos membros e hashes do pacote comum (ADR-0068)."""
    archive = zipfile.ZipFile(io.BytesIO(content))
    names = archive.namelist()
    assert names == [
        "LEIA-ME.pdf",
        *data_names,
        *([] if "modelo.xlsx" in data_names else ["metadados.xlsx"]),
        "metadados.json",
        "SHA256SUMS.txt",
    ]
    sums = archive.read("SHA256SUMS.txt").decode()
    assert sums == "".join(
        f"{hashlib.sha256(archive.read(n)).hexdigest()}  {n}\n" for n in names[:-1]
    )
    assert archive.read("LEIA-ME.pdf").startswith(b"%PDF")
    return archive


def _data_names(tables: Sequence[str], formato: str = "csv") -> list[str]:
    files = ["modelo.xlsx"] if formato == "xlsx" else [f"{t}.{formato}" for t in tables]
    return [*files, "relacionamentos.json", "power_query.m"]


def _assert_dictionary(tables: dict[str, pl.DataFrame], meta: dict[str, Any]) -> None:
    """Toda coluna de toda tabela tem tipo legível e definição."""
    rows = {row["campo"]: row for row in meta["dicionario"]}
    assert set(rows) == {f"{t}.{c}" for t, data in tables.items() for c in data.columns}
    missing = sorted(k for k, row in rows.items() if not row["definicao"] or not row["tipo"])
    assert not missing


LEGEND = {
    "valid": "valor publicado",
    "suppressed": "suprimido pela fonte (X): ausente, não é zero",
    "partial_sum": "soma parcial dos componentes disponíveis; consulte as notas e métodos",
    "absent": "combinação não publicada",
}
PACOTE = MetadadosPacote(
    capa=Capa(
        titulo="População residente",
        subtitulo="Unidades da Federação · 2010 e 2022 · por Cor ou raça e Sexo",
        resumo=["População residente por Unidade da Federação (dados de teste)."],
        fonte="IBGE — SIDRA, tabela 9606",
        licenca="Uso livre com citação da fonte.",
        licenca_url=None,
        citacao="IBGE. Elaboração: Open Data Brasil.",
        release_id="release-de-teste",
        gerado_em="2026-12-30T21:40:10+00:00",
        filtros=[("Nível", "Unidade da Federação")],
        como_usar=["Passo que já vinha na capa."],
    ),
    dicionario=[{"campo": "status", "valores": "; ".join(f"{k}: {v}" for k, v in LEGEND.items())}],
    fontes=[{"source_id": "dataset", "produtor": "IBGE"}],
    extras={"release": {"release_id": "release-de-teste"}},
)


def _flat(
    stack: dict[str, Any],  # noqa: F811
    *,
    levels: Sequence[str] = ("uf",),
    dim_sets: Sequence[Sequence[str]] = (("c86", "c2"),),
) -> tuple[pl.DataFrame, export_bi.BiContext]:
    """Linhas planas e contexto do pacote, pelas mesmas peças da exportação."""
    deps = stack["client"].app.state.deps
    ctx = deps.resolver.current()
    cfg = deps.kpis.kpi(ctx, "populacao_residente")
    labels = {d.classification: d.label for d in cfg.dimensions}
    indicator = deps.gold.indicators(ctx)[cfg.indicator]
    category_names = {k: c["name"] for k, c in deps.gold.categories(ctx).items()}
    frames = []
    for level in levels:
        ufs = {
            g["geography_key"]: g["uf_abbreviation"]
            for g in deps.gold.search_geographies(
                ctx, text=None, levels=(level,), within=None, limit=50_000
            )
        }
        for dim_set in dim_sets:
            _, dims, obs, _ = deps.kpis.export_rows(
                ctx,
                cfg.id,
                level=level,
                periods=[],
                within=None,
                dimensions=list(dim_set),
                max_rows=100_000,
                grain=None,
                correction=None,
                categories=[],
            )
            part = frame(
                obs,
                dims=dims,
                labels=labels,
                category_names=category_names,
                ufs=ufs,
                unit=indicator["unit"],
            ).with_columns(pl.lit(ctx.release_id).alias("release_id"))
            if len(levels) > 1:
                part = tag(part, level=level, grain="ano", kind="publicado")
            frames.append(part)
    data = concat(frames).with_row_index("row_id", offset=1)
    all_dims = list(dict.fromkeys(d for dim_set in dim_sets for d in dim_set))
    bi_ctx = export_bi.BiContext(
        kpi_id=cfg.id,
        kpi_label=cfg.label,
        indicator=indicator,
        unit=indicator["unit"],
        correction=None,
        release_id=ctx.release_id,
        dims=all_dims,
        labels=labels,
        categories=deps.gold.categories(ctx),
        geographies=deps.gold.geography_hierarchy(
            ctx, data.get_column("geography_key").unique().to_list()
        ),
    )
    return data, bi_ctx


def _conferir_formato(
    conteudo: bytes,
    formato: export_bi.FormatoTabelas,
    esperadas: dict[str, pl.DataFrame],
) -> tuple[dict[str, pl.DataFrame], dict[str, Any], zipfile.ZipFile]:
    tabelas, meta, arquivo = _package(conteudo)
    _assert_package(conteudo, _data_names(list(esperadas), formato))
    assert list(tabelas) == list(esperadas)
    relacoes = json.loads(arquivo.read("relacionamentos.json"))
    assert relacoes == meta["pacote_bi"]["relacionamentos"]
    _assert_integrity(tabelas, relacoes)
    m = arquivo.read("power_query.m").decode()
    leitores = {"csv": "Csv.Document", "parquet": "Parquet.Document", "xlsx": "Excel.Workbook"}
    assert {f for f, leitor in leitores.items() if leitor in m} == {formato}
    assert m.count(leitores[formato]) == len(tabelas)
    capa = _texto_pdf(arquivo.read("LEIA-ME.pdf"))
    assert formato in capa.lower()
    assert "parquet/" not in capa.lower()
    assert "parquet" not in m.lower() or formato == "parquet"
    for item in meta["arquivos"]:
        bruto = arquivo.read(item["arquivo"])
        assert item["sha256"] == hashlib.sha256(bruto).hexdigest()
        assert item["bytes"] == len(bruto)
    for nome, esperada in esperadas.items():
        assert f"// Consulta: {nome}\n" in m
        tabela = tabelas[nome]
        if formato == "csv":
            assert arquivo.read(f"{nome}.csv") == esperada.write_csv(include_bom=True).encode()
            assert (
                f'Csv.Document(File.Contents(Pasta & "{nome}.csv"), '
                '[Delimiter=",", Encoding=65001, QuoteStyle=QuoteStyle.Csv])'
            ) in m
            assert "Table.PromoteHeaders" in m
            assert "Table.TransformColumnTypes" in m
            assert 'Culture="en-US"' in m
            assert '{"row_id", Int64.Type}' in m
            assert '{"value_exact",' not in m
        elif formato == "parquet":
            assert f'Parquet.Document(File.Contents(Pasta & "{nome}.parquet"))' in m
        else:
            assert 'Excel.Workbook(File.Contents(Pasta & "modelo.xlsx"), true)' in m
            assert f'Fonte{{[Item="{nome}", Kind="Sheet"]}}[Data]' in m
        if formato != "parquet":
            tabela = tabela.cast(esperada.schema)
        assert_frame_equal(tabela, esperada)
    return tabelas, meta, arquivo


@pytest.mark.parametrize("formato", ["csv", "parquet", "xlsx"])
def test_pacote_bi_reproduz_a_exportacao_plana(
    stack: dict[str, Any],  # noqa: F811
    formato: export_bi.FormatoTabelas,
) -> None:
    flat, ctx = _flat(stack)
    esperadas, _, _ = export_bi.build_tables(flat, ctx, LEGEND)
    content = export_bi.render_bi(flat, {}, ctx, PACOTE, formato=formato)
    tables, meta, archive = _conferir_formato(content, formato, esperadas)
    assert set(tables) == BASE_FILES
    assert "LEIAME.txt" not in archive.namelist()
    package = meta["pacote_bi"]
    assert package["contrato"] == "odb-export-bi/1.0.0"
    assert package["modelo"] == "estrela"
    assert package["relacionamentos"] == json.loads(archive.read("relacionamentos.json"))
    assert meta["release"] == {"release_id": "release-de-teste"}
    assert meta["fontes"][0]["produtor"] == "IBGE"
    _assert_integrity(tables, package["relacionamentos"])
    _assert_dictionary(tables, meta)

    fact = tables["fato_observacao"]
    assert fact.height == flat.height
    joined = (
        fact.join(tables["dim_territorio"], on="territorio_key", how="left")
        .join(tables["dim_desagregacao"], on="desagregacao_key", how="left")
        .join(tables["dim_indicador"], on="indicador_key", how="left")
        .sort("row_id")
    )
    assert joined.get_column("territorio_key").to_list() == flat["geography_key"].to_list()
    assert joined.get_column("nome").to_list() == flat["territorio"].to_list()
    assert joined.get_column("uf_sigla").to_list() == flat["uf"].to_list()
    assert joined.get_column("periodo_key").to_list() == flat["periodo"].to_list()
    assert joined.get_column("value_exact").to_list() == flat["value_exact"].to_list()
    assert joined.get_column("status_key").to_list() == flat["status"].to_list()
    assert joined.get_column("unidade").to_list() == flat["unidade"].to_list()
    for label in ("Cor ou raça", "Sexo"):
        assert joined.get_column(label).to_list() == flat[label].to_list()
    for dim in ("c86", "c2"):
        column = f"{dim}_category_key"
        assert joined.get_column(column).to_list() == flat[column].to_list()

    # 27 UFs, 2 censos e (Total + 5) x (Total + 2) combinações.
    assert tables["dim_territorio"].height == 27
    assert tables["dim_periodo"].height == 2
    breakdown = tables["dim_desagregacao"]
    assert breakdown.height == 6 * 3
    total = breakdown.filter(pl.col("is_total"))
    assert total.height == 1
    assert total.get_column("non_total_count").to_list() == [0]
    assert breakdown.get_column("non_total_count").max() == 2


def test_dimensoes_trazem_hierarquia_calendario_e_regras(stack: dict[str, Any]) -> None:  # noqa: F811
    data, ctx = _flat(stack)
    tables, meta, archive = _package(export_bi.render_bi(data, {}, ctx, PACOTE))
    territory = tables["dim_territorio"]
    sp = territory.filter(pl.col("territorio_key") == "uf:35").row(0, named=True)
    assert sp["regiao_nome"] == "Sudeste"
    assert sp["brasil_key"] == "brasil:1"
    assert sp["uf_key"] == "uf:35"
    period = tables["dim_periodo"]
    assert period.schema["inicio"] == pl.Date
    assert set(period.get_column("grao")) == {"ano"}
    indicator = tables["dim_indicador"].row(0, named=True)
    assert indicator["indicador_key"] == "populacao_residente"
    assert indicator["somavel"] is True
    status = tables["dim_status_valor"]
    # Sem legenda em ``meta``, ela vem da coluna ``valores`` da linha status do dicionário.
    assert dict(status.select("status_key", "descricao").iter_rows()) == LEGEND
    assert not status.filter(pl.col("status_key") == "suppressed")["tem_valor"].item()
    rows = {row["campo"]: row for row in meta["dicionario"]}
    assert rows["dim_periodo.inicio"]["tipo"] == "data (Date)"
    assert rows["fato_observacao.row_id"]["tipo"] == "inteiro (UInt32)"
    assert rows["dim_indicador.somavel"]["tipo"] == "lógico (Boolean)"
    present = set(data["status"])
    assert rows["fato_observacao.status_key"]["valores"] == "; ".join(
        f"{k}: {v}" for k, v in LEGEND.items() if k in present
    )
    how = meta["capa"]["como_usar"]
    assert how[0] == "Passo que já vinha na capa."
    text = " ".join(how)
    assert "is_total" in text
    assert "Valor vazio nunca é zero" in text
    assert "Gold" not in json.dumps(meta["capa"], ensure_ascii=False)
    # Sem formato explícito, o pacote traz somente as tabelas em CSV.
    csv = archive.read("fato_observacao.csv").decode("utf-8-sig")
    assert archive.read("fato_observacao.csv").startswith(b"\xef\xbb\xbf")
    assert csv.splitlines()[0].startswith("row_id,indicador_key,territorio_key,periodo_key")
    assert len(csv.splitlines()) - 1 == tables["fato_observacao"].height
    assert "Csv.Document" in archive.read("power_query.m").decode()
    assert archive.namelist()[1:-3] == _data_names(list(tables))


def test_legenda_dos_metadados_tem_preferencia(stack: dict[str, Any]) -> None:  # noqa: F811
    data, ctx = _flat(stack)
    meta = {"legenda_status": {"valid": "da exportação"}}
    tables, _, _ = _package(export_bi.render_bi(data, meta, ctx, PACOTE))
    status = tables["dim_status_valor"]
    assert status.filter(pl.col("status_key") == "valid")["descricao"].item() == "da exportação"


def test_varios_niveis_e_sem_dimensoes(stack: dict[str, Any]) -> None:  # noqa: F811
    data, ctx = _flat(stack, levels=("uf", "regiao"), dim_sets=((),))
    tables, meta, _ = _package(export_bi.render_bi(data, {}, ctx, PACOTE))
    _assert_integrity(tables, meta["pacote_bi"]["relacionamentos"])
    _assert_dictionary(tables, meta)
    assert set(tables["dim_territorio"].get_column("nivel_id")) == {"uf", "regiao"}
    assert {"nivel", "grao", "tipo"} <= set(tables["fato_observacao"].columns)
    assert tables["dim_desagregacao"].get_column("desagregacao_key").to_list() == ["total"]
    assert tables["dim_desagregacao"].get_column("rotulo").to_list() == ["Total"]


def test_blocos_marginais_marcam_classificacao_nao_detalhada(
    stack: dict[str, Any],  # noqa: F811
) -> None:
    data, ctx = _flat(stack, dim_sets=(("c86",), ("c2",)))
    tables, meta, _ = _package(export_bi.render_bi(data, {}, ctx, PACOTE))
    _assert_integrity(tables, meta["pacote_bi"]["relacionamentos"])
    _assert_dictionary(tables, meta)
    breakdown = tables["dim_desagregacao"]
    assert export_bi.NOT_DETAILED in set(breakdown.get_column("Sexo"))
    assert set(breakdown.get_column("classificacoes").drop_nulls()) <= {"c2", "c86"}


def test_limite_de_linhas_vale_para_o_pacote(stack: dict[str, Any]) -> None:  # noqa: F811
    deps = stack["client"].app.state.deps
    original = deps.settings
    deps.settings = original.model_copy(update={"export_max_rows": 10})
    try:
        refused = stack["client"].post("/api/v1/exports", json=PAYLOAD | {"format": "bi"})
        assert refused.status_code == 413
    finally:
        deps.settings = original


# --------------------------------------------------------------- floco de neve

CATEGORIES: dict[str, dict[str, Any]] = {
    "c1:0": {"category_key": "c1:0", "name": "Total", "is_total": True, "depth": 0,
             "parent_category_key": None, "sort_order": 0},
    "c1:10": {"category_key": "c1:10", "name": "Lavouras", "is_total": False, "depth": 1,
              "parent_category_key": "c1:0", "sort_order": 1},
    "c1:11": {"category_key": "c1:11", "name": "Temporárias", "is_total": False, "depth": 2,
              "parent_category_key": "c1:10", "sort_order": 2},
    "c1:12": {"category_key": "c1:12", "name": "Permanentes", "is_total": False, "depth": 2,
              "parent_category_key": "c1:10", "sort_order": 3},
}  # fmt: skip


def _synthetic(combos: list[str]) -> tuple[pl.DataFrame, export_bi.BiContext]:
    observations = [
        Observation("uf:25", "Paraíba", "2024M05", (key,), Decimal(i), "valid", "1234")
        for i, key in enumerate(combos, start=1)
    ]
    data = frame(
        observations,
        dims=["c1"],
        labels={"c1": "Tipo"},
        category_names={k: c["name"] for k, c in CATEGORIES.items()},
        ufs={"uf:25": "PB"},
        unit="Hectares",
    ).with_row_index("row_id", offset=1)
    data = data.with_columns(pl.lit("rel").alias("release_id"))
    ctx = export_bi.BiContext(
        kpi_id="area",
        kpi_label="Área",
        indicator={"indicator_id": "area", "name": "Área", "additivity": "additive"},
        unit="Hectares",
        correction=None,
        release_id="rel",
        dims=["c1"],
        labels={"c1": "Tipo"},
        categories=CATEGORIES,
        geographies=[],
    )
    return data, ctx


def test_pai_e_filho_juntos_viram_floco_de_neve() -> None:
    data, ctx = _synthetic(["c1:10", "c1:11", "c1:12"])
    tables, relations, snow = export_bi.build_tables(data, ctx, {"valid": "valor publicado"})
    assert snow == ["c1"]
    categories = tables["dim_categoria_c1"]
    assert categories.get_column("category_key").to_list() == ["c1:0", "c1:10", "c1:11", "c1:12"]
    assert categories.filter(pl.col("category_key") == "c1:0")["no_fato"].item() is False
    assert categories.filter(pl.col("category_key") == "c1:11")["parent_category_key"].item() == (
        "c1:10"
    )
    assert "Tipo" not in tables["dim_desagregacao"].columns
    assert relations[-1]["para_tabela"] == "dim_categoria_c1"
    _assert_integrity(tables, relations)
    _, meta, _ = _package(export_bi.render_bi(data, {}, ctx, PACOTE))
    _assert_dictionary(tables, meta)
    assert meta["pacote_bi"]["modelo"] == "floco_de_neve"
    assert "floco de neve" in " ".join(meta["capa"]["como_usar"])
    # Território fora da dim_geography do release: fica com o nome e o nível da linha.
    assert tables["dim_territorio"].row(0, named=True)["nivel_id"] == "uf"
    period = tables["dim_periodo"].row(0, named=True)
    assert (period["grao"], period["mes"], period["trimestre"]) == ("mes", 5, 2)


def test_categorias_do_mesmo_nivel_ficam_na_estrela() -> None:
    data, ctx = _synthetic(["c1:0", "c1:11", "c1:12"])
    tables, _, snow = export_bi.build_tables(data, ctx, {})
    assert snow == []
    breakdown = tables["dim_desagregacao"]
    assert breakdown.get_column("Tipo").to_list() == ["Total", "Temporárias", "Permanentes"]
    assert breakdown.get_column("is_total").to_list() == [True, False, False]


def test_periodo_fora_do_calendario_nao_inventa_datas() -> None:
    table = export_bi.period_calendar(["2017-2018"])
    row = table.row(0, named=True)
    assert row["grao"] == "outro"
    assert row["inicio"] is None
    assert row["rotulo"] == "2017-2018"


def test_chave_da_desagregacao_nao_depende_da_ordem_das_dimensoes() -> None:
    data = pl.DataFrame({"c86_category_key": ["c86:1"], "c2_category_key": ["c2:4"]})
    a = data.select(export_bi.breakdown_key_expr(["c86", "c2"], data.columns)).item()
    b = data.select(export_bi.breakdown_key_expr(["c2", "c86"], data.columns)).item()
    assert a == b == "c2:4|c86:1"


def test_estados_derivados_no_tempo_tem_valor() -> None:
    """Agregação no tempo e período em andamento levam número; soma sem componentes não."""
    com_valor = [*TIME_AGGREGATION_STATUS.values(), "partial_period"]
    estados = export_bi._statuses([*com_valor, "incomplete_sum"], {})
    marcados = dict(zip(estados["status_key"], estados["tem_valor"], strict=True))
    assert all(marcados[c] for c in com_valor)
    assert marcados["incomplete_sum"] is False


@pytest.mark.parametrize("formato", ["csv", "parquet", "xlsx"])
def test_contas_preservam_fato_e_dimensoes(formato: export_bi.FormatoTabelas) -> None:
    dados = pl.DataFrame(
        {
            "periodo_key": ["2024M05"],
            "territorio_key": ["uf:25"],
            "situacao_territorial": ["identificado"],
            "classe_pagamento": ["pessoa_juridica"],
            "valor": [Decimal("-12.50")],
            "linhas_fonte": [1],
            "territorio": ["Paraíba"],
            "nivel": ["uf"],
            "uf_sigla": ["PB"],
            "uf_codigo": ["25"],
            "regiao_codigo": ["2"],
            "orgao_codigo": ["001"],
            "orgao": ["Órgão de teste"],
            "ug_codigo": ["002"],
            "ug": ["Unidade de teste"],
            "superior_codigo": [None],
            "superior": [None],
            "favorecido_key": ["teste"],
            "codigo": ["0003"],
            "nome": ["Nome, com vírgula"],
            "classe": ["pessoa_juridica"],
            "pessoa_fisica": [False],
        },
        schema_overrides={"valor": VALUE_DTYPE, "linhas_fonte": pl.Int32},
    )
    fato, dimensoes = contas._bi_tables(dados, "B", PACOTE.capa.release_id)
    conteudo = export_bi.render_contas_bi(fato, dimensoes, {}, PACOTE, formato=formato)
    esperadas = {"fato_pagamento": fato, **dimensoes}
    _, meta, arquivo = _conferir_formato(conteudo, formato, esperadas)
    assert meta["linhas"] == fato.height
    if formato == "csv":
        assert '{"valor", type number}' in arquivo.read("power_query.m").decode()
        assert b"-12.50" in arquivo.read("fato_pagamento.csv")
        assert b"2024-05-01" in arquivo.read("dim_periodo.csv")
        assert export_bi.render_contas_bi(fato, dimensoes, {}, PACOTE) == conteudo


def test_abas_encurtadas_nos_relacionamentos_e_consultas() -> None:
    prefixo = "dim_categoria_classificacao_muito_longa"
    fato = pl.DataFrame({"orgao_key": ["1"], "lente_key": ["B"]})
    dimensoes = {
        prefixo + "_orgao": fato.select("orgao_key"),
        prefixo + "_lente": fato.select("lente_key"),
    }
    conteudo = export_bi.render_contas_bi(fato, dimensoes, {}, PACOTE, formato="xlsx")
    tabelas, meta, arquivo = _package(conteudo)
    relacoes = json.loads(arquivo.read("relacionamentos.json"))
    assert relacoes == meta["pacote_bi"]["relacionamentos"]
    _assert_integrity(tabelas, relacoes)
    consultas = arquivo.read("power_query.m").decode()
    for relacao, dimensao in zip(relacoes, dimensoes.values(), strict=True):
        aba = relacao["para_tabela"]
        assert len(aba) <= 31
        assert_frame_equal(tabelas[aba], dimensao)
        assert f'Item="{aba}"' in consultas
        assert f"// Consulta: {aba}\n" in consultas
        assert aba in " ".join(meta["capa"]["como_usar"])
