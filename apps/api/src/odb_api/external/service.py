"""Autenticação, concorrência e medição da API externa (ADR-0066).

O piloto usa um único worker. O semáforo de consultas caras, o cache de identidades e
a proteção durante quedas do Valkey são locais a cada processo.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine
from starlette.background import BackgroundTask

from odb_api import docs_ui
from odb_api.config import ApiSettings
from odb_api.errors import error_response
from odb_api.external.quotas import Quota, Quotas
from odb_api.middleware import client_ip, rate_key, valkey_client
from odb_api.routes import contas, kpi, query
from odb_catalog.api_access import (
    KEY_PREFIX,
    KeyIdentity,
    KeyVerifier,
    Plan,
    access_engine,
    load_plans,
    record_usage,
)
from odb_common.settings import Settings

logger = logging.getLogger(__name__)
MAX_CACHED_KEYS = 1024
EXPENSIVE = {query.query, kpi.kpi_table, kpi.kpi_pivot, kpi.export, contas.export}
# Exportações em arquivo (ZIP, CSV) têm teto de linhas próprio, não o de bytes da página.
EXPORTS = {kpi.export, contas.export}
KEY_AUTH = HTTPBearer(
    scheme_name="chave",
    bearerFormat="odb_...",
    description="Chave pessoal `odb_...` emitida em `/conta/chaves` do portal (Minhas chaves).",
    auto_error=False,
)


class ExternalError(Exception):
    """Recusa no formato da API, com cabeçalhos opcionais."""

    def __init__(
        self, status: int, code: str, message: str, *, retry_after: int | None = None
    ) -> None:
        super().__init__(message)
        self.response = error_response(status, code, message)
        if retry_after is not None:
            self.response.headers["Retry-After"] = str(retry_after)
        if status == httpx.codes.UNAUTHORIZED:
            self.response.headers["WWW-Authenticate"] = "Bearer"


async def handle_error(_request: Request, exc: Exception) -> Response:
    assert isinstance(exc, ExternalError)  # noqa: S101
    return exc.response


class ExternalService:
    """Recursos de uma instância da API externa."""

    def __init__(
        self, api: ApiSettings, engine: Engine, plans: dict[str, Plan], quotas: Quotas
    ) -> None:
        self.api = api
        self.trusted_proxies = tuple(
            ipaddress.ip_network(cidr, strict=False) for cidr in api.trusted_proxies
        )
        self.engine = engine
        self.plans = plans
        self.quotas = quotas
        self.slots = asyncio.Semaphore(quotas.limits.expensive_concurrent)
        self.verifier = KeyVerifier(engine)
        self.http = httpx.AsyncClient(timeout=3.0)
        self._keys: dict[bytes, tuple[float, KeyIdentity]] = {}
        self._touch: dict[UUID, float] = {}

    @classmethod
    def build(cls, api: ApiSettings, settings: Settings) -> ExternalService:
        if not api.rate_limit_valkey_url.strip():
            raise ValueError("Defina ODB_API_RATE_LIMIT_VALKEY_URL para a API externa.")
        limits, plans = load_plans(settings.api_plans_path)
        engine = access_engine(settings, "api")
        if engine is None:
            raise ValueError("Defina ODB_ACCESS_API_PASSWORD para a API externa.")
        return cls(api, engine, plans, Quotas(valkey_client(api.rate_limit_valkey_url), limits))

    async def aclose(self) -> None:
        await self.http.aclose()
        await self.quotas.client.aclose()
        self.engine.dispose()

    async def verify(self, token: str) -> KeyIdentity | None:
        if not token.startswith(KEY_PREFIX):
            return None
        digest = hashlib.sha256(token.encode()).digest()
        now = time.monotonic()
        cached = self._keys.get(digest)
        if cached and cached[0] > now:
            return cached[1]
        identity = await asyncio.to_thread(self.verifier.verify, token)
        if identity:
            ttl = 30.0
            if identity.expires_at:
                ttl = min(ttl, (identity.expires_at - datetime.now(UTC)).total_seconds())
            if ttl <= 0:
                return None
            self._keys[digest] = (now + ttl, identity)
            if len(self._keys) > MAX_CACHED_KEYS:
                self._keys.pop(next(iter(self._keys)))
        return identity

    def forget(self, prefix: str) -> None:
        """A revogação por autosserviço já vale no próximo pedido deste processo."""
        self._keys = {k: v for k, v in self._keys.items() if v[1].prefix != prefix}

    async def record(self, quota: Quota, rows: int, size: int) -> None:
        now = time.monotonic()
        touch = now >= self._touch.get(quota.key_id, 0)
        if touch:
            self._touch = {key: expiry for key, expiry in self._touch.items() if expiry > now}
            self._touch[quota.key_id] = now + 60
        try:
            await asyncio.to_thread(
                record_usage, self.engine, quota.key_id, quota.day, rows, size, touch=touch
            )
        except Exception:
            logger.warning("Não foi possível registrar o consumo da API externa.")


def external(request: Request) -> ExternalService:
    service: ExternalService = request.app.state.external
    return service


Service = Annotated[ExternalService, Depends(external)]


async def authorize(
    request: Request,
    service: Service,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(KEY_AUTH)],
) -> AsyncIterator[None]:
    """Autentica e debita o pedido antes das dependências que consultam a Gold."""
    identity = await service.verify(credentials.credentials) if credentials else None
    if not identity or identity.plan not in service.plans:
        raise ExternalError(401, "nao_autorizado", "Chave de API ausente ou inválida.")
    plan = service.plans[identity.plan]
    quota = await service.quotas.check(identity.key_id, plan)
    request.state.quota = quota
    if quota.retry_after:
        raise ExternalError(429, "quota_excedida", "Quota excedida.", retry_after=quota.retry_after)
    if request.scope["endpoint"] not in EXPENSIVE:
        yield
        return
    try:
        await asyncio.wait_for(service.slots.acquire(), timeout=1)
    except TimeoutError as exc:
        raise ExternalError(
            503, "ocupado", "Serviço ocupado. Tente novamente.", retry_after=5
        ) from exc
    try:
        yield
    finally:
        service.slots.release()


async def measure(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Mede o corpo já serializado, antes do gzip. As rotas v1 não usam resposta em fluxo."""
    if any(v.startswith(KEY_PREFIX) for _, v in request.query_params.multi_items()):
        # O log de acesso do servidor lê a URL do escopo ao enviar os cabeçalhos.
        request.scope["query_string"] = b""
        return error_response(400, "chave_na_url", "Use o cabeçalho Authorization: Bearer.")
    service = external(request)
    client = None
    if request.url.path != "/health":
        client = rate_key(
            client_ip(
                request.client.host if request.client else None,
                request.headers.get("x-forwarded-for"),
                service.trusted_proxies,
            )
        )
        retry = await service.quotas.check_ip(
            client, service.api.externa_ip_per_minute, service.api.externa_auth_failures_per_10min
        )
        if retry:
            return ExternalError(
                429, "quota_excedida", "Quota excedida.", retry_after=retry
            ).response
    try:
        response = await call_next(request)
    except Exception as exc:
        # Não registrar parâmetros, corpo, credenciais ou detalhes de erros do banco.
        logger.error("Erro interno da API externa (%s).", type(exc).__name__)
        response = error_response(500, "erro_interno", "Erro interno da API.")
    if (
        request.scope.get("endpoint") is docs_ui.static_asset
        and response.status_code == httpx.codes.OK
    ):
        response.headers["Cache-Control"] = "public, max-age=604800"
    else:
        response.headers["Cache-Control"] = "private, no-store"
    if response.status_code == httpx.codes.UNAUTHORIZED and client is not None:
        await service.quotas.auth_failed(client)
    quota: Quota | None = getattr(request.state, "quota", None)
    if quota is None:
        return response
    size = int(response.headers.get("content-length", 0))
    rows = 0
    if response.status_code == httpx.codes.OK:
        if (
            size > service.api.externa_max_response_bytes
            and request.scope["endpoint"] not in EXPORTS
        ):
            response = error_response(413, "resposta_grande", "Solicite uma página menor.")
            size = len(response.body)
        else:
            rows = getattr(request.state, "rows", 0)
            if rows:
                await service.quotas.add_rows(quota, rows)
    response.headers.update(quota.headers)
    response.background = BackgroundTask(service.record, quota, rows, size)
    return response
