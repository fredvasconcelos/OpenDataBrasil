"""Reprodução de uma integração já aprovada pelo método incremental (O1 e O2, ADR-0062).

Parte da mesma base e da mesma remessa de uma integração feita pelo método antigo
(cópia integral, ``combinar_releases_sidra.py``) e prova que o método incremental chega
ao mesmo conteúdo, medindo memória e tempo. Sem rede; a Gold oficial é montada só para
leitura e nada é gravado nela: as tabelas integradas desta prova ficam na pasta da
execução.

Escopo (E7 completa): ``indicator_observation`` e ``dim_breakdown`` por acréscimo; as
dimensões pequenas unidas pela regra de ``odb_modeling.integracao`` e gravadas como
versão nova só quando mudam; os ``fact_onda_t*`` promovidos por cópia; o manifesto do
release; o confronto do acréscimo; o confronto integral e os pares D-3. O pacote do
catálogo (E8) e a QA (E9) dependem do catálogo PostgreSQL e ficam para a etapa seguinte.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, TypedDict

import deltalake as dl
import polars as pl

from odb_modeling import contracts
from odb_modeling.integracao import unir_dimensao
from odb_orchestration import preflight, registro
from odb_orchestration.catalogo import ativos, checagens_padrao, importar_metadados
from odb_orchestration.checks import AvisosConhecidos, afirmar, comparar
from odb_orchestration.delta_log import acoes_do_commit, arquivos_ativos, linhas
from odb_orchestration.estado_pg import EstadoPostgres
from odb_orchestration.incremental import (
    acrescentar_arquivos,
    acrescentar_chaves_novas,
    copiar_versao,
    sha256_arquivo,
)
from odb_orchestration.model import (
    ContratoError,
    DadoError,
    EstadoEtapa,
    Resultado,
    Severidade,
    Veredito,
)
from odb_orchestration.profiles import pacote, pacote_incremental, sidra
from odb_orchestration.report import gerar
from odb_orchestration.runner import Contexto, Etapa, Orquestrador, codigo_da_etapa
from odb_orchestration.verificacao import (
    Versao,
    conectar_duckdb,
    confronto_acrescimo,
    confronto_integral,
)
from odb_processing.quality import CheckStatus, check_contract, check_required, check_unique
from odb_semantics import SemanticCatalog

GIB = 1024**3
LAYOUT_TARGET_SIZE = 64 * 1024**2
# D10.4 (29/12/2026): sem limite, o z-order dos 31,9 M recortes chegou a 26,6 GB de RSS; com
# 8 GiB de memória antes do spill, 8,6 GB e 49 s; com 4 GiB, falha limpa sem commit.
LAYOUT_MAX_SPILL_SIZE = 8 * 1024**3
MARCA_LAYOUT = "odbManterLayout"
OBS, REC = "indicator_observation", "dim_breakdown"
GRANDES = (OBS, REC)
PEQUENAS = (
    "dim_category",
    "dim_classification",
    "dim_indicator",
    "dim_indicator_node",
    "dim_period",
    "dim_geography",
    "dim_geometry",
    "bridge_geography_ancestor",
    "bridge_period_ancestor",
)
COMPARTILHADAS = GRANDES + PEQUENAS
MARCA_CONSOLIDACAO = "_consolidacao.json"
CHAVES = {
    OBS: ["indicator_id", "geography_key", "period", "breakdown_key"],
    REC: ["breakdown_key"],
}
COLUNAS_OBS = [
    "indicator_id",
    "dataset_id",
    "geography_key",
    "level_id",
    "period",
    "breakdown_key",
    "value",
    "value_status",
    "value_raw",
    "value_decimals",
    "unit",
    "flags",
    "source_table_id",
    "source_variable_id",
    "silver_table_version",
    "bronze_artifact_id",
    "bronze_checksum_sha256",
    "gold_build_id",
]
CONTADAS = (OBS, REC, "dim_indicator", "dim_indicator_node", "dim_category")
IGNORADOS_NA_VERIFICACAO = {"segundos", "rss_max_mb"}
POR_REMESSA = (
    "acrescentar_observacoes",
    "acrescentar_recortes",
    "unir_dimensoes",
    "promover_fatos",
    "manter_layout",
    "montar_manifesto",
    "verificar_acrescimo",
    "pares_d3",
)


# ---------------------------------------------------------------- utilitários


def _p(ctx: Contexto, nome: str) -> Path:
    return Path(ctx.parametros[nome])


def _json(caminho: Path) -> Any:
    return json.loads(caminho.read_text(encoding="utf-8"))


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


def _manifesto(ctx: Contexto, nome: str) -> dict[str, dict[str, Any]]:
    return {t["table_id"]: t for t in _json(_p(ctx, nome))}


def _tab(ctx: Contexto, manifesto: str, tabela: str) -> Versao:
    ref = _manifesto(ctx, manifesto)[tabela]
    return Versao(_local(ctx, ref["uri"]), int(ref["version"]))


def _raiz(ctx: Contexto) -> Path:
    """Raiz das tabelas produzidas: a pasta da execução ou uma raiz nova da Gold (D-I1)."""
    return Path(ctx.parametros.get("raiz_integrada") or ctx.pasta)


def _permanente(ctx: Contexto) -> Path | None:
    """Raiz permanente da Gold integrada (modo real, D-I1), se houver."""
    valor = ctx.parametros.get("raiz_permanente")
    return Path(valor) if valor else None


def _exigir_permanente(ctx: Contexto) -> Path:
    raiz = _permanente(ctx)
    if raiz is None:
        msg = "etapa da inserção real sem --raiz-permanente"
        raise ContratoError(msg)
    return raiz


def _integrado(ctx: Contexto, tabela: str) -> Path:
    permanente = _permanente(ctx)
    if permanente is not None:
        return permanente / tabela
    return _raiz(ctx) / "integrado" / tabela


def _nativo(ctx: Contexto, tabela: str) -> Path:
    permanente = _permanente(ctx)
    return (permanente or _raiz(ctx)) / "nativo" / tabela


def _com_referencia(ctx: Contexto) -> bool:
    """Reprodução (com a integração de referência) ou inserção real (sem ela)."""
    return bool(ctx.parametros.get("evidencias_referencia"))


def _ref(ctx: Contexto, nome: str) -> Path:
    return _p(ctx, "evidencias_referencia") / nome


def _gravar(ctx: Contexto, nome: str, dados: Any) -> str:
    caminho = ctx.evidencias() / nome
    caminho.write_text(json.dumps(dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return str(caminho)


def _contrato(nome: str) -> Any:
    return getattr(contracts, nome.upper())


def _versao_base(ctx: Contexto, tabela: str) -> int:
    return int(ctx.saidas["consolidar"][tabela]["versao"])


def _versoes_append(ctx: Contexto) -> dict[str, int]:
    return {
        OBS: int(ctx.saidas["acrescentar_observacoes"]["prova"]["versao_nova"]),
        REC: int(ctx.saidas["acrescentar_recortes"]["prova"]["versao_nova"]),
    }


# ---------------------------------------------------------------- E0


def _gold_somente_leitura(ctx: Contexto) -> None:
    """Gold oficial só leitura; com raiz integrada dentro dela, só a raiz nova aceita escrita.

    A raiz integrada (D-I1) é uma pasta nova ao lado das oficiais: cada pasta oficial
    continua recusando escrita, e a raiz não pode coincidir com nenhuma delas.
    """
    gold = _p(ctx, "gold")
    raiz = Path(ctx.parametros.get("raiz_integrada") or ctx.pasta)
    if not raiz.is_relative_to(gold) or raiz == gold:
        ctx.checar(preflight.somente_leitura(gold, "gold_oficial"))
        return
    topo = raiz.relative_to(gold).parts[0]
    oficiais = sorted(d.name for d in gold.iterdir() if d.is_dir() and d.name != topo)
    ctx.checar(
        afirmar("prevoo.gold_oficial.pastas", bool(oficiais), f"pastas oficiais: {oficiais}")
    )
    for nome in oficiais:
        ctx.checar(preflight.somente_leitura(gold / nome, f"gold_oficial.{nome}"))
    destino = gold / topo
    # Numa retomada, a raiz já consolidada por esta mesma execução é a dela.
    consolidada = ctx.estado.dados["etapas"].get("consolidar", {}).get("estado") in {
        EstadoEtapa.CONCLUIDA,
        EstadoEtapa.PULADA,
    }
    ctx.checar(
        afirmar(
            "prevoo.raiz_integrada.nova",
            consolidada or not destino.exists() or not any(destino.iterdir()),
            f"raiz integrada {destino} nova (inexistente ou vazia) ou desta execução",
        )
    )


def prevoo(ctx: Contexto) -> dict[str, Any]:
    """E0: memória, disco, rede ausente, Gold oficial só leitura e entradas presentes."""
    ctx.checar(preflight.memoria(int(ctx.parametros["memoria_minima_gib"]) * GIB))
    ctx.checar(preflight.disco(ctx.pasta, int(ctx.parametros["reserva_disco_gib"]) * GIB))
    ctx.checar(preflight.sem_rede())
    if _permanente(ctx) is None:
        _gold_somente_leitura(ctx)
    else:
        _raiz_permanente_escrevivel(ctx)
    nomes = ["manifesto_base", "manifesto_remessa", "semantica_remessa", "pares_anteriores"]
    if _com_referencia(ctx):
        nomes.append("evidencias_referencia")
    for nome in nomes:
        ctx.checar(preflight.existe(_p(ctx, nome), nome))
    if ctx.parametros.get("catalogo"):
        catalogo = ["catalogo_base", "metadados_remessa"]
        if _com_referencia(ctx):
            catalogo.append("referencia_catalogo")
        for nome in catalogo:
            ctx.checar(preflight.existe(_p(ctx, nome), nome))
        if _com_referencia(ctx):
            # Na inserção real a fase sem rede não alcança o catálogo: ele é
            # conferido em ``prevoo_catalogo``, já na fase com o PostgreSQL.
            _catalogo_acessivel(ctx)
    for tabela in COMPARTILHADAS:
        for manifesto in ("manifesto_base", "manifesto_remessa"):
            ctx.checar(
                preflight.existe(_tab(ctx, manifesto, tabela).caminho, f"{manifesto}.{tabela}")
            )
    return {}


def _catalogo_acessivel(ctx: Contexto) -> None:
    ativo = {a["scope"]: a["release_id"] for a in ativos(_engine())}
    ctx.checar(
        afirmar(
            "prevoo.catalogo",
            registro.ESCOPO in ativo,
            f"catálogo acessível, com release ativo no escopo {registro.ESCOPO}",
        )
    )


def _raiz_permanente_escrevivel(ctx: Contexto) -> None:
    """Modo real: só a raiz permanente aceita escrita; as outras pastas da Gold, não."""
    gold = _p(ctx, "gold")
    raiz = _exigir_permanente(ctx)
    ctx.checar(
        afirmar(
            "prevoo.raiz_permanente.dentro_da_gold",
            raiz.is_relative_to(gold) and len(raiz.relative_to(gold).parts) == 1,
            f"raiz permanente {raiz} é uma pasta de primeiro nível da Gold {gold}",
        )
    )
    ctx.checar(
        afirmar(
            "prevoo.raiz_permanente.consolidada",
            (raiz / MARCA_CONSOLIDACAO).is_file(),
            f"{raiz} tem a marca da consolidação inicial (D-I1)",
        )
    )
    ctx.checar(preflight.escrevivel(raiz, "raiz_permanente"))
    outras = sorted(d.name for d in gold.iterdir() if d.is_dir() and d != raiz)
    for nome in outras:
        ctx.checar(preflight.somente_leitura(gold / nome, f"gold_oficial.{nome}"))


def prevoo_catalogo(ctx: Contexto) -> dict[str, Any]:
    """Modo real, fase com rede: catálogo acessível antes de juntar e importar."""
    _catalogo_acessivel(ctx)
    return {}


# ---------------------------------------------------------------- E7


def ancorar(ctx: Contexto) -> dict[str, Any]:
    """Modo real (D-I1): a base é a raiz permanente, na versão fixada pela base.

    Nada é copiado. Para cada tabela compartilhada, a versão esperada é a do
    release da base quando o manifesto aponta para a raiz permanente, ou a da
    marca da consolidação inicial quando a base ainda está na pasta de origem.
    A última versão da tabela tem de ser essa: um commit além dela (órfão de uma
    inserção interrompida) para a execução antes de qualquer escrita.
    """
    raiz = _exigir_permanente(ctx)
    marca = _json(raiz / MARCA_CONSOLIDACAO)
    base = _manifesto(ctx, "manifesto_base")
    saida: dict[str, Any] = {}
    for tabela in COMPARTILHADAS:
        destino = _integrado(ctx, tabela)
        ref = base[tabela]
        if _local(ctx, ref["uri"]) == destino:
            esperada, origem = int(ref["version"]), "release_base"
        else:
            ctx.checar(
                comparar(
                    f"ancora.{tabela}.marca",
                    ctx.parametros["release_base"],
                    marca["release_origem"],
                    "a marca da consolidação é do release da base",
                )
            )
            esperada, origem = int(marca["tabelas"][tabela]["versao"]), "marca"
            ctx.checar(
                comparar(
                    f"ancora.{tabela}.versao_da_base",
                    int(ref["version"]),
                    esperada,
                    "versão consolidada = versão fixada no release da base",
                )
            )
        atual = dl.DeltaTable(str(destino)).version()
        ctx.checar(
            comparar(
                f"ancora.{tabela}.sem_commit_orfao",
                esperada,
                atual,
                "última versão da raiz permanente = versão da base (nenhum commit órfão)",
            )
        )
        ativos_base = arquivos_ativos(destino, esperada)
        n = (
            linhas(ativos_base)
            if tabela in GRANDES
            else pl.read_delta(str(destino), version=esperada).height
        )
        saida[tabela] = {"versao": esperada, "linhas": n, "origem": origem}
    return saida


def consolidar(ctx: Contexto) -> dict[str, Any]:
    """Consolidação inicial (D-I1): a última cópia completa, para as tabelas integradas."""
    saida: dict[str, Any] = {}
    for tabela in COMPARTILHADAS:
        base = _tab(ctx, "manifesto_base", tabela)
        destino = _integrado(ctx, tabela)
        inventario = copiar_versao(base.caminho, destino, base.versao)
        ativos_origem = arquivos_ativos(base.caminho, base.versao)
        ativos_copia = arquivos_ativos(destino, base.versao)
        ctx.checar(
            comparar(
                f"consolidacao.{tabela}.arquivos",
                sorted(ativos_origem),
                sorted(ativos_copia),
                "a cópia tem exatamente os arquivos ativos da base",
            )
        )
        if tabela in GRANDES:
            n = linhas(ativos_copia)
            ctx.checar(
                comparar(
                    f"consolidacao.{tabela}.linhas",
                    linhas(ativos_origem),
                    n,
                    "linhas da cópia = linhas da base, pelo log",
                )
            )
        else:
            origem = pl.read_delta(str(base.caminho), version=base.versao)
            copia = pl.read_delta(str(destino), version=base.versao)
            n = copia.height
            ctx.checar(
                afirmar(
                    f"consolidacao.{tabela}.conteudo",
                    origem.equals(copia),
                    "conteúdo da cópia = conteúdo da base",
                )
            )
        saida[tabela] = {
            "versao": base.versao,
            "arquivos": len(inventario),
            "linhas": n,
            "bytes": sum(i["bytes"] for i in inventario),
            "inventario": _gravar(ctx, f"inventario-{tabela}.json", inventario),
        }
    return saida


def acrescentar_observacoes(ctx: Contexto) -> dict[str, Any]:
    """E7a: arquivos da remessa copiados e registrados num commit ``add``."""
    remessa = _tab(ctx, "manifesto_remessa", OBS)
    prova, inventario = acrescentar_arquivos(
        _integrado(ctx, OBS),
        _versao_base(ctx, OBS),
        remessa.caminho,
        remessa.versao,
        chave=CHAVES[OBS],
        particao="dataset_id",
        rotulo=OBS,
    )
    ctx.checar(
        afirmar(
            "acrescimo.observacao.so_add",
            prova.acoes_no_commit == ["add", "commitInfo"],
            "commit só com add e commitInfo",
        )
    )
    ctx.checar(
        afirmar(
            "acrescimo.observacao.base_contida",
            prova.base_contida,
            "todos os arquivos da base continuam ativos",
        )
    )
    ctx.checar(
        comparar(
            "acrescimo.observacao.linhas",
            ctx.saidas["consolidar"][OBS]["linhas"]
            + linhas(arquivos_ativos(remessa.caminho, remessa.versao)),
            prova.linhas_total,
            "linhas = base + remessa (log)",
        )
    )
    return {
        "prova": prova.to_json(),
        "inventario": _gravar(ctx, "inventario-remessa-observacao.json", inventario),
    }


def acrescentar_recortes(ctx: Contexto) -> dict[str, Any]:
    """E7b: só as chaves novas de ``dim_breakdown``, com chave comum de conteúdo igual."""
    remessa = _tab(ctx, "manifesto_remessa", REC)
    prova, comuns = acrescentar_chaves_novas(
        _integrado(ctx, REC),
        _versao_base(ctx, REC),
        remessa.caminho,
        remessa.versao,
        chave=CHAVES[REC],
        rotulo=REC,
    )
    ctx.checar(
        afirmar(
            "acrescimo.recortes.so_add",
            prova.acoes_no_commit == ["add", "commitInfo"],
            "commit só com add e commitInfo",
        )
    )
    ctx.checar(
        afirmar(
            "acrescimo.recortes.base_contida",
            prova.base_contida,
            "todos os arquivos da base continuam ativos",
        )
    )
    return {"prova": prova.to_json(), "chaves_comuns_iguais": comuns}


def unir_dimensoes(ctx: Contexto) -> dict[str, Any]:
    """E7c: dimensões pequenas unidas pela chave; versão nova só quando mudam."""
    saida: dict[str, Any] = {}
    for nome in PEQUENAS:
        destino = _integrado(ctx, nome)
        vb = _versao_base(ctx, nome)
        remessa = _tab(ctx, "manifesto_remessa", nome)
        base = pl.read_delta(str(destino), version=vb)
        adicional = pl.read_delta(str(remessa.caminho), version=remessa.versao)
        ct = _contrato(nome)
        unido, info = unir_dimensao(
            nome,
            base,
            adicional,
            list(ct.key),
            acrescentar_coordenadas=bool(ctx.parametros["acrescentar_coordenadas"]),
            base_combinada=bool(ctx.parametros["base_combinada"]),
        )
        resultados = [check_contract(unido, ct), check_required(unido, ct), check_unique(unido, ct)]
        ctx.checar(
            afirmar(
                f"dimensoes.{nome}.contrato",
                all(r.status.value == "pass" for r in resultados),
                "contrato, obrigatórios e unicidade da dimensão unida",
            )
        )
        if unido.equals(base):
            versao = vb
        else:
            unido.write_delta(str(destino), mode="overwrite")
            versao = dl.DeltaTable(str(destino)).version()
            ctx.checar(
                afirmar(
                    f"dimensoes.{nome}.versao_anterior_intacta",
                    pl.read_delta(str(destino), version=vb).equals(base),
                    "a versão da base continua legível e igual",
                )
            )
        saida[nome] = {"versao": versao, "linhas": unido.height, **info}
    return saida


def promover_fatos(ctx: Contexto) -> dict[str, Any]:
    """E7d: ``fact_onda_t*`` novos copiados como tabelas próprias, com hash da árvore."""
    base = _manifesto(ctx, "manifesto_base")
    remessa = _manifesto(ctx, "manifesto_remessa")
    fatos = sorted(t for t in remessa if t not in COMPARTILHADAS)
    estranhos = [t for t in fatos if not t.startswith(sidra.PREFIXO_FATO_NATIVO)]
    comuns = [t for t in fatos if t in base]
    if estranhos or comuns:
        msg = f"tabela de remessa fora do contrato (estranhas {estranhos}, comuns {comuns})"
        raise ContratoError(msg)
    saida = {}
    for nome in fatos:
        origem = _local(ctx, remessa[nome]["uri"])
        destino = _nativo(ctx, nome)
        h = sidra.promover_fato(origem, destino)
        versao = dl.DeltaTable(str(destino)).version()
        ctx.checar(
            comparar(
                f"fatos.{nome}.versao",
                int(remessa[nome]["version"]),
                versao,
                "versão promovida = versão da remessa",
            )
        )
        saida[nome] = {"tree_sha256": h, "versao": versao}
    return saida


def _extras_da_marca(ctx: Contexto) -> dict[str, dict[str, Any]]:
    raiz = _permanente(ctx)
    if raiz is None:
        return {}
    extras: dict[str, dict[str, Any]] = _json(raiz / MARCA_CONSOLIDACAO).get("extras", {})
    return extras


class _OpcoesLayout(TypedDict):
    target_size: int
    max_spill_size: int
    commit_properties: dl.CommitProperties
    post_commithook_properties: dl.PostCommitHookProperties


def _otimizar_tabela(
    ctx: Contexto,
    nome: str,
    entrada: int,
    *,
    executar: bool,
    datasets: list[str],
    marca: str,
    target_size: int,
    max_spill_size: int,
) -> dict[str, Any]:
    caminho = _integrado(ctx, nome)
    atual = dl.DeltaTable(str(caminho))
    antes = arquivos_ativos(caminho, entrada)
    saida = atual.version()
    prefixo = f"layout.{nome}"
    segundos = 0.0
    depois = antes
    if executar and saida == entrada:
        # A trava do orquestrador serializa execuções. Recuse retries sobre outra escrita.
        inicio_ms = time.time_ns() // 1_000_000
        opcoes: _OpcoesLayout = {
            "target_size": target_size,
            "max_spill_size": max_spill_size,
            "commit_properties": dl.CommitProperties(
                custom_metadata={MARCA_LAYOUT: marca, "odbLayoutInicioMs": inicio_ms},
                max_commit_retries=0,
            ),
            "post_commithook_properties": dl.PostCommitHookProperties(cleanup_expired_logs=False),
        }
        if nome == REC:
            atual.optimize.z_order(["breakdown_key"], **opcoes)
        else:
            atual.optimize.compact(partition_filters=[("dataset_id", "in", datasets)], **opcoes)
        saida = atual.version()
        segundos = (time.time_ns() // 1_000_000 - inicio_ms) / 1000

    if saida != entrada:
        if not executar or saida != entrada + 1:
            msg = f"{nome}: versão atual {saida} incompatível com a entrada {entrada} do layout"
            raise ContratoError(msg)
        acoes = acoes_do_commit(caminho, saida)
        info: dict[str, Any] = next((a["commitInfo"] for a in acoes if "commitInfo" in a), {})
        if info.get(MARCA_LAYOUT) != marca:
            msg = f"{nome}: v{saida} não é um OPTIMIZE desta etapa; verifique a escrita pendente"
            raise ContratoError(msg)
        mudancas = [(k, v) for a in acoes for k, v in a.items() if k != "commitInfo"]
        depois = arquivos_ativos(caminho, saida)
        protocolo_antes = dl.DeltaTable(str(caminho), version=entrada).protocol()
        checagens = [
            comparar(f"{prefixo}.operacao", "OPTIMIZE", info.get("operation"), "operação Delta"),
            afirmar(
                f"{prefixo}.acoes",
                {k for k, _ in mudancas} == {"add", "remove"}
                and all(v.get("dataChange") is False for _, v in mudancas),
                "somente add e remove com dataChange=false além do commitInfo",
            ),
            comparar(f"{prefixo}.linhas", linhas(antes), linhas(depois), "linhas pelo log"),
            afirmar(
                f"{prefixo}.protocolo",
                protocolo_antes == atual.protocol(),
                "protocolo de leitura, escrita e features preservados",
            ),
        ]
        if nome == OBS:
            particoes = set(datasets)
            fora_antes = {
                k: a for k, a in antes.items() if a.particao["dataset_id"] not in particoes
            }
            fora_depois = {
                k: a for k, a in depois.items() if a.particao["dataset_id"] not in particoes
            }
            checagens.append(
                afirmar(
                    f"{prefixo}.particoes",
                    fora_antes == fora_depois,
                    "arquivos ativos fora das partições da remessa preservados",
                )
            )
        for checagem in checagens:
            ctx.checar(checagem)
        if any(c.resultado == Resultado.FAIL for c in checagens):
            msg = f"{nome}: OPTIMIZE v{saida} falhou nas provas de manutenção física"
            raise DadoError(msg)
        # Os tempos no commit permitem recuperar a duração depois de uma interrupção.
        segundos = max(0, int(info["timestamp"]) - int(info["odbLayoutInicioMs"])) / 1000

    return {
        "versao_entrada": entrada,
        "versao_saida": saida,
        "arquivos_antes": len(antes),
        "arquivos_depois": len(depois),
        "bytes_antes": sum(a.size_bytes for a in antes.values()),
        "bytes_depois": sum(a.size_bytes for a in depois.values()),
        "segundos": segundos,
    }


def manter_layout(ctx: Contexto) -> dict[str, Any]:
    """Reorganiza os arquivos do append e registra as versões a publicar."""
    versoes = _versoes_append(ctx)
    prova = ctx.saidas["acrescentar_observacoes"]["prova"]
    datasets = sorted(set(prova["particoes_novas"]) | set(prova["particoes_comuns"]))
    habilitada = ctx.parametros.get("manter_layout") is not False
    # O z-order reescreve a dim_breakdown inteira (1,15 GB no 0c475f08) e, sem VACUUM, cada
    # execução soma esse volume ao disco e ao pacote da beta. Por isso só roda quando pedido:
    # na remessa do confronto integral (D-I2), a cada cinco remessas e antes de beta ou produção.
    ordenar = bool(ctx.parametros.get("ordenar_recortes"))
    tamanho = ctx.parametros.get("layout_target_size")
    target_size = LAYOUT_TARGET_SIZE if tamanho is None else int(tamanho)
    spill = ctx.parametros.get("layout_max_spill_size")
    max_spill_size = LAYOUT_MAX_SPILL_SIZE if spill is None else int(spill)
    if target_size <= 0 or max_spill_size <= 0:
        msg = "layout_target_size e layout_max_spill_size devem ser positivos"
        raise ContratoError(msg)
    impressao = {
        "codigo": codigo_da_etapa(Etapa("manter_layout", "", manter_layout)),
        "execucao": ctx.execucao,
        "versoes_entrada": versoes,
        "datasets": datasets,
        "ordenar_recortes": ordenar,
        "target_size": target_size,
        "max_spill_size": max_spill_size,
    }
    marca = hashlib.sha256(json.dumps(impressao, sort_keys=True).encode()).hexdigest()
    return {
        nome: _otimizar_tabela(
            ctx,
            nome,
            versoes[nome],
            executar=habilitada and (ordenar if nome == REC else bool(datasets)),
            datasets=datasets,
            marca=marca,
            target_size=target_size,
            max_spill_size=max_spill_size,
        )
        for nome in (REC, OBS)
    }


def montar_manifesto(ctx: Contexto) -> dict[str, Any]:
    """E7e: manifesto do release, com as versões fixadas das tabelas integradas."""
    base = _manifesto(ctx, "manifesto_base")
    remessa = _manifesto(ctx, "manifesto_remessa")
    versoes = {
        **{n: ctx.saidas["manter_layout"][n]["versao_saida"] for n in GRANDES},
        **{n: ctx.saidas["unir_dimensoes"][n]["versao"] for n in PEQUENAS},
    }
    manifesto = [
        {
            "table_id": nome,
            "uri": "file://" + str(_integrado(ctx, nome)),
            "version": versoes[nome],
            "contract": _contrato(nome).version,
            "quality": "passed",
        }
        for nome in COMPARTILHADAS
    ]
    # Mesma ordem do combinar: compartilhadas, herdadas em ordem alfabética, fatos novos.
    # Na inserção real, uma herdada copiada para a raiz permanente (extras da marca)
    # passa a apontar para a cópia, na mesma versão.
    extras = _extras_da_marca(ctx)
    for nome in sorted(base):
        if nome in COMPARTILHADAS:
            continue
        if nome in extras:
            ctx.checar(
                comparar(
                    f"manifesto.extras.{nome}.versao",
                    int(base[nome]["version"]),
                    int(extras[nome]["versao"]),
                    "a cópia na raiz permanente tem a versão fixada na base",
                )
            )
            manifesto.append({**base[nome], "uri": extras[nome]["uri"]})
        else:
            manifesto.append(base[nome])
    fora = sorted(
        t["table_id"]
        for t in manifesto
        if _permanente(ctx) is not None
        and not _local(ctx, t["uri"]).is_relative_to(_p(ctx, "gold"))
    )
    ctx.checar(
        comparar(
            "manifesto.dentro_da_gold",
            [],
            fora,
            "toda tabela do release fica no volume Gold",
        )
    )
    manifesto += [
        {
            "table_id": nome,
            "uri": "file://" + str(_nativo(ctx, nome)),
            "version": dados["versao"],
            "contract": remessa[nome]["contract"],
            "quality": remessa[nome]["quality"],
        }
        for nome, dados in ctx.saidas["promover_fatos"].items()
    ]
    caminho = _gravar(ctx, "manifesto-integrado.json", manifesto)
    return {"tabelas": len(manifesto), "manifesto": caminho, "versoes": versoes}


# ---------------------------------------------------------------- confrontos


def verificar_acrescimo(ctx: Contexto) -> dict[str, Any]:
    """Confronto do acréscimo: integrada nas partições novas = base + remessa."""
    vb = _versao_base(ctx, OBS)
    r = confronto_acrescimo(
        Versao(_integrado(ctx, OBS), vb),
        _tab(ctx, "manifesto_remessa", OBS),
        Versao(_integrado(ctx, OBS), ctx.saidas["montar_manifesto"]["versoes"][OBS]),
        colunas=COLUNAS_OBS,
        grupo="indicator_id",
        particao="dataset_id",
    )
    ctx.checar(
        afirmar(
            "verificacao.acrescimo.igual",
            r["igual"] and r["divergentes"] == 0,
            "partições tocadas: integrada = base + remessa, por todas as colunas",
        )
    )
    ctx.checar(
        comparar(
            "verificacao.acrescimo.linhas",
            r["linhas_esperadas"],
            r["linhas"],
            "linhas nas partições tocadas",
        )
    )
    return r


def pares_d3(ctx: Contexto) -> dict[str, Any]:
    """Pares D-3 iguais aos da integração anterior; nenhum nativo pareado é tocado."""
    versao = ctx.saidas["unir_dimensoes"]["dim_indicator"]["versao"]
    indicadores = pl.read_delta(str(_integrado(ctx, "dim_indicator")), version=versao)
    atuais = sidra.pares_d3(indicadores)
    anteriores = sidra.ler_pares(_p(ctx, "pares_anteriores") / "pares-d3.csv", atuais.schema)
    novos = {i["id"] for i in _json(_p(ctx, "semantica_remessa"))["indicators"]}
    tocados = sorted(novos & set(anteriores["nativo"]))
    ctx.checar(
        comparar(
            "pares.nativos_pareados_intocados",
            [],
            tocados,
            "a remessa não traz coordenadas para nativo já pareado",
        )
    )
    ctx.checar(
        afirmar(
            "pares.mesmos_pares",
            sidra.mesmos_pares(atuais, anteriores),
            "pares curado e nativo iguais aos da integração anterior",
        )
    )
    copias = {}
    for nome in ("pares-d3.csv", "pares-d3.json"):
        destino = ctx.evidencias() / nome
        shutil.copyfile(_p(ctx, "pares_anteriores") / nome, destino)
        copias[nome] = sha256_arquivo(destino)
        if not _com_referencia(ctx):
            continue
        ctx.checar(
            comparar(
                f"reproducao.pares.{nome}",
                sha256_arquivo(_ref(ctx, nome)),
                copias[nome],
                "arquivo de pares igual byte a byte ao da referência",
            )
        )
    return {"pares": atuais.height, "sha256": copias}


def verificar_integral(ctx: Contexto) -> dict[str, Any]:
    """Confronto integral (D-I2): tabela inteira contra as origens, Polars e DuckDB."""
    versoes = ctx.saidas["montar_manifesto"]["versoes"]
    r = confronto_integral(
        [_tab(ctx, "manifesto_base", OBS), _tab(ctx, "manifesto_remessa", OBS)],
        Versao(_integrado(ctx, OBS), versoes[OBS]),
        colunas=COLUNAS_OBS,
        grupo="indicator_id",
        particao="dataset_id",
        chave=CHAVES[OBS],
        amostra=int(ctx.parametros["amostra"]),
        contar={n: Versao(_integrado(ctx, n), versoes[n]) for n in CONTADAS},
        con=conectar_duckdb(),
    )
    ctx.checar(
        afirmar(
            "verificacao.integral.polars",
            r["polars_igual"] and r["polars_divergentes"] == 0,
            "tabela inteira = base + remessa, por indicador e por todas as colunas",
        )
    )
    ctx.checar(
        afirmar(
            "verificacao.integral.duckdb",
            r["duckdb_contagem_por_dataset_igual"]
            and r["duckdb_amostra_encontrada"] == r["duckdb_amostra"]
            and r["duckdb_amostra_valor_diferente"] == 0,
            "DuckDB: contagem por dataset e amostra de valores iguais às origens",
        )
    )
    _gravar(ctx, "verificacao-integrada.json", r)
    if not _com_referencia(ctx):
        return r
    referencia = _json(_ref(ctx, "verificacao-combinado.json"))
    deterministicos = {
        k: v
        for k, v in referencia.items()
        if k not in IGNORADOS_NA_VERIFICACAO and not k.startswith("duckdb_amostra")
    }
    ctx.checar(
        comparar(
            "reproducao.verificacao_igual",
            deterministicos,
            {k: r.get(k) for k in deterministicos},
            "mesmos resultados da verificação da referência (exceto amostra, tempo e memória)",
        )
    )
    return r


# ---------------------------------------------------------------- catálogo (E7)


def _engine() -> Any:
    """Catálogo da integração, pelas variáveis ``ODB_PG_*`` do contêiner."""
    from odb_catalog.db import make_engine  # noqa: PLC0415 - só nas etapas de catálogo
    from odb_common.settings import Settings  # noqa: PLC0415

    return make_engine(Settings())


VALORES_PADRAO: tuple[Any, ...] = (None, [], {}, False, "")


def diferencas_de_schema(
    referencia: Any, nosso: Any, caminho: str = "", acc: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Compara dois JSON: campos faltantes, valores diferentes e campos novos.

    Um campo novo é uma chave que só ``nosso`` tem (o modelo ganhou um campo opcional
    depois da referência); ele conta como compatível só com valor padrão.
    """
    acc = acc if acc is not None else {"faltantes": [], "diferentes": [], "novos": {}}
    if isinstance(referencia, dict) and isinstance(nosso, dict):
        acc["faltantes"] += [f"{caminho}.{k}" for k in referencia if k not in nosso]
        for k, v in nosso.items():
            if k in referencia:
                diferencas_de_schema(referencia[k], v, f"{caminho}.{k}", acc)
            else:
                chave = f"{caminho}.{k}"
                novo = acc["novos"].setdefault(chave, {"ocorrencias": 0, "nao_padrao": 0})
                novo["ocorrencias"] += 1
                novo["nao_padrao"] += v not in VALORES_PADRAO
    elif isinstance(referencia, list) and isinstance(nosso, list):
        if len(referencia) != len(nosso):
            acc["diferentes"].append(f"{caminho} (tamanho)")
        for x, y in zip(referencia, nosso, strict=False):
            diferencas_de_schema(x, y, f"{caminho}[]", acc)
    elif referencia != nosso:
        acc["diferentes"].append(caminho)
    return acc


