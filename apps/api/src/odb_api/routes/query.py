"""Consulta estruturada (sem SQL) sobre qualquer indicador publicado."""

from __future__ import annotations

from dataclasses import replace

from fastapi import APIRouter, Request

from odb_api.exports import exact_text
from odb_api.kpis import provenance, to_float
from odb_api.routes.common import ERRORS, Ctx, Deps
from odb_api.schemas import QueryIn, QueryOut, QueryRowOut
from odb_query_engine import QueryRejectedError
from odb_semantics import IndicatorQuery, SemanticError, check_semantics, plan_query

router = APIRouter(prefix="/api/v1", tags=["consulta"], responses=ERRORS)


@router.post("/query", response_model=QueryOut, summary="Consulta de indicadores")
def query(http: Request, d: Deps, ctx: Ctx, body: QueryIn) -> QueryOut:
    """Indicadores x território x período x desagregação, com as regras semânticas.

    ``breakdown`` mapeia classificação → categorias (``null`` traz todas). As
    classificações não pedidas ficam no Total. ``sum_to`` soma os territórios
    até um nível superior e marca o resultado como derivado.
    """
    if body.sum_to is not None and not d.settings.derived_queries_enabled:
        raise SemanticError("Esta revisão permite somente valores publicados pela fonte")
    limit = min(body.limit, d.settings.page_limit)
    request = IndicatorQuery(
        indicators=tuple(body.indicators),
        level=body.level,
        within=body.within,
        periods=tuple(body.periods),
        breakdown={k: None if v is None else tuple(v) for k, v in body.breakdown.items()},
        sum_to=body.sum_to,
    )
    meta = d.gold.indicator_meta(ctx)
    warnings = check_semantics(request, meta)
    plan = plan_query(request, meta)
    # O teto do motor vale por leitura, não pelo número acumulado de registros
    # já percorridos. Fatiar em Python encerrava a paginação em 100 mil linhas
    # (2654, cinco eixos, 03/12/2026) e relia todas as páginas anteriores.
    plan = replace(
        plan,
        sql_template=plan.sql_template + " LIMIT $api_page_limit OFFSET $api_page_offset",
        params={**plan.params, "api_page_limit": limit + 1, "api_page_offset": body.offset},
    )
    result = d.gold.run_plan(ctx, plan, max_rows=limit + 1)
    if result.truncated:
        raise QueryRejectedError("Página excede o limite do motor; reduza o parâmetro limit")
    rows = [dict(zip(result.columns, r, strict=True)) for r in result.rows]
    page = rows[:limit]
    http.state.rows = len(page)
    has_more = len(rows) > limit
    return QueryOut(
        rows=[
            QueryRowOut(
                indicator_id=r["indicator_id"],
                geography_key=r["geography_key"],
                territory_name=r["territory_name"],
                level_id=r["level_id"],
                period=r["period"],
                breakdown_key=r["breakdown_key"],
                breakdown_label=r["breakdown_label"] or "Total",
                value=to_float(r["value"]),
                value_exact=None if r["value"] is None else exact_text(r["value"]),
                value_status=r["value_status"],
                unit=r["unit"],
            )
            for r in page
        ],
        has_more=has_more,
        offset=body.offset,
        limit=limit,
        warnings=warnings,
        provenance=provenance(ctx, plan.aliases.values(), derived=plan.derived, truncated=has_more),
    )
