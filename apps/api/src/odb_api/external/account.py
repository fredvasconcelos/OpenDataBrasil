"""Autosserviço de chaves para a pessoa autenticada pelo Keycloak."""

from __future__ import annotations

import asyncio
import base64
import json
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    Field,
    StringConstraints,
)

from odb_api.errors import error_response
from odb_api.external.quotas import SAO_PAULO
from odb_api.external.service import ExternalError, Service
from odb_api.schemas import ErrorOut
from odb_catalog.api_access import (
    DEFAULT_KEY_DAYS,
    KEY_PREFIX,
    MAX_KEY_DAYS,
    SelfServiceError,
    normalize_email,
    personal_account,
)

router = APIRouter(
    prefix="/api/v1/conta",
    tags=["Minhas chaves"],
    responses={
        401: {"model": ErrorOut, "description": "Token inválido"},
        403: {"model": ErrorOut, "description": "Acesso à conta recusado"},
        409: {"model": ErrorOut, "description": "Conflito com o estado da conta"},
        422: {"model": ErrorOut, "description": "Parâmetro inválido"},
    },
)
TOKEN_AUTH = HTTPBearer(
    scheme_name="keycloak",
    bearerFormat="JWT",
    description="Token de acesso do Keycloak para gerenciar a conta e as chaves pessoais.",
    auto_error=False,
)


class UserInfo(BaseModel):
    sub: UUID
    email: Annotated[str, AfterValidator(normalize_email)]
    email_verified: Annotated[bool, BeforeValidator(lambda value: value is True)] = False


class Terms(BaseModel):
    required_version: str | None
    accepted_version: str | None


class Limits(BaseModel):
    requests_per_minute: int
    burst: int
    requests_per_day: int
    rows_per_day: int


class Usage(BaseModel):
    requests: int
    rows: int


class KeyOut(BaseModel):
    prefix: str
    label: str
    created_at: AwareDatetime
    expires_at: AwareDatetime
    revoked_at: AwareDatetime | None
    last_used_at: AwareDatetime | None
    state: Literal["active", "revoked", "expired"]


class AccountOut(BaseModel):
    email: str
    display_name: str
    plan: str
    status: str
    terms: Terms
    quotas: Limits
    usage_today: Usage
    keys: list[KeyOut]


class Acceptance(BaseModel):
    version: str


class Issue(BaseModel):
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    days: int = Field(default=DEFAULT_KEY_DAYS, ge=1, le=MAX_KEY_DAYS, strict=True)


class IssuedOut(BaseModel):
    prefix: str
    key: str
    expires_at: AwareDatetime


class Revocation(BaseModel):
    reason: str | None = Field(default=None, max_length=200)


async def handle_refusal(_request: Request, exc: Exception) -> Response:
    assert isinstance(exc, SelfServiceError)  # noqa: S101
    status = {
        "chave_nao_encontrada": 404,
        "termos_divergentes": 409,
        "termos_pendentes": 409,
        "limite_de_chaves": 409,
    }.get(exc.code, 403)
    return error_response(status, exc.code, str(exc))


async def identify(
    service: Service,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(TOKEN_AUTH)],
) -> UserInfo:
    """Só lê o cliente do JWT depois da validação do token pelo Keycloak."""
    invalid = ExternalError(401, "token_invalido", "Token de acesso inválido.")
    if not credentials or credentials.credentials.startswith(KEY_PREFIX):
        raise invalid
    token = credentials.credentials
    api = service.api
    if not api.keycloak_userinfo_url or not api.keycloak_client_id:
        raise invalid
    try:
        response = await service.http.get(
            api.keycloak_userinfo_url, headers={"Authorization": f"Bearer {token}"}, timeout=3.0
        )
        if response.status_code != httpx.codes.OK:
            raise invalid
        _, payload, _ = token.split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if not isinstance(claims, dict) or claims.get("azp") != api.keycloak_client_id:
            raise invalid
        user = UserInfo.model_validate(response.json())
    except (ValueError, httpx.HTTPError) as exc:
        raise invalid from exc
    # Com cadastro aberto, nem um POST direto pode vincular um convite por e-mail
    # sem a confirmação do Keycloak. Só o booleano true do userinfo é aceito.
    if api.externa_signup_plan.strip() and not user.email_verified:
        raise ExternalError(403, "email_nao_verificado", "Confirme seu e-mail para continuar.")
    return user


User = Annotated[UserInfo, Depends(identify)]


@router.get("", summary="Minha conta, consumo e chaves")
def account(service: Service, user: User) -> AccountOut:
    signup_plan = service.api.externa_signup_plan.strip()
    if signup_plan and signup_plan not in service.plans:
        raise ExternalError(503, "plano_indisponivel", "Plano de cadastro indisponível.")
    with personal_account(service.engine, user.sub, user.email, signup_plan=signup_plan) as current:
        plan = service.plans.get(current.plan)
        if plan is None:
            raise ExternalError(503, "plano_indisponivel", "Plano indisponível.")
        return AccountOut(
            email=current.email,
            display_name=current.display_name,
            plan=current.plan,
            status=current.status,
            terms=Terms(
                required_version=service.api.externa_terms_version or None,
                accepted_version=current.terms_version,
            ),
            quotas=Limits.model_validate(plan, from_attributes=True),
            usage_today=Usage(**current.usage(datetime.now(SAO_PAULO).date())),
            keys=[KeyOut(**row) for row in current.list_keys()],
        )


@router.post("/termos", status_code=204, summary="Aceitar a versão vigente dos termos")
def accept_terms(service: Service, user: User, body: Acceptance) -> None:
    with personal_account(service.engine, user.sub, user.email) as current:
        current.accept_terms(body.version, service.api.externa_terms_version)


@router.post("/chaves", status_code=201, summary="Emitir chave pessoal")
def issue_key(service: Service, user: User, body: Issue) -> IssuedOut:
    """A chave completa aparece somente nesta resposta."""
    with personal_account(service.engine, user.sub, user.email) as current:
        issued = current.issue_key(
            body.label,
            body.days,
            service.api.externa_terms_version,
            service.api.externa_max_active_keys,
        )
        return IssuedOut(prefix=issued.prefix, key=issued.token, expires_at=issued.expires_at)


@router.post(
    "/chaves/{prefix}/revogar",
    status_code=204,
    summary="Revogar chave pessoal",
    responses={404: {"model": ErrorOut, "description": "Chave não encontrada"}},
)
async def revoke_key(service: Service, user: User, prefix: str, body: Revocation) -> None:
    def revoke() -> None:
        with personal_account(service.engine, user.sub, user.email) as current:
            current.revoke_key(prefix, body.reason)

    await asyncio.to_thread(revoke)
    service.forget(prefix)