def juntar_catalogos(ctx: Contexto) -> dict[str, Any]:
    """Catálogos nativos (portal e semântica) da base e da remessa, unidos.

    Roda o ``juntar_catalogos_sidra.py`` da árvore de código do release, como as etapas
    do pacote: os modelos do portal mudam entre versões, e o arquivo unido precisa ser
    lido pelo mesmo código que o grava.
    """
    saida = ctx.pasta / "catalogo-nativo"
    if saida.exists():
        shutil.rmtree(saida)  # saída de uma tentativa anterior desta mesma etapa
    argumentos = [
        "--base",
        str(_p(ctx, "catalogo_base")),
        "--acrescimo",
        str(_p(ctx, "semantica_remessa").parent),
        "--saida",
        str(saida),
    ]
    if ctx.parametros["acrescentar_coordenadas"]:
        argumentos.append("--acrescentar-coordenadas")
    resultado: dict[str, Any] = {
        "script": pacote.rodar_script(ctx, "juntar_catalogos_sidra", *argumentos)
    }
    for nome in ("portal", "semantic"):
        destino = saida / f"{nome}.json"
        dados = _json(destino)
        if not _com_referencia(ctx):
            resultado[nome] = {"arquivo": str(destino), "sha256": sha256_arquivo(destino)}
            continue
        referencia = _ref(ctx, "nativo") / f"{nome}.json"
        # Mesmo conteúdo, na mesma ordem; campos novos de modelos posteriores à
        # referência só com valor padrão. Com o código da referência, byte a byte.
        dif = diferencas_de_schema(_json(referencia), dados)
        dif["diferentes"] = dif["diferentes"][:50]
        dif["faltantes"] = dif["faltantes"][:50]
        evidencia = _gravar(ctx, f"diferencas-{nome}.json", dif)
        ctx.checar(
            afirmar(
                f"reproducao.catalogo_nativo.{nome}",
                not dif["faltantes"]
                and not dif["diferentes"]
                and all(v["nao_padrao"] == 0 for v in dif["novos"].values()),
                f"{nome}.json unido com o conteúdo da referência; campos novos só com "
                f"valor padrão ({', '.join(sorted(dif['novos'])) or 'nenhum'})",
                evidencia=evidencia,
            )
        )
        resultado[nome] = {
            "arquivo": str(destino),
            "sha256": sha256_arquivo(destino),
            "igual_byte_a_byte": sha256_arquivo(destino) == sha256_arquivo(referencia),
            "campos_novos": sorted(dif["novos"]),
        }
    return resultado


