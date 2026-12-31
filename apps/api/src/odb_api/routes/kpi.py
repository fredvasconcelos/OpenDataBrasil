"""Portal: navegação e KPIs (mapa, detalhe, série, tabela) e exportação."""

from __future__ import annotations

import dataclasses
import io
from typing import Annotated, Any, Literal, cast

import polars as pl
import pyarrow.parquet as pq
from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import FileResponse, Response

from odb_api import export_bi, exports
from odb_api.bi_catalog import BiCatalogUnavailableError
from odb_api.dictionaries import DictionaryEntryOut, DictionaryIndexOut, load_dictionaries
from odb_api.external.flat_cache import flat_key
from odb_api.flat_region import acrescentar_regiao
from odb_api.gold import NotFoundError
from odb_api.routes.common import (
    ERRORS,
    GEOGRAPHY_KEY,
    PERIOD,
    Cats,
    CorrectionQ,
    Ctx,
    Deps,
    Dims,
    GrainQ,
    KpiId,
    Level,
    Periods,
    Within,
    validar_nivel_unico,
)
from odb_api.schemas import (
    MAX_OFFSET,
    DetailOut,
    ErrorOut,
    ExportIn,
    ExportOptionsOut,
    Grain,
    HistoryOut,
    KpiOut,
    MapOut,
    NavigationOut,
    PivotOut,
    PortalIndexOut,
    PowerBiOut,
    Provenance,
    SeasonalOut,
    SeriesOut,
    TableOut,
)
from odb_semantics import SemanticError

navigation_router = APIRouter(prefix="/api/v1", tags=["portal"], responses=ERRORS)
router = APIRouter(prefix="/api/v1", tags=["portal"], responses=ERRORS)
flat_router = APIRouter(prefix="/api/v1", tags=["dados"], responses=ERRORS)
Period = Annotated[str | None, Query(pattern=PERIOD, description="Padrão: o mais recente.")]
Geography = Annotated[str, Query(pattern=GEOGRAPHY_KEY, description="Território, ex.: uf:29.")]
AccumulateQ = Annotated[
    bool, Query(description="Acumulado dos períodos em ``periods`` (só fluxos e variações %).")
]


def _cached_json(request: Request, release_id: str, key: str, body: bytes) -> Response:
    """JSON pronto do release, com ETag (304 quando o cliente já o tem)."""
    etag = f'"{release_id}:{key}"'
    headers = {"ETag": etag, "Cache-Control": "public, max-age=60", "X-ODB-Release": release_id}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(body, media_type="application/json", headers=headers)


@navigation_router.get(
    "/portal/navigation", response_model=NavigationOut, summary="Navegação do portal"
)
def navigation(request: Request, d: Deps, ctx: Ctx) -> Response:
    """Temas, subtemas e KPIs, com níveis, períodos e dimensões disponíveis."""
    body, _ = d.kpis.serialized(ctx)
    return _cached_json(request, ctx.release_id, "navigation", body)


@navigation_router.get(
    "/portal/index", response_model=PortalIndexOut, summary="Índice leve do portal"
)
def portal_index(request: Request, d: Deps, ctx: Ctx) -> Response:
    """Temas, subtemas e campos de busca; metadados completos em ``/kpis/{id}``."""
    return _cached_json(request, ctx.release_id, "index", d.kpis.serialized_index(ctx))


@router.get("/dictionaries", response_model=DictionaryIndexOut, summary="Dicionários e apoios")
def dictionary_index(d: Deps) -> DictionaryIndexOut:
    """Inventário documental; candidatas continuam separadas dos KPIs publicados."""
    return load_dictionaries(d.settings.dictionaries_dir).index()


@router.get(
    "/dictionaries/{entry_id}",
    response_model=DictionaryEntryOut,
    summary="Ficha, códigos, fontes e métodos do indicador",
)
def dictionary_entry(
    d: Deps, entry_id: Annotated[str, Path(pattern=r"^[a-z][a-z0-9_-]{0,95}$")]
) -> DictionaryEntryOut:
    """Documentação obtida, com origem, versão e lacunas de cada variável/edição."""
    return load_dictionaries(d.settings.dictionaries_dir).entry(entry_id)


