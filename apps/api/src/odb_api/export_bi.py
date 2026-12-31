"""Pacote de exportação para BI: fato e dimensões em estrela ou floco de neve (ADR-0065).

O pacote é montado a partir das MESMAS linhas da exportação plana (ADR-0043): muda só
a forma de entrega. Assim, filtros, limites, valores e metadados são iguais, e juntar
o fato às dimensões reproduz exatamente o arquivo plano do mesmo pedido.

Regras:

* chaves naturais da Gold (território, período, KPI, categorias), nunca números locais:
  pacotes do mesmo release podem ser empilhados num modelo só (dimensões conformadas);
* dimensões só com as linhas usadas (nunca a ``dim_breakdown`` inteira);
* estrela por padrão; floco de neve só na classificação cujas categorias exportadas
  têm hierarquia (pai que não é o Total), com ``dim_categoria_<classificação>``;
* valor ausente fica vazio, nunca zero; o motivo está em ``status_key``.

As tabelas saem no pacote ZIP comum das exportações (ADR-0068): o "como usar" vai na capa
do LEIA-ME.pdf e o dicionário lista as colunas como ``<tabela>.<coluna>``.
"""

from __future__ import annotations

import io
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Literal

import polars as pl

# Importação mútua: exports usa este módulo. Os dois só se consultam dentro das funções.
from odb_api import export_workbook, exports
from odb_api.export_package import ArquivoPacote, MetadadosPacote, montar_pacote
from odb_semantics.periods import PeriodError, parse_period

FormatoTabelas = Literal["csv", "xlsx", "parquet"]
CONTRACT = "odb-export-bi/1.0.0"
CONTAS_CONTRACT = "odb-export-bi-contas/1.0.0"
TOTAL_KEY = "total"
BREAKDOWN_COLUMN = "desagregacao_key"
NOT_DETAILED = "(não detalhado)"
# Estados em que a linha tem número (os demais deixam o valor vazio).
WITH_VALUE = frozenset(
    {
        "valid",
        "true_zero",
        "rounded_zero",
        "partial_sum",
        "partial_period",
        # Agregação no tempo (odb_semantics.query.TIME_AGGREGATION_STATUS). A composição
        # pode sair vazia quando alguma variação é de -100% ou menos; o valor vazio do fato
        # continua sendo a verdade da linha.
        "derived_sum",
        "derived_mean",
        "derived_last",
        "derived_compound",
    }
)

FACT = "fato_observacao"
DIM_INDICATOR = "dim_indicador"
DIM_TERRITORY = "dim_territorio"
DIM_PERIOD = "dim_periodo"
DIM_BREAKDOWN = "dim_desagregacao"
DIM_STATUS = "dim_status_valor"

# Colunas da linha plana que viram atributos da própria linha do fato.
_ROW_ATTRIBUTES = ("nivel", "grao", "tipo", "block_id", "source_table_id", "fase", "release_id")


@dataclass(frozen=True, slots=True)
class BiContext:
    """O que o pacote precisa além das linhas planas."""

    kpi_id: str
    kpi_label: str
    indicator: Mapping[str, Any]
    unit: str
    correction: str | None
    release_id: str
    dims: Sequence[str]
    labels: Mapping[str, str]
    categories: Mapping[str, Mapping[str, Any]]
    geographies: Sequence[Mapping[str, Any]]


def indicator_key(kpi_id: str, correction: str | None) -> str:
    """Chave do indicador no pacote: o KPI, mais a correção de preços quando houver."""
    return f"{kpi_id}@{correction}" if correction else kpi_id


def hierarchical_dims(ctx: BiContext, data: pl.DataFrame) -> list[str]:
    """Classificações em que o pacote leva pai e filho juntos (fora o Total).

    É o caso em que somar as categorias conta em dobro e achatar níveis de profundidade
    variável confundiria o BI; aí a classificação vai em floco de neve. Categorias de um
    mesmo nível, mesmo com pais na fonte, continuam na estrela.
    """
    out = []
    for dim in ctx.dims:
        column = f"{dim}_category_key"
        if column not in data.columns:
            continue
        exported = set(data.get_column(column).drop_nulls().unique().to_list())
        for key in exported:
            if _non_total_ancestors(ctx, key) & exported:
                out.append(dim)
                break
    return out


def _non_total_ancestors(ctx: BiContext, key: str) -> set[str]:
    found: set[str] = set()
    parent = ctx.categories.get(key, {}).get("parent_category_key")
    while parent and parent not in found and parent in ctx.categories:
        if not ctx.categories[parent].get("is_total"):
            found.add(parent)
        parent = ctx.categories[parent].get("parent_category_key")
    return found


def breakdown_key_expr(dims: Sequence[str], columns: Sequence[str]) -> pl.Expr:
    """Chave da desagregação: chaves de categoria presentes, em ordem de classificação.

    A ordem não depende da escolha de dimensões na tela; sem categoria, ``total``.
    """
    parts = [pl.col(f"{d}_category_key") for d in sorted(dims) if f"{d}_category_key" in columns]
    if not parts:
        return pl.lit(TOTAL_KEY)
    joined = pl.concat_str(parts, separator="|", ignore_nulls=True)
    return pl.when(joined.is_null() | (joined == "")).then(pl.lit(TOTAL_KEY)).otherwise(joined)