def importar_catalogo(ctx: Contexto) -> dict[str, Any]:
    """Metadados da remessa no catálogo da integração, sem mudar nenhum ativo."""
    pasta = _p(ctx, "metadados_remessa")
    r = importar_metadados(_engine(), pasta / "catalogo-remessa-dados.sql", checagens_padrao(pasta))
    ctx.checar(
        comparar(
            "catalogo.ativos_inalterados",
            r["ativos_antes"],
            r["ativos_depois"],
            "releases ativos de todos os escopos iguais antes e depois da importação",
        )
    )
    return r


def _linhas_do_build(ctx: Contexto) -> dict[str, int | None]:
    obs = ctx.saidas["acrescentar_observacoes"]["prova"]["linhas_total"]
    rec = ctx.saidas["acrescentar_recortes"]["prova"]["linhas_total"]
    dims = {n: ctx.saidas["unir_dimensoes"][n]["combinado"] for n in PEQUENAS}
    return {OBS: obs, REC: rec, **dims}


def registrar_release(ctx: Contexto) -> dict[str, Any]:
    """Build Gold, checagens e release ``validated`` no catálogo; nada é ativado."""
    caminho_manifesto = Path(ctx.saidas["montar_manifesto"]["manifesto"])
    manifesto = _json(caminho_manifesto)
    catalogo = SemanticCatalog.model_validate_json(
        _p(ctx, "semantica_remessa").read_text(encoding="utf-8")
    )
    acrescimo = bool(ctx.parametros["acrescentar_coordenadas"])
    checks = registro.checagens_produzidas(
        manifesto,
        COMPARTILHADAS,
        disjuntas={OBS} if acrescimo else set(),
        acrescimo=acrescimo,
        catalogo=catalogo,
    )
    pares = _json(ctx.pasta / "evidencias" / "pares_d3" / "pares-d3.json")
    checks += registro.checagens_integracao(ctx.saidas["verificar_integral"], pares)
    for c in checks:
        ctx.checar(
            comparar(
                f"registro.{c.check_id}",
                CheckStatus.PASS.value,
                c.status.value,
                c.message,
                severidade=Severidade.AVISO
                if c.status is CheckStatus.WARN
                else Severidade.BLOQUEIA,
            )
        )
    out = registro.registrar(
        _engine(),
        manifesto,
        checks,
        linhas=_linhas_do_build(ctx),
        rotulo=f"{'retomada' if _com_referencia(ctx) else 'insercao'}{ctx.parametros['rotulo']}",
        code_version=str(ctx.parametros["code_version"]),
        entradas={
            "perfil": "reproducao (ADR-0062)" if _com_referencia(ctx) else "insercao (ADR-0062)",
            "release_base": ctx.parametros["release_base"],
            "release_remessa": ctx.parametros["release_remessa"],
            "manifesto_sha256": registro.sha256(caminho_manifesto),
            "codigo_sha256": registro.sha256(Path(__file__)),
            "limits": "Integração incremental sem mudança de valores; nada ativado.",
            "raiz_permanente": ctx.parametros.get("raiz_permanente"),
        },
        impressao=registro.sha256(caminho_manifesto),
    )
    _gravar(ctx, "release-integrado.json", out)
    return out


