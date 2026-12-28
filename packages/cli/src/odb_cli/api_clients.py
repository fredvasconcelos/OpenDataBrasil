"""``odb api-clients``: contas, chaves e auditoria da API externa (ADR-0066).

Roda na Vitrine, no serviço ``access-admin`` do ``compose.yaml`` (perfil ``identidade``),
com o papel ``odb_access_admin``. Só ``migrar`` usa o dono do banco (``odb_owner``).

Toda ação grava na auditoria quem a fez: ``--ator``, ou ``ODB_ACCESS_ACTOR``, ou
``cli:<usuário do sistema>``. A chave emitida aparece só uma vez, na saída padrão. Ela
nunca vai para o log nem para a auditoria, que guardam só o prefixo.
"""

from __future__ import annotations

import getpass
import json
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Any

import typer
from sqlalchemy import create_engine

from odb_catalog.api_access import (
    DEFAULT_KEY_DAYS,
    AccessAdmin,
    AccessError,
    access_engine,
    load_plans,
    owner_url,
)
from odb_catalog.migrate import ACCESS, current_revision, head_revision, upgrade
from odb_common.settings import Settings, load_settings

api_clients_app = typer.Typer(
    no_args_is_help=True, help="Contas, chaves e auditoria da API externa (ADR-0066)."
)
contas_app = typer.Typer(no_args_is_help=True, help="Contas da API externa.")
chaves_app = typer.Typer(no_args_is_help=True, help="Chaves de API das contas.")
api_clients_app.add_typer(contas_app, name="contas")
api_clients_app.add_typer(chaves_app, name="chaves")

Actor = Annotated[
    str | None,
    typer.Option("--ator", envvar="ODB_ACCESS_ACTOR", help="Quem faz a ação, para a auditoria."),
]
AsJson = Annotated[bool, typer.Option("--json", help="Saída em JSON.")]


def _fail(message: str) -> typer.Exit:
    typer.echo(f"erro: {message}", err=True)
    return typer.Exit(code=1)


def _admin(actor: str | None) -> AccessAdmin:
    settings = load_settings()
    engine = access_engine(settings, "admin")
    if engine is None:
        raise _fail("defina ODB_ACCESS_ADMIN_PASSWORD (papel odb_access_admin)")
    _, plans = load_plans(settings.api_plans_path)
    return AccessAdmin(engine, actor or f"cli:{getpass.getuser()}", plans)


def _run(actor: str | None, action: str, *args: Any) -> Any:
    admin = _admin(actor)
    try:
        return getattr(admin, action)(*args)
    except AccessError as exc:
        raise _fail(str(exc)) from exc


def _plain(value: object) -> object:
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    if isinstance(value, (dict, list, str, int, float, bool)) or value is None:
        return value
    return str(value)


def _emit(rows: list[Any], as_json: bool, columns: list[str]) -> None:
    records = [{k: _plain(v) for k, v in asdict(row).items()} for row in rows]
    if as_json:
        typer.echo(json.dumps(records, ensure_ascii=False, indent=2))
        return
    if not records:
        typer.echo("(nada)")
        return
    for record in records:
        typer.echo("  ".join(f"{c}={record[c]}" for c in columns))


@api_clients_app.command("migrar")
def migrar() -> None:
    """Aplica as migrações do odb_access (rodar com o papel odb_owner)."""
    settings: Settings = load_settings()
    url = owner_url(settings)
    upgrade(url, location=ACCESS)
    engine = create_engine(url)
    try:
        typer.echo(f"banco {settings.access_database} na revisão {current_revision(engine)}")
    finally:
        engine.dispose()


@api_clients_app.command("revisao")
def revisao() -> None:
    """Mostra a revisão aplicada no odb_access e a mais recente disponível."""
    engine = create_engine(owner_url(load_settings()))
    try:
        typer.echo(f"atual={current_revision(engine)} head={head_revision(ACCESS)}")
    finally:
        engine.dispose()