def build_tables(
    data: pl.DataFrame, ctx: BiContext, legend: Mapping[str, str]
) -> tuple[dict[str, pl.DataFrame], list[dict[str, str]], list[str]]:
    """Tabelas do pacote, relações e classificações em floco de neve."""
    ind_key = indicator_key(ctx.kpi_id, ctx.correction)
    keyed = data.with_columns(
        pl.lit(ind_key).alias("indicador_key"),
        breakdown_key_expr(ctx.dims, data.columns).alias("desagregacao_key"),
    )
    attributes = [c for c in _ROW_ATTRIBUTES if c in keyed.columns]
    originals = [c for c in keyed.columns if c.endswith("_nome_original")]
    fact = keyed.select(
        "row_id",
        "indicador_key",
        pl.col("geography_key").alias("territorio_key"),
        pl.col("periodo").alias("periodo_key"),
        "desagregacao_key",
        pl.col("status").alias("status_key"),
        "valor",
        "value_exact",
        *attributes,
        *originals,
    )
    snow = hierarchical_dims(ctx, data)
    tables: dict[str, pl.DataFrame] = {
        FACT: fact,
        DIM_INDICATOR: _indicator(ctx, ind_key),
        DIM_TERRITORY: _territories(keyed, ctx),
        DIM_PERIOD: period_calendar(keyed.get_column("periodo").unique().to_list()),
        DIM_BREAKDOWN: _breakdowns(keyed, ctx, snow),
        DIM_STATUS: _statuses(keyed.get_column("status").unique().to_list(), legend),
    }
    relations = [
        _relation(FACT, "indicador_key", DIM_INDICATOR, "indicador_key"),
        _relation(FACT, "territorio_key", DIM_TERRITORY, "territorio_key"),
        _relation(FACT, "periodo_key", DIM_PERIOD, "periodo_key"),
        _relation(FACT, "desagregacao_key", DIM_BREAKDOWN, "desagregacao_key"),
        _relation(FACT, "status_key", DIM_STATUS, "status_key"),
    ]
    for dim in snow:
        name = f"dim_categoria_{dim}"
        tables[name] = _category_table(keyed, ctx, dim)
        relations.append(_relation(DIM_BREAKDOWN, f"{dim}_category_key", name, "category_key"))
    return tables, relations, snow


def _relation(src: str, src_col: str, dst: str, dst_col: str) -> dict[str, str]:
    return {
        "de_tabela": src,
        "de_coluna": src_col,
        "para_tabela": dst,
        "para_coluna": dst_col,
        "cardinalidade": "muitos_para_um",
        "direcao_filtro": "unica",
    }


def _indicator(ctx: BiContext, key: str) -> pl.DataFrame:
    ind = ctx.indicator
    caveats = ind.get("caveats") or []
    return pl.DataFrame(
        {
            "indicador_key": [key],
            "kpi_id": [ctx.kpi_id],
            "kpi": [ctx.kpi_label],
            "indicator_id": [ind.get("indicator_id")],
            "nome": [ind.get("name")],
            "descricao": [ind.get("description")],
            "unidade": [ctx.unit],
            "aditividade": [ind.get("additivity")],
            "somavel": [ind.get("additivity") == "additive"],
            "agregacao_tempo": [ind.get("time_aggregation")],
            "dataset_id": [ind.get("dataset_id")],
            "tabela_origem": [ind.get("source_table_id")],
            "variavel_origem": [ind.get("source_variable_id")],
            "variavel_origem_nome": [ind.get("source_variable_name")],
            "licenca": [ind.get("license_id")],
            "link_oficial": [ind.get("reference_url")],
            "ressalvas": ["; ".join(str(c) for c in caveats) or None],
            "correcao": [ctx.correction],
            "release_id": [ctx.release_id],
        },
        schema_overrides={
            k: pl.String
            for k in (
                "indicator_id",
                "nome",
                "descricao",
                "aditividade",
                "agregacao_tempo",
                "dataset_id",
                "tabela_origem",
                "variavel_origem",
                "variavel_origem_nome",
                "licenca",
                "link_oficial",
                "ressalvas",
                "correcao",
            )
        },
    )


