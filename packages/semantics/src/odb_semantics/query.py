"""Consultas semânticas sobre a Gold publicada (§15.4, §18.4).

O planejador recebe uma consulta estruturada (indicadores, nível territorial,
recorte, períodos, desagregações e agregação opcional), aplica as regras
semânticas e produz um template SQL com parâmetros nomeados para o
``ReadEngine``. As tabelas entram só como ``{{alias}}``, resolvidas pelo
manifesto do release vigente. Nada do usuário vira SQL.

Regras aplicadas:

1. indicadores existem no release consultado;
2. indicadores declarados incompatíveis não são combinados na mesma consulta
   (por exemplo, as duas definições de população indígena);
3. o nível pedido está entre os níveis publicados do indicador;
4. só se desagrega por classificações do indicador. Classificações não pedidas
   ficam no Total, o que impede misturar totais e categorias;
5. ``sum_to`` (soma dos territórios filhos até um nível superior) só vale para
   indicadores aditivos. O resultado é marcado como derivado, nunca oficial,
   e traz os alertas do indicador.
6. ``grain`` (trimestre, semestre ou ano a partir dos meses, ADR-0013) só vale para
   fluxos (``time_aggregation = "sum"``). O período maior é a soma das partes e só
   soma os valores disponíveis e sinaliza ``partial_sum`` quando há lacunas
   (correção do mantenedor em 18/12/2026, ADR-0060). Também é derivado,
   e não se combina com ``sum_to``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from odb_semantics.geography import is_ancestor_level, level_rank
from odb_semantics.periods import GRAIN_LABELS, GRAINS

_GEOGRAPHY_KEY = re.compile(r"^[a-z_]{2,32}:[0-9A-Za-z]{1,16}$")
_PERIOD = re.compile(r"^[0-9A-Za-z]{1,16}$")
_CATEGORY = re.compile(r"^[0-9A-Za-z_\-]{1,32}$")

# Aliases das tabelas Gold usadas pelo planejador (``table_id`` no release).
OBSERVATION_TABLE = "indicator_observation"
GEOGRAPHY_TABLE = "dim_geography"
ANCESTOR_TABLE = "bridge_geography_ancestor"
BREAKDOWN_TABLE = "dim_breakdown"
PERIOD_BRIDGE_TABLE = "bridge_period_ancestor"
TABLE_ALIASES = {
    "obs": OBSERVATION_TABLE,
    "geo": GEOGRAPHY_TABLE,
    "anc": ANCESTOR_TABLE,
    "brk": BREAKDOWN_TABLE,
    "per": PERIOD_BRIDGE_TABLE,
}


class SemanticError(ValueError):
    """Consulta rejeitada por regra semântica."""


@dataclass(frozen=True, slots=True)
class IndicatorMeta:
    """Metadados de um indicador no release (lidos de ``dim_indicator``)."""

    indicator_id: str
    name: str
    unit: str
    additivity: str
    concept: str
    available_levels: tuple[str, ...]
    periods: tuple[str, ...]
    classification_ids: tuple[str, ...]
    caveats: tuple[str, ...] = ()
    incompatible_with: Mapping[str, str] = field(default_factory=dict)
    # Grãos de tempo oferecidos, do publicado ao menos detalhado (ADR-0013).
    time_grains: tuple[str, ...] = ()
    # "sum", "mean" ou "last" (ADR-0017); None: só o grão publicado.
    time_aggregation: str | None = None
    # Somente artefatos da fábrica nativa: poda redundante da dimensão de cruzamentos.
    native_breakdown_prefix: str | None = None


@dataclass(frozen=True, slots=True)
class IndicatorQuery:
    """Consulta estruturada.

    ``breakdown`` mapeia classificação → categorias oficiais pedidas. ``None``
    traz todas as categorias, inclusive o Total.
    """

    indicators: tuple[str, ...]
    level: str
    within: str | None = None
    periods: tuple[str, ...] = ()
    breakdown: Mapping[str, tuple[str, ...] | None] = field(default_factory=dict)
    sum_to: str | None = None
    # Grão de tempo pedido; ``None`` ou o grão publicado devolvem os valores publicados.
    grain: str | None = None
    # Período do grão ainda em andamento (o que contém o último período publicado): sai
    # com o valor acumulado até o último publicado e o status ``partial_period``, em vez
    # de ficar sem valor (ex.: 2026 somando janeiro a setembro).
    partial_period: str | None = None


@dataclass(frozen=True, slots=True)
class QueryPlan:
    """SQL controlado, parâmetros e metadados semânticos do resultado."""

    sql_template: str
    params: Mapping[str, Any]
    aliases: Mapping[str, str]
    warnings: tuple[str, ...]
    derived: bool


def _validate_shape(query: IndicatorQuery) -> None:
    if not query.indicators:
        msg = "informe ao menos um indicador"
        raise SemanticError(msg)
    if query.within is not None and not _GEOGRAPHY_KEY.fullmatch(query.within):
        msg = f"recorte territorial inválido: {query.within!r} (formato nível:código)"
        raise SemanticError(msg)
    try:
        level_rank(query.level)
        if query.sum_to is not None:
            level_rank(query.sum_to)
        if query.within is not None:
            level_rank(query.within.split(":", 1)[0])
    except ValueError as exc:
        raise SemanticError(str(exc)) from exc
    if query.grain is not None and query.grain not in GRAINS:
        msg = f"grão de tempo inválido: {query.grain!r} (use {list(GRAINS)})"
        raise SemanticError(msg)
    bad_periods = [p for p in query.periods if not _PERIOD.fullmatch(p)]
    if bad_periods:
        msg = f"períodos inválidos: {bad_periods}"
        raise SemanticError(msg)
    for cid, cats in query.breakdown.items():
        if cats is not None and (not cats or any(not _CATEGORY.fullmatch(c) for c in cats)):
            msg = f"categorias inválidas para {cid}: {cats}"
            raise SemanticError(msg)


def check_semantics(query: IndicatorQuery, meta: Mapping[str, IndicatorMeta]) -> list[str]:
    """Aplica as regras semânticas. Devolve os alertas do resultado."""
    _validate_shape(query)
    missing = [i for i in query.indicators if i not in meta]
    if missing:
        msg = f"indicadores não publicados no release: {missing}"
        raise SemanticError(msg)
    selected = [meta[i] for i in dict.fromkeys(query.indicators)]
    for a in selected:
        for b in selected:
            reason = a.incompatible_with.get(b.indicator_id)
            if reason:
                msg = f"{a.indicator_id} e {b.indicator_id} não podem ser combinados: {reason}"
                raise SemanticError(msg)
    for ind in selected:
        if query.level not in ind.available_levels:
            msg = (
                f"{ind.indicator_id} não é publicado no nível {query.level!r} "
                f"(níveis disponíveis: {list(ind.available_levels)})"
            )
            raise SemanticError(msg)
        unknown = sorted(set(query.breakdown) - set(ind.classification_ids))
        if unknown:
            msg = (
                f"{ind.indicator_id} não tem as classificações {unknown} "
                f"(disponíveis: {list(ind.classification_ids)})"
            )
            raise SemanticError(msg)
    warnings = [f"{ind.indicator_id}: {c}" for ind in selected for c in ind.caveats]
    if aggregates_time(query, meta):
        warnings.insert(0, _check_time(query, selected))
    if query.within is not None:
        within_level = query.within.split(":", 1)[0]
        if within_level != query.level and not is_ancestor_level(within_level, query.level):
            msg = f"o recorte {query.within} não contém unidades do nível {query.level}"
            raise SemanticError(msg)
    if query.sum_to is not None:
        warnings.insert(0, _check_sum_to(query, selected))
    return warnings


def _check_sum_to(query: IndicatorQuery, selected: Sequence[IndicatorMeta]) -> str:
    """Regra 5: soma territorial só de indicadores aditivos. Devolve o alerta."""
    if not is_ancestor_level(str(query.sum_to), query.level):
        msg = f"sum_to={query.sum_to} precisa ser um nível que contém {query.level}"
        raise SemanticError(msg)
    not_additive = [i.indicator_id for i in selected if i.additivity != "additive"]
    if not_additive:
        msg = (
            f"indicadores não aditivos não podem ser somados: {not_additive} "
            "(razões, percentuais e densidades)"
        )
        raise SemanticError(msg)
    return (
        f"valores somados a partir do nível {query.level}: resultado derivado, não é o "
        "total oficial. Para níveis publicados, consulte o valor oficial do próprio nível."
    )


def _check_time(query: IndicatorQuery, selected: Sequence[IndicatorMeta]) -> str:
    """Regra 6: o grão pedido vale para todos os indicadores. Devolve o alerta."""
    label = GRAIN_LABELS[str(query.grain)].lower()
    if query.sum_to is not None:
        msg = "não é possível somar territórios e períodos na mesma consulta"
        raise SemanticError(msg)
    for ind in selected:
        if query.grain not in ind.time_grains:
            msg = (
                f"{ind.indicator_id} não pode ser detalhado por {label} "
                f"(disponível: {list(ind.time_grains)})"
            )
            raise SemanticError(msg)
    rules = {ind.time_aggregation for ind in selected if ind.time_grains[0] != query.grain}
    if len(rules) > 1:
        listed = sorted(map(str, rules))
        msg = f"indicadores com agregações no tempo diferentes na mesma consulta: {listed}"
        raise SemanticError(msg)
    how = TIME_AGGREGATION_LABELS.get(next(iter(rules), None) or "sum", "somados")
    gap_note = (
        "Lacunas preservadas: soma dos valores disponíveis, identificada como parcial."
        if next(iter(rules), None) in (None, "sum")
        else "Período incompleto fica sem valor."
    )
    return (
        f"valores por {label} {how} a partir dos períodos publicados: "
        f"resultado derivado. {gap_note}"
    )


# Agregação no tempo (ADR-0017): expressão SQL, status do valor e texto do alerta. A
# ordem lexicográfica dos códigos de período ("2024M01" < "2024M12", "2024T1" < "2024T4")
# é a cronológica dentro do ano, o que basta para o último valor.
TIME_AGGREGATION_SQL = {
    "sum": "sum(o.value)",
    "mean": "avg(o.value)",
    "last": "arg_max(o.value, o.period)",
    # Variações percentuais encadeadas: (Π(1 + v/100) - 1) x 100. Uma variação ≤ -100%
    # não existe num índice de preços; o ln falharia, então o valor fica nulo.
    "compound": (
        "CASE WHEN min(o.value) > -100 THEN (exp(sum(ln(1 + o.value / 100))) - 1) * 100 END"
    ),
}
TIME_AGGREGATION_STATUS = {
    "sum": "derived_sum",
    "mean": "derived_mean",
    "last": "derived_last",
    "compound": "derived_compound",
}
TIME_AGGREGATION_LABELS = {
    "sum": "somados",
    "mean": "pela média",
    "last": "pelo último período",
    "compound": "pela composição das variações",
}


def time_aggregation(query: IndicatorQuery, meta: Mapping[str, IndicatorMeta]) -> str:
    """Regra de agregação no tempo dos indicadores da consulta (a mesma para todos)."""
    rules = {meta[i].time_aggregation for i in query.indicators if i in meta}
    return next(iter(rules - {None}), None) or "sum"


def aggregates_time(query: IndicatorQuery, meta: Mapping[str, IndicatorMeta]) -> bool:
    """A consulta pede um grão de tempo maior que o publicado."""
    if query.grain is None:
        return False
    published = {
        meta[i].time_grains[0] for i in query.indicators if i in meta and meta[i].time_grains
    }
    return published != {query.grain}


def _filters(
    query: IndicatorQuery, params: dict[str, Any], period_column: str = "o.period"
) -> list[str]:
    # Indicador e período com "= ANY(lista)", nunca list_contains: com list_contains o DuckDB
    # não poda arquivos pelas estatísticas e lê a indicator_observation inteira em toda
    # consulta (0,64 s contra 0,09 s no teste de carga de 2026-11-17).
    where = [
        "o.indicator_id = ANY(CAST($indicators AS VARCHAR[]))",
        "o.level_id = $level",
        # Classificações não pedidas ficam no Total.
        "list_has_all(CAST($dims AS VARCHAR[]), b.non_total_classifications)",
    ]
    params.update(
        indicators=list(dict.fromkeys(query.indicators)),
        level=query.level,
        dims=sorted(query.breakdown),
    )
    if query.periods:
        where.append(f"{period_column} = ANY(CAST($periods AS VARCHAR[]))")
        params["periods"] = list(query.periods)
    if query.within is not None:
        where.append(
            "EXISTS (SELECT 1 FROM {{anc}} AS w WHERE w.geography_key = o.geography_key "
            "AND w.ancestor_key = $within)"
        )
        params["within"] = query.within
    for n, (cid, cats) in enumerate(sorted(query.breakdown.items())):
        if cats is None:
            continue
        name = f"cats_{n}"
        where.append(f"list_has_any(b.category_keys, CAST(${name} AS VARCHAR[]))")
        params[name] = [f"{cid}:{c}" for c in cats]
    return where


def plan_query(query: IndicatorQuery, meta: Mapping[str, IndicatorMeta]) -> QueryPlan:
    """Valida e monta o SQL da consulta."""
    warnings = check_semantics(query, meta)
    params: dict[str, Any] = {}
    by_time = aggregates_time(query, meta)
    filters = _filters(query, params, "p.ancestor_period" if by_time else "o.period")
    prefixes = {meta[i].native_breakdown_prefix for i in query.indicators}
    native_breakdowns: str | None = None
    if prefixes and all(p is not None and re.fullmatch(r"t[0-9]+c", p) for p in prefixes):
        # Recortes nativos, inclusive de indicadores com medida no sufixo "_mN":
        # a dim_breakdown entra no join restrita a "none" e à faixa "t<tabela>c…"
        # de cada indicador, um ramo de UNION ALL por faixa. Com o filtro
        # "b.breakdown_key = 'none' OR (faixa)" no WHERE, o DuckDB não podava os arquivos
        # da dim_breakdown (29,6 milhões de chaves) e lia a tabela inteira em toda consulta
        # do painel nativo: 0,55 s → 0,2 s por consulta em 07/12/2026, com o mesmo resultado.
        branches = ["SELECT * FROM {{brk}} WHERE breakdown_key = 'none'"]
        for n, prefix in enumerate(sorted(p for p in prefixes if p is not None)):
            low, high = f"native_breakdown_low_{n}", f"native_breakdown_high_{n}"
            params[low], params[high] = prefix, prefix[:-1] + "d"
            branches.append(
                f"SELECT * FROM {{{{brk}}}} WHERE breakdown_key >= ${low} "
                f"AND breakdown_key < ${high}"
            )
        native_breakdowns = "(" + " UNION ALL ".join(branches) + ")"
    elif all(
        not re.match(r"t[0-9]", c) for i in query.indicators for c in meta[i].classification_ids
    ):
        # Nenhuma classificação no espaço "t<dígito>", reservado aos recortes nativos
        # ("t<tabela>c…", 29,6 milhões no release combinado). Como toda chave de recorte
        # começa por uma classificação do indicador, nenhuma linha dele cai nessa faixa, e
        # o DuckDB poda os arquivos dela pelas estatísticas (mapa: 1,4 s → 0,2 s em
        # 06/12/2026). A combinação da Gold recusa chave curada nesse espaço.
        filters.append("(b.breakdown_key < 't0' OR b.breakdown_key >= 't:')")
    where = " AND ".join(filters)
    order = "ORDER BY indicator_id, period, geography_key, breakdown_key"
    # O SQL é composto só de fragmentos fixos deste módulo; valores entram como $parâmetros.
    if by_time:
        params["grain"] = query.grain
        params["partial"] = query.partial_period or ""
        complete = "count(o.value) = any_value(p.parts)"
        rule = time_aggregation(query, meta)
        value, status = TIME_AGGREGATION_SQL[rule], TIME_AGGREGATION_STATUS[rule]
        available = "count(o.value) > 0 AND NOT bool_or(o.value_status = 'suppressed')"
        partial_value = f"WHEN {available} THEN {value} " if rule == "sum" else ""
        partial_status = f"WHEN {available} THEN 'partial_sum' " if rule == "sum" else ""
        sql = (
            "SELECT o.indicator_id, o.geography_key, g.name AS territory_name, o.level_id, "
            "p.ancestor_period AS period, o.breakdown_key, b.label AS breakdown_label, "
            f"CASE WHEN {complete} THEN {value} "
            f"WHEN p.ancestor_period = $partial THEN {value} "
            f"{partial_value}END AS value, "
            f"CASE WHEN ({complete} OR p.ancestor_period = $partial) "
            "AND bool_or(o.value_status = 'partial_sum') THEN 'partial_sum' "
            f"WHEN {complete} THEN '{status}' "
            "WHEN p.ancestor_period = $partial THEN 'partial_period' "
            f"{partial_status}ELSE 'incomplete_period' END "
            "AS value_status, any_value(o.unit) AS unit, count(o.value) AS parts_with_value, "
            "any_value(p.parts) AS parts_expected, "
            "min(o.source_table_id) AS source_table_id FROM {{obs}} AS o "
            "JOIN {{per}} AS p ON p.period = o.period AND p.ancestor_type = $grain "
            "JOIN {{geo}} AS g ON g.geography_key = o.geography_key "
            "JOIN {{brk}} AS b ON b.breakdown_key = o.breakdown_key "
            f"WHERE {where} "
            "GROUP BY o.indicator_id, o.geography_key, g.name, o.level_id, p.ancestor_period, "
            f"o.breakdown_key, b.label {order}"
        )
        aliases = {a: TABLE_ALIASES[a] for a in ("obs", "geo", "brk", "per")}
    elif query.sum_to is None:
        sql = (
            "SELECT o.indicator_id, o.geography_key, g.name AS territory_name, o.level_id, "
            "o.period, o.breakdown_key, b.label AS breakdown_label, o.value, o.value_status, "
            "o.unit, o.source_table_id FROM {{obs}} AS o "
            "JOIN {{geo}} AS g ON g.geography_key = o.geography_key "
            "JOIN {{brk}} AS b ON b.breakdown_key = o.breakdown_key "
            f"WHERE {where} {order}"
        )
        aliases = {a: TABLE_ALIASES[a] for a in ("obs", "geo", "brk")}
    else:
        params["sum_to"] = query.sum_to
        sql = (
            "SELECT o.indicator_id, a.ancestor_key AS geography_key, g.name AS territory_name, "
            "a.ancestor_level AS level_id, o.period, o.breakdown_key, "
            "b.label AS breakdown_label, sum(o.value) AS value, "
            "CASE WHEN count(o.value) = 0 THEN 'incomplete_sum' "
            "WHEN count(*) > count(o.value) OR bool_or(o.value_status = 'partial_sum') "
            "THEN 'partial_sum' ELSE 'derived_sum' END "
            "AS value_status, any_value(o.unit) AS unit, count(*) AS children, "
            "count(o.value) AS children_with_value, "
            "count(*) FILTER (WHERE list_contains(o.flags, 'pending_installation')) "
            "AS children_pending_installation, "
            "min(o.source_table_id) AS source_table_id FROM {{obs}} AS o "
            "JOIN {{anc}} AS a ON a.geography_key = o.geography_key "
            "AND a.ancestor_level = $sum_to "
            "JOIN {{geo}} AS g ON g.geography_key = a.ancestor_key "
            "JOIN {{brk}} AS b ON b.breakdown_key = o.breakdown_key "
            f"WHERE {where} "
            "GROUP BY o.indicator_id, a.ancestor_key, g.name, a.ancestor_level, o.period, "
            f"o.breakdown_key, b.label {order}"
        )
        aliases = {a: TABLE_ALIASES[a] for a in ("obs", "geo", "brk", "anc")}
    if query.within is not None:
        aliases["anc"] = ANCESTOR_TABLE
    if native_breakdowns is not None:
        joined = "JOIN {{brk}} AS b ON"
        if sql.count(joined) != 1:  # pragma: no cover - todos os modelos acima têm um join
            msg = "plano nativo sem o join da dim_breakdown"
            raise SemanticError(msg)
        sql = sql.replace(joined, f"JOIN {native_breakdowns} AS b ON")
    return QueryPlan(
        sql_template=sql,
        params=params,
        aliases=aliases,
        warnings=tuple(warnings),
        derived=query.sum_to is not None or by_time,
    )


def meta_from_rows(rows: Sequence[Mapping[str, Any]]) -> dict[str, IndicatorMeta]:
    """``IndicatorMeta`` a partir das linhas de ``dim_indicator``."""
    out: dict[str, IndicatorMeta] = {}
    for r in rows:
        table = str(r.get("source_table_id") or "")
        prefix = f"t{table}c"
        native = (
            re.fullmatch(r"[0-9]+", table)
            and (r.get("dataset_id"), r.get("fact_table"))
            in (
                (f"ibge-onda-t{table}", f"fact_onda_t{table}"),
                (f"ibge-onda-t{table}-percentuais", f"fact_onda_t{table}_percentuais"),
                (f"ibge-onda-t{table}-nominais", f"fact_onda_t{table}_nominais"),
            )
            and re.fullmatch(rf"sidra_t{table}_v[0-9]+(?:_m[0-9]+)?", str(r["indicator_id"]))
            and all(re.fullmatch(rf"{prefix}[0-9]+", c) for c in r["classification_ids"] or ())
        )
        out[str(r["indicator_id"])] = IndicatorMeta(
            indicator_id=str(r["indicator_id"]),
            name=str(r["name"]),
            unit=str(r["unit"]),
            additivity=str(r["additivity"]),
            concept=str(r["concept"]),
            available_levels=tuple(r["available_levels"] or ()),
            periods=tuple(r["periods"] or ()),
            classification_ids=tuple(r["classification_ids"] or ()),
            caveats=tuple(r["caveats"] or ()),
            incompatible_with={
                str(i["indicator"]): str(i["reason"]) for i in r["incompatible_with"] or ()
            },
            time_grains=tuple(r.get("time_grains") or ()),
            time_aggregation=r.get("time_aggregation"),
            native_breakdown_prefix=prefix if native else None,
        )
    return out