@router.get("/kpis/{kpi_id}", response_model=KpiOut, summary="KPI")
def kpi(request: Request, d: Deps, ctx: Ctx, kpi_id: KpiId) -> Response:
    """Metadados de um KPI."""
    _, kpis = d.kpis.serialized(ctx)
    body = kpis.get(kpi_id)
    if body is None:
        d.kpis.kpi(ctx, kpi_id)  # levanta 404
        raise AssertionError  # pragma: no cover
    return _cached_json(request, ctx.release_id, f"kpi:{kpi_id}", body)


@router.get("/kpis/{kpi_id}/map", response_model=MapOut, summary="Valores para o mapa")
def kpi_map(
    request: Request,
    d: Deps,
    ctx: Ctx,
    kpi_id: KpiId,
    level: Level,
    cats: Cats,
    periods: Periods,
    period: Period = None,
    within: Within = None,
    grain: GrainQ = None,
    correction: CorrectionQ = None,
    accumulate: AccumulateQ = False,
) -> MapOut:
    """Total do KPI em cada território do nível (ou a soma das categorias filtradas)."""
    result = d.kpis.map(
        ctx,
        kpi_id,
        level=level,
        period=period,
        within=within,
        grain=grain,
        correction=correction,
        categories=cats,
        periods=periods,
        accumulate=accumulate,
    )
    request.state.rows = len(result.values)
    return result


@router.get("/kpis/{kpi_id}/detail", response_model=DetailOut, summary="Detalhe (tooltip)")
def kpi_detail(
    d: Deps,
    ctx: Ctx,
    kpi_id: KpiId,
    geography: Geography,
    dims: Dims,
    cats: Cats,
    periods: Periods,
    period: Period = None,
    grain: GrainQ = None,
    correction: CorrectionQ = None,
    accumulate: AccumulateQ = False,
) -> DetailOut:
    """Sub-KPIs aninhados de um território, na ordem das dimensões do portal."""
    return d.kpis.detail(
        ctx,
        kpi_id,
        geography=geography,
        period=period,
        dimensions=dims,
        grain=grain,
        correction=correction,
        categories=cats,
        periods=periods,
        accumulate=accumulate,
    )


@router.get(
    "/kpis/{kpi_id}/details", response_model=list[DetailOut], summary="Detalhes de um nível"
)
def kpi_details(
    d: Deps,
    ctx: Ctx,
    kpi_id: KpiId,
    level: Level,
    dims: Dims,
    cats: Cats,
    periods: Periods,
    period: Period = None,
    within: Within = None,
    grain: GrainQ = None,
    correction: CorrectionQ = None,
    accumulate: AccumulateQ = False,
) -> list[DetailOut]:
    """Tooltips em uma leitura; municípios exigem ``within=uf:NN`` (Plano D, D6)."""
    return d.kpis.details(
        ctx,
        kpi_id,
        level=level,
        within=within,
        period=period,
        dimensions=dims,
        grain=grain,
        correction=correction,
        categories=cats,
        periods=periods,
        accumulate=accumulate,
    )


@router.get("/kpis/{kpi_id}/series", response_model=SeriesOut, summary="Série temporal")
def kpi_series(
    request: Request,
    d: Deps,
    ctx: Ctx,
    kpi_id: KpiId,
    geography: Geography,
    dims: Dims,
    cats: Cats,
    periods: Periods,
    grain: GrainQ = None,
    correction: CorrectionQ = None,
    accumulate: Annotated[
        Literal["running", "year"] | None,
        Query(description="Acumulado corrente (running) ou no ano (year), ADR-0026."),
    ] = None,
) -> SeriesOut:
    """Todos os períodos publicados de um território (ou somados no grão pedido)."""
    result = d.kpis.series(
        ctx,
        kpi_id,
        geography=geography,
        dimensions=dims,
        grain=grain,
        correction=correction,
        categories=cats,
        periods=periods,
        accumulate=accumulate,
    )
    request.state.rows = sum(len(item.points) for item in result.series)
    return result


