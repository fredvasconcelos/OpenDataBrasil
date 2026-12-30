"""Aplicação administrativa sem dependências de dados, cache de respostas ou telemetria."""

from __future__ import annotations

import logging
import math
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator
from starlette.exceptions import HTTPException

from odb_api.admin.service import Admin, AdminService, Service, Session, User, authenticate
from odb_api.config import ApiSettings
from odb_api.errors import error_response
from odb_api.external.service import ExternalError, handle_error
from odb_api.middleware import MAX_TRACKED_CLIENTS, rate_key
from odb_api.schemas import ErrorOut
from odb_catalog.api_access import (
    MAX_KEY_DAYS,
    AccessError,
    Account,
    AuditEvent,
    DailyUsage,
    GlobalLimits,
    Status,
)
from odb_common.settings import Settings

logger = logging.getLogger(__name__)
PER_MINUTE = 60
router = APIRouter(
    prefix="/api/v1/admin",
    dependencies=[Depends(authenticate)],
    responses={
        401: {"model": ErrorOut, "description": "Token inválido"},
        403: {"model": ErrorOut, "description": "Papel ou segundo fator ausente"},
        422: {"model": ErrorOut, "description": "Requisição inválida"},
        429: {"model": ErrorOut, "description": "Limite por IP excedido"},
        503: {"model": ErrorOut, "description": "Serviço de identidade indisponível"},
    },
)
NO_ACCOUNT: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorOut, "description": "Conta inexistente"}
}


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*")
    @classmethod
    def valid_text(cls, value: object) -> object:
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("Caractere inválido.")
        return value


class ChangePlan(Body):
    email: str
    plan: str


class CreateAccount(ChangePlan):
    display_name: str = Field(min_length=1, max_length=120)


class Created(BaseModel):
    account_id: UUID


class Reason(Body):
    reason: str = Field(min_length=1, max_length=200)


class ChangeStatus(Reason):
    email: str
    status: Status


class Issue(Body):
    email: str
    label: str = Field(min_length=1, max_length=80)
    days: int = Field(ge=1, le=MAX_KEY_DAYS, strict=True)


class Issued(BaseModel):
    prefix: str
    key: str
    expires_at: AwareDatetime


class KeyOut(BaseModel):
    prefix: str
    email: str
    label: str
    created_at: AwareDatetime
    expires_at: AwareDatetime
    revoked_at: AwareDatetime | None
    revoked_reason: str | None
    last_used_at: AwareDatetime | None


# O contrato administrativo expõe apenas as quotas da ADR-0066.
class Plan(BaseModel):
    """Quotas de um plano (``configs/api_externa/planos.toml``)."""

    name: str
    description: str
    requests_per_minute: int
    burst: int
    requests_per_day: int
    rows_per_day: int


class Plans(BaseModel):
    plans: list[Plan]
    limits: GlobalLimits = Field(serialization_alias="global")


@router.get("/sessao", summary="Sessão administrativa")
def session(user: User) -> Session:
    return user


@router.get("/contas", summary="Listar contas")
def accounts(admin: Admin) -> list[Account]:
    return admin.accounts()


@router.post(
    "/contas",
    status_code=201,
    summary="Criar conta",
    responses={409: {"model": ErrorOut, "description": "Conta existente"}},
)
def create(admin: Admin, body: CreateAccount) -> Created:
    return Created(account_id=admin.create_account(body.email, body.display_name, body.plan))


@router.post("/contas/situacao", status_code=204, summary="Alterar situação", responses=NO_ACCOUNT)
def change_status(admin: Admin, body: ChangeStatus) -> None:
    admin.set_status(body.email, body.status, body.reason)


@router.post("/contas/plano", status_code=204, summary="Alterar plano", responses=NO_ACCOUNT)
def change_plan(admin: Admin, body: ChangePlan) -> None:
    admin.set_plan(body.email, body.plan)


@router.get("/chaves", summary="Listar chaves da conta")
def keys(admin: Admin, email: str) -> list[KeyOut]:
    return [KeyOut.model_validate(key, from_attributes=True) for key in admin.keys(email)]


