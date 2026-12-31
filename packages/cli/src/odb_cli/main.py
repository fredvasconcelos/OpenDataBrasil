"""Ponto de entrada da CLI `odb`."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from typing import Annotated

import typer

from odb_catalog import make_engine
from odb_catalog.migrate import current_revision, head_revision, upgrade
from odb_cli.api_clients import api_clients_app
from odb_cli.bronze import bronze_app
from odb_cli.doctor import Status, run_checks
from odb_cli.fontes import fontes_app
from odb_cli.gold import gold_app, indicators_app, quality_gold, query_command, release_app
from odb_cli.ingest import ingest_app, sources_app
from odb_cli.metrics import metrics_app
from odb_cli.orquestrar import orquestrar_app
from odb_cli.panorama import panorama_app
from odb_cli.silver import quality_app, silver_app
from odb_cli.smoke import run_lakehouse_smoke
from odb_common.logging import configure_logging
from odb_common.settings import Settings, load_settings

app = typer.Typer(
    no_args_is_help=True, add_completion=False, help="Operação da plataforma OpenDataBrasil."
)
db_app = typer.Typer(no_args_is_help=True, help="Banco operacional (PostgreSQL).")
smoke_app = typer.Typer(no_args_is_help=True, help="Smoke tests do ambiente.")
app.add_typer(db_app, name="db")
app.add_typer(smoke_app, name="smoke")
app.add_typer(sources_app, name="sources")
app.add_typer(ingest_app, name="ingest")
app.add_typer(bronze_app, name="bronze")
app.add_typer(silver_app, name="silver")
app.add_typer(quality_app, name="quality")
app.add_typer(gold_app, name="gold")
app.add_typer(release_app, name="release")
app.add_typer(indicators_app, name="indicators")
app.add_typer(panorama_app, name="panorama")
app.add_typer(fontes_app, name="fontes")
app.add_typer(api_clients_app, name="api-clients")
app.add_typer(metrics_app, name="metrics")
app.add_typer(orquestrar_app, name="orquestrar")
app.command("query")(query_command)
quality_app.command("gold")(quality_gold)

logger = logging.getLogger("odb.cli")


def _settings() -> Settings:
    settings = load_settings()
    configure_logging(settings.log_level)
    return settings


@app.command()
def doctor(
    as_json: Annotated[bool, typer.Option("--json", help="Saída em JSON.")] = False,
) -> None:
    """Verifica versões, camadas, disco, extensão Delta do DuckDB e PostgreSQL."""
    settings = _settings()
    checks = run_checks(settings)
    if as_json:
        typer.echo(json.dumps([asdict(c) for c in checks], ensure_ascii=False, indent=2))
    else:
        for c in checks:
            typer.echo(f"[{c.status.value.upper():4}] {c.name:22} {c.detail}")
    if any(c.status is Status.FAIL for c in checks):
        raise typer.Exit(code=1)


@db_app.command("upgrade")
def db_upgrade(revision: str = "head") -> None:
    """Aplica migrações Alembic (executar com o role odb_owner)."""
    settings = _settings()
    upgrade(settings.postgres_url(), revision)
    engine = make_engine(settings, pool_size=1)
    try:
        typer.echo(f"banco {settings.pg_database} na revisão {current_revision(engine)}")
    finally:
        engine.dispose()


@db_app.command("current")
def db_current() -> None:
    """Mostra a revisão aplicada e a revisão head disponível."""
    settings = _settings()
    engine = make_engine(settings, pool_size=1)
    try:
        typer.echo(f"atual={current_revision(engine)} head={head_revision()}")
    finally:
        engine.dispose()


@smoke_app.command("lakehouse")
def smoke_lakehouse(
    keep: Annotated[bool, typer.Option(help="Mantém a tabela de smoke em tmp/.")] = False,
) -> None:
    """Escreve v0 a v2 em tmp/, lê a v0 por Polars e DuckDB e compara."""
    settings = _settings()
    report = run_lakehouse_smoke(settings, keep=keep)
    typer.echo(json.dumps({"status": "ok", **asdict(report)}, ensure_ascii=False, indent=2))