@router.get(
    "/kpis/{kpi_id}/seasonal",
    response_model=SeasonalOut,
    summary="Soma da mesma parte do ano entre anos",
)
def kpi_seasonal(
    d: Deps,
    ctx: Ctx,
    kpi_id: KpiId,
    geography: Geography,
    dims: Dims,
    cats: Cats,
    year_from: Annotated[int, Query(ge=1, le=9999)],
    year_to: Annotated[int, Query(ge=1, le=9999)],
    grain: GrainQ = None,
    correction: CorrectionQ = None,
) -> SeasonalOut:
    """Uma barra por parte e categoria, com cobertura do intervalo (ADR-0041)."""
    return d.kpis.seasonal(
        ctx,
        kpi_id,
        geography=geography,
        year_from=year_from,
        year_to=year_to,
        dimensions=dims,
        categories=cats,
        grain=grain,
        correction=correction,
    )


@router.get("/kpis/{kpi_id}/table", response_model=TableOut, summary="Tabela")
def kpi_table(
    request: Request,
    d: Deps,
    ctx: Ctx,
    kpi_id: KpiId,
    level: Level,
    dims: Dims,
    cats: Cats,
    periods: Periods,
    period: Period = None,
    within: Within = None,
    accumulate: Annotated[
        Literal["total", "running", "year"] | None,
        Query(description="Acumulado: total (uma coluna), running ou year, ADR-0026."),
    ] = None,
    sort: Annotated[Literal["value", "name"], Query()] = "value",
    order: Annotated[Literal["asc", "desc"], Query()] = "desc",
    grain: GrainQ = None,
    correction: CorrectionQ = None,
    offset: Annotated[int, Query(ge=0, le=MAX_OFFSET)] = 0,
    limit: Annotated[int, Query(ge=1, le=10_000)] = 100,
    locate: Annotated[
        str | None,
        Query(
            pattern=GEOGRAPHY_KEY,
            description="Território a localizar: devolve a página que o contém (ignora offset).",
        ),
    ] = None,
) -> TableOut:
    """Territórios do nível com o Total e as combinações de categorias, paginados."""
    result = d.kpis.table(
        ctx,
        kpi_id,
        level=level,
        period=period,
        within=within,
        dimensions=dims,
        sort=sort,
        descending=order == "desc",
        offset=offset,
        limit=min(limit, d.settings.externa_page_max) if d.settings.mode == "externa" else limit,
        locate=locate,
        grain=grain,
        correction=correction,
        categories=cats,
        periods=periods,
        accumulate=accumulate,
    )
    request.state.rows = len(result.rows)
    return result


@router.get(
    "/kpis/{kpi_id}/history", response_model=HistoryOut, summary="Série completa de um território"
)
def kpi_history(
    d: Deps,
    ctx: Ctx,
    kpi_id: KpiId,
    geography: Geography,
    dims: Dims,
    cats: Cats,
    grains: Annotated[
        str | None,
        Query(
            pattern=r"^(mes|trimestre|semestre|ano)(,(mes|trimestre|semestre|ano)){0,3}$",
            description="Grãos de tempo separados por vírgula; padrão: todos os do KPI.",
        ),
    ] = None,
    correction: CorrectionQ = None,
) -> HistoryOut:
    """Todos os períodos de um território nos grãos pedidos, com os derivados marcados (B5)."""
    return d.kpis.history(
        ctx,
        kpi_id,
        geography=geography,
        dimensions=dims,
        grains=tuple(grains.split(",")) if grains else (),
        correction=correction,
        categories=cats,
    )


# Seis classificações SIDRA mais território e período; o serviço confere
# existência e unicidade. O limite de células da matriz continua valendo.
FIELDS = r"^[a-z][a-z0-9_]{0,31}(,[a-z][a-z0-9_]{0,31}){0,7}$"


