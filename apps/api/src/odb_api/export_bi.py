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
"""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import polars as pl

from odb_semantics.periods import PeriodError, parse_period

CONTRACT = "odb-export-bi/1.0.0"
TOTAL_KEY = "total"
BREAKDOWN_COLUMN = "desagregacao_key"
NOT_DETAILED = "(não detalhado)"
# Estados em que a linha tem número (os demais deixam o valor vazio).
WITH_VALUE = frozenset({"valid", "true_zero", "rounded_zero", "derived_sum", "partial_sum"})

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


def render_bi(data: pl.DataFrame, meta: Mapping[str, Any], ctx: BiContext) -> bytes:
    """ZIP do pacote: CSV + Parquet de cada tabela, relações, Power Query, metadados e LEIAME."""
    legend = meta.get("legenda_status") or {}
    tables, relations, snow = build_tables(data, ctx, legend)
    model = "floco_de_neve" if snow else "estrela"
    package = {
        "contrato": CONTRACT,
        "modelo": model,
        "classificacoes_floco_de_neve": list(snow),
        "tabelas": {
            name: {"linhas": frame.height, "colunas": list(frame.columns)}
            for name, frame in tables.items()
        },
        "relacionamentos": relations,
        "chave_desagregacao": (
            "chaves de categoria das classificações detalhadas, em ordem alfabética da "
            f"classificação, unidas por '|'; '{TOTAL_KEY}' quando nenhuma é detalhada"
        ),
    }
    full_meta = {**meta, "pacote_bi": package}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, frame in tables.items():
            archive.writestr(f"{name}.csv", "﻿" + frame.write_csv())
            raw = io.BytesIO()
            frame.write_parquet(raw)
            archive.writestr(f"parquet/{name}.parquet", raw.getvalue())
        archive.writestr(
            "relacionamentos.json", json.dumps(relations, ensure_ascii=False, indent=2)
        )
        archive.writestr("power_query.m", power_query(tables))
        archive.writestr(
            "metadados.json", json.dumps(full_meta, ensure_ascii=False, indent=2, default=str)
        )
        archive.writestr("LEIAME.txt", readme(ctx, model, snow, relations, tables))
    return buffer.getvalue()


def power_query(tables: Mapping[str, pl.DataFrame]) -> str:
    """Consultas M, uma por tabela, lendo a pasta descompactada (Parquet, tipos prontos)."""
    lines = [
        "// Power Query (Power BI / Excel). Descompacte o ZIP e troque o caminho abaixo.",
        "// Crie uma consulta em branco para cada bloco 'Consulta:' e cole o trecho dela.",
        "// Os Parquet já vêm tipados; para usar os CSV, troque Parquet.Document por",
        '// Csv.Document(File.Contents(...), [Delimiter=",", Encoding=65001,',
        '//   QuoteStyle=QuoteStyle.Csv]) e converta os números com Culture="en-US"',
        "// (ponto decimal), para o Power BI em português não ler 12.5 como 125.",
        "",
        "// Consulta: Pasta (parâmetro)",
        '"C:\\caminho\\da\\pasta\\" meta [IsParameterQuery=true, Type="Text"]',
        "",
    ]
    for name in tables:
        lines += [
            f"// Consulta: {name}",
            "let",
            f'    Fonte = Parquet.Document(File.Contents(Pasta & "parquet\\{name}.parquet"))',
            "in",
            "    Fonte",
            "",
        ]
    return "\n".join(lines)


def readme(
    ctx: BiContext,
    model: str,
    snow: Sequence[str],
    relations: Sequence[Mapping[str, str]],
    tables: Mapping[str, pl.DataFrame],
) -> str:
    """Como abrir o pacote e as regras de soma deste indicador."""
    additive = ctx.indicator.get("additivity") == "additive"
    rel_lines = [
        f"  {r['de_tabela']}.{r['de_coluna']} → {r['para_tabela']}.{r['para_coluna']}"
        " (muitos para um)"
        for r in relations
    ]
    table_lines = [
        f"  {name}: {frame.height} {'linha' if frame.height == 1 else 'linhas'}"
        for name, frame in tables.items()
    ]
    snow_text = (
        "Floco de neve nas classificações "
        + ", ".join(f"{d} ({ctx.labels.get(d, d)})" for d in snow)
        + ": as categorias têm hierarquia e ficam em dim_categoria_<classificação>, com "
        "parent_category_key. Não some pai e filho juntos."
        if snow
        else "Estrela: território com a hierarquia em colunas e uma coluna por classificação."
    )
    sum_text = (
        "Este indicador é somável (aditivo), mas somar tudo conta em dobro: o fato traz o\n"
        "Total junto com as categorias. Filtre dim_desagregacao[is_total] = verdadeiro para\n"
        "o total, ou fique só com as categorias de uma classificação. Não some níveis\n"
        "territoriais diferentes (município com UF) nem períodos de grãos diferentes."
        if additive
        else "Este indicador NÃO é somável (percentual, taxa, média ou índice). Não use SOMA\n"
        "nas medidas: mostre o valor de cada linha. Somar territórios, categorias ou\n"
        "períodos produz números sem sentido."
    )
    return "\n".join(
        [
            "Open Data Brasil — pacote para BI (fatos e dimensões)",
            "=" * 54,
            "",
            f"KPI: {ctx.kpi_label} ({ctx.kpi_id})",
            f"Indicador: {ctx.indicator.get('name')} [{ctx.indicator.get('indicator_id')}]",
            f"Unidade: {ctx.unit}",
            f"Release: {ctx.release_id}",
            f"Contrato: {CONTRACT}",
            "",
            "MODELO",
            snow_text,
            "",
            "TABELAS",
            *table_lines,
            "Cada tabela vem em CSV (UTF-8, ponto decimal, datas AAAA-MM-DD) e em",
            "parquet/ (tipada; preferível no Power BI).",
            "",
            "RELACIONAMENTOS (também em relacionamentos.json)",
            *rel_lines,
            "Filtro em direção única, das dimensões para o fato.",
            "",
            "REGRAS DE SOMA",
            sum_text,
            "",
            "VALORES AUSENTES",
            "Valor vazio nunca é zero. O motivo está em status_key (ver dim_status_valor):",
            "suprimido pela fonte, não disponível, não se aplica etc.",
            "Use value_exact (texto) quando precisar de todas as casas publicadas.",
            "",
            "CHAVES",
            "As chaves são as da Gold do Open Data Brasil: territorio_key (ex.: uf:35),",
            "periodo_key (2024, 2024M05, 2024T2, 2024S1), indicador_key (KPI) e",
            "desagregacao_key (categorias, ou 'total'). Pacotes do MESMO release podem ser",
            "empilhados (acrescentar linhas no fato e nas dimensões, sem repetir chaves).",
            f"'{NOT_DETAILED}' indica classificação não detalhada naquele bloco.",
            "",
            "ORIGEM E LICENÇA",
            "Fonte, licença, filtros, versões das tabelas e métodos estão em metadados.json.",
            "Cite a fonte oficial e o Open Data Brasil ao reutilizar.",
            "",
            "POWER BI",
            "Descompacte, abra power_query.m, crie as consultas e os relacionamentos acima.",
            "",
        ]
    )
