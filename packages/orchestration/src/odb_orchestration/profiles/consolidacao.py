"""Consolidação inicial da Gold integrada (D-I1, ADR-0062).

Uma única vez, as tabelas compartilhadas do release vigente (observações, recortes e
dimensões) são copiadas para a raiz integrada permanente, dentro da Gold. É a última
cópia completa: daí em diante cada remessa é um commit Delta novo nessas tabelas.

A cópia nasce na mesma versão Delta da origem e é conferida arquivo a arquivo
(SHA-256), pelo log (arquivos ativos e linhas) e pela leitura do DuckDB na versão
fixada, que é o caminho da API. As pastas oficiais da Gold ficam montadas só para
leitura; só a raiz nova aceita escrita, e ela precisa estar vazia. Nenhum release é
registrado nem ativado: o release de origem continua com as próprias URIs.
"""

from __future__ import annotations

import argparse
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import polars as pl

from odb_orchestration import preflight
from odb_orchestration.checks import AvisosConhecidos, afirmar, comparar
from odb_orchestration.delta_log import arquivos_ativos, linhas
from odb_orchestration.estado_pg import EstadoPostgres
from odb_orchestration.incremental import copiar_versao
from odb_orchestration.model import ContratoError, EstadoEtapa, Veredito
from odb_orchestration.profiles.reproducao import COMPARTILHADAS, GRANDES, MARCA_CONSOLIDACAO
from odb_orchestration.report import gerar
from odb_orchestration.runner import Contexto, Etapa, Orquestrador
from odb_orchestration.verificacao import Versao, conectar_duckdb

GIB = 1024**3
MARCADOR = MARCA_CONSOLIDACAO


def _manifesto(ctx: Contexto) -> dict[str, Any]:
    dados: dict[str, Any] = json.loads(
        Path(ctx.parametros["manifesto"]).read_text(encoding="utf-8")
    )
    return dados


def _local(ctx: Contexto, uri: str) -> Path:
    """URI do manifesto → caminho no contêiner (``--mapear PREFIXO=PASTA``)."""
    for regra in ctx.parametros.get("mapear") or []:
        prefixo, pasta = regra.split("=", 1)
        if uri.startswith(prefixo):
            return Path(pasta + uri[len(prefixo) :])
    if not uri.startswith("file://"):
        msg = f"URI fora do lakehouse local: {uri}"
        raise ContratoError(msg)
    return Path(uri.removeprefix("file://"))


def origens(ctx: Contexto) -> dict[str, Versao]:
    """Tabelas compartilhadas do release de origem, na versão fixada no manifesto."""
    tabelas = {t["table_id"]: t for t in _manifesto(ctx)["tables"]}
    return {
        nome: Versao(_local(ctx, tabelas[nome]["storage_uri"]), int(tabelas[nome]["delta_version"]))
        for nome in COMPARTILHADAS
        if nome in tabelas
    }


def _raiz(ctx: Contexto) -> Path:
    return Path(ctx.parametros["raiz"])


def prevoo(ctx: Contexto) -> dict[str, Any]:
    """Memória, disco, sem rede, Gold oficial só leitura, raiz nova e manifesto completo."""
    ctx.checar(preflight.memoria(int(ctx.parametros["memoria_minima_gib"]) * GIB))
    raiz, gold = _raiz(ctx), Path(ctx.parametros["gold"])
    ctx.checar(preflight.disco(raiz, int(ctx.parametros["reserva_disco_gib"]) * GIB))
    ctx.checar(preflight.sem_rede())
    ctx.checar(
        afirmar(
            "prevoo.raiz.dentro_da_gold",
            raiz.is_relative_to(gold) and len(raiz.relative_to(gold).parts) == 1,
            f"raiz {raiz} é uma pasta de primeiro nível de {gold}",
        )
    )
    oficiais = sorted(d.name for d in gold.iterdir() if d.is_dir() and d.name != raiz.name)
    ctx.checar(
        afirmar("prevoo.gold_oficial.pastas", bool(oficiais), f"pastas oficiais: {oficiais}")
    )
    for nome in oficiais:
        ctx.checar(preflight.somente_leitura(gold / nome, f"gold_oficial.{nome}"))
    consolidada = ctx.estado.dados["etapas"].get("consolidar", {}).get("estado") in {
        EstadoEtapa.CONCLUIDA,
        EstadoEtapa.PULADA,
    }
    ctx.checar(
        afirmar(
            "prevoo.raiz.nova",
            consolidada or (raiz.is_dir() and not any(raiz.iterdir())),
            f"raiz {raiz} existe, aceita escrita e está vazia (ou foi consolidada por esta "
            "execução)",
        )
    )
    manifesto = _manifesto(ctx)
    ctx.checar(
        comparar(
            "prevoo.manifesto.release",
            ctx.parametros["release"],
            manifesto.get("release_id"),
            "manifesto é o do release de origem",
        )
    )
    tabelas = origens(ctx)
    ctx.checar(
        comparar(
            "prevoo.manifesto.tabelas",
            sorted(COMPARTILHADAS),
            sorted(tabelas),
            "manifesto tem todas as tabelas compartilhadas",
        )
    )
    for nome, origem in tabelas.items():
        ctx.checar(preflight.existe(origem.caminho / "_delta_log", f"origem.{nome}"))
    return {"oficiais": oficiais, "origens": {n: str(o.caminho) for n, o in tabelas.items()}}


