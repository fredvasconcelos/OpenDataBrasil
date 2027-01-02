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
from odb_common.storage import LakehouseLayout, Layer, StorageError, uri_to_local_path
from odb_ingestion.bronze_backup import (
    BackupInvalidoError,
    como_dict,
    comparar_esperados,
    conferir_conjunto,
    gravar_conjunto,
    listar_arquivos,
    restaurar_prefixo,
)
from odb_ingestion.bronze_compressao import (
    CompressaoInvalidaError,
    comprimir_lista,
    conferir_volume,
    relatorio_como_dict,
)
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


def _raizes(valores: list[str]) -> dict[str, Path]:
    raizes: dict[str, Path] = {}
    for valor in valores:
        rotulo, sep, caminho = valor.partition("=")
        if not sep or not rotulo or not caminho or rotulo in raizes:
            raise typer.BadParameter(f"Use ROTULO=CAMINHO, com rótulo único: {valor!r}")
        raizes[rotulo] = Path(caminho)
    return raizes


@bronze_app.command("backup-gravar")
def backup_gravar(
    *,
    raiz: Annotated[
        list[str], typer.Option(help="ROTULO=CAMINHO de uma raiz de origem. Pode ser repetida.")
    ],
    destino: Annotated[Path, typer.Option(help="Diretório do meio externo.")],
    nome: Annotated[str, typer.Option(help="Nome novo do conjunto.")],
    incluir: Annotated[
        list[str] | None,
        typer.Option(help="Padrão do nome de arquivo a incluir. Pode ser repetido."),
    ] = None,
    fatia_gib: Annotated[float, typer.Option(help="Tamanho máximo de cada fatia, em GiB.")] = 4.0,
    excluir: Annotated[
        list[str] | None,
        typer.Option(help="Nome no conjunto (ROTULO/caminho) a deixar de fora. Pode ser repetido."),
    ] = None,
    registrar_links: Annotated[
        bool,
        typer.Option(
            "--registrar-links", help="Anota os links simbólicos em links.jsonl em vez de recusar."
        ),
    ] = False,
    executar: Annotated[
        bool, typer.Option("--executar", help="Grava o conjunto. Sem ele, só mede.")
    ] = False,
) -> None:
    """Grava um conjunto de backup com manifesto e SHA-256 por arquivo (B5)."""
    try:
        links: list[dict[str, str]] | None = [] if registrar_links else None
        entradas = listar_arquivos(
            _raizes(raiz), incluir=incluir or (), excluir=excluir or (), links=links
        )
        relatorio = gravar_conjunto(
            entradas,
            destino,
            nome=nome,
            executar=executar,
            fatia_bytes=int(fatia_gib * 1024**3),
            links=links or (),
        )
    except (BackupInvalidoError, OSError) as exc:
        typer.echo(f"Falha no backup da Bronze: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(como_dict(relatorio), ensure_ascii=False))


@bronze_app.command("backup-conferir")
def backup_conferir(
    *,
    conjunto: Annotated[Path, typer.Option(help="Diretório do conjunto gravado.")],
    esperados: Annotated[
        Path | None,
        typer.Option(help="JSONL com nome e sha256 esperados (por exemplo, do catálogo)."),
    ] = None,
) -> None:
    """Relê o conjunto inteiro e confere cada arquivo e cada fatia."""
    try:
        relatorio = conferir_conjunto(conjunto)
        saida = como_dict(relatorio)
        ok = relatorio.ok
        if esperados is not None:
            with esperados.open(encoding="utf-8") as arquivo:
                pares = [(str(d["nome"]), str(d["sha256"])) for d in map(json.loads, arquivo)]
            comparacao = comparar_esperados(conjunto, pares)
            saida["esperados"] = {"total": len(pares), **comparacao}
            ok = ok and not comparacao["ausentes"] and not comparacao["divergentes"]
            saida["ok"] = ok
    except (BackupInvalidoError, OSError, KeyError, ValueError) as exc:
        typer.echo(f"Falha na conferência do backup: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(saida, ensure_ascii=False))
    if not ok:
        raise typer.Exit(1)


@bronze_app.command("backup-restaurar")
def backup_restaurar(
    *,
    conjunto: Annotated[Path, typer.Option(help="Diretório do conjunto gravado.")],
    prefixo: Annotated[str, typer.Option(help="Prefixo dos nomes a restaurar.")],
    alvo: Annotated[Path, typer.Option(help="Diretório vazio que recebe os arquivos.")],
) -> None:
    """Restaura um prefixo do conjunto e confere o SHA de cada arquivo."""
    try:
        relatorio = restaurar_prefixo(conjunto, prefixo=prefixo, alvo=alvo)
    except (BackupInvalidoError, OSError) as exc:
        typer.echo(f"Falha na restauração do backup: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(como_dict(relatorio), ensure_ascii=False))


def _raiz_bronze(raiz: Path | None) -> Path:
    if raiz is not None:
        return raiz
    layout = LakehouseLayout(load_settings().lakehouse_root_uri)
    return Path(uri_to_local_path(layout.layer_uri(Layer.BRONZE)))


@bronze_app.command("comprimir")
def comprimir(
    *,
    lista: Annotated[
        Path,
        typer.Option(help="JSONL com storage_uri, sha256 e bytes de cada artefato .json."),
    ],
    raiz: Annotated[
        Path | None,
        typer.Option(help="Raiz local do volume Bronze (padrão: layout do ambiente)."),
    ] = None,
    diario: Annotated[
        Path | None,
        typer.Option(help="Diário JSONL (anexado). Obrigatório com --executar."),
    ] = None,
    executar: Annotated[
        bool,
        typer.Option("--executar", help="Grava os .gz e remove os originais. Sem ele, ensaia."),
    ] = False,
    limite: Annotated[
        int | None,
        typer.Option(min=0, help="Processa no máximo N itens da lista."),
    ] = None,
) -> None:
    """Comprime em gzip os JSON da Bronze curada listados em JSONL (B4)."""
    if executar and diario is None:
        raise typer.BadParameter("--diario é obrigatório com --executar.")
    try:
        relatorio = comprimir_lista(
            lista,
            raiz=_raiz_bronze(raiz),
            diario=diario,
            executar=executar,
            limite=limite,
        )
    except (CompressaoInvalidaError, StorageError, OSError) as exc:
        typer.echo(f"Falha na compressão da Bronze: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(relatorio_como_dict(relatorio), ensure_ascii=False))
    if not relatorio.ok:
        raise typer.Exit(1)


@bronze_app.command("conferir-volume")
def conferir_volume_cmd(
    *,
    lista: Annotated[
        Path,
        typer.Option(help="Arquivo no formato sha256sum (<sha>  <caminho relativo à raiz>)."),
    ],
    raiz: Annotated[
        Path | None,
        typer.Option(help="Raiz local do volume Bronze (padrão: layout do ambiente)."),
    ] = None,
) -> None:
    """Confere os artefatos da lista no volume Bronze (original ou .gz)."""
    try:
        relatorio = conferir_volume(lista, raiz=_raiz_bronze(raiz))
    except (CompressaoInvalidaError, StorageError, OSError) as exc:
        typer.echo(f"Falha na conferência do volume Bronze: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(relatorio_como_dict(relatorio), ensure_ascii=False))
    if not relatorio.ok:
        raise typer.Exit(1)