def _consulta(sql: str, **parametros: Any) -> list[tuple[Any, ...]]:
    from sqlalchemy import text  # noqa: PLC0415 - só nas etapas de catálogo

    with _engine().connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql), parametros)]


def _csv(caminho: Path) -> list[tuple[str, ...]]:
    linhas_csv = pl.read_csv(caminho, infer_schema=False).rows()
    return [tuple("" if v is None else str(v) for v in r) for r in linhas_csv]


def comparar_registro(ctx: Contexto) -> dict[str, Any]:
    """Release, checagens do build, tabelas e linhas iguais aos da referência."""
    ref = _json(_ref(ctx, "release-combinado.json"))
    out = ctx.saidas["registrar_release"]
    for campo in ("status", "tabelas", "checks", "ativo_do_escopo_inalterado"):
        ctx.checar(
            comparar(
                f"reproducao.registro.{campo}",
                ref[campo],
                out[campo],
                f"{campo} do registro igual ao da referência",
            )
        )
    pasta = _p(ctx, "referencia_catalogo")
    checagens = _consulta(
        "SELECT check_id, status, message FROM quality.gold_check_result "
        "WHERE build_id = :b ORDER BY check_id",
        b=out["build_id"],
    )
    ctx.checar(
        comparar(
            "reproducao.registro.checagens_do_build",
            _csv(pasta / "checagens-build-024d.csv"),
            [tuple(str(v) for v in r) for r in checagens],
            "mesmas checagens, estados e mensagens no build",
        )
    )
    tabelas = _consulta(
        "SELECT table_id, storage_uri, delta_version, contract_version, quality_status "
        "FROM publication.release_table WHERE release_id = :r ORDER BY table_id",
        r=out["release_id"],
    )
    nosso = {r[0]: tuple(str(v) for v in r) for r in tabelas}
    manifesto = {
        t["table_id"]: (
            t["table_id"],
            t["uri"],
            str(t["version"]),
            t["contract"],
            t["quality"],
        )
        for t in _json(Path(ctx.saidas["montar_manifesto"]["manifesto"]))
    }
    ctx.checar(
        comparar(
            "registro.release_igual_ao_manifesto",
            sorted(manifesto.values()),
            sorted(nosso.values()),
            "o release registrado fixa exatamente o manifesto",
        )
    )
    deles = {r[0]: r for r in _csv(pasta / "release-table-024d.csv")}
    proprias = set(COMPARTILHADAS) | set(ctx.saidas["promover_fatos"])
    ctx.checar(
        comparar(
            "reproducao.registro.herdadas",
            sorted(v for k, v in deles.items() if k not in proprias),
            sorted(v for k, v in nosso.items() if k not in proprias),
            "tabelas herdadas com URI, versão, contrato e qualidade iguais às da referência",
        )
    )
    ctx.checar(
        comparar(
            "reproducao.registro.contratos",
            {k: v[3:] for k, v in deles.items()},
            {k: v[3:] for k, v in nosso.items()},
            "contrato e qualidade de todas as tabelas iguais aos da referência",
        )
    )
    build = _consulta(
        "SELECT tables FROM operations.gold_build WHERE build_id = :b", b=out["build_id"]
    )
    linhas_nossas = {k: v.get("rows") for k, v in build[0][0].items()}
    linhas_ref = {
        k: v.get("rows") for k, v in _json(pasta / "gold-build-024d.json")["tables"].items()
    }
    ctx.checar(
        comparar(
            "reproducao.registro.linhas_do_build",
            linhas_ref,
            linhas_nossas,
            "linhas por tabela registradas no build iguais às da referência",
        )
    )
    return {"release_id": out["release_id"], "checagens": len(checagens), "tabelas": len(nosso)}


