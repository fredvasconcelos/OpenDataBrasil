"""Exportações de KPIs (§19.3, ADR-0068): CSV, XLSX, Parquet, JSON e pacote BI.

Todo download sai no pacote ZIP do contrato ``odb-export/2.0.0`` (``export_package``):
capa em PDF, arquivos de dados, metadados em planilha e em JSON, e SHA-256.

* CSV: ``dados.csv``, UTF-8 com BOM, para abrir no Excel;
* XLSX: ``dados.xlsx``, com os dados e as abas de metadados;
* Parquet: ``dados.parquet``, com os metadados no rodapé (chave ``odb_metadata``);
* JSON: ``dados.json``, uma lista de linhas.

Os dados planos por endereço (ADR-0067) ficam fora do ZIP: ``render`` devolve o arquivo
puro, com todas as colunas do contrato ``flat_schema``.

Valores ausentes ficam vazios, nunca zero, e a coluna ``status`` diz o motivo
(por exemplo ``suppressed`` para o ``X`` do IBGE).
"""

from __future__ import annotations

import io
import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import urlencode

import polars as pl

from odb_api.dictionaries import DictionaryEntryOut
from odb_api.display_units import RULE_TEXT, RULE_VERSION, UNCHANGED, export_block
from odb_api.export_package import (
    PACKAGE_CONTRACT,
    SITE,
    ArquivoPacote,
    Capa,
    MetadadosPacote,
    data_legivel,
    metadados_json,
    montar_pacote,
)
from odb_api.export_workbook import WorkbookLimitError, render_workbook
from odb_api.kpis import Observation
from odb_api.schemas import ExportFormat, Provenance, TableVersionOut
from odb_api.source_identifiers import official_variable_id
from odb_processing.categorical import (
    ENCODING_CAVEAT_PREFIX,
    ORIGIN_CAVEAT_PREFIX,
    read_encoding,
)
from odb_semantics import SemanticError
from odb_semantics.geography import LEVELS_BY_ID
from odb_semantics.periods import PeriodError, parse_period

# Tipo do que cada rota entrega. ``parquet`` é o arquivo puro dos dados planos (ADR-0067);
# dentro do pacote do portal vale sempre ``PACKAGE_MEDIA_TYPE``.
PACKAGE_MEDIA_TYPE = "application/zip"
MEDIA_TYPES: dict[str, str] = {
    "csv": PACKAGE_MEDIA_TYPE,
    "parquet": "application/vnd.apache.parquet",
    "xlsx": PACKAGE_MEDIA_TYPE,
    "json": PACKAGE_MEDIA_TYPE,
}

# Iguais em todas as linhas: no pacote do portal ficam na capa e nos metadados.
CONSTANT_COLUMNS = ("kpi_id", "indicator_id", "release_id")

STATUS_LEGEND: dict[str, str] = {
    "valid": "valor publicado",
    "true_zero": "zero publicado",
    "rounded_zero": "zero por arredondamento",
    "derived_sum": "soma calculada a partir dos valores publicados",
    "derived_mean": "média calculada a partir dos valores publicados",
    "derived_last": "valor do último período publicado",
    "derived_compound": "composição das variações publicadas",
    "partial_sum": "soma parcial dos componentes disponíveis; consulte as notas e métodos",
    "partial_period": "período em andamento, calculado até o último dado publicado",
    "incomplete_period": "período incompleto: falta parte dos dados, fica sem valor",
    "suppressed": "suprimido pela fonte (X): ausente, não é zero",
    "not_available": "não disponível (...)",
    "not_applicable": "não se aplica (..)",
    "range_code": "faixa de valores com significado próprio da tabela; sem número",
    "conversion_error": "texto da fonte não reconhecido como número",
    "absent": "combinação não publicada",
}
# No acervo documental, uma definição ausente vem descrita por estes textos.
_LACUNAS = ("não localizad", "não inventad")

_NIVEIS = {
    "regiao": "Grandes Regiões",
    "uf": "Unidades da Federação",
    "regiao_intermediaria": "Regiões Geográficas Intermediárias",
    "regiao_imediata": "Regiões Geográficas Imediatas",
    "municipio": "Municípios",
    "territorio_quilombola": "Territórios Quilombolas",
    "territorio_quilombola_uf": "Territórios Quilombolas por Unidade da Federação",
    "terra_indigena": "Terras Indígenas",
    "terra_indigena_uf": "Terras Indígenas por Unidade da Federação",
    "coordenacao_regional_funai": "Coordenações Regionais da Funai",
    "regiao_metropolitana": "Regiões Metropolitanas (recorte até 2020)",
}
_GRAOS = {"mes": "mês", "trimestre": "trimestre", "semestre": "semestre", "ano": "ano"}
_TIPOS = {
    pl.String: "texto",
    pl.Boolean: "lógico",
    pl.Date: "data",
    pl.Null: "sem valores",
}
_MAX_PERIODOS = 3  # no subtítulo; acima disso, mostra o intervalo


class ExportTooLargeError(ValueError):
    """Resultado acima do limite de linhas da exportação."""


@contextmanager
def limite_planilha() -> Iterator[None]:
    """Converte o limite do Excel em erro de exportação (HTTP 413) nos dois modelos."""
    try:
        yield
    except WorkbookLimitError as exc:
        raise ExportTooLargeError(str(exc)) from exc