def _territories(data: pl.DataFrame, ctx: BiContext) -> pl.DataFrame:
    """Territórios do recorte com a hierarquia desnormalizada (estrela).

    Para cada nível ancestral presente (inclusive o próprio), duas colunas:
    ``<nível>_key`` e ``<nível>_nome``, da mais ampla à mais detalhada.
    """
    seen = data.select("geography_key", "territorio", "uf").unique("geography_key")
    by_key: dict[str, dict[str, Any]] = {}
    levels: dict[str, tuple[int, str]] = {}
    for row in ctx.geographies:
        entry = by_key.setdefault(
            row["geography_key"],
            {
                "nivel_id": row["level_id"],
                "nivel": row["level_name"],
                "nivel_ordem": row["level_rank"],
                "codigo": row["territory_code"],
                "nome": row["name"],
                "parent_key": row["parent_key"],
                "uf_sigla": row["uf_abbreviation"],
                "ancestors": {},
            },
        )
        level = row.get("ancestor_level")
        if level and level not in entry["ancestors"]:
            entry["ancestors"][level] = (row["ancestor_key"], row["ancestor_name"])
            levels.setdefault(level, (int(row["ancestor_rank"] or 0), row["ancestor_level_name"]))
    ordered = sorted(levels, key=lambda lv: (levels[lv][0], lv))
    out: dict[str, list[Any]] = {
        c: []
        for c in (
            "territorio_key",
            "nome",
            "nivel_id",
            "nivel",
            "nivel_ordem",
            "codigo",
            "uf_sigla",
            "parent_key",
        )
    }
    for level in ordered:
        out[f"{level}_key"] = []
        out[f"{level}_nome"] = []
    for key, name, uf in seen.sort("geography_key").iter_rows():
        found = by_key.get(key)
        out["territorio_key"].append(key)
        out["nome"].append(found["nome"] if found else name)
        out["nivel_id"].append(found["nivel_id"] if found else key.split(":", 1)[0])
        out["nivel"].append(found["nivel"] if found else None)
        out["nivel_ordem"].append(found["nivel_ordem"] if found else None)
        out["codigo"].append(found["codigo"] if found else key.split(":", 1)[-1])
        out["uf_sigla"].append((found["uf_sigla"] if found else None) or uf)
        out["parent_key"].append(found["parent_key"] if found else None)
        for level in ordered:
            anc = found["ancestors"].get(level) if found else None
            out[f"{level}_key"].append(anc[0] if anc else None)
            out[f"{level}_nome"].append(anc[1] if anc else None)
    return pl.DataFrame(out, schema_overrides={c: pl.String for c in out if c != "nivel_ordem"})


def period_calendar(codes: Sequence[str]) -> pl.DataFrame:
    """Calendário só com os períodos usados, pelas mesmas regras da Gold (ADR-0013)."""
    out: dict[str, list[Any]] = {
        c: []
        for c in (
            "periodo_key",
            "grao",
            "ano",
            "semestre",
            "trimestre",
            "mes",
            "inicio",
            "fim",
            "rotulo",
            "rotulo_curto",
        )
    }
    for code in sorted(codes):
        try:
            p = parse_period(code)
        except PeriodError:
            # Período fora dos formatos do calendário (ex.: edição plurianual): fica com o
            # próprio código e sem datas; nada é inventado.
            values: list[Any] = [code, "outro", None, None, None, None, None, None, code, code]
        else:
            values = [
                code,
                p.grain,
                p.year,
                p.semester,
                p.quarter,
                p.month,
                p.start,
                p.end,
                p.label,
                p.short_label,
            ]
        for column, value in zip(out, values, strict=True):
            out[column].append(value)
    frame = pl.DataFrame(
        out,
        schema={
            "periodo_key": pl.String,
            "grao": pl.String,
            "ano": pl.Int32,
            "semestre": pl.Int16,
            "trimestre": pl.Int16,
            "mes": pl.Int16,
            "inicio": pl.Date,
            "fim": pl.Date,
            "rotulo": pl.String,
            "rotulo_curto": pl.String,
        },
    )
    return frame.with_columns(
        pl.col("inicio").fill_null(date(9999, 12, 31)).rank("dense").cast(pl.Int32).alias("ordem")
    )


def _breakdowns(data: pl.DataFrame, ctx: BiContext, snow: Sequence[str]) -> pl.DataFrame:
    """Uma linha por combinação usada; uma coluna por classificação (estrela)."""
    dims = [d for d in ctx.dims if f"{d}_category_key" in data.columns]
    category_columns = [f"{d}_category_key" for d in dims]
    combos = data.select([BREAKDOWN_COLUMN, *category_columns]).unique(
        BREAKDOWN_COLUMN, maintain_order=True
    )
    out: dict[str, list[Any]] = {"desagregacao_key": [], "rotulo": []}
    for dim in dims:
        if dim in snow:
            out[f"{dim}_category_key"] = []
        else:
            out[ctx.labels.get(dim, dim)] = []
            out[f"{dim}_codigo"] = []
            out[f"{dim}_category_key"] = []
            out[f"{dim}_total"] = []
            out[f"{dim}_ordem"] = []
    out["is_total"] = []
    out["non_total_count"] = []
    out["classificacoes"] = []
    for row in combos.sort("desagregacao_key").iter_rows(named=True):
        parts: list[str] = []
        non_total = 0
        detailed: list[str] = []
        for dim in dims:
            key = row[f"{dim}_category_key"]
            cat = ctx.categories.get(key, {}) if key else {}
            label = ctx.labels.get(dim, dim)
            if key:
                detailed.append(dim)
                parts.append(f"{label}: {cat.get('name', key)}")
                non_total += 0 if cat.get("is_total") else 1
            out[f"{dim}_category_key"].append(key)
            if dim not in snow:
                out[label].append(cat.get("name", key) if key else NOT_DETAILED)
                out[f"{dim}_codigo"].append(key.split(":", 1)[1] if key else None)
                out[f"{dim}_total"].append(bool(cat.get("is_total")) if key else None)
                out[f"{dim}_ordem"].append(cat.get("sort_order") if key else None)
        out["desagregacao_key"].append(row["desagregacao_key"])
        out["rotulo"].append(" · ".join(parts) or "Total")
        out["is_total"].append(non_total == 0)
        out["non_total_count"].append(non_total)
        out["classificacoes"].append("|".join(sorted(detailed)) or None)
    schema: dict[str, Any] = {}
    for column in out:
        if column.endswith("_total") or column == "is_total":
            schema[column] = pl.Boolean
        elif column.endswith("_ordem"):
            schema[column] = pl.Int32
        elif column == "non_total_count":
            schema[column] = pl.Int16
        else:
            schema[column] = pl.String
    return pl.DataFrame(out, schema=schema)


