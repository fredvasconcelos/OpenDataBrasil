"""Bloco 2 do portal: contas públicas federais (ADR-0034, ADR-0036, ADR-0037).

As rotas leem o release do escopo ``contas``, informado em ``X-ODB-Release``. Não
aceitam SQL, caminhos nem nomes de tabela: só parâmetros estruturados e validados.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response

from odb_api import exports
from odb_api.contas import PERSON_WARNING_HEADER, ContasService
from odb_api.contas_schemas import (
    ContasCompositionOut,
    ContasExecutionOut,
    ContasMapOut,
    ContasMetaOut,
    ContasRankingOut,
    ContasSearchOut,
    ContasSeriesOut,
    ContasTableOut,
    RecipientProfileOut,
)
from odb_api.release import ReleaseContext, ReleaseUnavailableError
from odb_api.routes.common import ERRORS, GEOGRAPHY_KEY, ID, Deps, Periods
from odb_api.schemas import ErrorOut

router = APIRouter(prefix="/api/v1/contas", tags=["contas públicas"], responses=ERRORS)

LensQ = Annotated[Literal["A", "B"], Query(description="A: transferências; B: favorecidos.")]
GeoQ = Annotated[str, Query(pattern=GEOGRAPHY_KEY, description="Território, ex.: uf:25.")]
DimQ = Annotated[str | None, Query(pattern=ID, description="Dimensão do detalhar por.")]
PageQ = Annotated[int, Query(ge=1, le=100, description="Página de 10 linhas (até 100).")]
FiltersQ = Annotated[
    list[str] | None,
    Query(alias="filter", description="dimensão:código (repetível), ex.: function:10. Até 10."),
]


def _split(values: list[str] | None, limit: int) -> list[str]:
    out: list[str] = []
    for item in values or []:
        out.extend(p.strip() for p in item.split(",") if p.strip())
    return out[:limit]


def service(d: Deps) -> ContasService:
    """Serviço das contas (503 quando o bloco não está configurado)."""
    if d.contas is None:
        msg = "bloco de contas públicas indisponível nesta API"
        raise ReleaseUnavailableError(msg)
    return d.contas


def contas_context(
    response: Response, svc: Annotated[ContasService, Depends(service)]
) -> ReleaseContext:
    """Release do escopo ``contas`` da requisição (cabeçalho ``X-ODB-Release``)."""
    ctx = svc.resolver.current()
    response.headers["X-ODB-Release"] = ctx.release_id
    return ctx


Svc = Annotated[ContasService, Depends(service)]
CCtx = Annotated[ReleaseContext, Depends(contas_context)]


@router.get("/meta", response_model=ContasMetaOut, summary="Lentes, dimensões e meses")
def meta(request: Request, svc: Svc, ctx: CCtx) -> ContasMetaOut:
    """O que o release oferece e a situação de cada mês (aberto, incompleto, fechado)."""
    result = svc.meta(ctx)
    request.state.rows = len(result.lenses)
    return result


@router.get("/map", response_model=ContasMapOut, summary="Mapa: total por território")
def contas_map(
    request: Request,
    svc: Svc,
    ctx: CCtx,
    periods: Periods,
    lens: LensQ = "A",
    level: Annotated[Literal["regiao", "uf", "municipio"], Query()] = "uf",
    within: Annotated[str | None, Query(pattern=GEOGRAPHY_KEY)] = None,
    dimension: DimQ = None,
    categories: Annotated[
        list[str] | None, Query(description="Categorias da dimensão (soma das escolhidas).")
    ] = None,
) -> ContasMapOut:
    """Só o montante por território (ADR-0034, decisão 1); com ``dimension`` e
    ``categories``, a soma das categorias escolhidas."""
    result = svc.map(
        ctx,
        lens=lens,
        level=level,
        within=within,
        periods=periods,
        dimension=dimension,
        categories=_split(categories, 50),
    )
    request.state.rows = len(result.rows)
    return result


@router.get("/composition", response_model=ContasCompositionOut, summary="Composição do território")
def composition(
    request: Request,
    svc: Svc,
    ctx: CCtx,
    periods: Periods,
    geography_key: GeoQ,
    dimension: Annotated[str, Query(pattern=ID)],
    lens: LensQ = "A",
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
) -> ContasCompositionOut:
    """As maiores categorias do território e "demais" (tooltip e gráfico de barras)."""
    result = svc.composition(
        ctx, lens=lens, geography_key=geography_key, periods=periods, dimension=dimension,
        limit=limit,
    )  # fmt: skip
    request.state.rows = len(result.rows)
    return result


@router.get("/series", response_model=ContasSeriesOut, summary="Série mensal ou anual")
def series(
    request: Request,
    svc: Svc,
    ctx: CCtx,
    periods: Periods,
    geography_key: GeoQ = "brasil:1",
    lens: LensQ = "A",
    grain: Annotated[Literal["mes", "ano"], Query()] = "mes",
    dimension: DimQ = None,
    categories: Annotated[list[str] | None, Query()] = None,
) -> ContasSeriesOut:
    """Total, ou até 10 categorias + "demais", no território (ADR-0034, decisão 2)."""
    result = svc.series(
        ctx,
        lens=lens,
        geography_key=geography_key,
        periods=periods,
        grain=grain,
        dimension=dimension,
        categories=_split(categories, 10),
    )
    request.state.rows = sum(len(line.points) for line in result.lines)
    return result


@router.get("/ranking", response_model=ContasRankingOut, summary="Maiores destinatários")
def ranking(
    request: Request,
    response: Response,
    svc: Svc,
    ctx: CCtx,
    geography_key: GeoQ = "brasil:1",
    lens: LensQ = "B",
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    page: PageQ = 1,
) -> ContasRankingOut:
    """Os maiores do território no ano, todos os municípios dele incluídos (ADR-0034, 4)."""
    result = svc.ranking(ctx, lens=lens, geography_key=geography_key, year=year, page=page)
    request.state.rows = len(result.rows)
    if any(row.recipient.is_natural_person for row in result.rows):
        response.headers["X-ODB-Aviso"] = PERSON_WARNING_HEADER
    return result


@router.get("/table", response_model=ContasTableOut, summary="Tabela paginada")
def table(
    request: Request,
    response: Response,
    svc: Svc,
    ctx: CCtx,
    periods: Periods,
    geography_key: GeoQ = "brasil:1",
    lens: LensQ = "A",
    group_by: Annotated[str, Query(pattern=ID, description="territory, recipient ou dimensão.")] = (
        "territory"
    ),
    filters: FiltersQ = None,
    sort: Annotated[Literal["value", "name"], Query()] = "value",
    page: PageQ = 1,
    include_intermediaries: bool = False,
) -> ContasTableOut:
    """Desdobra em todos os níveis, 10 linhas por página (ADR-0034, decisão 3)."""
    result = svc.table(
        ctx,
        lens=lens,
        geography_key=geography_key,
        periods=periods,
        group_by=group_by,
        filters=_split(filters, 11),
        sort=sort,
        page=page,
        include_intermediaries=include_intermediaries,
    )
    request.state.rows = len(result.rows)
    if any(row.recipient and row.recipient.is_natural_person for row in result.rows):
        response.headers["X-ODB-Aviso"] = PERSON_WARNING_HEADER
    return result


@router.get(
    "/export",
    summary="Exportação das contas para BI",
    response_class=Response,
    responses={
        200: {
            "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
            "headers": {
                "X-ODB-Format": {"schema": {"type": "string", "enum": ["csv", "xlsx", "parquet"]}},
                "X-ODB-Modelo": {"schema": {"type": "string", "enum": ["estrela"]}},
            },
        },
        413: {"model": ErrorOut, "description": "Exportação acima do limite de linhas"},
    },
)
def export(
    request: Request,
    d: Deps,
    svc: Svc,
    ctx: CCtx,
    periods: Periods,
    fmt: Annotated[
        Literal["csv", "xlsx", "parquet", "bi"],
        Query(
            alias="format", description="Formato das tabelas. 'bi' é um apelido obsoleto de 'csv'."
        ),
    ] = "csv",
    geography_key: GeoQ = "brasil:1",
    lens: LensQ = "A",
    group_by: Annotated[str, Query(pattern=ID)] = "territory",
    filters: FiltersQ = None,
    include_intermediaries: bool = False,
) -> Response:
    """ZIP em modelo estrela com a tabela fato mensal e as dimensões em CSV, XLSX ou Parquet.

    Inclui LEIA-ME em PDF, metadados e hashes. O arquivo traz todo o recorte, sem paginação.

    Use o mesmo recorte da tabela. Apenas group_by=recipient exclui intermediários
    por padrão. O agrupamento da tela não altera o grão do arquivo. O código do
    favorecido vem como publicado, com o CPF mascarado na fonte.
    """
    if fmt == "bi":
        fmt = "csv"
    content, count, has_person = svc.export_bi(
        ctx,
        formato=fmt,
        lens=lens,
        geography_key=geography_key,
        periods=periods,
        group_by=group_by,
        filters=_split(filters, 11),
        include_intermediaries=include_intermediaries,
        limit=d.settings.export_max_rows,
    )
    request.state.rows = count
    headers = {
        "Content-Disposition": f'attachment; filename="contas_{lens}_{fmt}.zip"',
        "X-ODB-Release": ctx.release_id,
        "X-ODB-Format": fmt,
        "X-ODB-Modelo": "estrela",
    }
    if has_person:
        headers["X-ODB-Aviso"] = PERSON_WARNING_HEADER
        headers["X-Robots-Tag"] = "noindex, nofollow"
    return Response(content, media_type=exports.PACKAGE_MEDIA_TYPE, headers=headers)


@router.get(
    "/favorecidos/{recipient_id}",
    response_model=RecipientProfileOut,
    summary="Ficha do favorecido",
)
def recipient(
    request: Request,
    svc: Svc,
    ctx: CCtx,
    response: Response,
    periods: Periods,
    recipient_id: Annotated[str, Path(pattern=r"^[0-9a-f]{16}$")],
) -> RecipientProfileOut:
    """O que o favorecido recebeu, por lente, ano, mês e órgão.

    Fichas de pessoa física não são indexadas por buscadores (ADR-0031, 5.6).
    """
    profile = svc.recipient(ctx, recipient_id, periods)
    request.state.rows = len(profile.totals) + len(profile.organs) + len(profile.series)
    if profile.recipient.is_natural_person:
        response.headers["X-ODB-Aviso"] = PERSON_WARNING_HEADER
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return profile


@router.get("/busca", response_model=ContasSearchOut, summary="Busca")
def search(
    request: Request,
    svc: Svc,
    ctx: CCtx,
    q: Annotated[str, Query(min_length=3, max_length=80)],
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
) -> ContasSearchOut:
    """Favorecidos PJ, órgãos, programas e ações (pessoas físicas ficam fora)."""
    result = svc.search(ctx, q, limit)
    request.state.rows = len(result.hits)
    return result


@router.get("/execucao", response_model=ContasExecutionOut, summary="Execução da despesa")
def execution(
    request: Request,
    svc: Svc,
    ctx: CCtx,
    periods: Periods,
    dimension: Annotated[str, Query(pattern=ID)] = "function",
    filters: Annotated[list[str] | None, Query(alias="filter")] = None,
    page: PageQ = 1,
) -> ContasExecutionOut:
    """Empenhado, liquidado, pago e restos a pagar por categoria (lente C)."""
    result = svc.execution(
        ctx, periods=periods, dimension=dimension, filters=_split(filters, 11), page=page
    )
    request.state.rows = len(result.rows)
    return result