@router.post("/chaves", status_code=201, summary="Emitir chave", responses=NO_ACCOUNT)
def issue(admin: Admin, body: Issue) -> Issued:
    """A chave completa aparece somente nesta resposta."""
    key = admin.issue_key(body.email, body.label, body.days)
    return Issued(prefix=key.prefix, key=key.token, expires_at=key.expires_at)


@router.post(
    "/chaves/{prefix}/revogar",
    status_code=204,
    summary="Revogar chave",
    responses={404: {"model": ErrorOut, "description": "Chave não encontrada"}},
)
def revoke(admin: Admin, prefix: str, body: Reason) -> None:
    admin.revoke_key(prefix, body.reason)


@router.get("/auditoria", summary="Consultar eventos recentes")
def audit(admin: Admin, limite: Annotated[int, Query(ge=1, le=500)] = 50) -> list[AuditEvent]:
    return admin.audit(limite)


@router.get("/planos", summary="Consultar planos e limites globais")
def plans(service: Service) -> Plans:
    return Plans(
        plans=[Plan.model_validate(p, from_attributes=True) for p in service.plans.values()],
        limits=service.limits,
    )


@router.get("/uso", summary="Consultar consumo diário por conta")
def usage(admin: Admin, dias: Annotated[int, Query(ge=1, le=90)] = 30) -> list[DailyUsage]:
    return admin.usage(dias)


async def refusal(_request: Request, exc: Exception) -> Response:
    assert isinstance(exc, AccessError)  # noqa: S101
    status, message = {
        "conta_inexistente": (404, "Conta inexistente."),
        "chave_nao_encontrada": (404, "Chave não encontrada."),
        "conta_existente": (409, "Já existe uma conta com este e-mail."),
        "plano_invalido": (422, "Plano inválido."),
    }.get(exc.code, (422, "Verifique os parâmetros e a situação da conta ou chave."))
    return error_response(status, exc.code, message)


async def invalid(_request: Request, exc: Exception) -> Response:
    status = exc.status_code if isinstance(exc, HTTPException) else 422
    return error_response(status, "requisicao_invalida", "Requisição inválida.")


def create_admin_app(api: ApiSettings, common: Settings | None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.admin = AdminService.build(api, common or Settings())
        try:
            yield
        finally:
            await app.state.admin.aclose()

    app = FastAPI(
        title="Plataforma de Dados Abertos do Brasil — Administração da API externa",
        version="0.1.0",
        lifespan=lifespan,
        openapi_url=None,
        redirect_slashes=False,
    )
    app.add_exception_handler(ExternalError, handle_error)
    app.add_exception_handler(AccessError, refusal)
    app.add_exception_handler(HTTPException, invalid)
    app.add_exception_handler(RequestValidationError, invalid)
    app.include_router(router)

    @app.get("/health", summary="Saúde do serviço")
    def health() -> dict[str, Literal["ok"]]:
        return {"status": "ok"}

    # Janela móvel por conexão de origem. Não confiar em IP enviado pelo cliente.
    clients: OrderedDict[str, deque[float]] = OrderedDict()

    @app.middleware("http")
    async def protect(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        peer = rate_key(request.client.host if request.client else "desconhecido")
        times = clients.setdefault(peer, deque())
        clients.move_to_end(peer)
        if len(clients) > MAX_TRACKED_CLIENTS:
            clients.popitem(last=False)
        now = time.monotonic()
        while times and times[0] <= now - 60:
            times.popleft()
        if request.url.path != "/health" and len(times) >= PER_MINUTE:
            response: Response = error_response(
                429, "quota_excedida", "Limite de pedidos excedido."
            )
            response.headers["Retry-After"] = str(math.ceil(times[0] + 60 - now))
        else:
            if request.url.path != "/health":
                times.append(now)
            try:
                response = await call_next(request)
            except Exception as exc:
                logger.error("Erro interno da administração (%s).", type(exc).__name__)
                response = error_response(500, "erro_interno", "Erro interno da administração.")
        response.headers["Cache-Control"] = "no-store"
        return response

    return app