def _category_table(data: pl.DataFrame, ctx: BiContext, dim: str) -> pl.DataFrame:
    """Categorias de uma classificação hierárquica (floco de neve), com os ancestrais.

    Os pais entram mesmo sem linha no fato, para toda ``parent_category_key`` existir.
    """
    in_fact = set(data.get_column(f"{dim}_category_key").drop_nulls().to_list())
    keys = set(in_fact)
    pending = list(keys)
    while pending:
        parent = ctx.categories.get(pending.pop(), {}).get("parent_category_key")
        if parent and parent not in keys and parent in ctx.categories:
            keys.add(parent)
            pending.append(parent)
    rows = sorted(
        (ctx.categories.get(k, {"category_key": k}) for k in keys),
        key=lambda c: (c.get("sort_order") or 0, c["category_key"]),
    )
    return pl.DataFrame(
        {
            "category_key": [c["category_key"] for c in rows],
            "classificacao_id": [dim] * len(rows),
            "classificacao": [ctx.labels.get(dim, dim)] * len(rows),
            "codigo": [c["category_key"].split(":", 1)[-1] for c in rows],
            "nome": [c.get("name") for c in rows],
            "nome_oficial": [c.get("official_name") for c in rows],
            "parent_category_key": [
                p if (p := c.get("parent_category_key")) in keys else None for c in rows
            ],
            "nivel": [c.get("depth") for c in rows],
            "is_total": [bool(c.get("is_total")) for c in rows],
            "no_fato": [c["category_key"] in in_fact for c in rows],
            "ordem": [c.get("sort_order") for c in rows],
        },
        schema_overrides={
            "nome": pl.String,
            "nome_oficial": pl.String,
            "parent_category_key": pl.String,
            "nivel": pl.Int16,
            "ordem": pl.Int32,
        },
    )


def _statuses(present: Sequence[str], legend: Mapping[str, str]) -> pl.DataFrame:
    codes = list(legend) + sorted(set(present) - set(legend))
    return pl.DataFrame(
        {
            "status_key": codes,
            "descricao": [
                legend.get(c, "estado sem descrição; consulte metadados.json") for c in codes
            ],
            "tem_valor": [c in WITH_VALUE for c in codes],
        }
    )


# ------------------------------------------------------------------ arquivo


def render_bi(
    data: pl.DataFrame,
    meta: Mapping[str, Any],
    ctx: BiContext,
    pacote: MetadadosPacote,
    *,
    formato: FormatoTabelas = "csv",
) -> bytes:
    """ZIP com fato e dimensões no formato pedido, relações, Power Query e metadados."""
    legend = meta.get("legenda_status") or _legend_from_dictionary(pacote.dicionario)
    tables, relations, snow = build_tables(data, ctx, legend)
    if formato == "xlsx":
        tables, relations = _usar_nomes_abas(tables, relations)
    model = "floco_de_neve" if snow else "estrela"
    package = {
        "contrato": CONTRACT,
        "modelo": model,
        "classificacoes_floco_de_neve": list(snow),
        "tabelas": _table_summary(tables),
        "relacionamentos": relations,
        "chave_desagregacao": (
            "chaves de categoria das classificações detalhadas, em ordem alfabética da "
            f"classificação, unidas por '|'; '{TOTAL_KEY}' quando nenhuma é detalhada"
        ),
    }
    capa = replace(
        pacote.capa,
        como_usar=[*pacote.capa.como_usar, *como_usar(ctx, snow, relations, formato)],
    )
    present = set(data.get_column("status").drop_nulls().to_list())
    return _package(
        tables,
        relations,
        replace(
            pacote,
            capa=capa,
            dicionario=table_dictionary(
                tables,
                labels={ctx.labels.get(d, d) for d in ctx.dims},
                values={f"{FACT}.status_key": _legend_text(legend, present)},
            ),
            extras={**pacote.extras, "pacote_bi": package},
        ),
        formato,
    )


