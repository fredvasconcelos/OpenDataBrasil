"""Precisão, segurança e rastreabilidade comuns aos formatos do pacote ZIP (ADR-0068)."""

from __future__ import annotations

import hashlib
import io
import json
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from odb_api.dictionaries import DictionaryCatalog, DictionaryEntryOut
from odb_api.export_package import MetadadosPacote, data_legivel
from odb_api.exports import (
    frame,
    merge_provenance,
    metadados_pacote,
    metadata,
    render,
    render_pacote,
)
from odb_api.kpis import Observation
from odb_api.schemas import ExportFormat, Provenance, TableVersionOut
from odb_semantics import SemanticError

ROOT = Path(__file__).resolve().parents[3]
FORMATS: tuple[ExportFormat, ...] = ("csv", "json", "parquet", "xlsx")


PEDIDO = {"kpi_id": "nascidos_vivos", "level": "uf", "format": "csv"}


def _documentation() -> DictionaryEntryOut:
    return DictionaryCatalog(ROOT / "docs/data_catalog/dicionarios-2026-11-26").entry(
        "nascidos_vivos"
    )


def _example(
    *, blocks: tuple[str, ...] = ("bloco-1",), **changes: Any
) -> tuple[pl.DataFrame, dict[str, Any]]:
    """Três linhas por bloco, com as colunas que a rota acrescenta."""
    observations = [
        Observation(
            "uf:25", "=1+2", "2024", ("c240:0015",), Decimal("1234567890123456.789012"), "valid"
        ),
        Observation("uf:25", "Paraíba", "2024", ("c240:0016",), None, "suppressed"),
        Observation("uf:25", "Paraíba", "2024", ("c240:0017",), Decimal(0), "true_zero"),
    ]
    part = frame(
        observations,
        dims=["c240"],
        labels={"c240": "Idade"},
        category_names={f"c240:00{i}": f"{i} anos" for i in (15, 16, 17)},
        ufs={},
        unit="Pessoas",
    )
    data = pl.concat(
        part.with_columns(
            pl.lit(block).alias("block_id"),
            pl.lit("nascidos_vivos").alias("kpi_id"),
            pl.lit("nascidos_vivos").alias("indicator_id"),
            pl.lit("teste").alias("release_id"),
        )
        for block in blocks
    ).with_row_index("row_id", offset=1)
    options: dict[str, Any] = {
        "kpi": {"kpi_id": "nascidos_vivos", "label": "Nascidos vivos"},
        "indicator": {},
        "dataset": {"source_id": "teste", "license_id": "licenca-teste"},
        "filters": {"level": "uf", "dimensions": ["c240"], "categories": ["c240:0015"]},
        "provenance": Provenance(release_id="teste-123456", tables=[]),
        "rows": data.height,
        "documentation": _documentation(),
        "data": data,
        "labels": {"c240": "Idade"},
    }
    return data, metadata(**{**options, **changes})