def exact_text(value: Decimal | float | int) -> str:
    """Valor exato como texto decimal, sem zeros à direita (ADR-0053, D-R1).

    O tipo do valor tem 13 casas; o texto mostra o número, sem os zeros que a escala
    acrescenta (``10``, ``12.4086331``), e nunca passa por float.
    """
    exact = value if isinstance(value, Decimal) else Decimal(str(value))
    text = format(exact, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def row_limit(kpi_id: str, default: int) -> int:
    """Aplica os 200 mil autorizados em 18/11/2026 apenas aos dois KPIs LSPA.

    A auditoria D0 encontrou 162.675 e 137.592 linhas por UF/produto. As seis
    medidas municipais do PIB e os demais KPIs conservam o limite padrão.
    """
    return 200_000 if kpi_id in {"safra_estimada", "safra_area_colhida"} else default


def frame(
    observations: Sequence[Observation],
    *,
    dims: Sequence[str],
    labels: Mapping[str, str],
    category_names: Mapping[str, str],
    ufs: Mapping[str, str | None],
    unit: str,
    series: Mapping[str, Any] | None = None,
) -> pl.DataFrame:
    """Formato longo: território, período, uma coluna por dimensão, valor e estado.

    Numa série unificada (ADR-0052, ``series``), cada linha diz também a fase da tabela
    de origem e o nome original da categoria naquela fase; o valor é sempre o original.
    """
    data: dict[str, list[Any]] = {
        "geography_key": [o.geography_key for o in observations],
        "territorio": [o.name for o in observations],
        "uf": [ufs.get(o.geography_key) for o in observations],
        "periodo": [o.period for o in observations],
    }
    for i, dim in enumerate(dims):
        data[labels.get(dim, dim)] = [category_names[o.combo[i]] for o in observations]
    values = [o.value for o in observations]
    # Contagens saem como inteiros; razões e áreas mantêm as casas publicadas.
    # Publicados vêm em Decimal; derivados por média (ADR-0017) podem vir em float.
    integral = all(
        v is None
        or (v == v.to_integral_value() if isinstance(v, Decimal) else float(v).is_integer())
        for v in values
    )
    integral = integral and all(v is None or -(2**63) <= v < 2**63 for v in values)
    data["valor"] = [None if v is None else (int(v) if integral else float(v)) for v in values]
    data["status"] = [o.status for o in observations]
    data["unidade"] = [unit] * len(observations)
    # O número auxiliar pode perder precisão; esta coluna conserva o Decimal recebido.
    data["value_exact"] = [None if v is None else exact_text(v) for v in values]
    data["source_table_id"] = [o.source for o in observations]
    if series:
        regimes = {f["tabela"]: f["regime"] for f in series["fases"]}
        data["fase"] = [regimes.get(str(o.source)) for o in observations]
    for i, dim in enumerate(dims):
        data[f"{dim}_code"] = [o.combo[i].split(":", 1)[1] for o in observations]
        data[f"{dim}_category_key"] = [o.combo[i] for o in observations]
        if series and dim == series["classification_id"]:
            originais = series["originais"]
            data[f"{dim}_nome_original"] = [
                originais.get(o.combo[i], {}).get(str(o.source)) for o in observations
            ]
    return pl.DataFrame(
        data, schema_overrides={"valor": pl.Int64 if integral else pl.Float64, "uf": pl.String}
    )


def tag(data: pl.DataFrame, *, level: str, grain: str, kind: str) -> pl.DataFrame:
    """Colunas da exportação ampliada (B5): nível, grão e tipo (publicado ou derivado)."""
    return data.with_columns(
        pl.lit(level).alias("nivel"), pl.lit(grain).alias("grao"), pl.lit(kind).alias("tipo")
    ).select(["nivel", "grao", *data.columns[:4], *data.columns[4:], "tipo"])


def concat(frames: Sequence[pl.DataFrame]) -> pl.DataFrame:
    """Junta as partes; contagens inteiras e médias decimais viram decimal juntas."""
    if len(frames) == 1:
        return frames[0]
    return pl.concat(list(frames), how="diagonal_relaxed")


def merge_provenance(items: Sequence[Provenance], release_id: str) -> Provenance:
    """Une tabelas de todas as partes; recusa releases ou versões contraditórios."""
    versions: dict[str, TableVersionOut] = {}
    for item in items:
        if item.release_id != release_id:
            raise SemanticError("a exportação recebeu partes de releases diferentes")
        for table in item.tables:
            previous = versions.get(table.table_id)
            if previous and previous.delta_version != table.delta_version:
                raise SemanticError("a exportação recebeu versões divergentes da mesma tabela")
            versions[table.table_id] = table
    return items[0].model_copy(
        update={
            "tables": list(versions.values()),
            "derived": any(p.derived for p in items),
            "truncated": any(p.truncated for p in items),
            **{
                field: getattr(items[0], field)
                if len({getattr(item, field) for item in items}) == 1
                else None
                for field in ("correction", "correction_label", "price_base")
            },
        }
    )


def metadata(
    *,
    kpi: Mapping[str, Any],
    indicator: Mapping[str, Any],
    dataset: Mapping[str, Any] | None,
    filters: Mapping[str, Any],
    provenance: Provenance,
    rows: int,
    documentation: DictionaryEntryOut | None = None,
    blocks: Sequence[Mapping[str, Any]] = (),
    data: pl.DataFrame | None = None,
    labels: Mapping[str, str] | None = None,
    display: Mapping[str, Any] | None = None,
    series: Mapping[str, Any] | None = None,
    territory: str | None = None,
    conference: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Metadados que acompanham a exportação.

    ``data`` são as linhas exportadas: o dicionário, as categorias e os estados descritos
    são só os que estão nelas. ``labels`` é o rótulo de cada classificação, o mesmo de
    ``frame``; ``territory``, o nome do recorte; ``conference``, a conferência da soma dos
    municípios (ADR-0067), quando o release a tem.
    """
    data = pl.DataFrame() if data is None else data
    dim_labels = dict(labels or {})
    encoded = read_encoding(
        indicator.get("caveats", ()) or (),
        table_id=indicator.get("source_table_id"),
        variable_id=indicator.get("source_variable_id"),
    )
    codes, origin = encoded if encoded is not None else (None, None)
    presentation = export_block(str(indicator.get("unit") or ""), display)
    if codes is not None:
        presentation.update(
            declaracao="Valores nominais codificados; rótulos originais no dicionário "
            "de codificação (ADR-0055).",
            abreviacao_na_exibicao="não",
            fator_unidade=None,
            unidade_base=None,
            regra_exibicao="Código nominal, sem escala, ordenação ou agregação.",
        )
    generated = datetime.now(UTC).isoformat()
    tables = _official_tables(data, indicator, dataset, documentation)
    links = _exported_links(documentation, {t["tabela"] for t in tables})
    sources = [
        {
            "source_id": "dataset",
            "produtor": _producer(dataset, links),
            "url": (dataset or {}).get("reference_url") or indicator.get("reference_url"),
            "edicao": None,
            "secao": None,
            "afirmacao": "Fonte do indicador exportado",
            "licenca": (dataset or {}).get("license_name") or (dataset or {}).get("license_id"),
        }
    ]
    methods = [
        {
            "method_id": "exportacao_periodos_separados_v1",
            "tipo": "operacao_portal",
            "definicao": "Consulta das observações do release fixado pelos filtros indicados",
            "metodo": "Períodos separados. O acumulado e a soma sazonal do gráfico não são "
            "aplicados ao arquivo.",
            "universo": "Recorte exportado",
            "limites": "Sem nova regra de agregação",
            "lacunas": None,
        },
        {
            "method_id": RULE_VERSION,
            "tipo": "exibicao_portal",
            "definicao": "Escala da unidade e abreviação dos valores na tela (ADR-0047)",
            "metodo": RULE_TEXT,
            "universo": "Tooltips, mapa e legenda, gráfico e tabela do portal",
            "limites": UNCHANGED,
            "lacunas": None,
        },
    ]
    if documentation:
        sources.extend(
            {
                "source_id": f"dataset:{link['dataset']}:v{link['variavel']}",
                "produtor": link["fonte_produtora"],
                "url": link["referencia_url"],
                "edicao": link["disponibilidade_fonte"],
                "secao": link["titulo_tabela"],
                "afirmacao": link["notas_fonte"],
                "licenca": link["licenca"],
            }
            for link in links
        )
        for method in documentation.methods:
            methods.append(
                {
                    "method_id": method["id"],
                    "tipo": "sintese_documental_parcial",
                    "definicao": method["conceito"],
                    "metodo": method["metodo"],
                    "universo": method["universo"],
                    "limites": method["limites"],
                    "lacunas": method["lacunas"],
                }
            )
            sources.extend(
                {
                    "source_id": f"{method['id']}:{i}",
                    "produtor": "Referência oficial",
                    "url": source["url"],
                    "edicao": source.get("edicao"),
                    "secao": source.get("secao"),
                    "afirmacao": source.get("afirmacao_sustentada"),
                    "licenca": None,
                }
                for i, source in enumerate(method["fontes"], 1)
            )
    if codes is not None:
        methods[1]["limites"] = presentation["declaracao"]
        methods.append(
            {
                "method_id": "nominal/1",
                "tipo": "codificacao_nominal",
                "definicao": "ADR-0055: código estável por variável, reversível pelo dicionário",
                "metodo": _nominal_text(codes),
                "limites": "Sem ordem, magnitude ou agregação; ausências não são categorias.",
            }
        )
    return {
        "gerado_em": generated,
        "artifact": {
            "generator_name": "Open Data Brasil",
            "generator_url": "https://opendatabrasil.org",
            "generator_role": "geracao_do_arquivo",
            "schema_version": PACKAGE_CONTRACT,
            "generated_at": generated,
        },
        "kpi": dict(kpi),
        "exibicao": presentation,
        **(
            {
                "codificacao": {
                    "version": "nominal/1",
                    "labels": codes,
                    "ordered": False,
                    "aggregatable": False,
                    **({"origin_contract": origin} if origin is not None else {}),
                    "original_text": "Texto original conservado no release; "
                    "rótulo recuperável em labels",
                }
            }
            if codes is not None
            else {}
        ),
        "indicador": {
            k: indicator.get(k)
            for k in (
                "indicator_id",
                "name",
                "description",
                "unit",
                "additivity",
                "source_table_id",
                "source_variable_id",
                "source_variable_name",
                "reference_url",
                "caveats",
                "time_aggregation",
            )
        }
        | {"source_variable_id": official_variable_id(indicator)},
        "fonte": dict(dataset) if dataset else None,
        "filtros": dict(filters),
        "release": provenance.model_dump(),
        "linhas": rows,
        "blocos": list(blocks),
        # A ficha inteira fica em /api/v1/dictionaries/{entry_id}; aqui, só a referência.
        "documentacao": {
            "entry_id": documentation.entry_id,
            "version": documentation.version,
            "documentary_status": documentation.documentary_status,
        }
        if documentation
        else None,
        "recorte_nome": territory,
        "tabelas_oficiais": tables,
        "classificacoes": dim_labels,
        "dicionario": _dictionary(data),
        "categorias": _categories(data, dim_labels, documentation),
        "fontes": sources,
        "metodos": methods,
        "serie_unificada": {
            "adr": "ADR-0052",
            "serie": series["serie"],
            "fases": [
                {
                    "tabela": f["tabela"],
                    "periodos": f["periodos"],
                    "regime": f["regime"],
                    "mudanca": f.get("quebra"),
                }
                for f in series["fases"]
            ],
            "regra_categorias": series.get("regra", {}),
            "nota": "Cada valor é o da tabela de origem da linha (source_table_id). Categorias "
            "equivalentes aparecem com um rótulo só; o nome original de cada fase está em "
            "<dimensão>_nome_original.",
        }
        if series
        else None,
        "conferencia": dict(conference) if conference else None,
        # Descrição de todos os estados, para a dimensão de estados do pacote BI. Não vai
        # aos arquivos: neles, o dicionário descreve só os estados presentes.
        "legenda_status": STATUS_LEGEND,
    }


def _producer(dataset: Mapping[str, Any] | None, links: Sequence[Mapping[str, Any]]) -> str | None:
    """Instituição que publica: a do catálogo ou a da ficha; um identificador não é nome."""
    if found := (dataset or {}).get("produtor"):
        return str(found)
    source_id = (dataset or {}).get("source_id")
    named = (link.get("fonte_produtora") for link in links)
    return next((str(name) for name in named if name and name != source_id), None)


def _exported_links(
    documentation: DictionaryEntryOut | None, tables: set[str]
) -> list[dict[str, Any]]:
    """Ligações documentais das tabelas exportadas; todas, se nenhuma coincidir."""
    links = documentation.links if documentation else []
    return [link for link in links if str(link["tabela"]) in tables] or links


def _official_tables(
    data: pl.DataFrame,
    indicator: Mapping[str, Any],
    dataset: Mapping[str, Any] | None,
    documentation: DictionaryEntryOut | None,
) -> list[dict[str, Any]]:
    """Tabelas de origem das linhas, com o título oficial quando a ficha ou o catálogo o têm."""
    own = indicator.get("source_table_id")
    exported = (
        [str(t) for t in data["source_table_id"].drop_nulls().unique().sort()]
        if "source_table_id" in data.columns
        else []
    )
    titles = {
        str(link["tabela"]): link.get("titulo_tabela")
        for link in (documentation.links if documentation else [])
    }
    return [
        {
            "tabela": table,
            "titulo": titles.get(table)
            or ((dataset or {}).get("title") if table == str(own) else None),
        }
        for table in exported or ([str(own)] if own else [])
    ]


def _readable_type(dtype: pl.DataType) -> str:
    """Tipo em pt-BR com o tipo físico: ``inteiro (Int64)``."""
    if dtype.is_integer():
        name = "inteiro"
    elif dtype.is_numeric():
        name = "decimal"
    else:
        name = _TIPOS.get(dtype.base_type(), "outro")
    return f"{name} ({dtype})"


def _dictionary(data: pl.DataFrame) -> list[dict[str, Any]]:
    """Uma entrada por coluna de ``data``; ``status`` descreve só os estados presentes."""
    present = set(data["status"].unique().to_list()) if "status" in data.columns else set()
    order = [*STATUS_LEGEND, *sorted(present - STATUS_LEGEND.keys())]
    states = "; ".join(
        f"{code}: {STATUS_LEGEND.get(code, 'estado sem descrição')}"
        for code in order
        if code in present
    )
    return [
        {
            "campo": column,
            "tipo": _readable_type(dtype),
            "definicao": _column_definition(column),
            "valores": (states or None) if column == "status" else None,
            "fonte": "Open Data Brasil — contrato de exportação",
        }
        for column, dtype in data.schema.items()
    ]


def _categories(
    data: pl.DataFrame, labels: Mapping[str, str], documentation: DictionaryEntryOut | None
) -> list[dict[str, Any]]:
    """Categorias presentes em ``data``, na ordem em que aparecem.

    A definição só entra quando a fonte a traz; texto de lacuna do acervo não é definição.
    """
    tables = (
        set(data["source_table_id"].drop_nulls().unique().cast(pl.String).to_list())
        if "source_table_id" in data.columns
        else set()
    )
    official: dict[tuple[str, str], dict[str, Any]] = {}
    # As tabelas exportadas primeiro: o mesmo código pode estar em várias.
    for code in sorted(
        documentation.codes if documentation else [], key=lambda c: c["tabela"] not in tables
    ):
        entry = official.setdefault(
            (f"c{code['classificacao']}", code["codigo"]),
            {"fonte": code["fonte"], "definicao": None},
        )
        text = (code["definicao_oficial"] or "").strip()
        located = text and not any(gap in text.casefold() for gap in _LACUNAS)
        if located and entry["definicao"] is None:
            entry.update(definicao=text, fonte=code["fonte"])
    out = []
    for column in data.columns:
        dim = column.removesuffix("_code")
        # ``<dim>_category_key`` separa as colunas de categoria de um rótulo terminado igual.
        if dim == column or f"{dim}_category_key" not in data.columns:
            continue
        label = labels.get(dim, dim)
        names = pl.col(label) if label in data.columns else pl.lit(None, dtype=pl.String)
        pairs = (
            data.select(pl.col(column).alias("codigo"), names.alias("rotulo"))
            .drop_nulls("codigo")
            .unique("codigo", keep="first", maintain_order=True)
        )
        for code_id, name in pairs.iter_rows():
            found = official.get((dim, code_id), {})
            out.append(
                {
                    "classificacao": dim,
                    "classificacao_nome": label,
                    "codigo": code_id,
                    "rotulo": name,
                    "definicao": found.get("definicao"),
                    "fonte": found.get("fonte"),
                }
            )
    return out


def _nominal_text(codes: Mapping[str, int]) -> str:
    """Códigos nominais por extenso: ``0 = Não; 1 = Sim``."""
    ordered = sorted(codes.items(), key=lambda item: item[1])
    return "; ".join(f"{code} = {label}" for label, code in ordered)


def _column_definition(column: str) -> str:
    """Definições do contrato; campos desconhecidos ficam sem interpretação inventada."""
    definitions = {
        "geography_key": "Chave territorial do release, com tipo de unidade.",
        "territorio": "Nome do território no release consultado.",
        "uf": "Sigla da UF quando aplicável; vazio não é uma UF inferida.",
        "regiao": "Nome da grande região do município no release consultado.",
        "periodo": "Código do período: 2024, 2024S1, 2024T2 ou 2024M05.",
        "valor": "Valor numérico auxiliar; use value_exact para preservar a representação decimal.",
        "value_exact": "Valor recebido como texto decimal, sem conversão para float.",
        "status": "Estado do valor; ausência e sigilo não equivalem a zero.",
        "unidade": "Unidade efetiva, incluindo correção de preços quando solicitada.",
        "source_table_id": "Tabela de origem informada pela observação; nulo se não disponível.",
        "fase": "Série unificada (ADR-0052): fase da tabela de origem (lista, base ou definição).",
        "block_id": "Parte da consulta a que a linha pertence (blocos, em metadados.json).",
        "row_id": "Identificador único da linha neste arquivo.",
        "indicator_id": "Identificador do indicador semântico.",
        "kpi_id": "Identificador do KPI solicitado.",
        "release_id": "Release fixado para todas as partes do arquivo.",
        "nivel": "Nível territorial consultado.",
        "grao": "Grão temporal efetivamente consultado.",
        "tipo": "Publicado ou derivado conforme a consulta executada.",
        "periodo_inicio": "Primeiro dia do período (calendário da ADR-0013); vazio fora dele.",
        "periodo_fim": "Último dia do período; vazio fora do calendário.",
        "periodo_rotulo": "Rótulo curto do período, como no portal (ex.: jan 2024, T2 2024).",
        "ano": "Ano do período; vazio fora do calendário.",
    }
    if column.endswith("_code"):
        return (
            "Chave textual da categoria na classificação indicada; o rótulo sai em coluna própria."
        )
    if column.endswith("_category_key"):
        return "Chave da categoria no release, com identificador da classificação."
    if column.endswith("_e_total"):
        return (
            "Verdadeiro na linha do Total da classificação; filtre falso para somar categorias "
            "sem contar o Total (dados planos, ADR-0067)."
        )
    if column.endswith("_nome_original"):
        return (
            "Nome da categoria na tabela de origem da linha; difere do rótulo quando a série "
            "agrupou categorias equivalentes (ADR-0052)."
        )
    return definitions.get(column, "Rótulo de categoria da dimensão; códigos em coluna própria.")


# ------------------------------------------------------------------ capa e pacote


def _join(items: Sequence[str]) -> str:
    """``a, b e c``."""
    return " e ".join([", ".join(items[:-1]), items[-1]] if len(items) > 1 else items)


def _count(total: int, singular: str, plural: str) -> str:
    return f"{total:,} {singular if total == 1 else plural}".replace(",", ".")


def _levels(filters: Mapping[str, Any]) -> list[str]:
    level = filters.get("level")
    return [level] if isinstance(level, str) else list(level or [])


def _level_name(level: str) -> str:
    known = LEVELS_BY_ID.get(level)
    return _NIVEIS.get(level) or (known.name if known else level)


def _period_names(codes: Sequence[str]) -> list[str]:
    """Rótulos curtos em ordem de calendário; código fora do calendário fica como está."""
    known, others = [], []
    for code in codes:
        try:
            period = parse_period(code)
        except PeriodError:
            others.append(code)
        else:
            known.append((period.start, period.end, period.short_label))
    return [label for _, _, label in sorted(known)] + sorted(others)


def _period_summary(codes: Sequence[str]) -> str:
    """Poucos períodos, todos; muitos, o intervalo e a quantidade (pode haver lacunas)."""
    names = _period_names(codes)
    if len(names) <= _MAX_PERIODOS:
        return _join(names)
    return f"{names[0]} a {names[-1]} ({len(names)} períodos)"


def _readable_filters(meta: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Filtros do pedido com rótulos; só os que foram aplicados."""
    filters, labels = meta["filtros"], meta["classificacoes"]
    out: list[tuple[str, str]] = []
    if levels := _levels(filters):
        out.append(("Níveis territoriais", _join([_level_name(level) for level in levels])))
    if within := filters.get("within"):
        name = meta.get("recorte_nome")
        out.append(("Território", f"{name} ({within})" if name else str(within)))
    by_grain = filters.get("periods_by_grain") or {}
    periods = filters.get("periods")
    if isinstance(periods, (list, tuple)) and periods:
        out.append(("Períodos", _join(_period_names(periods))))
    elif periods and not by_grain:
        out.append(("Períodos", "todos os publicados"))
    out.extend(
        (f"Períodos por {_GRAOS.get(grain, grain)}", _join(_period_names(codes)))
        for grain, codes in by_grain.items()
    )
    grain = filters.get("grains") or filters.get("grain")
    if grains := [grain] if isinstance(grain, str) else list(grain or []):
        out.append(("Agrupamento no tempo", _join([_GRAOS.get(g, g) for g in grains])))
    if dimensions := filters.get("dimensions"):
        out.append(("Detalhamento", _join([labels.get(d, d) for d in dimensions])))
    if categories := filters.get("categories"):
        names = {(c["classificacao"], c["codigo"]): c["rotulo"] for c in meta["categorias"]}
        chosen: dict[str, list[str]] = {}
        for key in categories:
            dim, _, code = key.partition(":")
            chosen.setdefault(dim, []).append(names.get((dim, code)) or key)
        text = "; ".join(f"{labels.get(d, d)}: {_join(items)}" for d, items in chosen.items())
        out.append(("Categorias", text))
    if correction := filters.get("correction"):
        out.append(("Correção de preços", str(meta["release"]["correction_label"] or correction)))
    return out


def _official_source(meta: Mapping[str, Any]) -> str:
    """Produtor e tabelas de origem, com o endereço oficial."""
    dataset, source = meta["fonte"] or {}, meta["fontes"][0]
    producer = dataset.get("produtor_sigla") or source["produtor"] or dataset.get("source_id")
    tables = "; ".join(_table_title(table) for table in meta["tabelas_oficiais"])
    text = " — ".join(part for part in (producer, tables) if part)
    return ". ".join(part for part in (text, source["url"]) if part) or (
        "Não informada nos metadados deste release."
    )


def _table_title(table: Mapping[str, Any]) -> str:
    title = str(table["titulo"] or "").strip().rstrip(".")
    return f"{title} (tabela {table['tabela']})" if title else f"Tabela {table['tabela']}"


def _citation(meta: Mapping[str, Any]) -> str:
    """Citação pronta. Parte sem campo nos metadados é omitida, nunca suposta."""
    parts = [
        str(meta["fontes"][0]["produtor"] or "").rstrip("."),
        "; ".join(_table_title(table) for table in meta["tabelas_oficiais"]),
        f"Dados obtidos via Open Data Brasil ({SITE}), "
        f"release {meta['release']['release_id'][:8]}, "
        f"em {data_legivel(meta['gerado_em']).split()[0]}",
    ]
    return ". ".join(part for part in parts if part) + "."


def _license(meta: Mapping[str, Any]) -> str:
    dataset = meta["fonte"] or {}
    name = str(dataset.get("license_name") or dataset.get("license_id") or "").rstrip(".")
    text = ". ".join(part for part in (name, dataset.get("conditions")) if part)
    return text or "Não informada nos metadados; consulte a fonte oficial."


def _summary(meta: Mapping[str, Any], data: pl.DataFrame) -> list[str]:
    indicator = meta["indicador"]
    size = [_count(data.height, "linha", "linhas")]
    if "geography_key" in data.columns:
        territories = data["geography_key"].n_unique()
        size.append(_count(territories, "território", "territórios"))
    if "periodo" in data.columns:
        size.append(_count(data["periodo"].n_unique(), "período", "períodos"))
    if meta["categorias"]:
        size.append(_count(len(meta["categorias"]), "categoria", "categorias"))
    description = str(indicator.get("description") or "").strip()
    unit = f" Unidade: {indicator['unit']}." if indicator.get("unit") else ""
    return [*([description] if description else []), f"O arquivo tem {_join(size)}.{unit}"]


def _series_notices(meta: Mapping[str, Any]) -> list[str]:
    """Quebras da série unificada (ADR-0052) que estão dentro do arquivo."""
    exported = {table["tabela"] for table in meta["tabelas_oficiais"]}
    phases = (meta["serie_unificada"] or {}).get("fases", [])
    inside = [phase for phase in phases if str(phase["tabela"]) in exported]
    # A mudança descrita numa fase é em relação à anterior: a primeira não tem quebra.
    return [
        f"Quebra de série em {_period_names(phase['periodos'][:1])[0]} "
        f"(tabela {phase['tabela']}): {phase['mudanca']}"
        for phase in inside[1:]
        if phase["mudanca"]
    ]


def _calculation_notices(meta: Mapping[str, Any]) -> list[str]:
    """O que o Open Data Brasil calculou e o que não se pode somar."""
    release, indicator = meta["release"], meta["indicador"]
    out = []
    if release["correction_label"]:
        base = f", a preços de {release['price_base']}" if release["price_base"] else ""
        out.append(
            f"Valores corrigidos por {release['correction_label']}{base}. A correção é cálculo "
            "do Open Data Brasil, não da fonte oficial."
        )
    if release["derived"]:
        out.append(
            "Parte dos valores foi calculada pelo Open Data Brasil a partir dos publicados. "
            "O estado de cada linha (status) diz quais."
        )
    if indicator.get("additivity") == "non_additive":
        out.append("Este indicador não é somável: não some territórios, categorias nem períodos.")
    checked = (meta["conferencia"] or {}).get("classe")
    if "municipio" in _levels(meta["filtros"]):
        if checked == "soma_confere":
            out.append(
                "Conferência da soma: neste release, a soma dos municípios é igual ao valor "
                "oficial em todas as linhas comparadas."
            )
        elif checked == "soma_diverge":
            out.append(
                "Conferência da soma: neste release, a soma dos municípios difere do valor "
                "oficial em parte das linhas comparadas. Para outro nível, use o valor "
                "publicado nele."
            )
    return out


def _notices(meta: Mapping[str, Any], data: pl.DataFrame) -> list[str]:
    """Avisos da capa, só os que valem para este arquivo."""
    out = [*_series_notices(meta), *_calculation_notices(meta)]
    if "status" in data.columns and "valor" in data.columns:
        hidden = data.filter(pl.col("status") == "suppressed").height
        empty = data["valor"].null_count() - hidden
        if hidden:
            out.append(
                f"{_count(hidden, 'valor suprimido', 'valores suprimidos')} pela fonte (sigilo). "
                "Célula vazia não é zero."
            )
        if empty > 0:
            out.append(
                f"{_count(empty, 'valor ausente', 'valores ausentes')} por outros motivos. "
                "Célula vazia não é zero; o estado da linha (status) diz o motivo."
            )
    if codes := (meta.get("codificacao") or {}).get("labels"):
        out.append(
            f"Os números são códigos de categorias: {_nominal_text(codes)}. "
            "Não some, não ordene e não calcule média."
        )
    else:
        out.append(
            "A coluna valor pode arredondar números muito longos. A coluna value_exact traz "
            "todas as casas recebidas da fonte."
        )
    if missing := sum(c["definicao"] is None for c in meta["categorias"]):
        out.append(
            f"{_count(missing, 'categoria', 'categorias')} sem definição oficial localizada "
            "na fonte."
        )
    out.extend(
        str(note)
        for note in meta["indicador"].get("caveats") or ()
        if not str(note).startswith((ENCODING_CAVEAT_PREFIX, ORIGIN_CAVEAT_PREFIX))
    )
    return out


_EMPTY = "Célula vazia não é zero: a coluna status diz o motivo."
_HOW_TO: dict[str, tuple[str, ...]] = {
    "csv": (
        "Extraia o ZIP e abra dados.csv. O texto está em UTF-8, com vírgula entre as colunas "
        "e ponto nos decimais.",
        "No Excel em português, use Dados > De Texto/CSV e escolha a localidade Inglês "
        "(Estados Unidos), para o ponto decimal ser lido certo.",
        "Importe as colunas de código como texto, para não perder zeros à esquerda.",
        _EMPTY,
    ),
    "xlsx": (
        "Extraia o ZIP e abra dados.xlsx. Os dados estão na aba dados; as outras abas "
        "explicam o arquivo.",
        _EMPTY,
    ),
    "parquet": (
        "Extraia o ZIP e leia dados.parquet com Python, R, DuckDB ou Power BI. As colunas já "
        "vêm com o tipo certo.",
        "Os metadados também estão dentro do arquivo, na chave odb_metadata do rodapé.",
        "Valor nulo não é zero: a coluna status diz o motivo.",
    ),
    "json": (
        "Extraia o ZIP e leia dados.json: uma lista com um objeto por linha.",
        "Valor null não é zero: o campo status diz o motivo.",
    ),
}


def _panel_url(meta: Mapping[str, Any]) -> str | None:
    """Painel do portal no mesmo indicador, nível, detalhamento e território."""
    filters = meta["filtros"]
    kpi_id, levels = meta["kpi"].get("kpi_id"), _levels(filters)
    if not kpi_id or not levels:
        return None
    query = {"kpi": kpi_id, "nivel": levels[0]}
    if dimensions := filters.get("dimensions"):
        query["dim"] = ",".join(dimensions)
    if within := filters.get("within"):
        query["territorio"] = within
    return f"{SITE}/estatisticas/painel?{urlencode(query, safe=':,')}"


def _provenance(
    meta: Mapping[str, Any], request: Mapping[str, Any] | None
) -> list[tuple[str, str]]:
    """Campo e valor legíveis; o pedido vai em JSON, pronto para repetir."""
    release, indicator, display = meta["release"], meta["indicador"], meta["exibicao"]
    kpi, document = meta["kpi"], meta["documentacao"] or {}
    correction = (release["correction_label"], release["price_base"])
    rows: list[tuple[str, Any]] = [
        ("Contrato", PACKAGE_CONTRACT),
        ("Gerado em", data_legivel(meta["gerado_em"])),
        ("Release", release["release_id"]),
        *(
            (f"Tabela {table['table_id']}", f"versão Delta {table['delta_version']}")
            for table in release["tables"]
        ),
        ("KPI (kpi_id)", kpi.get("kpi_id")),
        ("Indicador (indicator_id)", indicator.get("indicator_id")),
        ("Nome do indicador", indicator.get("name")),
        ("Tabela oficial", ", ".join(table["tabela"] for table in meta["tabelas_oficiais"])),
        ("Variável oficial", indicator.get("source_variable_id")),
        ("Nome da variável oficial", indicator.get("source_variable_name")),
        *((f"Filtro: {name}", value) for name, value in _readable_filters(meta)),
        *(
            (
                f"Parte {block['block_id']}",
                f"{_level_name(block['level'])}; {_count(block['rows'], 'linha', 'linhas')}; "
                + (
                    _join([meta["classificacoes"].get(d, d) for d in block["dimensions"]])
                    or "Total"
                ),
            )
            for block in (meta["blocos"] if len(meta["blocos"]) > 1 else ())
        ),
        ("Correção de preços", " — base ".join(str(part) for part in correction if part)),
        ("Unidade publicada", display["unidade_publicada"]),
        ("Unidade base", display["unidade_base"]),
        ("Fator da unidade", display["fator_unidade"]),
        ("Abreviação na tela do portal", display["abreviacao_na_exibicao"]),
        ("Regra de exibição na tela", display["regra_exibicao"]),
        ("Valores do arquivo", display["declaracao"]),
        ("Ficha documental", document.get("entry_id")),
        ("Versão da documentação", document.get("version")),
    ]
    if request is not None:
        body = json.dumps(request, ensure_ascii=False, separators=(",", ":"), default=str)
        rows.append(("Pedido que refaz o arquivo (POST /api/v1/exports)", body))
    return [(name, str(value)) for name, value in rows if value not in (None, "")]


# Blocos de ``metadata`` que vão ao ``metadados.json`` com o mesmo nome. A conferência dos
# releases lê ``release``, ``indicador``, ``codificacao``, ``filtros`` e ``blocos``.
_EXTRAS = (
    "kpi",
    "indicador",
    "fonte",
    "filtros",
    "release",
    "linhas",
    "blocos",
    "exibicao",
    "codificacao",
    "documentacao",
    "serie_unificada",
    "conferencia",
)


def metadados_pacote(
    meta: Mapping[str, Any],
    data: pl.DataFrame,
    *,
    formato: str,
    pedido: Mapping[str, Any] | None = None,
) -> MetadadosPacote:
    """Metadados do pacote a partir de ``metadata`` e das colunas de ``data``.

    ``pedido`` é o corpo do ``POST /api/v1/exports`` que refaz o arquivo. No modelo estrela,
    o "como usar" fica vazio: quem monta as tabelas do pacote o escreve.
    """
    levels = _join([_level_name(level) for level in _levels(meta["filtros"])])
    periods = (
        _period_summary(data["periodo"].drop_nulls().unique().to_list())
        if "periodo" in data.columns
        else ""
    )
    dimensions = meta["filtros"].get("dimensions") or []
    detail = _join([meta["classificacoes"].get(d, d) for d in dimensions])
    where = meta.get("recorte_nome") or meta["filtros"].get("within") or ""
    subtitle = [levels, where, periods, f"por {detail}" if detail else ""]
    capa = Capa(
        titulo=str(meta["kpi"].get("label") or meta["kpi"].get("kpi_id") or "Exportação"),
        subtitulo=" · ".join(part for part in subtitle if part),
        resumo=_summary(meta, data),
        fonte=_official_source(meta),
        licenca=_license(meta),
        licenca_url=(meta["fonte"] or {}).get("license_url"),
        citacao=_citation(meta),
        release_id=meta["release"]["release_id"],
        gerado_em=meta["gerado_em"],
        filtros=_readable_filters(meta),
        avisos=_notices(meta, data),
        como_usar=() if pedido and pedido.get("modelo") == "estrela" else _HOW_TO.get(formato, ()),
        url_portal=_panel_url(meta),
    )
    return MetadadosPacote(
        capa=capa,
        dicionario=_dictionary(data),
        categorias=meta["categorias"],
        fontes=meta["fontes"],
        metodos=meta["metodos"],
        proveniencia=_provenance(meta, pedido),
        extras={key: meta[key] for key in _EXTRAS if meta.get(key) is not None},
    )


def package_columns(data: pl.DataFrame) -> pl.DataFrame:
    """Colunas do pacote do portal: sem as constantes, que ficam na capa e nos metadados."""
    drop = list(CONSTANT_COLUMNS)
    if "block_id" in data.columns and data["block_id"].n_unique() <= 1:
        drop.append("block_id")
    return data.drop(drop, strict=False)


def _csv(data: pl.DataFrame) -> bytes:
    buffer = io.BytesIO()
    data.write_csv(buffer, include_bom=True)
    return buffer.getvalue()


def _parquet(data: pl.DataFrame, metadados: str) -> bytes:
    buffer = io.BytesIO()
    data.write_parquet(buffer, metadata={"odb_metadata": metadados})
    return buffer.getvalue()


def render(data: pl.DataFrame, meta: Mapping[str, Any], fmt: Literal["csv", "parquet"]) -> bytes:
    """Arquivo puro, fora do pacote, com todas as colunas de ``data`` (dados planos, ADR-0067)."""
    if fmt == "csv":
        return _csv(data)
    footer = {key: value for key, value in meta.items() if key != "legenda_status"}
    return _parquet(data, json.dumps(footer, ensure_ascii=False, indent=2, default=str))


def render_pacote(
    data: pl.DataFrame,
    meta: Mapping[str, Any],
    fmt: ExportFormat,
    *,
    pedido: Mapping[str, Any] | None,
) -> bytes:
    """ZIP do contrato para CSV, XLSX, Parquet ou JSON; o ``bi`` sai de ``export_bi``."""
    if fmt == "bi":
        raise ValueError("o pacote BI é montado por export_bi.render_bi")
    data = package_columns(data)
    pacote = metadados_pacote(meta, data, formato=fmt, pedido=pedido)
    if fmt == "csv":
        content, description = _csv(data), "Os dados em CSV (UTF-8), uma observação por linha."
    elif fmt == "json":
        content = json.dumps(data.to_dicts(), ensure_ascii=False, default=str).encode()
        description = "Os dados em JSON, um objeto por observação."
    elif fmt == "parquet":
        # O rodapé não descreve o próprio arquivo: ele não pode conter o seu SHA-256.
        content = _parquet(data, metadados_json(pacote, ()).decode())
        description = "Os dados em Parquet, com tipos e metadados no rodapé."
    else:
        with limite_planilha():
            content = render_workbook(data, pacote)
        description = "Os dados e, nas outras abas, os metadados."
    return montar_pacote(
        [ArquivoPacote(f"dados.{fmt}", content, description)],
        pacote,
        incluir_metadados_xlsx=fmt != "xlsx",
    )