def render_contas_bi(
    fact: pl.DataFrame,
    dimensions: Mapping[str, pl.DataFrame],
    meta: Mapping[str, Any],
    pacote: MetadadosPacote,
    *,
    formato: FormatoTabelas = "csv",
) -> bytes:
    """Estrela das contas. Cada dimensão começa pela chave usada no fato."""
    tables = {"fato_pagamento": fact, **dimensions}
    relations = [
        _relation("fato_pagamento", dim.columns[0], name, dim.columns[0])
        for name, dim in dimensions.items()
    ]
    if formato == "xlsx":
        tables, relations = _usar_nomes_abas(tables, relations)
    package = {
        "contrato": CONTAS_CONTRACT,
        "modelo": "estrela",
        "tabelas": _table_summary(tables),
        "relacionamentos": relations,
    }
    return _package(
        tables,
        relations,
        replace(
            pacote,
            capa=replace(
                pacote.capa,
                como_usar=[*_abrir_pacote(relations, formato), *pacote.capa.como_usar],
            ),
            dicionario=table_dictionary(tables),
            # O que as contas registram do recorte (release, filtros, regras) segue no JSON.
            extras={**pacote.extras, **meta, "linhas": fact.height, "pacote_bi": package},
        ),
        formato,
    )


def _usar_nomes_abas(
    tabelas: Mapping[str, pl.DataFrame], relacoes: Sequence[Mapping[str, str]]
) -> tuple[dict[str, pl.DataFrame], list[dict[str, str]]]:
    """Usa os mesmos nomes na capa, no dicionário e nos relacionamentos do Excel."""
    abas = export_workbook.nomes_abas(tabelas)
    return {abas[nome]: tabela for nome, tabela in tabelas.items()}, [
        {**r, "de_tabela": abas[r["de_tabela"]], "para_tabela": abas[r["para_tabela"]]}
        for r in relacoes
    ]


def _table_summary(tables: Mapping[str, pl.DataFrame]) -> dict[str, Any]:
    return {
        name: {"linhas": table.height, "colunas": list(table.columns)}
        for name, table in tables.items()
    }


_NOMES_FORMATOS = {"csv": "CSV", "parquet": "Parquet", "xlsx": "XLSX"}


def _package(
    tables: Mapping[str, pl.DataFrame],
    relations: Sequence[Mapping[str, str]],
    pacote: MetadadosPacote,
    formato: FormatoTabelas,
) -> bytes:
    """Arquivos de dados do pacote BI dentro do ZIP comum das exportações."""
    arquivos: list[ArquivoPacote] = []
    abas = None
    nome_formato = _NOMES_FORMATOS[formato]
    if formato == "xlsx":
        livro, abas = export_workbook.render_workbook_tabelas(tables, pacote)
        arquivos.append(
            ArquivoPacote("modelo.xlsx", livro, "Planilha XLSX com fato, dimensões e metadados.")
        )
    else:
        for nome, tabela in tables.items():
            linhas = f"{tabela.height} {'linha' if tabela.height == 1 else 'linhas'}"
            dados = io.BytesIO()
            if formato == "csv":
                tabela.write_csv(dados, include_bom=True, date_format="%Y-%m-%d")
            else:
                tabela.write_parquet(dados)
            arquivos.append(
                ArquivoPacote(
                    f"{nome}.{formato}",
                    dados.getvalue(),
                    f"Tabela {nome} em {nome_formato}, {linhas}.",
                )
            )
    arquivos += [
        ArquivoPacote(
            "relacionamentos.json",
            json.dumps(relations, ensure_ascii=False, indent=2).encode(),
            "Ligações entre as abas." if formato == "xlsx" else "Ligações entre as tabelas.",
        ),
        ArquivoPacote(
            "power_query.m",
            power_query(tables, formato, abas=abas).encode(),
            f"Consultas do Power Query para {nome_formato}, uma por tabela.",
        ),
    ]
    return montar_pacote(arquivos, pacote, incluir_metadados_xlsx=formato != "xlsx")


def _texto_m(texto: str) -> str:
    """Protege aspas e sequências de escape em nomes de colunas e arquivos."""
    return '"' + texto.replace("#(", "#(#)(").replace('"', '""') + '"'


def _consulta_csv(nome: str, tabela: pl.DataFrame) -> list[str]:
    tipos = []
    for coluna, tipo in tabela.schema.items():
        if tipo.is_numeric():
            destino = "Int64.Type" if tipo.is_integer() else "type number"
            tipos.append(f"{{{_texto_m(coluna)}, {destino}}}")
    linhas = [
        f"    Fonte = Csv.Document(File.Contents(Pasta & {_texto_m(nome + '.csv')}), "
        '[Delimiter=",", Encoding=65001, QuoteStyle=QuoteStyle.Csv]),',
        "    Cabecalhos = Table.PromoteHeaders(Fonte, [PromoteAllScalars=true])",
    ]
    if not tipos:
        return [*linhas, "in", "    Cabecalhos"]
    linhas[-1] += ","
    lista = "{" + ", ".join(tipos) + "}"
    return [
        *linhas,
        f'    Tipos = Table.TransformColumnTypes(Cabecalhos, {lista}, [Culture="en-US"])',
        "in",
        "    Tipos",
    ]