# ---------------------------------------------------------------- referência


def _comparar_observacoes(
    ctx: Contexto, relatorio: dict[str, Any], ref: Versao, versoes: dict[str, int]
) -> dict[str, Any]:
    """Mesmos caminhos; bytes iguais salvo onde a referência regravou; mesmas contagens."""
    nosso = {
        i["file"]: i["sha256"]
        for caminho in (
            ctx.saidas["consolidar"][OBS]["inventario"],
            ctx.saidas["acrescentar_observacoes"]["inventario"],
        )
        for i in _json(Path(caminho))
    }
    arquivos = relatorio["tabelas"][OBS]["files"]
    deles = {f["file"]: f["sha256"] for f in arquivos}
    origem = {f["file"]: f.get("sha256_origem", f["sha256"]) for f in arquivos}
    ctx.checar(
        comparar(
            "reproducao.observacao.caminhos_identicos",
            sorted(deles),
            sorted(nosso),
            "mesmos caminhos de arquivo da referência",
        )
    )
    # O método antigo regravava cada arquivo da base; quase todos saíram com os mesmos
    # bytes, mas alguns não (024d: 3 de 9.920). Nesses, nossa cópia guarda os bytes
    # originais (``sha256_origem`` da referência) e o conteúdo precisa ser igual.
    regravados = sorted(k for k in deles if nosso.get(k) != deles[k])
    conteudo_igual = [
        k
        for k in regravados
        if nosso.get(k) == origem[k]
        and pl.read_parquet(ref.caminho / k).equals(pl.read_parquet(_integrado(ctx, OBS) / k))
    ]
    ctx.checar(
        comparar(
            "reproducao.observacao.regravados_com_conteudo_igual",
            regravados,
            conteudo_igual,
            "arquivos com bytes diferentes só onde a referência regravou, com conteúdo igual",
        )
    )
    ctx.checar(
        comparar(
            "reproducao.observacao.linhas_log",
            linhas(arquivos_ativos(ref.caminho, ref.versao)),
            linhas(arquivos_ativos(_integrado(ctx, OBS), versoes[OBS])),
            "linhas pelo log: referência e incremental",
        )
    )
    con = conectar_duckdb()
    sql = "SELECT dataset_id, count(*) FROM delta_scan(?, version => ?) GROUP BY 1"

    def por_dataset(v: Versao) -> dict[str, int]:
        return {str(d): int(n) for d, n in con.execute(sql, [v.uri, v.versao]).fetchall()}

    c_ref = por_dataset(ref)
    c_nova = por_dataset(Versao(_integrado(ctx, OBS), versoes[OBS]))
    c_base = por_dataset(Versao(_integrado(ctx, OBS), _versao_base(ctx, OBS)))
    ctx.checar(
        comparar(
            "reproducao.observacao.duckdb_por_dataset",
            c_ref,
            c_nova,
            "contagem por dataset igual à referência (DuckDB, versão nova)",
        )
    )
    ctx.checar(
        comparar(
            "reproducao.observacao.versao_anterior_intacta",
            ctx.saidas["consolidar"][OBS]["linhas"],
            sum(c_base.values()),
            "a versão base continua legível e igual depois do commit",
        )
    )
    _gravar(ctx, "regravados-pela-referencia.json", regravados)
    return {
        "regravados_pela_referencia": len(regravados),
        "referencia": sum(c_ref.values()),
        "incremental": sum(c_nova.values()),
        "datasets": len(c_nova),
        "datasets_referencia": len(c_ref),
    }