@router.get("/kpis/{kpi_id}/pivot", response_model=PivotOut, summary="Tabela dinâmica")
def kpi_pivot(
    request: Request,
    d: Deps,
    ctx: Ctx,
    kpi_id: KpiId,
    level: Level,
    cats: Cats,
    rows: Annotated[
        str, Query(pattern=FIELDS, description="Campos nas linhas: territorio, periodo, cNNN.")
    ],
    cols: Annotated[str, Query(pattern=FIELDS, description="Campos nas colunas.")],
    periods: Periods,
    within: Within = None,
    grain: GrainQ = None,
    correction: CorrectionQ = None,
) -> PivotOut:
    """Linhas e colunas à escolha; os campos fora delas ficam no Total publicado (B6).

    Com ``periods``, só esses períodos (DS 2.9: a tabela segue o Período do portal)."""
    result = d.kpis.pivot(
        ctx,
        kpi_id,
        level=level,
        within=within,
        rows=rows.split(","),
        cols=cols.split(","),
        grain=grain,
        correction=correction,
        categories=cats,
        periods=periods,
    )
    request.state.rows = len(result.rows)
    return result


def _sugestao_powerbi(d: Deps, ctx: Ctx, kpi_id: str, within: str | None) -> PowerBiOut | None:
    if d.bi_catalog is None:
        return None
    try:
        classe, niveis = d.bi_catalog.sugestao(ctx.release_id, kpi_id, within=within)
    except (BiCatalogUnavailableError, NotFoundError):
        # A ausência de metadados de BI não impede as demais exportações do KPI.
        return None
    return PowerBiOut(classe=classe, niveis_sugeridos=list(niveis), modelo_disponivel=True)


@router.get(
    "/kpis/{kpi_id}/export-options",
    response_model=ExportOptionsOut,
    summary="Opções de exportação no recorte",
)
def export_options(d: Deps, ctx: Ctx, kpi_id: KpiId, within: Within = None) -> ExportOptionsOut:
    """Estimativa territorial baseada na geografia publicada, sem contagens inventadas."""
    kpi = d.kpis.kpi(ctx, kpi_id)
    counts = d.gold.geography_counts(ctx, within)
    return ExportOptionsOut(
        release_id=ctx.release_id,
        within=within,
        territory_counts={
            level: counts.get(level, 0)
            for level in d.gold.indicators(ctx)[kpi.indicator]["available_levels"]
        },
        max_rows=exports.row_limit(kpi_id, d.settings.export_max_rows),
        powerbi=_sugestao_powerbi(d, ctx, kpi_id, within),
    )


def _bi_package(
    d: Deps,
    ctx: Ctx,
    data: pl.DataFrame,
    meta: dict[str, Any],
    base: export_bi.BiContext,
    pedido: dict[str, Any],
    *,
    formato: export_bi.FormatoTabelas,
) -> bytes:
    """Pacote BI (ADR-0065) sobre as mesmas linhas da exportação plana."""
    bi_ctx = dataclasses.replace(
        base,
        categories=d.gold.categories(ctx),
        geographies=d.gold.geography_hierarchy(
            ctx, data.get_column("geography_key").unique().to_list()
        ),
    )
    pacote = exports.metadados_pacote(meta, data, formato=formato, pedido=pedido)
    with exports.limite_planilha():
        return export_bi.render_bi(data, meta, bi_ctx, pacote, formato=formato)


def _export_dataset(d: Deps, dataset_id: str) -> dict[str, Any] | None:
    """Dataset do indicador, com a licença e o nome da instituição que o publica."""
    found = d.catalog.datasets(dataset_id)
    if not found:
        return None
    dataset = {k: v for k, v in found[0].items() if k != "description"}
    source = next(
        (s for s in d.catalog.sources() if s["source_id"] == dataset.get("source_id")), {}
    )
    name, acronym = source.get("institution_name"), source.get("institution_acronym")
    if name:
        dataset["produtor"] = f"{name} ({acronym})" if acronym else name
        dataset["produtor_sigla"] = acronym
    return dataset


def _conference(d: Deps, ctx: Ctx, indicator_id: str) -> dict[str, Any] | None:
    """Conferência da soma dos municípios (ADR-0067), quando o release a tem."""
    if d.bi_catalog is None:
        return None
    try:
        found = d.bi_catalog.conferencia(ctx.release_id, indicator_id)
    except BiCatalogUnavailableError:
        return None
    return dataclasses.asdict(found) if found else None