def power_query(
    tables: Mapping[str, pl.DataFrame],
    formato: FormatoTabelas = "csv",
    *,
    abas: Mapping[str, str] | None = None,
) -> str:
    """Consultas M para ler as tabelas na pasta descompactada."""
    linhas = [
        "// Power Query (Power BI / Excel). Descompacte o ZIP e troque o caminho abaixo.",
        "// Crie uma consulta em branco para cada bloco 'Consulta:' e cole o trecho dela.",
        "",
        "// Consulta: Pasta (parâmetro)",
        '"C:\\caminho\\da\\pasta\\" meta [IsParameterQuery=true, Type="Text"]',
        "",
    ]
    if formato == "xlsx" and abas is None:
        abas = export_workbook.nomes_abas(tables)
    for nome, tabela in tables.items():
        consulta = abas[nome] if formato == "xlsx" and abas is not None else nome
        linhas += [f"// Consulta: {consulta}", "let"]
        if formato == "csv":
            linhas += _consulta_csv(nome, tabela)
        elif formato == "parquet":
            arquivo = _texto_m(f"{nome}.parquet")
            linhas += [
                f"    Fonte = Parquet.Document(File.Contents(Pasta & {arquivo}))",
                "in",
                "    Fonte",
            ]
        else:
            linhas += [
                '    Fonte = Excel.Workbook(File.Contents(Pasta & "modelo.xlsx"), true),',
                f'    Aba = Fonte{{[Item={_texto_m(consulta)}, Kind="Sheet"]}}[Data]',
                "in",
                "    Aba",
            ]
        linhas.append("")
    return "\n".join(linhas)


def _abrir_pacote(relations: Sequence[Mapping[str, str]], formato: FormatoTabelas) -> list[str]:
    """Passos para abrir o pacote no BI, iguais para os KPIs e para as contas."""
    instrucoes = {
        "csv": "Cada tabela vem em CSV (UTF-8, ponto decimal, datas AAAA-MM-DD). "
        "Importe os códigos como texto para preservar zeros à esquerda.",
        "parquet": "Cada tabela vem em Parquet, com os tipos das colunas definidos.",
        "xlsx": "Abra modelo.xlsx. A planilha XLSX traz uma aba por tabela e os metadados.",
    }
    return [
        "Descompacte o ZIP numa pasta.",
        instrucoes[formato],
        "Abra power_query.m. Crie uma consulta em branco para cada bloco e troque o caminho "
        "da pasta.",
        "Crie os relacionamentos de muitos para um indicados em relacionamentos.json. "
        "O filtro segue da dimensão para o fato.",
        *(
            f"Ligue {r['de_tabela']}.{r['de_coluna']} a {r['para_tabela']}.{r['para_coluna']}."
            for r in relations
        ),
    ]


def como_usar(
    ctx: BiContext,
    snow: Sequence[str],
    relations: Sequence[Mapping[str, str]],
    formato: FormatoTabelas = "csv",
) -> list[str]:
    """Como abrir o pacote e as regras de soma deste indicador (vai na capa)."""
    if snow:
        names = ", ".join(f"{d} ({ctx.labels.get(d, d)})" for d in snow)
        model = (
            f"Modelo em floco de neve em {names}. Cada hierarquia tem uma tabela própria. "
            "A coluna parent_category_key indica o pai. Não some pai e filho juntos."
        )
    else:
        model = (
            "Modelo em estrela: o território traz a hierarquia em colunas e há uma coluna "
            "por classificação."
        )
    if ctx.indicator.get("additivity") == "additive":
        sums = [
            "Este indicador é somável, mas somar tudo conta em dobro: o fato traz o Total "
            "junto com as categorias.",
            "Para o total, filtre dim_desagregacao[is_total] = verdadeiro. Ou fique só com as "
            "categorias de uma classificação.",
            "Não some níveis territoriais diferentes (município com UF) nem períodos de grãos "
            "diferentes.",
        ]
    else:
        sums = [
            "Este indicador NÃO é somável (percentual, taxa, média ou índice).",
            "Não use SOMA nas medidas: mostre o valor de cada linha. Somar territórios, "
            "categorias ou períodos produz números sem sentido.",
        ]
    return [
        *_abrir_pacote(relations, formato),
        model,
        *sums,
        "Valor vazio nunca é zero. O motivo está em status_key (veja dim_status_valor).",
        "Use value_exact (texto) quando precisar de todas as casas publicadas.",
        "Chaves: territorio_key (ex.: uf:35), periodo_key (ex.: 2024, 2024M05, 2024T2), "
        "indicador_key (KPI) e desagregacao_key (categorias, ou 'total').",
        "Pacotes do mesmo release podem ser empilhados num modelo só, sem repetir chaves.",
        f"'{NOT_DETAILED}' indica classificação que não foi detalhada naquela parte.",
    ]


# ------------------------------------------------------------------ dicionário

_SOURCE = "Open Data Brasil — contrato de exportação"

