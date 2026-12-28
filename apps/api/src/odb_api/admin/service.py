"""Introspecção e recursos exclusivos da administração local (ADR-0066)."""

from __future__ import annotations

import hashlib
import time
from typing import Annotated

import httpx
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Engine

from odb_api.config import ApiSettings
from odb_api.external.service import ExternalError
from odb_catalog.api_access import AccessAdmin, GlobalLimits, Plan, access_engine, load_plans
from odb_common.settings import Settings

AUTH = HTTPBearer(scheme_name="Keycloak", bearerFormat="JWT", auto_error=False)
MAX_SESSIONS = 1024


class Session(BaseModel):
    username: str = Field(min_length=1, max_length=114)
    email: str
    roles: list[str]


def invalid_token() -> ExternalError:
    return ExternalError(401, "token_invalido", "Token de acesso inválido.")


def _session(data: object, client_id: str) -> tuple[Session, int | None]:
    if not isinstance(data, dict) or data.get("active") is not True or data.get("azp") != client_id:
        raise invalid_token()
    exp = data.get("exp")
    if exp is not None and (type(exp) is not int or exp <= time.time()):
        raise invalid_token()
    realm = data.get("realm_access")
    roles = realm.get("roles") if isinstance(realm, dict) else None
    if not isinstance(roles, list) or "odb-admin" not in roles:
        raise ExternalError(403, "sem_permissao", "Acesso reservado à administração.")
    if data.get("acr") != "otp":
        raise ExternalError(403, "segundo_fator", "Confirme o segundo fator de autenticação.")
    username = data.get("preferred_username")
    if not isinstance(username, str) or not username.strip() or "\x00" in username:
        raise invalid_token()
    try:
        return Session(username=username, email=data.get("email", ""), roles=roles), exp
    except ValidationError as exc:
        raise invalid_token() from exc


class AdminService:
    def __init__(
        self, api: ApiSettings, engine: Engine, limits: GlobalLimits, plans: dict[str, Plan]
    ) -> None:
        self.api = api
        self.engine = engine
        self.limits = limits
        self.plans = plans
        self.http = httpx.AsyncClient(timeout=3.0, trust_env=False)
        self._sessions: dict[bytes, tuple[float, int, Session]] = {}

    @classmethod
    def build(cls, api: ApiSettings, settings: Settings) -> AdminService:
        if not api.keycloak_introspection_url.strip():
            raise ValueError("Defina ODB_API_KEYCLOAK_INTROSPECTION_URL.")
        if not api.keycloak_admin_api_secret.get_secret_value().strip():
            raise ValueError("Defina ODB_API_KEYCLOAK_ADMIN_API_SECRET.")
        if not api.keycloak_admin_client_id.strip():
            raise ValueError("Defina ODB_API_KEYCLOAK_ADMIN_CLIENT_ID.")
        limits, plans = load_plans(settings.api_plans_path)
        engine = access_engine(settings, "admin")
        if engine is None:
            raise ValueError("Defina ODB_ACCESS_ADMIN_PASSWORD para a administração.")
        return cls(api, engine, limits, plans)

    async def aclose(self) -> None:
        self._sessions.clear()
        await self.http.aclose()
        self.engine.dispose()

    async def verify(self, token: str) -> Session:
        digest = hashlib.sha256(token.encode()).digest()
        now = time.monotonic()
        cached = self._sessions.get(digest)
        if cached and now < cached[0] and time.time() < cached[1]:
            return cached[2]
        self._sessions.pop(digest, None)
        try:
            response = await self.http.post(
                self.api.keycloak_introspection_url,
                data={"token": token},
                auth=("odb-admin-api", self.api.keycloak_admin_api_secret.get_secret_value()),
            )
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ExternalError(
                503, "identidade_indisponivel", "Serviço de identidade indisponível."
            ) from exc
        session, exp = _session(data, self.api.keycloak_admin_client_id)
        # Sem prazo explícito, consulte o Keycloak novamente no próximo pedido.
        if exp is not None:
            self._sessions[digest] = (now + 30, exp, session)
            if len(self._sessions) > MAX_SESSIONS:
                self._sessions.pop(next(iter(self._sessions)))
        return session


def service(request: Request) -> AdminService:
    admin: AdminService = request.app.state.admin
    return admin


Service = Annotated[AdminService, Depends(service)]


async def authenticate(
    admin: Service,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(AUTH)],
) -> Session:
    if not credentials:
        raise invalid_token()
    return await admin.verify(credentials.credentials)


User = Annotated[Session, Depends(authenticate)]


def access(admin: Service, user: User) -> AccessAdmin:
    return AccessAdmin(admin.engine, f"admin:{user.username}", admin.plans)


Admin = Annotated[AccessAdmin, Depends(access)]