def _export_block(
    d: Deps,
    ctx: Ctx,
    body: ExportIn,
    *,
    level: str,
    grain: str | None,
    periods: list[str],
    dimensions: list[str],
    limit: int,
    total: int,
    by_address: bool,
    labels: dict[str, str],
    unit: str,
) -> tuple[pl.DataFrame, list[str], Provenance, str]:
    """Lê um recorte lógico. Cada lote municipal usa o mesmo release e o saldo do arquivo."""
    cuts: list[str | None] = [body.within]
    if by_address and level == "municipio" and body.within is None:
        cuts = [
            g["geography_key"]
            for g in d.gold.search_geographies(
                ctx, text=None, levels=("uf",), within=None, limit=100
            )
        ]
        if not cuts or len(cuts) != d.gold.geography_counts(ctx, None).get("uf"):
            raise SemanticError("não foi possível identificar todas as UFs do release")

    frames: list[pl.DataFrame] = []
    provenances = []
    for within in cuts:
        cfg, dims, obs, prov = d.kpis.export_rows(
            ctx,
            body.kpi_id,
            level=level,
            periods=periods,
            within=within,
            dimensions=dimensions,
            max_rows=limit - total,
            grain=grain,
            correction=body.correction,
            categories=body.categories,
        )
        total += len(obs)
        if total > limit or prov.truncated:
            if by_address:
                reason = (
                    f"o arquivo excede o limite de {limit:,} linhas".replace(",", ".")
                    if total > limit
                    else "um lote excede o limite de linhas do motor de consulta"
                )
                raise exports.ExportTooLargeError(
                    f"{reason}. Restrinja os períodos ou o território."
                )
            msg = (
                f"a exportação passa do limite de {limit:,} linhas".replace(",", ".")
                + "; desmarque níveis, grãos ou detalhes, ou recorte por um estado; "
                "para um extrato completo, use o contato do portal"
            )
            raise exports.ExportTooLargeError(msg)
        provenances.append(prov)
        if not frames:
            # Só depois de validar o primeiro lote, uma vez para o recorte inteiro.
            category_names = {k: c["name"] for k, c in d.gold.categories(ctx).items()}
            ufs = {
                g["geography_key"]: g["uf_abbreviation"]
                for g in d.gold.search_geographies(
                    ctx, text=None, levels=(level,), within=body.within, limit=50_000
                )
            }
            series = d.gold.series(ctx).get(cfg.indicator)
        unit_text = (
            f"{unit} a preços de {prov.price_base} ({prov.correction_label})"
            if prov.correction
            else unit
        )
        frames.append(
            exports.frame(
                obs,
                series=series,
                dims=dims,
                labels=labels,
                category_names=category_names,
                ufs=ufs,
                unit=unit_text,
            )
        )
        del obs
    data = exports.concat(frames)
    if by_address and level == "municipio":
        # A consulta ordena por período, território e breakdown_key. Cada município
        # pertence a um lote só, então a ordenação estável conserva as categorias.
        data = data.sort("periodo", "geography_key", maintain_order=True)
    return data, dims, exports.merge_provenance(provenances, ctx.release_id), unit_text


def _total_flags(d: Deps, ctx: Ctx, data: pl.DataFrame, dims: list[str]) -> pl.DataFrame:
    """Uma coluna ``<classificação>_e_total`` por dimensão (dados planos, ADR-0067).

    O arquivo traz o Total e as categorias juntos; no BI, filtrar ``_e_total`` falso evita
    somar o mesmo total duas vezes. Classificação sem Total no release não ganha a coluna.
    """
    flags = []
    for dim in dims:
        column = f"{dim}_category_key"
        if column not in data.columns:
            continue
        try:
            total = d.gold.total_category(ctx, dim)["category_key"]
        except NotFoundError:
            continue
        flags.append((pl.col(column) == total).alias(f"{dim}_e_total"))
    return data.with_columns(flags) if flags else data