# Colunas do pacote com o mesmo significado de uma coluna da exportação plana.
_FLAT_NAME = {
    "territorio_key": "geography_key",
    "periodo_key": "periodo",
    "status_key": "status",
    "uf_sigla": "uf",
    "inicio": "periodo_inicio",
    "fim": "periodo_fim",
    "rotulo_curto": "periodo_rotulo",
}
# Colunas planas com definição em ``exports._column_definition`` usadas com o próprio nome.
_FLAT_COLUMNS = frozenset(
    {
        "row_id", "valor", "value_exact", "nivel", "grao", "tipo", "block_id", "indicator_id",
        "kpi_id", "release_id", "source_table_id", "fase", "territorio", "periodo", "uf",
        "geography_key",
        "status", "ano", "periodo_inicio", "periodo_fim", "periodo_rotulo",
    }
)  # fmt: skip
# Colunas próprias do pacote, descritas pelo que este módulo e o das contas fazem.
_DEFINITIONS = {
    "indicador_key": "Chave do indicador: o KPI, com a correção de preços quando houver.",
    "desagregacao_key": "Categorias da linha, em ordem de classificação, unidas por '|'; "
    "'total' quando nenhuma é detalhada.",
    "lente_key": "Lente das contas públicas. As lentes não se somam.",
    "orgao_key": "Órgão e unidade gestora, juntos.",
    "favorecido_key": "Favorecido, pelo par código e nome. Não use só o código ou o nome.",
    "dim_indicador.kpi": "Nome do KPI.",
    "dim_indicador.nome": "Nome do indicador.",
    "dim_indicador.descricao": "Descrição do indicador.",
    "dim_indicador.unidade": "Unidade efetiva, incluindo correção de preços quando solicitada.",
    "dim_indicador.aditividade": "Se o indicador pode ser somado (additive ou non_additive).",
    "dim_indicador.somavel": "Verdadeiro quando o indicador é somável (aditivo).",
    "dim_indicador.agregacao_tempo": "Como o indicador se comporta entre períodos.",
    "dim_indicador.dataset_id": "Identificador do conjunto de dados de origem.",
    "dim_indicador.tabela_origem": "Tabela oficial de origem.",
    "dim_indicador.variavel_origem": "Variável na tabela oficial.",
    "dim_indicador.variavel_origem_nome": "Nome da variável na tabela oficial.",
    "dim_indicador.licenca": "Licença da fonte.",
    "dim_indicador.link_oficial": "Endereço oficial de referência.",
    "dim_indicador.ressalvas": "Ressalvas do indicador.",
    "dim_indicador.correcao": "Correção de preços aplicada; vazio quando não há.",
    "dim_territorio.nome": "Nome do território no release consultado.",
    "dim_territorio.nivel_id": "Identificador do nível territorial.",
    "dim_territorio.nivel": "Nível territorial.",
    "dim_territorio.nivel_ordem": "Posição do nível, do mais amplo ao mais detalhado.",
    "dim_territorio.codigo": "Código do território.",
    "dim_territorio.parent_key": "Chave do território imediatamente acima.",
    "dim_territorio.uf_codigo": "Código da UF.",
    "dim_territorio.regiao_codigo": "Código da grande região.",
    "dim_periodo.semestre": "Semestre do período; vazio quando não se aplica.",
    "dim_periodo.trimestre": "Trimestre do período; vazio quando não se aplica.",
    "dim_periodo.mes": "Mês do período; vazio quando não se aplica.",
    "dim_periodo.rotulo": "Rótulo do período.",
    "dim_periodo.ordem": "Posição do período na ordem das datas de início.",
    "dim_desagregacao.rotulo": "Categorias da linha por extenso; 'Total' quando não há detalhe.",
    "dim_desagregacao.is_total": "Verdadeiro quando nenhuma categoria detalhada difere do Total.",
    "dim_desagregacao.non_total_count": "Quantas classificações da linha estão fora do Total.",
    "dim_desagregacao.classificacoes": "Classificações detalhadas na linha.",
    "dim_status_valor.descricao": "O que significa o estado do valor.",
    "dim_status_valor.tem_valor": "Verdadeiro nos estados em que a linha tem número.",
    "fato_pagamento.valor": "Valor em reais nominais; preserve os negativos.",
    "fato_pagamento.situacao_territorial": "Situação do território no lançamento.",
    "fato_pagamento.classe_pagamento": "Classe do favorecido no pagamento; define a "
    "elegibilidade para rankings.",
    "fato_pagamento.elegivel_ranking": "Falso em agregados, fluxos dentro da União, bancos "
    "pagadores, sigilosos e sem informação.",
    "fato_pagamento.fonte_valor": "Fonte do montante.",
    "fato_pagamento.tipo_transferencia": "Tipo de transferência.",
    "fato_pagamento.tipo_favorecido": "Tipo de favorecido.",
    "fato_pagamento.exercicio": "Ano do orçamento da ação.",
    "fato_pagamento.funcao": "Código da função.",
    "fato_pagamento.subfuncao": "Código da subfunção.",
    "fato_pagamento.programa": "Código do programa.",
    "fato_pagamento.acao": "Código da ação.",
    "fato_pagamento.grupo_despesa": "Código do grupo de despesa.",
    "fato_pagamento.modalidade": "Código da modalidade de aplicação.",
    "fato_pagamento.elemento": "Código do elemento de despesa.",
    "fato_pagamento.linhas_fonte": "Quantas linhas da fonte formam a linha.",
    "dim_orgao.orgao_codigo": "Código do órgão.",
    "dim_orgao.orgao": "Nome do órgão.",
    "dim_orgao.ug_codigo": "Código da unidade gestora.",
    "dim_orgao.ug": "Nome da unidade gestora.",
    "dim_orgao.superior_codigo": "Código do órgão superior.",
    "dim_orgao.superior": "Nome do órgão superior.",
    "dim_favorecido.codigo": "Código do favorecido como publicado; o CPF vem mascarado.",
    "dim_favorecido.nome": "Nome do favorecido como publicado.",
    "dim_favorecido.classe": "Classe do favorecido.",
    "dim_favorecido.pessoa_fisica": "Verdadeiro quando o favorecido é pessoa física.",
    "dim_lente.nome": "Nome da lente.",
    "dim_lente.descricao": "O que a lente mede.",
}
# Colunas de ``dim_categoria_<classificação>`` (floco de neve).
_CATEGORY_DEFINITIONS = {
    "category_key": "Chave da categoria no release, com identificador da classificação.",
    "classificacao_id": "Identificador da classificação.",
    "classificacao": "Nome da classificação.",
    "codigo": "Código da categoria.",
    "nome": "Nome da categoria.",
    "nome_oficial": "Nome oficial da categoria.",
    "parent_category_key": "Categoria imediatamente acima. Não some pai e filho juntos.",
    "nivel": "Profundidade da categoria na hierarquia.",
    "is_total": "Verdadeiro na linha do Total da classificação.",
    "no_fato": "Falso quando a categoria entra só para completar a hierarquia.",
    "ordem": "Ordem da categoria na classificação.",
}