def _comparar_recortes(
    ctx: Contexto, relatorio: dict[str, Any], ref: Versao, versao_publicada: int
) -> int:
    """Base de recortes com os mesmos bytes; linhas novas iguais às da referência."""
    base_rec = {
        i["file"]: i["sha256"] for i in _json(Path(ctx.saidas["consolidar"][REC]["inventario"]))
    }
    ref_rec = {f["file"]: f["sha256"] for f in relatorio["tabelas"][REC]["files"]}
    ctx.checar(
        afirmar(
            "reproducao.recortes.base_identica",
            all(ref_rec.get(k) == v for k, v in base_rec.items()),
            "arquivos da base de recortes com o mesmo SHA-256 na referência",
        )
    )
    extras_ref = sorted(set(ref_rec) - set(base_rec))
    vb = _versao_base(ctx, REC)
    novos_nosso = sorted(
        set(arquivos_ativos(_integrado(ctx, REC), _versoes_append(ctx)[REC]))
        - set(arquivos_ativos(_integrado(ctx, REC), vb))
    )
    chave = CHAVES[REC]
    a = pl.concat([pl.read_parquet(ref.caminho / f) for f in extras_ref]).sort(chave)
    b = pl.concat([pl.read_parquet(_integrado(ctx, REC) / f) for f in novos_nosso]).sort(chave)
    ctx.checar(
        afirmar(
            "reproducao.recortes.conteudo_novo_igual",
            a.height == b.height and a.select(b.columns).equals(b),
            "recortes novos com conteúdo igual",
        )
    )
    ctx.checar(
        comparar(
            "reproducao.recortes.linhas_total",
            linhas(arquivos_ativos(ref.caminho, ref.versao)),
            linhas(arquivos_ativos(_integrado(ctx, REC), versao_publicada)),
            "linhas totais de dim_breakdown pelo log",
        )
    )
    return b.height


def _comparar_manifesto(ctx: Contexto, ref_man: list[dict[str, Any]]) -> int:
    """Mesmas tabelas e ordem; herdadas idênticas; contrato e qualidade iguais."""
    nosso_man = _json(Path(ctx.saidas["montar_manifesto"]["manifesto"]))
    ctx.checar(
        comparar(
            "reproducao.manifesto.tabelas",
            [t["table_id"] for t in ref_man],
            [t["table_id"] for t in nosso_man],
            "mesmas tabelas na mesma ordem",
        )
    )
    proprias = set(COMPARTILHADAS) | set(ctx.saidas["promover_fatos"])
    ctx.checar(
        comparar(
            "reproducao.manifesto.herdadas",
            [t for t in ref_man if t["table_id"] not in proprias],
            [t for t in nosso_man if t["table_id"] not in proprias],
            "tabelas herdadas da base com URI, versão, contrato e qualidade idênticos",
        )
    )
    ctx.checar(
        comparar(
            "reproducao.manifesto.contratos",
            {t["table_id"]: [t["contract"], t["quality"]] for t in ref_man},
            {t["table_id"]: [t["contract"], t["quality"]] for t in nosso_man},
            "contrato e qualidade de todas as tabelas",
        )
    )
    return len(nosso_man)