def _period_columns(data: pl.DataFrame) -> pl.DataFrame:
    """Datas e rótulo do período ao lado do código (dados planos, ADR-0067).

    Mesmas regras do calendário do pacote BI (ADR-0013, ADR-0065): o Power BI ganha um
    eixo de datas sem converter ``2024M01``. Período fora do calendário fica sem datas.
    """
    calendar = export_bi.period_calendar(data["periodo"].unique().to_list()).select(
        pl.col("periodo_key").alias("periodo"),
        pl.col("inicio").alias("periodo_inicio"),
        pl.col("fim").alias("periodo_fim"),
        pl.col("rotulo_curto").alias("periodo_rotulo"),
        pl.col("ano"),
    )
    return data.join(calendar, on="periodo", how="left", maintain_order="left")


def _flat_export(
    d: Deps, ctx: Ctx, body: ExportIn, *, limit: int, by_address: bool
) -> tuple[pl.DataFrame, dict[str, Any], export_bi.BiContext]:
    """Linhas e metadados da ADR-0043, antes da escolha do formato de entrega."""
    levels = body.levels or [body.level]
    grains: list[str | None] = list(body.grains) or [body.grain]
    multi = len(levels) > 1 or len(grains) > 1 or bool(body.levels or body.grains)
    frames = []
    blocks: list[dict[str, Any]] = []
    provenances = []
    all_dims: list[str] = []
    unit_text = ""
    total = 0
    published = d.kpis.published_grain(ctx, body.kpi_id)
    cfg = d.kpis.kpi(ctx, body.kpi_id)
    labels = {dim.classification: dim.label for dim in cfg.dimensions}
    indicator = d.gold.indicators(ctx)[cfg.indicator]
    selected_grains = {grain or published for grain in grains}
    if set(body.periods_by_grain) - selected_grains:
        msg = "a seleção de períodos contém um grão não escolhido na exportação"
        raise SemanticError(msg)
    for level in levels:
        # Dimensões marginais (ADR-0016) que não se cruzam neste nível: uma passada por
        # dimensão, no mesmo arquivo (as outras colunas de dimensão ficam vazias).
        crossable = (
            not cfg.exclusive_dimensions
            or len(body.dimensions) <= 1
            or cfg.can_cross(list(body.dimensions), level)
        )
        if by_address and not crossable:
            raise SemanticError(
                "Essas dimensões não se cruzam neste nível. Use um endereço para cada detalhamento."
            )
        dim_sets = [list(body.dimensions)] if crossable else [[x] for x in body.dimensions]
        for grain, dim_set in ((g, ds) for g in grains for ds in dim_sets):
            periods = body.periods_by_grain.get(
                cast(Grain, grain or published), body.periods if not multi else []
            )
            part, dims, prov, unit_text = _export_block(
                d,
                ctx,
                body,
                level=level,
                periods=periods,
                dimensions=dim_set,
                limit=limit,
                total=total,
                grain=grain,
                by_address=by_address,
                labels=labels,
                unit=indicator["unit"],
            )
            total += part.height
            all_dims = list(dict.fromkeys([*all_dims, *dims]))
            provenances.append(prov)
            block_id = f"bloco-{len(blocks) + 1}"
            blocks.append(
                {
                    "block_id": block_id,
                    "level": level,
                    "grain": grain or published,
                    "dimensions": dims,
                    "categories": body.categories,
                    "periods_requested": periods,
                    "periods_exported": part["periodo"].unique().sort().to_list(),
                    "rows": part.height,
                    "provenance": prov.model_dump(),
                    "time_aggregation": indicator.get("time_aggregation")
                    if grain and grain != published
                    else None,
                    "correction_config": next(
                        (c.model_dump() for c in cfg.corrections if c.id == body.correction), None
                    ),
                }
            )
            part = part.with_columns(
                pl.lit(block_id).alias("block_id"),
                pl.lit(cfg.id).alias("kpi_id"),
                pl.lit(cfg.indicator).alias("indicator_id"),
                pl.lit(ctx.release_id).alias("release_id"),
            )
            if multi:
                derived = grain is not None and grain != published
                part = exports.tag(
                    part,
                    level=level,
                    grain=grain or published or "publicado",
                    kind="derivado" if derived else "publicado",
                )
            frames.append(part)
    data = exports.concat(frames)
    if by_address:
        if data.is_empty():
            # Sem observações, o Polars infere Null nas colunas de texto, inclusive periodo.
            data = data.cast({pl.Null: pl.String})
        data = _period_columns(_total_flags(d, ctx, data, all_dims))
        if body.level == "municipio":
            data = acrescentar_regiao(data, gold=d.gold, ctx=ctx)
    data = data.with_row_index("row_id", offset=1)
    prov = exports.merge_provenance(provenances, ctx.release_id)
    meta = exports.metadata(
        display=d.kpis.display(str(indicator.get("unit") or "")),
        kpi={"kpi_id": cfg.id, "label": cfg.label},
        indicator=indicator,
        dataset=_export_dataset(d, indicator["dataset_id"]),
        filters={
            "level": levels if multi else body.level,
            "grains": [g or "publicado" for g in grains] if multi else body.grain,
            "within": body.within,
            "periods": body.periods or "todos",
            "periods_by_grain": body.periods_by_grain,
            "dimensions": all_dims,
            "categories": body.categories,
            "correction": body.correction,
        },
        provenance=prov,
        rows=data.height,
        documentation=(dictionaries.entry(cfg.id) if cfg.id in dictionaries.documents else None)
        if (dictionaries := load_dictionaries(d.settings.dictionaries_dir))
        else None,
        blocks=blocks,
        data=data,
        labels=labels,
        series=d.gold.series(ctx).get(cfg.indicator),
        territory=d.gold.geography(ctx, body.within)["name"] if body.within else None,
        conference=_conference(d, ctx, cfg.indicator) if "municipio" in levels else None,
    )
    base = export_bi.BiContext(
        kpi_id=cfg.id,
        kpi_label=cfg.label,
        indicator=indicator,
        unit=unit_text,
        correction=body.correction,
        release_id=ctx.release_id,
        dims=all_dims,
        labels=labels,
        categories={},
        geographies=[],
    )
    return data, meta, base


