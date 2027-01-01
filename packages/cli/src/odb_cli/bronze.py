"""Comandos de inspeção e registro da camada Bronze."""

import json
import zlib
from dataclasses import asdict
from pathlib import Path
from typing import Annotated

import typer
from sqlalchemy.exc import SQLAlchemyError

from odb_catalog import make_engine
from odb_catalog.bronze_registro import RegistroInvalidoError, registrar, registrar_promocao
from odb_common.settings import load_settings
from odb_ingestion.bronze_inventario import InventarioInvalidoError, inventariar
from odb_ingestion.bronze_promocao import PromocaoParticao, RelatorioLote, promover_lote

bronze_app = typer.Typer(no_args_is_help=True, help="Inspeção e registro da camada Bronze.")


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


@bronze_app.command("registrar")
def registrar_capturas(
    *,
    inventario: Annotated[Path, typer.Option(help="Diretório do inventário B0 com SHA conferido.")],
    localizador: Annotated[
        list[str],
        typer.Option(help="PREFIXO=SUBSTITUTO, por exemplo /logs=data/logs. Pode ser repetido."),
    ],
    executar: Annotated[
        bool, typer.Option("--executar", help="Confirma a transação. Por padrão faz ensaio.")
    ] = False,
) -> None:
    """Registra no catálogo as capturas em lote da Bronze."""
    engine = make_engine(load_settings(), pool_size=1)
    try:
        resumo = registrar(
            engine, inventario=inventario, localizadores=localizador, executar=executar
        )
    except (RegistroInvalidoError, OSError) as exc:
        typer.echo(f"Falha no registro da Bronze: {exc}", err=True)
        raise typer.Exit(1) from exc
    except SQLAlchemyError as exc:
        typer.echo(f"Falha no catálogo ao registrar a Bronze ({type(exc).__name__})", err=True)
        raise typer.Exit(1) from exc
    finally:
        engine.dispose()
    typer.echo(json.dumps(resumo, ensure_ascii=False))


@bronze_app.command("promover")
def promover(
    *,
    lote: Annotated[list[Path], typer.Option(help="Lote integrado. Pode ser repetido.")],
    destino: Annotated[Path, typer.Option(help="Raiz do volume Bronze.")],
    diario: Annotated[Path | None, typer.Option(help="Diário JSONL da execução.")] = None,
    executar: Annotated[
        bool, typer.Option("--executar", help="Grava, registra e libera os corpos na origem.")
    ] = False,
) -> None:
    """Promove as capturas SIDRA. Sem --executar, apenas ensaia a promoção."""
    engine = make_engine(load_settings(), pool_size=1) if executar else None

    def atualizar(promocao: PromocaoParticao) -> None:
        if engine is not None:
            try:
                registrar_promocao(engine, promocao)
            except SQLAlchemyError as exc:
                raise RegistroInvalidoError(f"Falha no catálogo ({type(exc).__name__})") from exc

    relatorios = []
    simuladas: dict[Path, str] = {}
    try:
        for pasta in lote:
            try:
                relatorio = promover_lote(
                    pasta,
                    destino_raiz=destino,
                    executar=executar,
                    ao_promover=atualizar if executar else None,
                    diario=diario,
                    simuladas=simuladas,
                )
            except (OSError, ValueError) as exc:
                relatorio = RelatorioLote(str(pasta), erros=[{"motivo": str(exc)}])
            relatorios.append(asdict(relatorio))
    finally:
        if engine is not None:
            engine.dispose()
    total = {
        campo: sum(r[campo] for r in relatorios)
        for campo in (
            "particoes",
            "promovidas",
            "ja_promovidas",
            "repetidas",
            "de_outro_lote",
            "bytes_originais",
            "bytes_gzip",
            "duracao_segundos",
        )
    }
    total["erros"] = sum(len(r["erros"]) for r in relatorios)
    typer.echo(
        json.dumps({"executado": executar, "lotes": relatorios, "total": total}, ensure_ascii=False)
    )
    if total["erros"]:
        raise typer.Exit(1)
