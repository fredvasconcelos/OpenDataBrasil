"""Comandos de inspeção da camada Bronze."""

import zlib
from pathlib import Path
from typing import Annotated

import typer

from odb_ingestion.bronze_inventario import InventarioInvalidoError, inventariar

bronze_app = typer.Typer(no_args_is_help=True, help="Inspeção da camada Bronze.")


@bronze_app.command("inventario")
def inventario(
    *,
    capturas: Annotated[list[Path], typer.Option(help="Raiz dos lotes. Pode ser repetida.")],
    bronze: Annotated[Path, typer.Option(help="Raiz do volume Bronze.")],
    saida: Annotated[Path, typer.Option(help="Diretório novo para o relatório.")],
    backup: Annotated[Path | None, typer.Option(help="Raiz da cópia de backup.")] = None,
    lotes_integrados: Annotated[
        Path | None,
        typer.Option(
            help="Lista JSON de caminhos de lote, absolutos ou relativos ao diretório atual."
        ),
    ] = None,
    conferir_sha: Annotated[
        bool, typer.Option(help="Confere em fluxo o SHA-256 registrado nos recibos.")
    ] = False,
) -> None:
    """Gera o inventário B0 da Bronze."""
    try:
        inventariar(
            capturas=capturas,
            bronze=bronze,
            saida=saida,
            backup=backup,
            lotes_integrados=lotes_integrados,
            conferir_sha=conferir_sha,
        )
    except (InventarioInvalidoError, OSError, EOFError, zlib.error) as exc:
        typer.echo(f"Falha no inventário da Bronze: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Inventário da Bronze gravado em {saida}")