def consolidar(ctx: Contexto) -> dict[str, Any]:
    """Cópia conferida de cada tabela, na versão de origem, e o marcador da raiz."""
    raiz = _raiz(ctx)
    saida: dict[str, Any] = {}
    for nome, origem in origens(ctx).items():
        destino = raiz / nome
        inventario = copiar_versao(origem.caminho, destino, origem.versao)
        ativos_origem = arquivos_ativos(origem.caminho, origem.versao)
        ativos_copia = arquivos_ativos(destino, origem.versao)
        ctx.checar(
            comparar(
                f"consolidacao.{nome}.arquivos",
                sorted(ativos_origem),
                sorted(ativos_copia),
                "a cópia tem exatamente os arquivos ativos da origem",
            )
        )
        if nome in GRANDES:
            n = linhas(ativos_copia)
            ctx.checar(
                comparar(
                    f"consolidacao.{nome}.linhas",
                    linhas(ativos_origem),
                    n,
                    "linhas da cópia = linhas da origem, pelo log",
                )
            )
        else:
            copia = pl.read_delta(str(destino), version=origem.versao)
            n = copia.height
            ctx.checar(
                afirmar(
                    f"consolidacao.{nome}.conteudo",
                    pl.read_delta(str(origem.caminho), version=origem.versao).equals(copia),
                    "conteúdo da cópia = conteúdo da origem",
                )
            )
        caminho_inv = ctx.evidencias() / f"inventario-{nome}.json"
        caminho_inv.write_text(
            json.dumps(inventario, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        saida[nome] = {
            "origem": str(origem.caminho),
            "versao": origem.versao,
            "arquivos": len(inventario),
            "linhas": n,
            "bytes": sum(i["bytes"] for i in inventario),
            "inventario": str(caminho_inv),
        }
    marcador = {
        "release_origem": ctx.parametros["release"],
        "execucao": ctx.estado.dados["execucao"],
        "consolidado_em": datetime.now(UTC).isoformat(timespec="seconds"),
        "tabelas": {n: {"versao": s["versao"], "linhas": s["linhas"]} for n, s in saida.items()},
    }
    (raiz / MARCADOR).write_text(
        json.dumps(marcador, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return saida


def conferir_leitura(ctx: Contexto) -> dict[str, Any]:
    """O DuckDB lê cada cópia na versão fixada com as mesmas linhas da origem."""
    con = conectar_duckdb()
    contagens: dict[str, int] = {}
    for nome, origem in origens(ctx).items():
        copia = Versao(_raiz(ctx) / nome, origem.versao)
        par = []
        for t in (origem, copia):
            linha = con.execute(
                "SELECT count(*) FROM delta_scan(?, version => ?)", [t.uri, t.versao]
            ).fetchone()
            par.append(int(linha[0]) if linha else -1)
        ctx.checar(
            comparar(
                f"leitura.{nome}.duckdb",
                par[0],
                par[1],
                "DuckDB lê a cópia na versão fixada com as linhas da origem",
            )
        )
        ctx.checar(
            comparar(
                f"leitura.{nome}.log",
                ctx.saidas["consolidar"][nome]["linhas"],
                par[1],
                "linhas pelo DuckDB = linhas da consolidação",
            )
        )
        contagens[nome] = par[1]
    return {"linhas": contagens}


# ---------------------------------------------------------------- tabelas fora da Gold


def _extras(ctx: Contexto) -> dict[str, tuple[Versao, str]]:
    """Tabelas do release fora das compartilhadas cujas URIs começam por um prefixo.

    ``--extras PREFIXO=PASTA``: cada tabela vai para ``raiz/PASTA/<tabela>`` (decisão do
    mantenedor de 20/12/2026 para as tabelas do Sinesp fora do volume Gold).
    """
    regras = [r.split("=", 1) for r in ctx.parametros.get("extras") or []]
    saida: dict[str, tuple[Versao, str]] = {}
    for t in _manifesto(ctx)["tables"]:
        if t["table_id"] in COMPARTILHADAS:
            continue
        for prefixo, pasta in regras:
            if t["storage_uri"].startswith(prefixo):
                origem = Versao(_local(ctx, t["storage_uri"]), int(t["delta_version"]))
                saida[t["table_id"]] = (origem, pasta)
    return saida


def prevoo_extras(ctx: Contexto) -> dict[str, Any]:
    """Raiz já consolidada do mesmo release; destino das tabelas extras ainda livre."""
    ctx.checar(preflight.memoria(int(ctx.parametros["memoria_minima_gib"]) * GIB))
    raiz, gold = _raiz(ctx), Path(ctx.parametros["gold"])
    ctx.checar(preflight.disco(raiz, int(ctx.parametros["reserva_disco_gib"]) * GIB))
    ctx.checar(preflight.sem_rede())
    oficiais = sorted(d.name for d in gold.iterdir() if d.is_dir() and d.name != raiz.name)
    for nome in oficiais:
        ctx.checar(preflight.somente_leitura(gold / nome, f"gold_oficial.{nome}"))
    marca = json.loads((raiz / MARCADOR).read_text(encoding="utf-8"))
    ctx.checar(
        comparar(
            "prevoo.extras.marca",
            ctx.parametros["release"],
            marca["release_origem"],
            "a raiz foi consolidada do mesmo release",
        )
    )
    extras = _extras(ctx)
    ctx.checar(afirmar("prevoo.extras.tabelas", bool(extras), f"{len(extras)} tabelas extras"))
    feita = ctx.estado.dados["etapas"].get("consolidar_extras", {}).get("estado") in {
        EstadoEtapa.CONCLUIDA,
        EstadoEtapa.PULADA,
    }
    for nome, (origem, pasta) in extras.items():
        ctx.checar(preflight.existe(origem.caminho / "_delta_log", f"origem.{nome}"))
        ctx.checar(
            afirmar(
                f"prevoo.extras.{nome}.livre",
                feita or not (raiz / pasta / nome).exists(),
                f"{raiz / pasta / nome} ainda não existe",
            )
        )
        ctx.checar(
            afirmar(
                f"prevoo.extras.{nome}.ja_registrada",
                feita or nome not in marca.get("extras", {}),
                "tabela ainda não registrada na marca",
            )
        )
    return {"extras": {n: str(o.caminho) for n, (o, _) in extras.items()}}


def consolidar_extras(ctx: Contexto) -> dict[str, Any]:
    """Cópia conferida (arquivos ativos e conteúdo) e registro na marca da raiz."""
    raiz = _raiz(ctx)
    saida: dict[str, Any] = {}
    for nome, (origem, pasta) in _extras(ctx).items():
        destino = raiz / pasta / nome
        inventario = copiar_versao(origem.caminho, destino, origem.versao)
        ctx.checar(
            comparar(
                f"extras.{nome}.arquivos",
                sorted(arquivos_ativos(origem.caminho, origem.versao)),
                sorted(arquivos_ativos(destino, origem.versao)),
                "a cópia tem exatamente os arquivos ativos da origem",
            )
        )
        copia = pl.read_delta(str(destino), version=origem.versao)
        ctx.checar(
            afirmar(
                f"extras.{nome}.conteudo",
                pl.read_delta(str(origem.caminho), version=origem.versao).equals(copia),
                "conteúdo da cópia = conteúdo da origem",
            )
        )
        saida[nome] = {
            "origem": str(origem.caminho),
            "uri": "file://" + str(destino),
            "versao": origem.versao,
            "linhas": copia.height,
            "bytes": sum(i["bytes"] for i in inventario),
        }
    caminho = raiz / MARCADOR
    marca = json.loads(caminho.read_text(encoding="utf-8"))
    marca.setdefault("extras", {}).update(
        {
            n: {"uri": s["uri"], "versao": s["versao"], "linhas": s["linhas"]}
            for n, s in saida.items()
        }
    )
    marca.setdefault("execucoes_extras", []).append(ctx.estado.dados["execucao"])
    temporario = caminho.with_suffix(".tmp")
    temporario.write_text(json.dumps(marca, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporario.replace(caminho)
    return saida


def conferir_extras(ctx: Contexto) -> dict[str, Any]:
    """O DuckDB lê cada cópia extra na versão fixada com as linhas da origem."""
    con = conectar_duckdb()
    contagens: dict[str, int] = {}
    for nome, (origem, pasta) in _extras(ctx).items():
        copia = Versao(_raiz(ctx) / pasta / nome, origem.versao)
        par = []
        for t in (origem, copia):
            linha = con.execute(
                "SELECT count(*) FROM delta_scan(?, version => ?)", [t.uri, t.versao]
            ).fetchone()
            par.append(int(linha[0]) if linha else -1)
        ctx.checar(comparar(f"leitura.{nome}.duckdb", par[0], par[1], "DuckDB: cópia = origem"))
        contagens[nome] = par[1]
    return {"linhas": contagens}


def etapas(*, extras: bool = False) -> list[Etapa]:
    """Sequência do perfil de consolidação; ``extras`` copia as tabelas fora da Gold."""
    if extras:
        return [
            Etapa("prevoo", "guardas das tabelas extras", prevoo_extras),
            Etapa("consolidar_extras", "cópia conferida das tabelas extras", consolidar_extras),
            Etapa("conferir_extras", "leitura pelo DuckDB na versão fixada", conferir_extras),
        ]
    return [
        Etapa("prevoo", "guardas de execução", prevoo),
        Etapa("consolidar", "cópia conferida das tabelas compartilhadas (D-I1)", consolidar),
        Etapa("conferir_leitura", "leitura pelo DuckDB na versão fixada", conferir_leitura),
    ]


def main() -> None:
    """Linha de comando da consolidação (worker Docker, sem rede)."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pasta", required=True, type=Path)
    p.add_argument("--gold", required=True, help="Gold oficial, montada só para leitura")
    p.add_argument("--raiz", required=True, help="raiz integrada nova, vazia, dentro da Gold")
    p.add_argument("--release", required=True, help="release de origem")
    p.add_argument("--manifesto", required=True, help="manifesto do release de origem (JSON)")
    p.add_argument(
        "--mapear",
        action="append",
        default=[],
        help="PREFIXO=PASTA para URIs do manifesto (por exemplo file:///c8=/c8)",
    )
    p.add_argument(
        "--extras",
        action="append",
        default=[],
        help="PREFIXO=PASTA: copia para raiz/PASTA as tabelas do release com URI no prefixo "
        "(a raiz já consolidada; só essas tabelas)",
    )
    p.add_argument("--memoria-minima-gib", type=int, default=26)
    p.add_argument("--reserva-disco-gib", type=int, default=100)
    p.add_argument("--avisos", type=Path)
    p.add_argument("--estado-pg", action="store_true", help="grava também em operations")
    p.add_argument("--trava", type=Path, required=True)
    p.add_argument("--execucao")
    args = p.parse_args()
    parametros = {
        k: (str(v) if isinstance(v, Path) else v)
        for k, v in vars(args).items()
        if k not in {"pasta", "avisos", "trava", "execucao", "estado_pg"}
    }
    orq = Orquestrador(
        args.pasta,
        args.execucao or f"consolidacao-{uuid.uuid4().hex[:8]}",
        "consolidacao",
        parametros,
        avisos=AvisosConhecidos.carregar(args.avisos),
        trava=args.trava,
        estado_pg=EstadoPostgres.do_ambiente() if args.estado_pg else None,
    )
    estado = orq.executar(etapas(extras=bool(args.extras)))
    saidas = orq.contexto.saidas.get("consolidar_extras" if args.extras else "consolidar", {})
    numeros = [
        (f"{n}: versão / linhas", f"v{s['versao']}", f"{s['linhas']:,}".replace(",", "."))
        for n, s in saidas.items()
    ]
    if saidas:
        numeros.append(
            ("Bytes copiados (GiB)", "—", round(sum(s["bytes"] for s in saidas.values()) / GIB, 2))
        )
    notas = [
        f"Release de origem: {args.release}. Nenhum release foi registrado nem ativado.",
        "Consolidação única (D-I1): daí em diante cada remessa é um commit Delta nas tabelas "
        "desta raiz (ADR-0062).",
        "Na cópia só as versões a partir da de origem são legíveis.",
        "Gold oficial montada só para leitura; só a raiz nova aceitou escrita.",
    ]
    print(gerar(args.pasta, estado, Veredito.CONSOLIDADA, numeros, notas))


if __name__ == "__main__":
    main()