def _members(content: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        assert archive.testzip() is None
        return {name: archive.read(name) for name in archive.namelist()}


def _package(fmt: ExportFormat, **options: Any) -> dict[str, bytes]:
    data, meta = _example(**options)
    return _members(render_pacote(data, meta, fmt, pedido=PEDIDO))


def _read(fmt: ExportFormat, members: dict[str, bytes]) -> pl.DataFrame:
    content = members[f"dados.{fmt}"]
    if fmt == "json":
        return pl.DataFrame(json.loads(content))
    if fmt == "csv":
        assert content.startswith(b"\xef\xbb\xbf")
        return pl.read_csv(io.BytesIO(content), infer_schema=False)
    if fmt == "parquet":
        return pl.read_parquet(io.BytesIO(content))
    return pl.read_excel(io.BytesIO(content), sheet_name="dados", infer_schema_length=None)


@pytest.mark.parametrize("fmt", FORMATS)
def test_estrutura_do_pacote_por_formato(fmt: ExportFormat) -> None:
    members = _package(fmt)
    sheet = [] if fmt == "xlsx" else ["metadados.xlsx"]
    assert list(members) == [
        "LEIA-ME.pdf",
        f"dados.{fmt}",
        *sheet,
        "metadados.json",
        "SHA256SUMS.txt",
    ]
    meta = json.loads(members["metadados.json"])
    assert meta["contrato"] == "odb-export/2.0.0"
    (described,) = meta["arquivos"]
    assert described["arquivo"] == f"dados.{fmt}"
    assert described["sha256"] == hashlib.sha256(members[f"dados.{fmt}"]).hexdigest()
    assert meta["release"]["release_id"] == "teste-123456"
    assert {"unit", "source_table_id"} <= meta["indicador"].keys()
    assert "codificacao" not in meta
    # O que saiu do contrato 1.x não volta por outro caminho.
    assert (
        not {
            "aviso",
            "artifact",
            "legenda_status",
            "operacoes_visuais",
            "precisao",
            "documentacao_status",
        }
        & meta.keys()
    )
    assert meta["documentacao"].keys() == {"entry_id", "version", "documentary_status"}


@pytest.mark.parametrize("fmt", FORMATS)
def test_decimal_codigo_sigilo_e_zero_sobrevivem_aos_formatos(fmt: ExportFormat) -> None:
    members = _package(fmt)
    result = _read(fmt, members)
    assert str(result["value_exact"][0]) == "1234567890123456.789012"
    assert result["value_exact"][1] is None
    assert result["valor"][1] is None
    assert str(result["value_exact"][2]) == "0"
    assert str(result["c240_code"][0]) == "0015"
    assert result["status"].to_list() == ["valid", "suppressed", "true_zero"]
    assert json.loads(members["metadados.json"])["filtros"]["categories"] == ["c240:0015"]


def test_xlsx_traz_as_abas_de_metadados_sem_formulas() -> None:
    with zipfile.ZipFile(io.BytesIO(_package("xlsx")["dados.xlsx"])) as archive:
        ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        book = ET.fromstring(archive.read("xl/workbook.xml"))  # noqa: S314 - XML gerado no teste
        assert [s.attrib["name"] for s in book.findall("m:sheets/m:sheet", ns)] == [
            "Leia-me",
            "dados",
            "dicionario",
            "categorias",
            "fontes",
            "metodos",
            "proveniencia",
            "arquivos",
            "textos_longos",
        ]
        assert not any(
            ET.fromstring(archive.read(n)).findall(".//m:f", ns)  # noqa: S314 - XML do teste
            for n in archive.namelist()
            if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        )


def test_rodape_do_parquet_repete_os_metadados_do_pacote() -> None:
    members = _package("parquet")
    footer = json.loads(
        pl.read_parquet_metadata(io.BytesIO(members["dados.parquet"]))["odb_metadata"]
    )
    # O arquivo não pode conter o próprio SHA-256: a lista de arquivos fica vazia no rodapé.
    assert footer.pop("arquivos") == []
    package = json.loads(members["metadados.json"])
    assert len(package.pop("arquivos")) == 1
    assert footer == package


@pytest.mark.parametrize("fmt", FORMATS)
def test_colunas_constantes_saem_e_bloco_unico_tambem(fmt: ExportFormat) -> None:
    one, two = _package(fmt), _package(fmt, blocks=("bloco-1", "bloco-2"))
    for members in (one, two):
        columns = _read(fmt, members).columns
        assert not {"kpi_id", "indicator_id", "release_id"} & set(columns)
        dictionary = json.loads(members["metadados.json"])["dicionario"]
        assert [entry["campo"] for entry in dictionary] == columns
    assert "block_id" not in _read(fmt, one).columns
    assert set(_read(fmt, two)["block_id"]) == {"bloco-1", "bloco-2"}


def test_dicionario_so_descreve_o_que_esta_no_arquivo() -> None:
    meta = json.loads(_package("csv")["metadados.json"])
    dictionary = {entry["campo"]: entry for entry in meta["dicionario"]}
    assert dictionary["status"]["valores"] == (
        "valid: valor publicado; true_zero: zero publicado; "
        "suppressed: suprimido pela fonte (X): ausente, não é zero"
    )
    assert all(e["valores"] is None for c, e in dictionary.items() if c != "status")
    assert dictionary["valor"]["tipo"] == "decimal (Float64)"
    assert dictionary["territorio"]["tipo"] == "texto (String)"
    assert dictionary["row_id"]["tipo"] == "inteiro (UInt32)"
    assert not any(c.startswith(("exibicao.", "tabela:")) for c in dictionary)
    text = json.dumps([meta["dicionario"], meta["categorias"]], ensure_ascii=False)
    assert "não localizad" not in text
    assert "não inventad" not in text


def test_categorias_so_exportadas_com_definicao_so_quando_localizada() -> None:
    entry = _documentation()
    code = {"tabela": "1", "classificacao": "240", "nome_classificacao": "Idade", "fonte": "url"}
    documentation = entry.model_copy(
        update={
            "codes": [
                {**code, "codigo": "0015", "definicao_oficial": "Quinze anos completos."},
                {
                    **code,
                    "codigo": "0016",
                    "definicao_oficial": "não localizada no campo Descricao",
                },
                {**code, "codigo": "0099", "definicao_oficial": "Fora do arquivo."},
            ]
        }
    )
    meta = json.loads(_package("json", documentation=documentation)["metadados.json"])
    assert [
        (c["classificacao_nome"], c["codigo"], c["rotulo"], c["definicao"], c["fonte"])
        for c in meta["categorias"]
    ] == [
        ("Idade", "0015", "15 anos", "Quinze anos completos.", "url"),
        ("Idade", "0016", "16 anos", None, "url"),
        ("Idade", "0017", "17 anos", None, None),
    ]
    assert "2 categorias sem definição oficial localizada na fonte." in meta["capa"]["avisos"]
    assert (
        "1 valor suprimido pela fonte (sigilo). Célula vazia não é zero."
        in (meta["capa"]["avisos"])
    )


def _cover(**changes: Any) -> MetadadosPacote:
    data, meta = _example(**changes)
    return metadados_pacote(meta, data, formato="csv", pedido=PEDIDO)


def test_citacao_so_usa_campos_existentes() -> None:
    day = data_legivel(_example()[1]["gerado_em"]).split()[0]
    tail = (
        "Dados obtidos via Open Data Brasil (https://opendatabrasil.org), "
        f"release teste-12, em {day}."
    )
    # Sem produtor, título nem tabela nos metadados: só a parte que se sabe.
    assert _cover(documentation=None).capa.citacao == tail
    full = _cover(
        documentation=None,
        indicator={"source_table_id": "9606"},
        dataset={
            "source_id": "ibge-sidra",
            "title": "Cor ou raça e sexo",
            "produtor": "Instituto Fictício (IF)",
            "produtor_sigla": "IF",
            "license_name": "Reuso com citação",
            "license_url": "https://example.org/licenca",
            "conditions": "Citar a fonte.",
        },
    ).capa
    assert full.citacao == f"Instituto Fictício (IF). Cor ou raça e sexo (tabela 9606). {tail}"
    assert full.fonte == "IF — Cor ou raça e sexo (tabela 9606)"
    assert full.licenca == "Reuso com citação. Citar a fonte."
    assert full.licenca_url == "https://example.org/licenca"
    # Um identificador interno nunca vira produtor na citação.
    assert _cover(documentation=None, indicator={"source_table_id": "9606"}).capa.citacao == (
        f"Tabela 9606. {tail}"
    )


def test_capa_legivel_filtros_quebra_de_serie_e_pedido() -> None:
    observations = [
        Observation("uf:25", "Paraíba", str(year), ("c1:1",), Decimal(1), "valid", source=table)
        for year, table in ((2012, "5806"), (2013, "5806"), (2014, "7752"), (2015, "7752"))
    ]
    series = {
        "serie": "s",
        "classification_id": "c1",
        "originais": {},
        "fases": [
            {"tabela": "5806", "periodos": ["2012", "2013"], "regime": "A"},
            {"tabela": "7752", "periodos": ["2014", "2023"], "regime": "B", "quebra": "Mudou."},
            {"tabela": "10476", "periodos": ["2024", "2024"], "regime": "C", "quebra": "Outra."},
        ],
    }
    data = frame(
        observations,
        dims=["c1"],
        labels={"c1": "Produto"},
        category_names={"c1:1": "Aço"},
        ufs={},
        unit="Reais",
        series=series,
    )
    meta = metadata(
        kpi={"kpi_id": "producao", "label": "Produção"},
        indicator={"unit": "Reais", "additivity": "additive"},
        dataset=None,
        filters={
            "level": ["uf", "municipio"],
            "within": "uf:25",
            "periods": "todos",
            "dimensions": ["c1"],
            "categories": ["c1:1", "c1:9"],
            "correction": "ipca",
        },
        provenance=Provenance(
            release_id="r",
            tables=[TableVersionOut(table_id="indicator_observation", delta_version=7)],
            derived=True,
            correction="ipca",
            correction_label="IPCA",
            price_base="dez 2025",
        ),
        rows=data.height,
        data=data,
        labels={"c1": "Produto"},
        series=series,
        territory="Paraíba",
        conference={"classe": "soma_diverge", "niveis": {}},
    )
    package = metadados_pacote(meta, data, formato="csv", pedido={"kpi_id": "producao"})
    capa = package.capa
    assert capa.subtitulo == (
        "Unidades da Federação e Municípios · Paraíba · 2012 a 2015 (4 períodos) · por Produto"
    )
    assert dict(capa.filtros) == {
        "Níveis territoriais": "Unidades da Federação e Municípios",
        "Território": "Paraíba (uf:25)",
        "Períodos": "todos os publicados",
        "Detalhamento": "Produto",
        "Categorias": "Produto: Aço e c1:9",
        "Correção de preços": "IPCA",
    }
    notices = "\n".join(capa.avisos)
    assert "Quebra de série em 2014 (tabela 7752): Mudou." in notices
    assert "Outra." not in notices  # a fase de 2024 não está no arquivo
    assert "Valores corrigidos por IPCA, a preços de dez 2025." in notices
    assert "soma dos municípios difere" in notices
    assert "calculada pelo Open Data Brasil" in notices
    assert capa.url_portal == (
        "https://opendatabrasil.org/estatisticas/painel"
        "?kpi=producao&nivel=uf&dim=c1&territorio=uf:25"
    )
    provenance = dict(package.proveniencia)
    assert provenance["Contrato"] == "odb-export/2.0.0"
    assert provenance["Tabela indicator_observation"] == "versão Delta 7"
    assert provenance["Pedido que refaz o arquivo (POST /api/v1/exports)"] == (
        '{"kpi_id":"producao"}'
    )


def test_parquet_dos_dados_planos_continua_puro_e_completo() -> None:
    data, meta = _example()
    content = render(data, meta, "parquet")
    assert content.startswith(b"PAR1")
    assert pl.read_parquet(io.BytesIO(content)).equals(data)
    footer = json.loads(pl.read_parquet_metadata(io.BytesIO(content))["odb_metadata"])
    assert footer["linhas"] == data.height
    assert [entry["campo"] for entry in footer["dicionario"]] == data.columns
    assert render(data, meta, "csv") == b"\xef\xbb\xbf" + data.write_csv().encode()


def test_pacote_bi_nao_passa_por_render_pacote() -> None:
    data, meta = _example()
    with pytest.raises(ValueError, match="render_bi"):
        render_pacote(data, meta, "bi", pedido=None)
    # As chaves ficam para o fato do pacote BI, e o "como usar" é de quem monta as tabelas.
    package = metadados_pacote(meta, data, formato="bi")
    assert {"kpi_id", "release_id", "block_id"} <= {e["campo"] for e in package.dicionario}
    assert not package.capa.como_usar


def test_uniao_de_proveniencia_preserva_todas_as_tabelas_e_bloqueia_conflitos() -> None:
    a = Provenance(release_id="r", tables=[TableVersionOut(table_id="a", delta_version=1)])
    b = Provenance(
        release_id="r", tables=[TableVersionOut(table_id="b", delta_version=2)], derived=True
    )
    merged = merge_provenance([a, b], "r")
    assert {t.table_id for t in merged.tables} == {"a", "b"}
    assert merged.derived
    with pytest.raises(SemanticError, match="releases diferentes"):
        merge_provenance([a, b.model_copy(update={"release_id": "outro"})], "r")
    with pytest.raises(SemanticError, match="versões divergentes"):
        merge_provenance(
            [a, a.model_copy(update={"tables": [TableVersionOut(table_id="a", delta_version=2)]})],
            "r",
        )


def _workbook(meta: dict[str, Any], data: pl.DataFrame, pedido: dict[str, Any]) -> io.BytesIO:
    return io.BytesIO(_members(render_pacote(data, meta, "xlsx", pedido=pedido))["dados.xlsx"])


def test_pedido_extenso_tem_partes_recomponiveis_sem_truncamento() -> None:
    data, meta = _example()
    pedido = {"categories": ["ação" * 20_000]}
    rows = pl.read_excel(_workbook(meta, data, pedido), sheet_name="textos_longos")
    assert rows.height > 1
    assert set(rows["aba"]) == {"proveniencia"}
    assert json.loads("".join(rows.sort("parte")["texto"].to_list())) == pedido


def test_texto_de_fonte_acima_do_limite_vira_resumo_e_integra_em_textos_longos() -> None:
    """Notas da 6579 (36.832 caracteres) quebravam o xlsx de populacao_estimada."""
    data, meta = _example()
    longo = "Nota; com vírgulas, ação e =fórmula. " * 1_000
    meta["fontes"].append(
        {"source_id": "dataset:ibge-sidra-6579:v9324", "url": "u", "afirmacao": longo}
    )
    book = _workbook(meta, data, PEDIDO)
    fontes = pl.read_excel(book, sheet_name="fontes")
    celula = fontes.filter(pl.col("source_id") == "dataset:ibge-sidra-6579:v9324")["afirmacao"][0]
    assert len(celula) <= 32_767
    assert celula.startswith(longo[:2_000])
    linha = len(meta["fontes"]) + 1
    assert f"{len(longo):,} caracteres".replace(",", ".") in celula
    assert f"aba textos_longos (aba fontes, linha {linha}, campo afirmacao)" in celula
    partes = pl.read_excel(book, sheet_name="textos_longos")
    assert set(partes["chave"].to_list()) == {"dataset:ibge-sidra-6579:v9324"}
    assert partes["partes"].to_list() == [2, 2]
    assert partes["linha"].to_list() == [linha, linha]
    assert "".join(partes.sort("parte")["texto"].to_list()) == longo
    # Os textos curtos continuam intactos na própria célula.
    assert fontes["afirmacao"][0] == meta["fontes"][0]["afirmacao"]


def test_texto_longo_sem_excecao_continua_vazio() -> None:
    data, meta = _example()
    partes = pl.read_excel(_workbook(meta, data, PEDIDO), sheet_name="textos_longos")
    assert partes.height == 0


def test_catalogo_inclui_todas_as_fichas_apoios_e_candidatas_sem_promocao() -> None:
    catalog = DictionaryCatalog(ROOT / "docs/data_catalog/dicionarios-2026-11-26")
    assert len(catalog.documents) == 344
    assert sum(d["kpi_id"] is None for d in catalog.documents.values()) == 44
    assert len(catalog.expansions) == 50
    for key in catalog.documents:
        entry = catalog.entry(key)
        assert entry.document["lacunas"]
        assert entry.documentary_status == "revisao_parcial"


def test_documentacao_industrial_vincula_medidas_cnae_e_historico() -> None:
    """As fichas novas são candidatas e os snapshots anteriores permanecem identificados."""
    catalog = DictionaryCatalog(ROOT / "docs/data_catalog/dicionarios-2026-11-26")
    variables = [
        "13816",
        "631",
        "673",
        "811",
        "2086",
        "834",
        "835",
        "836",
        "837",
        "838",
        "839",
        "840",
        "810",
    ]
    for variable in variables:
        ident = "industria_uf" if variable == "13816" else f"industria_uf_v{variable}"
        entry = catalog.entry(ident)
        assert len(entry.links) == 1
        assert entry.links[0]["variavel"] == variable
        assert entry.links[0]["tabela"] == "10457"
        assert len(entry.codes) == 32
        assert entry.fields[0]["unidade"] == entry.links[0]["variavel_oficial"]["UnidadeMedida"]
        assert entry.context is not None
        assert entry.context["natureza"] == "atualizacao_documental_sem_ativacao"
        assert entry.document["lacunas"]
        if variable in {"13816", "631", "673", "811"}:
            assert entry.document["historico_documental_base"]
        else:
            assert entry.document["status"] == "candidata_sidra_em_validacao"
