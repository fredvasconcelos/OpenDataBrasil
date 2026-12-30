"""Autenticação, concorrência e medição da API externa (ADR-0066).

O piloto usa um único worker. O semáforo de consultas caras, o cache de identidades e
a proteção durante quedas do Valkey são locais a cada processo.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import logging
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.security.http import HTTPBase
from sqlalchemy import Engine
from starlette.background import BackgroundTask

from odb_api import docs_ui
from odb_api.config import ApiSettings
from odb_api.errors import error_response
from odb_api.external.flat_cache import FlatCache, flat_key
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
# Exportações têm teto de linhas próprio e ficam fora do teto de bytes da página.
EXPORTS = {kpi.export, kpi.flat_data, contas.export}
EXPENSIVE = {query.query, kpi.kpi_table, kpi.kpi_pivot, *EXPORTS}
KEY_AUTH = HTTPBearer(
    scheme_name="chave",
    bearerFormat="odb_...",
    description="Chave pessoal `odb_...` emitida em `/conta/chaves` do portal (Minhas chaves).",
    auto_error=False,
)
BASIC_AUTH = HTTPBase(
    scheme="basic",
    scheme_name="basica",
    description="Use a chave pessoal como senha. O nome de usuário é ignorado.",
    auto_error=False,
)
CHALLENGE = 'Bearer, Basic realm="OpenDataBrasil", charset="UTF-8"'
# Espera máxima na fila de consultas caras para os dados planos, antes do 503.
FLAT_QUEUE_SECONDS = 60.0


def _basic_key(credentials: HTTPAuthorizationCredentials | None) -> str | None:
    """Valida o Base64 estritamente e aceita nomes de usuário em UTF-8."""
    if not credentials or credentials.scheme.lower() != "basic":
        return None
    try:
        decoded = base64.b64decode(credentials.credentials, validate=True).decode("utf-8")
    except ValueError:
        return None
    _, separator, password = decoded.partition(":")
    return password if separator else None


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
        root = api.externa_flat_cache_dir or str(Path(tempfile.gettempdir()) / "odb-dados-planos")
        self.flat_cache = FlatCache(Path(root), api.externa_flat_cache_seconds)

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


def _flat_ready(request: Request, service: ExternalService, plan: str) -> bool:
    """Parquet dos dados planos já pronto no cache: dispensa a fila de consultas caras."""
    deps = getattr(request.app.state, "deps", None)
    if (
        deps is None
        or request.scope["endpoint"] is not kpi.flat_data
        or request.path_params.get("formato") != "parquet"
    ):
        return False
    key = flat_key(
        deps.resolver.current().release_id,
        plan,
        request.url.path,
        request.query_params.multi_items(),
    )
    return service.flat_cache.get(key) is not None


async def authorize(
    request: Request,
    service: Service,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(KEY_AUTH)],
    basic: Annotated[HTTPAuthorizationCredentials | None, Depends(BASIC_AUTH)],
) -> AsyncIterator[None]:
    """Autentica e debita o pedido antes das dependências que consultam a Gold."""
    token = credentials.credentials if credentials else _basic_key(basic)
    identity = await service.verify(token) if token else None
    if not identity or identity.plan not in service.plans:
        raise ExternalError(401, "nao_autorizado", "Chave de API ausente ou inválida.")
    plan = service.plans[identity.plan]
    ready = _flat_ready(request, service, plan.name)
    if ready:
        # Servir um Parquet já pronto é ler o disco. O Power BI repete o download inteiro
        # várias vezes por carga (mais de 30 por minuto no teste de 30/12); o teto por IP
        # continua valendo.
        request.state.quota = service.quotas.passthrough(identity.key_id, plan)
        yield
        return
    quota = await service.quotas.check(identity.key_id, plan)
    request.state.quota = quota
    if quota.retry_after:
        raise ExternalError(429, "quota_excedida", "Quota excedida.", retry_after=quota.retry_after)
    if request.scope["endpoint"] not in EXPENSIVE or ready:
        yield
        return
    # Dados planos (ADR-0067) esperam na fila: o Power BI atualiza várias consultas ao mesmo
    # tempo, e cada arquivo grande leva dezenas de segundos para ficar pronto.
    wait = FLAT_QUEUE_SECONDS if request.scope["endpoint"] is kpi.flat_data else 1
    try:
        await asyncio.wait_for(service.slots.acquire(), timeout=wait)
    except TimeoutError as exc:
        raise ExternalError(
            503, "ocupado", "Serviço ocupado. Tente novamente.", retry_after=5
        ) from exc
    try:
        yield
    finally:
        service.slots.release()


def _cache_control(request: Request, status: int) -> str:
    endpoint = request.scope.get("endpoint")
    if endpoint is docs_ui.static_asset and status == httpx.codes.OK:
        return "public, max-age=604800"
    if (
        endpoint is kpi.flat_data
        and request.url.path.endswith(".parquet")
        and status in (httpx.codes.OK, httpx.codes.PARTIAL_CONTENT)
    ):
        # O Power BI só lê aos saltos o que pode guardar; com no-store, trata a resposta
        # como fluxo e o conector Parquet recusa. Guardado só no cliente, por 1 h.
        return "private, max-age=3600"
    return "private, no-store"


async def measure(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Mede o corpo já serializado, antes do gzip. As rotas v1 não usam resposta em fluxo."""
    if any(v.startswith(KEY_PREFIX) for _, v in request.query_params.multi_items()):
        # O log de acesso do servidor lê a URL do escopo ao enviar os cabeçalhos.
        request.scope["query_string"] = b""
        return error_response(
            400,
            "chave_na_url",
            "Envie a chave no cabeçalho Authorization (Bearer ou Básica), nunca no endereço.",
        )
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
    response.headers["Cache-Control"] = _cache_control(request, response.status_code)
    if response.status_code == httpx.codes.UNAUTHORIZED and client is not None:
        response.headers["WWW-Authenticate"] = CHALLENGE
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
