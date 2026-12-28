"""Catálogo: release, fontes, datasets e indicadores."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response

from odb_api.gold import NotFoundError
from odb_api.routes.common import ERRORS, ID, Ctx, Deps
from odb_api.schemas import (
    DatasetOut,
    IndicatorOut,
    LicenseOut,
    ReleaseOut,
    SourceOut,
    TableVersionOut,
    TreeNodeOut,
)
from odb_api.source_identifiers import official_variable_id

router = APIRouter(prefix="/api/v1", tags=["catálogo"], responses=ERRORS)


@router.get("/release", response_model=ReleaseOut, summary="Release ativo")
def release(ctx: Ctx) -> ReleaseOut:
    """Release vigente e as versões Delta de suas tabelas."""
    r = ctx.release
    return ReleaseOut(
        release_id=r.release_id,
        scope=r.scope,
        activated_at=r.activated_at.isoformat() if r.activated_at else None,
        code_version=r.code_version,
        tables=[
            TableVersionOut(table_id=t.table_id, delta_version=t.delta_version)
            for t in r.tables.values()
        ],
    )


@router.get("/sources", response_model=list[SourceOut], summary="Fontes")
def sources(d: Deps) -> list[SourceOut]:
    """Fontes de dados cadastradas."""
    return [SourceOut(**s) for s in d.catalog.sources()]


def _dataset(row: dict[str, object]) -> DatasetOut:
    return DatasetOut(
        dataset_id=str(row["dataset_id"]),
        source_id=str(row["source_id"]),
        official_id=str(row["official_id"]),
        title=str(row["title"]),
        description=str(row["description"]),
        periodicity=str(row["periodicity"]),
        reference_url=None if row["reference_url"] is None else str(row["reference_url"]),
        access_classification=str(row["access_classification"]),
        license=LicenseOut(
            license_id=str(row["license_id"]),
            name=str(row["license_name"]),
            url=None if row["license_url"] is None else str(row["license_url"]),
            conditions=str(row["conditions"]),
            review_status=str(row["review_status"]),
        ),
    )


def _visible(d: Deps, row: dict[str, object]) -> bool:
    return d.settings.mode == "portal" or row.get("access_classification") == "public_authorized"


@router.get("/datasets", response_model=list[DatasetOut], summary="Datasets")
def datasets(d: Deps) -> list[DatasetOut]:
    """Datasets habilitados, com licença."""
    return [_dataset(r) for r in d.catalog.datasets() if _visible(d, r)]


@router.get("/datasets/{dataset_id}", response_model=DatasetOut, summary="Dataset")
def dataset(d: Deps, dataset_id: Annotated[str, Path(pattern=r"^[a-z0-9\-]{1,80}$")]) -> DatasetOut:
    """Um dataset."""
    found = d.catalog.datasets(dataset_id)
    if not found or not _visible(d, found[0]):
        msg = f"dataset inexistente: {dataset_id}"
        raise NotFoundError(msg)
    return _dataset(found[0])


def _indicator(row: dict[str, object]) -> IndicatorOut:
    return IndicatorOut.model_validate(
        {k: row.get(k) for k in IndicatorOut.model_fields}
        | {"source_variable_id": official_variable_id(row)}
        | {
            k: list(row.get(k) or [])  # type: ignore[call-overload]
            for k in ("theme_path", "classification_ids", "available_levels", "periods", "caveats")
        }
    )


# Página padrão da API externa quando o cliente não pede ``limit``: a lista inteira do
# release passa do teto de bytes da resposta (35 mil indicadores, 763 mil nós em 12/2026).
EXTERNA_INDICATORS_PAGE = 1000
EXTERNA_TREE_PAGE = 5000
# A árvore inteira do portal (sem ``limit``), como antes da paginação.
PORTAL_TREE_MAX = 50_000
TOTAL_HEADER = "X-Total-Count"
LIMIT_DOC = (
    "Itens por página (até o teto do serviço). Sem ele, o portal recebe tudo e a API "
    "externa recebe a primeira página padrão. O total vem no cabeçalho X-Total-Count."
)


def _page(d: Deps, limit: int | None, default: int) -> int | None:
    if limit is not None:
        return min(limit, d.settings.page_limit)
    if d.settings.mode == "externa":
        return min(default, d.settings.page_limit)
    return None


@router.get("/indicators", response_model=list[IndicatorOut], summary="Indicadores")
def indicators(
    d: Deps,
    ctx: Ctx,
    response: Response,
    q: Annotated[
        str | None, Query(max_length=80, description="Texto no nome ou descrição.")
    ] = None,
    limit: Annotated[int | None, Query(ge=1, le=10_000, description=LIMIT_DOC)] = None,
    offset: Annotated[int, Query(ge=0, le=100_000, description="Itens a pular.")] = 0,
) -> list[IndicatorOut]:
    """Indicadores publicados no release ativo, com busca simples por texto e paginação."""
    needle = (q or "").casefold()
    found = [
        row
        for row in d.gold.indicators(ctx).values()
        if needle
        in f"{row['name']} {row['description']} {' '.join(row['theme_path'] or [])}".casefold()
    ]
    response.headers[TOTAL_HEADER] = str(len(found))
    size = _page(d, limit, EXTERNA_INDICATORS_PAGE)
    page = found[offset:] if size is None else found[offset : offset + size]
    return [_indicator(row) for row in page]


@router.get("/indicators/tree", response_model=list[TreeNodeOut], summary="Árvore temática")
def tree(
    d: Deps,
    ctx: Ctx,
    response: Response,
    parent: Annotated[
        str | None,
        Query(max_length=400, description="Só os filhos diretos deste node_key."),
    ] = None,
    limit: Annotated[int | None, Query(ge=1, le=10_000, description=LIMIT_DOC)] = None,
    offset: Annotated[int, Query(ge=0, le=1_000_000, description="Nós a pular.")] = 0,
) -> list[TreeNodeOut]:
    """Árvore temática da Gold: grupo → indicador → classificação → categoria.

    Em ordem de exibição, um pai sempre antes dos filhos. Para navegar sem baixar a árvore
    inteira, peça os grupos (``parent`` ausente, ``depth`` 0) e depois os filhos de cada nó.
    """
    size = _page(d, limit, EXTERNA_TREE_PAGE)
    nodes, total = d.gold.tree(
        ctx, parent=parent, limit=PORTAL_TREE_MAX if size is None else size, offset=offset
    )
    response.headers[TOTAL_HEADER] = str(total)
    return [TreeNodeOut(**r) for r in nodes]


@router.get("/indicators/{indicator_id}", response_model=IndicatorOut, summary="Indicador")
def indicator(d: Deps, ctx: Ctx, indicator_id: Annotated[str, Path(pattern=ID)]) -> IndicatorOut:
    """Metadados de um indicador no release ativo."""
    row = d.gold.indicators(ctx).get(indicator_id)
    if row is None:
        msg = f"indicador não publicado: {indicator_id}"
        raise NotFoundError(msg)
    return _indicator(row)