def comparar_referencia(ctx: Contexto) -> dict[str, Any]:
    """Compara tabelas, dimensões, fatos e manifesto com a integração por cópia."""
    relatorio = _json(_ref(ctx, "combinar-relatorio.json"))
    ref_man = _json(_ref(ctx, "manifesto-combinado.json"))
    ref = {t["table_id"]: t for t in ref_man}
    versoes = ctx.saidas["montar_manifesto"]["versoes"]

    def ref_tab(nome: str) -> Versao:
        return Versao(_local(ctx, ref[nome]["uri"]), int(ref[nome]["version"]))

    observacoes = _comparar_observacoes(ctx, relatorio, ref_tab(OBS), versoes)
    recortes_novos = _comparar_recortes(ctx, relatorio, ref_tab(REC), versoes[REC])
    dimensoes = {}
    for nome in PEQUENAS:
        deles = pl.read_delta(str(ref_tab(nome).caminho), version=ref_tab(nome).versao)
        nosso = pl.read_delta(str(_integrado(ctx, nome)), version=versoes[nome])
        ctx.checar(
            afirmar(
                f"reproducao.{nome}.conteudo_igual",
                deles.equals(nosso),
                "dimensão unida igual à da referência, linha a linha e na mesma ordem",
            )
        )
        info_ref = relatorio["tabelas"][nome]
        info_nosso = ctx.saidas["unir_dimensoes"][nome]
        ctx.checar(
            comparar(
                f"reproducao.{nome}.evidencia_uniao",
                info_ref,
                {k: info_nosso.get(k) for k in info_ref},
                "contagens e resolução de raízes iguais às da referência",
            )
        )
        dimensoes[nome] = nosso.height
    ctx.checar(
        comparar(
            "reproducao.fatos.arvores",
            {f["table_id"]: f["tree_sha256"] for f in relatorio["fatos_nativos"]},
            {n: d["tree_sha256"] for n, d in ctx.saidas["promover_fatos"].items()},
            "fatos nativos com o mesmo hash de árvore da referência",
        )
    )
    return {
        "observacoes": observacoes,
        "recortes_novos": recortes_novos,
        "dimensoes": dimensoes,
        "tabelas_no_manifesto": _comparar_manifesto(ctx, ref_man),
    }


def etapas(*, catalogo: bool = False, real: bool = False) -> list[Etapa]:
    """Sequência do perfil; ``catalogo`` acrescenta o registro (E7).

    ``real`` é a inserção (sem integração de referência): a base é a raiz
    permanente (``ancorar`` no lugar da cópia), sem os confrontos com a referência,
    e o catálogo é conferido já na fase com rede (``prevoo_catalogo``).
    """
    base = (
        Etapa("consolidar", "base na raiz permanente, sem commit órfão (D-I1)", ancorar)
        if real
        else Etapa("consolidar", "cópia inicial da base (D-I1)", consolidar)
    )
    sequencia = [
        Etapa("prevoo", "guardas de execução", prevoo),
        base,
        Etapa("acrescentar_observacoes", "commit add das observações", acrescentar_observacoes),
        Etapa("acrescentar_recortes", "commit das chaves novas de recortes", acrescentar_recortes),
        Etapa("unir_dimensoes", "dimensões pequenas unidas pela chave", unir_dimensoes),
        Etapa("promover_fatos", "fatos nativos como tabelas próprias", promover_fatos),
        Etapa("manter_layout", "compactação da remessa; z-order opcional", manter_layout),
        Etapa("montar_manifesto", "manifesto com versões fixadas", montar_manifesto),
        Etapa("verificar_acrescimo", "confronto das partições novas", verificar_acrescimo),
        Etapa("pares_d3", "pares curado e nativo retidos", pares_d3),
        Etapa("comparar_referencia", "confronto com a integração por cópia", comparar_referencia),
        Etapa("verificar_integral", "confronto integral periódico (D-I2)", verificar_integral),
    ]
    if real:
        sequencia = [e for e in sequencia if e.id != "comparar_referencia"]
    if catalogo:
        if real:
            sequencia.append(Etapa("prevoo_catalogo", "catálogo acessível", prevoo_catalogo))
        sequencia += [
            Etapa(
                "juntar_catalogos",
                "catálogos nativos unidos",
                juntar_catalogos,
                pacote.entradas_script("juntar_catalogos_sidra"),
            ),
            Etapa("importar_catalogo", "metadados da remessa no catálogo", importar_catalogo),
            Etapa("registrar_release", "build e release validated", registrar_release),
        ]
        if not real:
            sequencia.append(
                Etapa("comparar_registro", "registro igual ao da referência", comparar_registro)
            )
    return sequencia


def _numeros(
    estado: dict[str, Any], saidas: dict[str, Any], pasta_ref: Path
) -> list[tuple[str, Any, Any]]:
    ref = {e: _json(pasta_ref / f"{e}-recursos.json") for e in ("combinar", "verificar")}
    rec = {k: r.get("recursos", {}) for k, r in estado["etapas"].items()}
    obtido = saidas.get("comparar_referencia", {})
    obs = obtido.get("observacoes", {})

    def maximo(chave: str, etapas: Any) -> float:
        valores = [rec.get(k, {}).get(chave) or 0 for k in etapas]
        return round(max(valores, default=0) / GIB, 2)

    pacote_ref = [
        pasta_ref / f"pacote-{p}-recursos.json"
        for p in (
            "series",
            "portal",
            "indice",
            "navegacao-bruta",
            "familias",
            "navegacao-familias",
            "camadas",
        )
    ]
    extras: list[tuple[str, Any, Any]] = []
    if "conferir_pacote" in rec and all(c.exists() for c in pacote_ref):
        extras.append(
            (
                "Pacote do catálogo (E8, sem o contador): duração (s)",
                round(sum(_json(c)["elapsed_s"] for c in pacote_ref)),
                round(sum(rec.get(e.id, {}).get("duracao_s", 0) for e in pacote.etapas()), 1),
            )
        )
    return [
        ("Observações (DuckDB)", obs.get("referencia"), obs.get("incremental")),
        ("Datasets", obs.get("datasets_referencia"), obs.get("datasets")),
        ("Tabelas no manifesto", "—", obtido.get("tabelas_no_manifesto")),
        ("Recortes novos", "—", obtido.get("recortes_novos")),
        (
            "Integração por remessa: duração (s)",
            round(ref["combinar"]["elapsed_s"] + ref["verificar"]["elapsed_s"]),
            round(sum(rec.get(k, {}).get("duracao_s", 0) for k in POR_REMESSA), 1),
        ),
        (
            "Integração por remessa: RSS máximo (GiB)",
            round(max(r["process_max_rss_bytes"] for r in ref.values()) / GIB, 2),
            maximo("rss_max_processo_bytes", POR_REMESSA),
        ),
        (
            "Confronto integral periódico: duração (s)",
            round(ref["verificar"]["elapsed_s"]),
            round(rec.get("verificar_integral", {}).get("duracao_s", 0), 1),
        ),
        (
            "Pico do cgroup, com cache de página (GiB)",
            round(max(r["cgroup_memory_peak_bytes"] for r in ref.values()) / GIB, 2),
            maximo("cgroup_pico_bytes", [k for k in rec if k != "prevoo"]),
        ),
        *extras,
    ]


def _numeros_insercao(saidas: dict[str, Any]) -> list[tuple[str, Any, Any]]:
    """Inserção real: base (antes) e integrada (depois), sem referência."""
    base = saidas.get("consolidar", {})
    obs = saidas.get("acrescentar_observacoes", {}).get("prova", {})
    rec = saidas.get("acrescentar_recortes", {}).get("prova", {})
    versoes = saidas.get("montar_manifesto", {}).get("versoes", {})
    return [
        ("Observações", base.get(OBS, {}).get("linhas"), obs.get("linhas_total")),
        ("Recortes", base.get(REC, {}).get("linhas"), rec.get("linhas_total")),
        ("Versão das observações", base.get(OBS, {}).get("versao"), versoes.get(OBS)),
        ("Fatos nativos novos", "—", len(saidas.get("promover_fatos", {}))),
        ("Tabelas no manifesto", "—", saidas.get("montar_manifesto", {}).get("tabelas")),
        ("Release validated", "—", saidas.get("registrar_release", {}).get("release_id")),
    ]