@router.post(
    "/exports",
    summary="Exportação de um KPI",
    response_class=Response,
    responses={
        200: {
            "description": "Pacote ZIP (contrato odb-export/2.0.0)",
            "headers": {
                "X-ODB-Format": {
                    "schema": {"type": "string", "enum": ["csv", "xlsx", "parquet", "json"]}
                },
                "X-ODB-Modelo": {"schema": {"type": "string", "enum": ["plano", "estrela"]}},
            },
            "content": {
                exports.PACKAGE_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}
            },
        },
        413: {"model": ErrorOut, "description": "Exportação acima do limite de linhas"},
    },
)
def export(request: Request, d: Deps, ctx: Ctx, body: ExportIn) -> Response:
    """Pacote ZIP com os dados em CSV, XLSX, Parquet ou JSON.

    O modelo estrela separa a tabela fato das dimensões. JSON aceita apenas o modelo plano.
    Todos os formatos trazem LEIA-ME.pdf, metadados e SHA256SUMS.txt (ADR-0068).
    """
    fmt = "csv" if body.format == "bi" else body.format
    modelo = "estrela" if body.format == "bi" else body.modelo
    formato_estrela = None
    if modelo == "estrela":
        if fmt == "json":
            raise SemanticError("O modelo estrela não está disponível em JSON.")
        formato_estrela = fmt

    limit = exports.row_limit(body.kpi_id, d.settings.export_max_rows)
    data, meta, base = _flat_export(d, ctx, body, limit=limit, by_address=False)
    levels = body.levels or [body.level]
    where = "niveis" if len(levels) > 1 else levels[0]
    pedido = body.model_dump(mode="json", exclude_unset=True) | {"format": fmt, "modelo": modelo}
    if formato_estrela is not None:
        content = _bi_package(d, ctx, data, meta, base, pedido, formato=formato_estrela)
    else:
        content = exports.render_pacote(data, meta, fmt, pedido=pedido)
    sufixo = "_estrela" if modelo == "estrela" else ""
    name = f"{base.kpi_id}_{where}_{fmt}{sufixo}.zip"
    request.state.rows = data.height
    return Response(
        content,
        media_type=exports.PACKAGE_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-ODB-Release": ctx.release_id,
            # Lidos pelo log de acesso do Caddy para contar downloads (ADR-0027): o corpo
            # do POST não aparece no log.
            "X-ODB-KPI": base.kpi_id,
            "X-ODB-Format": fmt,
            "X-ODB-Modelo": modelo,
        },
    )


