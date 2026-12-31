"""Aplicação FastAPI (ADR-0009).

Execução: ``uvicorn --factory odb_api.app:create_default_app``.
"""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from starlette.types import Receive, Scope, Send

from odb_api import docs_ui, errors, telemetry, warmup
from odb_api.admin.routes import create_admin_app
from odb_api.config import ApiSettings
from odb_api.deps import ApiDeps, build_deps
from odb_api.external import routes as external_routes
from odb_api.external.service import ExternalService
from odb_api.middleware import Limiter, RateLimiter, SharedRateLimiter, make_middleware
from odb_api.response_cache import ResponseCache, make_cache_middleware
from odb_api.routes import catalog, contas, kpi, metrics, query, territory
from odb_api.routes.common import Deps
from odb_api.schemas import HealthOut
from odb_common.logging import configure_logging
from odb_common.settings import Settings

DESCRIPTION = (
    "Consulta aos dados analíticos publicados (release Gold em Delta Lake). "
    "Nenhuma rota aceita SQL ou caminhos: as consultas são estruturadas e passam "
    "pelas regras semânticas do catálogo. Toda resposta informa o release usado."
)


class PortalGZipMiddleware(GZipMiddleware):
    """Deixa a malha negociar e servir o gzip já pronto, inclusive quando q=0 (D3)."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # O Parquet dos dados planos (ADR-0067) já vem comprimido e responde a ``Range``,
        # que o gzip quebraria.
        if scope["type"] == "http" and (
            scope["path"].startswith("/api/v1/geometries/")
            or scope["path"].endswith("/dados.parquet")
        ):
            await self.app(scope, receive, send)
        else:
            await super().__call__(scope, receive, send)


def build_limiter(settings: ApiSettings) -> Limiter:
    """Limitador compartilhado em Valkey quando configurado; senão, por processo (V1)."""
    if settings.rate_limit_valkey_url:
        return SharedRateLimiter.from_url(
            settings.rate_limit_valkey_url, settings.rate_limit_per_minute
        )
    return RateLimiter(settings.rate_limit_per_minute)


def create_app(
    deps: ApiDeps | None, settings: ApiSettings | None = None, *, common: Settings | None = None
) -> FastAPI:
    """Aplicação com os componentes informados (os testes injetam os seus).

    ``deps=None`` monta só as rotas, para gerar o contrato OpenAPI.
    """
    settings = settings or (deps.settings if deps else ApiSettings())
    if settings.mode == "admin":
        return create_admin_app(settings, common)

    is_external = settings.mode == "externa"
    if is_external and deps is not None and settings is not deps.settings:
        deps = replace(deps, settings=settings)
    limiter = None if is_external else build_limiter(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if is_external:
            _app.state.external = ExternalService.build(settings, common or Settings())
        # O uvicorn só aceita pedidos neste processo depois desta etapa (warmup.py).
        if deps is not None and settings.warm_on_start:
            lock = Path(
                settings.warm_lock_path or Path(tempfile.gettempdir()) / "odb-api-warm.lock"
            )
            await asyncio.to_thread(warmup.warm, deps, lock)
        try:
            yield
        finally:
            if limiter is not None:
                await limiter.aclose()
            else:
                await _app.state.external.aclose()
            if deps is not None:
                deps.close()

    app = FastAPI(
        title="Plataforma de Dados Abertos do Brasil — API" + (" externa" if is_external else ""),
        version="0.1.0",
        description=external_routes.DESCRIPTION if is_external else DESCRIPTION,
        docs_url=None if is_external else "/docs",
        redoc_url=None if is_external else "/redoc",
        lifespan=lifespan,
    )
    app.state.deps = deps
    errors.install(app)
    if limiter is None:
        external_routes.install(app, settings.externa_page_max)
        app.include_router(docs_ui.router)
        app.add_middleware(PortalGZipMiddleware, minimum_size=1024)
    else:
        # Ordem: o último registrado é o mais externo. O cache fica dentro do limite de
        # requisições (respostas do cache também contam) e dentro da compressão.
        if deps is not None:
            cache = ResponseCache(settings.response_cache_mb * 1024 * 1024)
            app.state.response_cache = cache
            contas_svc = deps.contas
            contas_release = (
                (lambda: contas_svc.resolver.current().release_id) if contas_svc else None
            )
            app.middleware("http")(
                make_cache_middleware(
                    cache,
                    lambda: deps.resolver.current().release_id,
                    contas_release=contas_release,
                )
            )
        app.middleware("http")(make_middleware(limiter, settings.trusted_proxies))
        app.add_middleware(PortalGZipMiddleware, minimum_size=1024)
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "If-None-Match"],
            expose_headers=[
                "X-ODB-Release",
                "ETag",
                "Content-Disposition",
                "X-ODB-KPI",
                "X-ODB-Format",
                "X-ODB-Modelo",
            ],
        )
        routers = (
            catalog.router,
            territory.search_router(),
            territory.router,
            kpi.navigation_router,
            kpi.router,
            query.router,
            metrics.router,
        )
        for router in (*routers, contas.router):
            app.include_router(router)

    @app.get("/health", tags=["operação"], summary="Saúde do serviço")
    def health(d: Deps) -> HealthOut:
        """PostgreSQL acessível, release ativo resolvido e coerência do portal.

        ``portal`` é ``degraded`` quando algum KPI da configuração não casa com o
        release ativo; esses KPIs saem da navegação e os demais seguem no ar
        (ADR-0015). O serviço continua saudável (200).
        """
        d.catalog.ping()
        ctx = d.resolver.current()
        unavailable = d.kpis.unavailable(ctx)
        return HealthOut(
            status="ok",
            release_id=ctx.release_id,
            portal="degraded" if unavailable else "ok",
            unavailable_kpis=unavailable,
        )

    return app


def create_default_app() -> FastAPI:
    """Aplicação com a configuração do ambiente (``ODB_*`` e ``ODB_API_*``)."""
    settings = Settings()
    configure_logging(settings.log_level)
    api = ApiSettings()
    if api.mode == "admin":
        return create_app(None, api, common=settings)
    deps = build_deps(settings, api)
    app = create_app(deps, common=settings)
    # A instrumentação HTTP captura a URL antes da remoção de chaves indevidas.
    if deps.settings.mode == "portal":
        telemetry.setup(app, code_version=settings.code_version, environment=settings.env)
    return app


def write_openapi(path: str) -> None:
    """Grava o contrato OpenAPI (``python -m odb_api.app <arquivo>``)."""
    import json  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    spec = create_app(None).openapi()
    Path(path).write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    import sys

    write_openapi(sys.argv[1])