def _argumentos_pacote(p: argparse.ArgumentParser) -> None:
    """Argumentos do pacote do catálogo (E8)."""
    p.add_argument(
        "--pacote",
        action="store_true",
        help="acrescenta o pacote do catálogo (E8) e a comparação com o da referência",
    )
    p.add_argument("--codigo-pacote", help="árvore do produto com os scripts e configs do pacote")
    p.add_argument(
        "--diretorio-trabalho",
        help="diretório de trabalho dos scripts (padrão: /app, o da imagem)",
    )
    p.add_argument("--servidor-revisao", help="serve_combinado.py (padrão: o do --codigo-pacote)")
    p.add_argument("--series-unificadas", help="series-unificadas.json (ADR-0052)")
    p.add_argument("--acrescimo-series", help="pasta do acréscimo que gerou as séries")
    p.add_argument("--portal-curado", help="pasta da configuração curada do portal")
    p.add_argument("--panorama-curado", help="panorama curado (TOML)")
    p.add_argument("--descritores", help="índice dos descritores oficiais")
    p.add_argument("--raiz-descritores", help="raiz dos caminhos do índice dos descritores")
    p.add_argument("--familias-anteriores", help="familias.json do release da base")
    p.add_argument("--contador-publico", help="contador-publico.json (ADR-0048)")
    p.add_argument("--unidades-display", help="unidades de exibição (ADR-0047)")
    p.add_argument("--contas-release", help="release das contas públicas servido pela API")
    p.add_argument(
        "--portal-combinado-base", help="inserção: portal-combinado.json servido pela base"
    )
    p.add_argument(
        "--panorama-combinado-base", help="inserção: panorama-combinado.json servido pela base"
    )
    p.add_argument(
        "--decisoes-percentuais-base",
        help="inserção: decisões dos % oficiais já aplicadas na base (ADR-0056)",
    )
    p.add_argument(
        "--revisar-totais-base",
        action="store_true",
        default=None,  # ausente fora da impressão das etapas já feitas
        help="inserção: aplica a ADR-0064 a todo o portal da base, não só aos KPIs novos",
    )
    p.add_argument("--referencia-pacote", help="pasta do pacote de referência (catalogo-camadas)")
    p.add_argument("--referencia-integracao", help="pasta da integração de referência")


def argumentos_layout(p: argparse.ArgumentParser) -> None:
    """Opções da manutenção física, compartilhadas com o perfil de inserção."""
    p.add_argument("--sem-manter-layout", dest="manter_layout", action="store_false", default=None)
    p.add_argument(
        "--ordenar-recortes",
        action="store_true",
        help="z-order da dim_breakdown inteira; usar na remessa do D-I2 e antes de beta/produção",
    )
    p.add_argument("--layout-target-size", type=int, help="tamanho alvo em bytes (padrão: 64 MiB)")
    p.add_argument(
        "--layout-max-spill-size", type=int, help="limite em memória antes do spill (padrão: 8 GiB)"
    )


def main() -> None:  # noqa: PLR0915 - linha de comando dos dois modos
    """Linha de comando da reprodução (executada no worker Docker, sem rede)."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pasta", required=True, type=Path)
    p.add_argument("--rotulo", required=True, help="remessa reproduzida, por exemplo 024d")
    p.add_argument("--gold", required=True, help="Gold oficial, montada só para leitura")
    p.add_argument("--manifesto-base", required=True, help="manifesto da base integrada")
    p.add_argument("--manifesto-remessa", required=True, help="manifesto da remessa")
    p.add_argument("--semantica-remessa", required=True, help="semantic.json da remessa")
    p.add_argument(
        "--evidencias-referencia",
        help="pasta da integração por cópia (relatório, manifesto, verificação, recursos); "
        "sem ela, inserção real na --raiz-permanente",
    )
    p.add_argument(
        "--raiz-permanente",
        help="inserção real: raiz permanente da Gold integrada (D-I1), consolidada antes",
    )
    p.add_argument(
        "--ate",
        help="para depois desta etapa (fase sem rede); não entra na impressão das etapas",
    )
    p.add_argument("--pares-anteriores", required=True, help="pasta da integração anterior")
    p.add_argument(
        "--mapear",
        action="append",
        default=[],
        help="PREFIXO=PASTA para URIs dos manifestos (por exemplo file:///work=/retomada)",
    )
    p.add_argument(
        "--sem-acrescentar-coordenadas", dest="acrescentar_coordenadas", action="store_false"
    )
    p.add_argument("--base-nao-combinada", dest="base_combinada", action="store_false")
    p.add_argument("--amostra", type=int, default=200_000)
    p.add_argument(
        "--catalogo",
        action="store_true",
        help="acrescenta junção, importação e registro no catálogo (ODB_PG_*)",
    )
    p.add_argument("--catalogo-base", help="pasta com portal.json e semantic.json da base")
    p.add_argument("--metadados-remessa", help="pasta com os metadados exportados da remessa")
    p.add_argument("--referencia-catalogo", help="pasta com o registro de referência")
    p.add_argument("--release-base", default="", help="release da base integrada")
    p.add_argument("--release-remessa", default="", help="release validated da remessa")
    p.add_argument("--code-version", default="desconhecida")
    p.add_argument(
        "--raiz-integrada",
        help="onde gravar as tabelas produzidas (padrão: a pasta da execução); uma raiz "
        "nova dentro de /lakehouse/gold deixa o release legível pela API (D-I1)",
    )
    _argumentos_pacote(p)
    argumentos_layout(p)
    p.add_argument("--memoria-minima-gib", type=int, default=26)
    p.add_argument("--reserva-disco-gib", type=int, default=100)
    p.add_argument("--avisos", type=Path)
    p.add_argument(
        "--estado-pg",
        action="store_true",
        help="grava também em operations.orchestration_* (ODB_PG_*, migração 0006)",
    )
    p.add_argument("--trava", type=Path, required=True)
    p.add_argument("--execucao")
    args = p.parse_args()
    parametros = {
        k: (str(v) if isinstance(v, Path) else v)
        for k, v in vars(args).items()
        if k not in {"pasta", "avisos", "trava", "execucao", "estado_pg", "ate"}
    }
    real = not args.evidencias_referencia
    if real and not (args.raiz_permanente and args.release_base):
        p.error("sem --evidencias-referencia, a inserção exige --raiz-permanente e --release-base")
    if not real and args.raiz_permanente:
        p.error("--raiz-permanente é só da inserção real (sem --evidencias-referencia)")
    execucao = args.execucao or f"reproducao-{args.rotulo}-{uuid.uuid4().hex[:8]}"
    orq = Orquestrador(
        args.pasta,
        execucao,
        "reproducao",
        parametros,
        avisos=AvisosConhecidos.carregar(args.avisos),
        trava=args.trava,
        estado_pg=EstadoPostgres.do_ambiente() if args.estado_pg else None,
    )
    if args.pacote and not args.catalogo:
        p.error("--pacote exige --catalogo (o pacote é do release registrado)")
    sequencia = etapas(catalogo=args.catalogo, real=real)
    if args.pacote:
        sequencia += pacote_incremental.etapas() if real else pacote.etapas(reproducao=True)
    if args.ate:
        ids = [e.id for e in sequencia]
        if args.ate not in ids:
            p.error(f"--ate {args.ate}: etapa fora da sequência {ids}")
        sequencia = sequencia[: ids.index(args.ate) + 1]
    estado = orq.executar(sequencia)
    if real:
        sucesso = Veredito.FASE if args.ate else Veredito.INTEGRADA
        print(gerar(args.pasta, estado, sucesso, _numeros_insercao(orq.contexto.saidas), []))
        return
    numeros = _numeros(estado, orq.contexto.saidas, Path(args.evidencias_referencia))
    notas = [
        "Referência: integração aprovada por cópia integral (combinar + verificar).",
        "A consolidação inicial (D-I1) é feita uma vez; não entra na duração por remessa.",
        "O confronto integral (D-I2) roda a cada cinco remessas e antes de beta ou produção; "
        "aqui roda para comparar com a referência, e entra à parte.",
        "Escopo: E7 completa"
        + ("; catálogo e registro" if args.catalogo else "")
        + ("; pacote do catálogo (E8)" if args.pacote else "")
        + ". A QA (E9) é reproduzida na etapa seguinte da O2.",
        "Gold oficial montada só para leitura; nenhum dado oficial foi alterado.",
        "O pico do cgroup inclui cache de página das cópias e encosta no limite do "
        "contêiner sem indicar falta de memória; o RSS é o do processo.",
    ]
    print(gerar(args.pasta, estado, Veredito.REPRODUZIDA, numeros, notas))


if __name__ == "__main__":
    main()
