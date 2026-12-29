"""Confronto integral periódico (D-I2, ADR-0062) de uma cadeia de remessas.

Roda no worker Docker, sem rede e com a Gold só para leitura. Compara a tabela de
observações integrada, na versão do último release, com a união das origens
independentes: a base original (antes da consolidação D-I1) e as Golds isoladas de cada
remessa, na ordem em que foram acrescentadas. Etapas:

1. ``prevoo``: memória e disco;
2. ``confronto``: ``confronto_integral`` (Polars por indicador e todas as colunas;
   DuckDB: contagem por dataset e amostra de valores);
3. ``retencao``: cada versão fixada continua legível e tem a contagem da base mais
   as remessas até ela (os releases anteriores dependem dessas versões).

Nada é gravado na Gold; nenhum release é registrado nem ativado.
"""

from __future__ import annotations

import argparse
import uuid
from itertools import accumulate
from pathlib import Path
from typing import Any

from odb_orchestration import preflight
from odb_orchestration.checks import AvisosConhecidos, afirmar, comparar
from odb_orchestration.estado_pg import EstadoPostgres
from odb_orchestration.model import ContratoError, Veredito
from odb_orchestration.profiles.reproducao import CHAVES, COLUNAS_OBS, OBS
from odb_orchestration.report import gerar
from odb_orchestration.runner import Contexto, Etapa, Orquestrador
from odb_orchestration.verificacao import Versao, conectar_duckdb, confronto_integral

GIB = 1024**3


def versao_de(texto: str) -> Versao:
    """``CAMINHO@VERSAO`` (caminho absoluto no contêiner)."""
    caminho, sep, versao = texto.rpartition("@")
    if not sep or not caminho.startswith("/") or not versao.isdigit():
        msg = f"{texto!r}: use /caminho/da/tabela@versao"
        raise ContratoError(msg)
    return Versao(Path(caminho), int(versao))


def _origens(ctx: Contexto) -> list[Versao]:
    return [versao_de(o) for o in ctx.parametros["origem"]]


def _integrada(ctx: Contexto) -> Versao:
    return versao_de(str(ctx.parametros["integrada"]))


def _versoes_fixadas(ctx: Contexto) -> list[int]:
    versoes = [int(v) for v in ctx.parametros.get("versoes_integradas", [])]
    if (
        not versoes
        or versoes[0] < 0
        or versoes != sorted(set(versoes))
        or len(versoes) != len(ctx.parametros["origem"])
        or versoes[-1] != _integrada(ctx).versao
    ):
        msg = (
            "informe uma versão integrada fixada por origem (base e remessas em ordem), "
            "em ordem crescente, terminando na versão do último release"
        )
        raise ContratoError(msg)
    return versoes


def prevoo(ctx: Contexto) -> dict[str, Any]:
    """Memória e disco antes de ler a tabela inteira."""
    versoes = _versoes_fixadas(ctx)
    ctx.checar(preflight.memoria(int(ctx.parametros["memoria_minima_gib"]) * GIB))
    ctx.checar(preflight.disco(ctx.pasta, int(ctx.parametros["reserva_disco_gib"]) * GIB))
    return {"origens": len(versoes), "versoes_integradas": versoes}


def confronto(ctx: Contexto) -> dict[str, Any]:
    """Tabela inteira = união das origens independentes."""
    r = confronto_integral(
        _origens(ctx),
        _integrada(ctx),
        colunas=COLUNAS_OBS,
        grupo="indicator_id",
        particao="dataset_id",
        chave=CHAVES[OBS],
        amostra=int(ctx.parametros["amostra"]),
        con=conectar_duckdb(),
    )
    ctx.checar(
        afirmar(
            "confronto.polars",
            r["polars_igual"] and r["polars_divergentes"] == 0,
            "tabela inteira = base original + remessas, por indicador e por todas as colunas",
        )
    )
    ctx.checar(
        afirmar(
            "confronto.duckdb",
            r["duckdb_contagem_por_dataset_igual"]
            and r["duckdb_amostra_encontrada"] == r["duckdb_amostra"]
            and r["duckdb_amostra_valor_diferente"] == 0,
            "DuckDB: contagem por dataset e amostra de valores iguais às origens",
        )
    )
    return r


def retencao(ctx: Contexto) -> dict[str, Any]:
    """Versões fixadas nos releases legíveis, com as contagens acumuladas."""
    versoes = _versoes_fixadas(ctx)
    con = conectar_duckdb()
    integrada = _integrada(ctx)
    origens = _origens(ctx)
    contagem = "SELECT count(*) FROM delta_scan(?, version => ?)"

    def contar(uri: str, versao: int) -> int:
        linha = con.execute(contagem, [uri, versao]).fetchone()
        if linha is None:
            msg = f"{uri}@{versao}: contagem vazia"
            raise ContratoError(msg)
        return int(linha[0])

    por_origem = [contar(o.uri, o.versao) for o in origens]
    esperadas = dict(zip(versoes, accumulate(por_origem), strict=True))
    obtidas = {v: contar(integrada.uri, v) for v in esperadas}
    ctx.checar(
        comparar(
            "retencao.contagens",
            {str(k): v for k, v in esperadas.items()},
            {str(k): v for k, v in obtidas.items()},
            "cada versão = base + remessas até ela, e legível",
        )
    )
    return {"por_versao": {f"v{k}": v for k, v in obtidas.items()}}


def etapas() -> list[Etapa]:
    """Etapas do confronto."""
    return [
        Etapa("prevoo", "memória e disco", prevoo),
        Etapa("confronto", "tabela inteira = origens (Polars e DuckDB)", confronto),
        Etapa("retencao", "versões fixadas e contagens acumuladas", retencao),
    ]


def main() -> None:
    """Linha de comando do confronto (worker Docker, sem rede)."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pasta", required=True, type=Path)
    p.add_argument(
        "--origem",
        action="append",
        required=True,
        help="CAMINHO@VERSAO: base original primeiro, depois cada remessa na ordem",
    )
    p.add_argument("--integrada", required=True, help="CAMINHO@VERSAO do último release")
    p.add_argument(
        "--versao-integrada",
        dest="versoes_integradas",
        type=int,
        action="append",
        required=True,
        help="versão integrada fixada no manifesto/estado do E7, uma por --origem na mesma ordem",
    )
    p.add_argument("--amostra", type=int, default=200_000)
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
        args.execucao or f"confronto-{uuid.uuid4().hex[:8]}",
        "confronto",
        parametros,
        avisos=AvisosConhecidos.carregar(args.avisos),
        trava=args.trava,
        estado_pg=EstadoPostgres.do_ambiente() if args.estado_pg else None,
    )
    estado = orq.executar(etapas())
    r = orq.contexto.saidas.get("confronto", {})
    numeros = [
        ("Origens (base + remessas)", "—", len(args.origem)),
        ("Indicadores", "—", r.get("polars_indicadores")),
        ("Linhas", "—", r.get("polars_linhas")),
        ("Amostra DuckDB", "—", r.get("duckdb_amostra")),
    ]
    notas = [
        "Gold montada só para leitura; nada gravado, nenhum release registrado nem ativado.",
        "Origens independentes da cadeia: a base antes da consolidação D-I1 e a Gold isolada "
        "de cada remessa.",
    ]
    print(gerar(args.pasta, estado, Veredito.CONFRONTADA, numeros, notas))


if __name__ == "__main__":
    main()