def _definition(table: str, column: str, labels: set[str]) -> str | None:
    """Definição da coluna; ``None`` quando não há uma (nenhuma é inventada)."""
    if table.startswith("dim_categoria_"):
        return _CATEGORY_DEFINITIONS.get(column)
    if known := _DEFINITIONS.get(f"{table}.{column}") or _DEFINITIONS.get(column):
        return known
    if flat := _flat_column(table, column, labels):
        return exports._column_definition(flat)
    if table == DIM_BREAKDOWN and column.endswith("_ordem"):
        return "Ordem da categoria na classificação."
    if table == DIM_TERRITORY:
        for suffix, what in (("_key", "Chave"), ("_nome", "Nome")):
            if column.endswith(suffix):
                level = column.removesuffix(suffix)
                return f"{what} do território de nível '{level}' que contém este."
    return None


def _flat_column(table: str, column: str, labels: set[str]) -> str | None:
    """Coluna da exportação plana que tem o mesmo significado, se houver."""
    name = _FLAT_NAME.get(column, column)
    if (
        name in _FLAT_COLUMNS
        or column in labels
        or column.endswith(("_category_key", "_nome_original"))
    ):
        return name
    if table == DIM_BREAKDOWN:
        for suffix, like in (("_codigo", "_code"), ("_total", "_e_total")):
            if column.endswith(suffix):
                return column.removesuffix(suffix) + like
    return None


def _readable_type(dtype: pl.DataType) -> str:
    """Tipo em pt-BR, com o tipo físico entre parênteses."""
    if dtype == pl.Boolean:
        name = "lógico"
    elif dtype.is_integer():
        name = "inteiro"
    elif dtype.is_numeric():
        name = "decimal"
    elif dtype.is_temporal():
        name = "data"
    else:
        name = "texto"
    return f"{name} ({dtype})"


def table_dictionary(
    tables: Mapping[str, pl.DataFrame],
    *,
    labels: set[str] | None = None,
    values: Mapping[str, str | None] | None = None,
) -> list[dict[str, Any]]:
    """Dicionário das colunas das tabelas do pacote, como ``<tabela>.<coluna>``."""
    return [
        {
            "campo": f"{table}.{column}",
            "tipo": _readable_type(dtype),
            "definicao": _definition(table, column, labels or set()),
            "valores": (values or {}).get(f"{table}.{column}"),
            "fonte": _SOURCE,
        }
        for table, frame in tables.items()
        for column, dtype in frame.schema.items()
    ]


def _legend_from_dictionary(dictionary: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Estados e descrições da coluna ``valores`` da linha ``status`` do dicionário."""
    for row in dictionary:
        if row.get("campo") == "status" and row.get("valores"):
            # As descrições podem ter ";": só separa antes do próximo código de estado.
            parts = re.split(r";\s+(?=[a-z_]+: )", str(row["valores"]))
            pairs = (part.partition(": ") for part in parts)
            return {code: text for code, found, text in pairs if found}
    return {}


def _legend_text(legend: Mapping[str, str], present: set[str]) -> str | None:
    """``valid: valor publicado; …`` só com os estados presentes no arquivo."""
    return "; ".join(f"{k}: {v}" for k, v in legend.items() if k in present) or None