@api_clients_app.command("planos")
def planos(as_json: AsJson = False) -> None:
    """Mostra os planos e o teto global de configs/api_externa/planos.toml."""
    try:
        limits, plans = load_plans(load_settings().api_plans_path)
    except AccessError as exc:
        raise _fail(str(exc)) from exc
    if as_json:
        data = {"global": asdict(limits), "planos": {k: asdict(p) for k, p in plans.items()}}
        typer.echo(json.dumps(data, ensure_ascii=False, indent=2))
        return
    typer.echo(
        f"global: {limits.requests_per_minute}/min, {limits.requests_per_day}/dia, "
        f"{limits.expensive_concurrent} consulta(s) cara(s) por vez"
    )
    for plan in plans.values():
        typer.echo(
            f"{plan.name}: {plan.requests_per_minute}/min (rajada {plan.burst}), "
            f"{plan.requests_per_day}/dia, {plan.rows_per_day} linhas/dia — {plan.description}"
        )


@contas_app.command("criar")
def contas_criar(
    email: Annotated[str, typer.Option("--email", help="Contato da pessoa.")],
    nome: Annotated[str, typer.Option("--nome", help="Nome ou organização.")],
    plano: Annotated[str, typer.Option("--plano", help="Plano de quotas.")] = "piloto",
    ator: Actor = None,
) -> None:
    """Cria uma conta (no piloto, só o administrador cria contas)."""
    account_id = _run(ator, "create_account", email, nome, plano)
    typer.echo(f"conta criada: {account_id}")


@contas_app.command("listar")
def contas_listar(as_json: AsJson = False) -> None:
    """Lista as contas com o número de chaves válidas."""
    _emit(
        _run(None, "accounts"),
        as_json,
        ["email", "plan", "status", "active_keys", "display_name"],
    )


@contas_app.command("suspender")
def contas_suspender(
    email: str,
    motivo: Annotated[str, typer.Option("--motivo", help="Registrado na auditoria.")],
    ator: Actor = None,
) -> None:
    """Suspende a conta: nenhuma chave dela é aceita até reativar."""
    _run(ator, "set_status", email, "suspensa", motivo)
    typer.echo("conta suspensa")


@contas_app.command("reativar")
def contas_reativar(
    email: str,
    motivo: Annotated[str, typer.Option("--motivo", help="Registrado na auditoria.")],
    ator: Actor = None,
) -> None:
    """Reativa uma conta suspensa."""
    _run(ator, "set_status", email, "ativa", motivo)
    typer.echo("conta reativada")


@contas_app.command("plano")
def contas_plano(email: str, plano: str, ator: Actor = None) -> None:
    """Troca o plano (as quotas) da conta."""
    _run(ator, "set_plan", email, plano)
    typer.echo(f"plano alterado para {plano}")


@chaves_app.command("emitir")
def chaves_emitir(
    email: str,
    rotulo: Annotated[str, typer.Option("--rotulo", help="Para que serve (ex.: Power BI).")],
    dias: Annotated[int, typer.Option("--dias", help="Validade em dias.")] = DEFAULT_KEY_DAYS,
    ator: Actor = None,
) -> None:
    """Emite uma chave. Ela aparece só agora: entregue à pessoa por canal seguro."""
    issued = _run(ator, "issue_key", email, rotulo, dias)
    typer.echo(
        f"chave {issued.prefix} válida até {issued.expires_at:%d/%m/%Y}. "
        "Ela não será mostrada de novo:",
        err=True,
    )
    typer.echo(issued.token)


@chaves_app.command("listar")
def chaves_listar(
    email: Annotated[str | None, typer.Argument(help="Só desta conta.")] = None,
    as_json: AsJson = False,
) -> None:
    """Lista as chaves, sem o segredo."""
    _emit(
        _run(None, "keys", email),
        as_json,
        ["prefix", "email", "label", "expires_at", "revoked_at", "last_used_at"],
    )


@chaves_app.command("revogar")
def chaves_revogar(
    prefixo: str,
    motivo: Annotated[str, typer.Option("--motivo", help="Registrado na auditoria.")],
    ator: Actor = None,
) -> None:
    """Revoga a chave pelo prefixo (os 8 caracteres depois de odb_)."""
    _run(ator, "revoke_key", prefixo, motivo)
    typer.echo("chave revogada")


@api_clients_app.command("auditoria")
def auditoria(
    limite: Annotated[int, typer.Option("--limite", min=1, max=1000)] = 50,
    as_json: AsJson = False,
) -> None:
    """Últimas ações de administração, da mais recente para a mais antiga."""
    _emit(
        _run(None, "audit", limite),
        as_json,
        ["at", "actor", "action", "email", "prefix", "detail"],
    )
