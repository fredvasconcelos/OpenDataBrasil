"""Rotas expostas no serviço externo e seus mecanismos de autenticação."""

from fastapi import Depends, FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from odb_api.errors import error_response
from odb_api.external import account
from odb_api.external.service import (
    CHALLENGE,
    EXPENSIVE,
    ExternalError,
    authorize,
    handle_error,
    measure,
)
from odb_api.routes import catalog, contas, kpi, powerbi, query, territory
from odb_api.schemas import ErrorOut
from odb_catalog.api_access import SelfServiceError

DESCRIPTION = (
    "O download do modelo Power BI (.pbit, solto ou em ZIP com o LEIA-ME) é público. "
    "Para consultar os dados, "
    "envie a chave pessoal no cabeçalho Authorization como Bearer ou como senha da "
    "autenticação Básica (usuário ignorado). Em caso de 401, os dois esquemas são "
    f"anunciados em um único cabeçalho `WWW-Authenticate: {CHALLENGE}`. Há quotas por segundo, "
    "minuto e dia, de linhas por dia (horário de São Paulo) e limites globais. "
    "RateLimit-Limit, RateLimit-Remaining e RateLimit-Reset informam o teto por minuto, "
    "o saldo e os segundos até a renovação. X-ODB-Quota-Day-Remaining e "
    "X-ODB-Rows-Day-Remaining mostram os saldos diários de pedidos e linhas. "
    "Em caso de excesso, aguarde os segundos indicados em Retry-After. "
    "Minhas chaves exige o token de acesso do Keycloak."
)


async def invalid(_request: Request, exc: Exception) -> Response:
    """Não devolve valores de entrada nem as mensagens em inglês do validador."""
    assert isinstance(exc, RequestValidationError)  # noqa: S101
    fields = [str(error["loc"][1]) for error in exc.errors() if len(error.get("loc", ())) > 1]
    message = "Verifique os parâmetros da requisição."
    if fields:
        message = "Verifique os campos " + ", ".join(dict.fromkeys(fields)) + "."
    return error_response(422, "invalid_request", message)


async def http_error(_request: Request, exc: Exception) -> Response:
    assert isinstance(exc, HTTPException)  # noqa: S101
    if exc.status_code == status.HTTP_404_NOT_FOUND:
        return error_response(404, "not_found", "Recurso inexistente.")
    response = error_response(exc.status_code, "invalid_request", "Requisição inválida.")
    response.headers.update(exc.headers or {})
    return response


def install(app: FastAPI, page_max: int) -> None:
    app.middleware("http")(measure)
    app.add_exception_handler(RequestValidationError, invalid)
    app.add_exception_handler(HTTPException, http_error)
    app.add_exception_handler(ExternalError, handle_error)
    app.add_exception_handler(SelfServiceError, account.handle_refusal)
    routers = [
        catalog.router,
        territory.search_router(page_max),
        territory.router,
        kpi.router,
        kpi.flat_router,
        query.router,
    ]
    # Sem dependências, a aplicação gera o OpenAPI completo. Em execução,
    # ApiDeps.contas=None desliga o bloco. Sem release, o serviço responde 503.
    if app.state.deps is None or app.state.deps.contas is not None:
        routers.append(contas.router)
        EXPENSIVE.update((contas.table, contas.export, contas.execution, contas.recipient))
    for router in routers:
        app.include_router(
            router,
            dependencies=[Depends(authorize, scope="function")],
            responses={
                401: {"model": ErrorOut, "description": "Chave ausente ou inválida"},
                413: {"model": ErrorOut, "description": "Resposta acima do limite"},
            },
        )
    app.include_router(powerbi.router)
    app.include_router(account.router)
