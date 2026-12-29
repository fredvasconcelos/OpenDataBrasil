"""``odb orquestrar``: execuções do orquestrador da inserção (ADR-0061).

O agente e o mantenedor decidem pelo relatório e por ``erros.jsonl``; estes comandos
leem a pasta de uma execução sem abrir o JSON à mão. Para **retomar**, repete-se o
comando que iniciou a execução, com a mesma pasta: as etapas já concluídas com as mesmas
entradas são puladas e registradas como tal.

``planejar``, ``executar`` e ``decidir`` chegam com o perfil SIDRA de ponta a ponta (O3).
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Annotated, Any

import typer

from odb_orchestration.report import separar_erros

orquestrar_app = typer.Typer(
    no_args_is_help=True, help="Orquestrador da inserção: relatório, erros e reprodução."
)

Pasta = Annotated[
    Path,
    typer.Argument(exists=True, file_okay=False, help="Pasta da execução (com estado.json)."),
]


def _ler(pasta: Path) -> dict[str, Any]:
    caminho = pasta / "estado.json"
    if not caminho.exists():
        typer.echo(f"{caminho} não existe: não é a pasta de uma execução.", err=True)
        raise typer.Exit(2)
    estado: dict[str, Any] = json.loads(caminho.read_text(encoding="utf-8"))
    return estado


def _erros(pasta: Path) -> list[dict[str, Any]]:
    caminho = pasta / "erros.jsonl"
    if not caminho.exists():
        return []
    return [json.loads(x) for x in caminho.read_text(encoding="utf-8").splitlines() if x]


def _veredito(pasta: Path, estado: dict[str, Any]) -> str:
    relatorio = pasta / "relatorio.json"
    if relatorio.exists():
        return str(json.loads(relatorio.read_text(encoding="utf-8"))["veredito"])
    if estado.get("parou_em"):
        return f"FALHOU NA ETAPA {estado['parou_em']}"
    return "EM EXECUÇÃO" if estado.get("estado") == "executando" else "SEM RELATÓRIO"


@orquestrar_app.command("status")
def status(pasta: Pasta) -> None:
    """Veredito, etapas e contagem de checagens; código 1 se não passou."""
    estado = _ler(pasta)
    veredito = _veredito(pasta, estado)
    typer.echo(f"{veredito}  ({estado['execucao']}, perfil {estado['perfil']})")
    for etapa, registro in estado["etapas"].items():
        duracao = registro.get("recursos", {}).get("duracao_s")
        extra = f" {duracao:.1f} s" if isinstance(duracao, (int, float)) else ""
        typer.echo(f"  {etapa:<28} {registro.get('estado', '?')}{extra}")
    contagem = Counter(c["resultado"] for c in estado["checagens"])
    pendentes, resolvidos = separar_erros(estado, _erros(pasta))
    typer.echo(
        f"checagens: {contagem.get('pass', 0)} pass, {contagem.get('warn', 0)} warn, "
        f"{contagem.get('fail', 0)} fail; erros pendentes: {len(pendentes)}"
        f" (resolvidos na retomada: {len(resolvidos)})"
    )
    aprovado = not pendentes and not contagem.get("fail") and estado.get("estado") == "concluida"
    if not aprovado:
        raise typer.Exit(1)


@orquestrar_app.command("erros")
def erros(pasta: Pasta) -> None:
    """Uma linha por erro: situação, etapa, classe, ação, checagem e mensagem.

    Sai com 1 só se houver erro pendente; os resolvidos numa retomada aparecem marcados.
    """
    estado = _ler(pasta)
    pendentes, resolvidos = separar_erros(estado, _erros(pasta))
    if not pendentes and not resolvidos:
        typer.echo("nenhum erro registrado")
        return
    for situacao, lista in (("pendente", pendentes), ("resolvido", resolvidos)):
        for e in lista:
            alvo = e.get("check_id") or e.get("tabela") or "-"
            typer.echo(
                f"{situacao}\t{e['etapa']}\t{e['classe']}\t{e['acao']}\t{alvo}\t{e['mensagem']}"
            )
    if pendentes:
        raise typer.Exit(1)


@orquestrar_app.command("sincronizar")
def sincronizar(
    pastas: Annotated[list[Path], typer.Argument(exists=True, file_okay=False)],
) -> None:
    """Grava no PostgreSQL de operação o estado de cada pasta (restauração; idempotente).

    Usa ``ODB_PG_*``; a migração 0006 precisa estar aplicada.
    """
    from odb_orchestration.estado_pg import EstadoPostgres  # noqa: PLC0415 - carga sob demanda

    pg = EstadoPostgres.do_ambiente()
    for pasta in pastas:
        _ler(pasta)
        try:
            feito = pg.sincronizar_pasta(pasta)
            gravado = pg.resumo(feito["execucao"])
        except Exception as exc:  # mensagem curta; o arquivo continua íntegro
            primeira = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
            causa = f"{type(exc).__name__}: {primeira}"
            typer.echo(f"{pasta}: falha ao gravar no PostgreSQL: {causa}", err=True)
            raise typer.Exit(1) from exc
        typer.echo(
            f"{feito['execucao']}: {gravado['etapas']} etapas, {gravado['checagens']} "
            f"checagens ({gravado['falhas']} fail), {gravado['erros']} erros, {gravado['estado']}"
        )
        if (gravado["etapas"], gravado["checagens"], gravado["erros"]) != (
            feito["etapas"],
            feito["checagens"],
            feito["erros"],
        ):
            typer.echo(f"{pasta}: o banco não confere com a pasta", err=True)
            raise typer.Exit(1)


@orquestrar_app.command(
    "reproduzir",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
    add_help_option=False,
)
def reproduzir(contexto: typer.Context) -> None:
    """Reproduz uma integração aprovada pelo método incremental (perfil ``reproducao``).

    Os argumentos seguem para o perfil; ``odb orquestrar reproduzir --help`` os lista.
    """
    import sys  # noqa: PLC0415 - só para repassar argv ao perfil

    from odb_orchestration.profiles import reproducao  # noqa: PLC0415 - carga sob demanda

    sys.argv = ["odb orquestrar reproduzir", *contexto.args]
    reproducao.main()


@orquestrar_app.command(
    "consolidar",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
    add_help_option=False,
)
def consolidar(contexto: typer.Context) -> None:
    """Consolidação inicial da Gold integrada, D-I1 (perfil ``consolidacao``).

    Os argumentos seguem para o perfil; ``odb orquestrar consolidar --help`` os lista.
    """
    import sys  # noqa: PLC0415 - só para repassar argv ao perfil

    from odb_orchestration.profiles import consolidacao  # noqa: PLC0415 - carga sob demanda

    sys.argv = ["odb orquestrar consolidar", *contexto.args]
    consolidacao.main()