@flat_router.get(
    "/kpis/{kpi_id}/dados.{formato}",
    summary="Dados planos de um KPI para BI",
    response_class=Response,
    responses={
        200: {
            "description": "CSV com BOM ou Parquet com metadados, uma linha por observação",
            "content": {"text/csv": {}, exports.MEDIA_TYPES["parquet"]: {}},
            "headers": {
                name: {"schema": {"type": "integer" if name == "X-ODB-Rows" else "string"}}
                for name in (
                    "Content-Disposition",
                    "X-ODB-Release",
                    "X-ODB-Rows",
                    "X-ODB-KPI",
                    "X-ODB-Format",
                )
            },
        },
        413: {"model": ErrorOut, "description": "Exportação acima do limite de linhas"},
    },
)
def flat_data(
    request: Request,
    d: Deps,
    ctx: Ctx,
    kpi_id: KpiId,
    formato: Literal["csv", "parquet"],
    level: Level,
    dims: Dims,
    cats: Cats,
    periods: Periods,
    within: Within = None,
    grain: GrainQ = None,
    correction: CorrectionQ = None,
) -> Response:
    """Um nível por endereço. Sem ``periods``, inclui todos os períodos publicados."""
    validar_nivel_unico(request)
    # Os parâmetros já passaram pelos validadores das rotas de KPI. A lista de
    # períodos do GET não tem o teto de 50 itens do corpo do POST.
    body = ExportIn.model_construct(
        kpi_id=kpi_id,
        level=level,
        within=within,
        periods=periods,
        dimensions=dims,
        categories=cats,
        grain=grain,
        correction=correction,
        format=formato,
    )
    plan = request.state.quota.plan
    limit = plan.rows_per_file
    if limit is None:
        limit = exports.row_limit(kpi_id, d.settings.export_max_rows)

    def headers(rows: int) -> dict[str, str]:
        return {
            "Content-Disposition": f'attachment; filename="{kpi_id}_{level}.{formato}"',
            "X-ODB-Release": ctx.release_id,
            "X-ODB-Rows": str(rows),
            "X-ODB-KPI": kpi_id,
            "X-ODB-Format": formato,
        }

    if formato == "csv":
        data, _, _ = _flat_export(d, ctx, body, limit=limit, by_address=True)
        buffer = io.BytesIO()
        data.write_csv(buffer, include_bom=True)
        request.state.rows = data.height
        return Response(
            buffer.getvalue(), media_type="text/csv; charset=utf-8", headers=headers(data.height)
        )
    # O conector Parquet do Power BI lê aos saltos (``Range``): o arquivo fica pronto
    # por uma hora e o FileResponse atende os intervalos.
    cache = request.app.state.external.flat_cache
    key = flat_key(ctx.release_id, plan.name, request.url.path, request.query_params.multi_items())
    # As linhas contam na quota só quando o arquivo é gerado: o Power BI baixa o mesmo
    # arquivo várias vezes (prévia, carga, novas tentativas), e servi-lo pronto é barato.
    path = cache.get(key)
    if path is None:
        data, meta, _ = _flat_export(d, ctx, body, limit=limit, by_address=True)
        path = cache.put(key, exports.render(data, meta, "parquet"))
        rows = request.state.rows = data.height
    else:
        rows = pq.read_metadata(path).num_rows
    return FileResponse(path, media_type=exports.MEDIA_TYPES["parquet"], headers=headers(rows))


# HEAD informa tamanho e ``Accept-Ranges`` antes da leitura aos saltos. Fica fora do
# OpenAPI para não duplicar a operação.
flat_router.add_api_route(
    "/kpis/{kpi_id}/dados.{formato}",
    flat_data,
    methods=["HEAD"],
    include_in_schema=False,
    response_class=Response,
)
