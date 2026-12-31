"""E9: QA de um release validated na porta de revisão própria (3020/8020).

Roda no host, porque sobe os serviços e o navegador pelo Docker. Nenhuma etapa lê o
volume Gold diretamente: os casos saem das candidatas da remessa (em ``data/logs``) e o
resto é HTTP e navegador. As consultas HTTP rodam num contêiner na rede da revisão
(``odb_orchestration.qa_http``). A API de referência (a da revisão anterior, para os
indicadores nominais) só existe na rede interna, sem porta no host.

Substitui ``validar024d.py``, com as mesmas checagens e contagens derivadas das entradas:

- casos congelados das candidatas (um recorte por indicador exposto e nível);
- fichas e exportações reais nos quatro formatos, reconciliadas com a Gold;
- metadados de cada formato iguais ao recorte pedido, sem truncamento;
- regressão da API: universos, nominais iguais aos da referência, séries mensais;
- famílias: a série pela família é a do membro que a publica;
- navegador: acréscimos e regressão do portal, em três larguras e dois esquemas.

Nada é ativado. A API e o portal continuam servindo o release na 3020/8020.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import posixpath
import shutil
import socket
import subprocess
import time
import urllib.request
import uuid
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import polars as pl

import odb_orchestration
from odb_orchestration import preflight
from odb_orchestration.checks import AvisosConhecidos, afirmar, comparar
from odb_orchestration.estado_pg import EstadoPostgres
from odb_orchestration.model import ContratoError, DadoError, InfraestruturaError, Veredito
from odb_orchestration.report import gerar
from odb_orchestration.runner import Contexto, Etapa, Orquestrador
from odb_processing.values import decimal_text

GIB = 1024**3
PROJETO = "odb-orquestrador-revisao"
API_LOCAL = "http://127.0.0.1:8020"
PORTAL_LOCAL = "http://127.0.0.1:3020"
OFICIAIS = ("combinado", "contas", "demografia", "sidra_nativo")
NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
SCRIPTS_NAVEGADOR = Path(odb_orchestration.__file__).resolve().parent / "qa"
INSTANTES = frozenset({"generated_at", "gerado_em", "started_at", "finished_at"})
# Na comparação com a referência: a versão Delta é conferida contra o manifesto do release
# (auditar_metadados), e o tamanho e o SHA dos arquivos mudam com o release e o instante.
SO_DA_EXECUCAO = INSTANTES | {"delta_version", "sha256", "bytes"}
# A capa e a proveniência repetem em texto a data, o release e as versões; o conteúdo delas
# é comparado pelos blocos estruturados (indicador, filtros, release e blocos).
SO_DA_EXPORTACAO = SO_DA_EXECUCAO | {"capa", "proveniencia"}
FORMATOS = ("json", "csv", "parquet", "xlsx")
LARGURAS = (1440, 1920, 390)
ESQUEMAS = ("light", "dark")
LIMITE_RECORTE = 8000
TELAS_REGRESSAO = 2  # telas por caso em qa/regressao-portal.cjs
HTTP_OK = 200


# ---------------------------------------------------------------- utilitários


def _p(ctx: Contexto, nome: str) -> Path:
    valor = ctx.parametros.get(nome)
    if not valor:
        msg = f"parâmetro --{nome.replace('_', '-')} ausente para a QA (E9)"
        raise ContratoError(msg)
    return Path(valor)


def _json(caminho: Path) -> Any:
    return json.loads(caminho.read_text(encoding="utf-8"))


def _gravar(caminho: Path, dados: Any) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(
        json.dumps(dados, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8"
    )


def _sha(caminho: Path) -> str:
    return hashlib.sha256(caminho.read_bytes()).hexdigest()


def _pacote(ctx: Contexto) -> Path:
    """Pasta, no host, da execução que registrou o release e montou o pacote (E7 e E8)."""
    return _p(ctx, "execucao_pacote")


def _estado_pacote(ctx: Contexto) -> dict[str, Any]:
    estado: dict[str, Any] = _json(_pacote(ctx) / "estado.json")
    return estado


def _release(ctx: Contexto) -> str:
    return str(_estado_pacote(ctx)["etapas"]["registrar_release"]["saidas"]["release_id"])


def _local(ctx: Contexto, uri: str) -> Path:
    """URI de manifesto (``file:///work/...``) para o caminho no host, por ``--mapear``."""
    for regra in ctx.parametros.get("mapear") or []:
        prefixo, pasta = regra.split("=", 1)
        if uri.startswith(prefixo):
            return Path(pasta + uri[len(prefixo) :])
    return Path(uri.removeprefix("file://"))


def _limpar(pasta: Path) -> Path:
    """Pasta de saída da etapa, sem restos de uma tentativa anterior dela mesma."""
    if pasta.exists():
        shutil.rmtree(pasta)
    pasta.mkdir(parents=True)
    return pasta


def _docker(ctx: Contexto, nome: str, argv: list[str]) -> str:
    """Executa o Docker com o log nas evidências; código diferente de zero é erro de dado."""
    log = ctx.evidencias() / f"{nome}.log"
    with log.open("wb") as saida:
        r = subprocess.run(  # noqa: S603 - argv montado pelo perfil, sem shell
            argv, stdout=saida, stderr=subprocess.STDOUT, check=False
        )
    texto = log.read_text(encoding="utf-8", errors="replace")
    if r.returncode != 0:
        fim = " | ".join(texto.strip().splitlines()[-4:])
        msg = f"{nome}: saiu com {r.returncode}; {fim}"
        raise DadoError(msg)
    return texto


def _rede() -> str:
    return f"{PROJETO}_default"


def _qa_http(
    ctx: Contexto, comando: str, saida: str, montagens: dict[str, Path], *argumentos: str
) -> dict[str, Any]:
    """Roda ``qa_http`` num contêiner na rede da revisão e devolve a prova gravada."""
    fonte = Path(odb_orchestration.__file__).resolve().parents[1]
    volumes = [x for alvo, origem in montagens.items() for x in ("-v", f"{origem}:{alvo}:ro")]
    argv = [
        "docker",
        "run",
        "--rm",
        "--name",
        f"odb-orquestrador-qa-{comando}-{uuid.uuid4().hex[:6]}",
        "--network",
        _rede(),
        "--memory",
        "2g",
        "--user",
        "1000:1000",
        "-e",
        "PYTHONPATH=/o",
        "-v",
        f"{fonte}:/o:ro",
        "-v",
        f"{ctx.pasta}:/qa",
        *volumes,
        str(ctx.parametros["imagem_worker"]),
        "python",
        "-P",
        "-m",
        "odb_orchestration.qa_http",
        comando,
        "--api",
        "http://api:8000",
        "--release",
        _release(ctx),
        "--pasta",
        "/qa",
        "--saida",
        f"/qa/{saida}",
        *argumentos,
    ]
    _docker(ctx, comando, argv)
    prova: dict[str, Any] = _json(ctx.pasta / saida)
    return prova


def _entradas_pacote(ctx: Contexto) -> dict[str, Any]:
    return {"release": _release(ctx), "estado_pacote": _sha(_pacote(ctx) / "estado.json")}


def _entradas_exportacoes(ctx: Contexto) -> dict[str, Any]:
    """``qa_http`` roda em subprocesso: o arquivo entra na impressão por SHA-256."""
    return {**_entradas_pacote(ctx), "qa_http": _sha(Path(__file__).parents[1] / "qa_http.py")}


# ---------------------------------------------------------------- E9.0


def prevoo_qa(ctx: Contexto) -> dict[str, Any]:
    """Pacote conferido, release validated, Docker e portas da revisão disponíveis."""
    ctx.checar(preflight.memoria(int(ctx.parametros["memoria_minima_gib"]) * GIB))
    ctx.checar(preflight.disco(ctx.pasta, int(ctx.parametros["reserva_disco_gib"]) * GIB))
    estado = _estado_pacote(ctx)
    falhas = [c["id"] for c in estado["checagens"] if c["resultado"] == "fail"]
    ctx.checar(
        afirmar(
            "prevoo.pacote_conferido",
            estado.get("estado") == "concluida"
            and not falhas
            and "conferir_pacote" in estado["etapas"],
            f"execução do pacote concluída, com conferir_pacote e sem falha ({len(falhas)})",
        )
    )
    registro = estado["etapas"]["registrar_release"]["saidas"]
    ctx.checar(comparar("prevoo.release_validated", "validated", registro["status"], "release"))
    ctx.checar(afirmar("prevoo.docker", shutil.which("docker") is not None, "Docker no host"))
    ocupadas = []
    for porta in (3020, 8020):
        with socket.socket() as s:
            s.settimeout(1)
            if s.connect_ex(("127.0.0.1", porta)) == 0:
                ocupadas.append(porta)
    nossas = _docker(
        ctx,
        "portas",
        ["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={PROJETO}"],
    ).split()
    ctx.checar(
        afirmar(
            "prevoo.portas_revisao",
            not ocupadas or bool(nossas),
            f"3020/8020 livres ou da revisão do orquestrador (ocupadas: {ocupadas})",
        )
    )
    return {"release_id": registro["release_id"]}


# ---------------------------------------------------------------- E9.1 casos


def _total_das_escolhidas(quadro: pl.DataFrame, escolhidas: list[str]) -> pl.DataFrame:
    """Esperado de um KPI com partes por categoria (ADR-0056) sob filtro de categorias.

    A API (DS 2.4) refaz o Total de cada classificação filtrada como a soma das
    categorias escolhidas. Os casos escolhem uma categoria por classificação; então
    toda linha do recorte (território, período) recebe o valor e o estado da célula
    com todas as escolhidas.
    """
    classificacoes = [k.split(":", 1)[0] for k in escolhidas]
    if len(set(classificacoes)) != len(classificacoes):
        msg = "partes por categoria: o caso deve escolher uma categoria por classificação"
        raise ContratoError(msg)
    folha = sorted(escolhidas)
    celulas = quadro.filter(pl.col("category_keys") == pl.lit(folha, dtype=pl.List(pl.String)))
    celulas = celulas.select(
        "geography_key", "period", pl.col("value").alias("_v"), pl.col("value_status").alias("_s")
    )
    junto = quadro.join(celulas, on=["geography_key", "period"], how="left")
    if junto["_s"].null_count():
        msg = "partes por categoria: recorte sem a célula de todas as escolhidas"
        raise ContratoError(msg)
    return junto.with_columns(value=pl.col("_v"), value_status=pl.col("_s")).drop("_v", "_s")


def _casos_da_candidata(
    ctx: Contexto,
    candidata: dict[str, Any],
    semantica: dict[str, Any],
    expostos: set[str],
    partes: frozenset[str] | set[str] = frozenset(),
) -> tuple[list[dict[str, Any]], dict[str, pl.DataFrame], int]:
    """Porte do ``preparar.py`` da 024d para uma candidata."""
    classes = {c["id"]: c for c in semantica["classifications"]}
    fatos = {f["id"]: f for f in semantica["facts"]}

    def dados(tabela: str) -> pl.DataFrame:
        ref = candidata["versions"][tabela]
        return pl.read_delta(str(_local(ctx, ref["uri"])), version=ref["delta_version"])

    obs = dados("indicator_observation")
    chave = pl.struct("indicator_id", "geography_key", "period", "breakdown_key")
    if (
        obs.schema["value"] != pl.Decimal(38, 13)
        or obs.height != candidata["rows"]
        or obs.select(chave.n_unique()).item() != obs.height
    ):
        msg = f"{candidata['table']}: Decimal, linhas ou coordenadas fora do contrato"
        raise DadoError(msg, tabela=candidata["table"])
    recortes = dados("dim_breakdown").select("breakdown_key", "category_keys", "non_total_count")
    casos: list[dict[str, Any]] = []
    esperados: dict[str, pl.DataFrame] = {}
    contagem = 0
    for ind in semantica["indicators"]:
        iid = ind["id"]
        if iid not in expostos:
            continue
        contagem += 1
        d = obs.filter(pl.col("indicator_id") == iid).join(recortes, on="breakdown_key", how="left")
        dims = fatos[ind["fact"]]["classifications"]
        totais = [cid + ":" + classes[cid]["total"] for cid in dims]
        for nivel in sorted(d["level_id"].unique().to_list()):
            parte = d.filter(pl.col("level_id") == nivel)
            periodos = [parte["period"].max()]
            parte = parte.filter(pl.col("period").is_in(periodos))
            ordem = parte.sort(["non_total_count", "breakdown_key"], descending=[True, False])
            escolhidas = [k for k in ordem["category_keys"][0].to_list() if k not in totais]
            usadas = list(dict.fromkeys(k.split(":")[0] for k in escolhidas))
            for cid in dims:
                permitidas = [k for k in escolhidas if k.startswith(cid + ":")]
                if classes[cid]["total_published"]:
                    permitidas.append(cid + ":" + classes[cid]["total"])
                fora = pl.element().str.starts_with(cid + ":") & ~pl.element().is_in(permitidas)
                parte = parte.filter(~pl.col("category_keys").list.eval(fora).list.any())
            quadro = parte.select(
                "geography_key", "period", "breakdown_key", "category_keys", "value", "value_status"
            ).with_columns(
                pl.col("category_keys")
                .list.eval(pl.element().filter(~pl.element().is_in(totais)))
                .list.sort()
            )
            if not 0 < quadro.height <= LIMITE_RECORTE:
                msg = f"{iid} {nivel}: recorte com {quadro.height} linhas"
                raise DadoError(msg, tabela=candidata["table"])
            if iid in partes:
                quadro = _total_das_escolhidas(quadro, escolhidas)
            nome = iid + "-" + nivel
            esperados[nome] = quadro
            casos.append(
                {
                    "name": nome,
                    "kpi_id": iid,
                    "table": candidata["table"],
                    "level": nivel,
                    "levels": [],
                    "periods": periodos,
                    "dimensions": usadas,
                    "categories": escolhidas,
                    "total_keys": totais,
                    "rows": quadro.height,
                    "unit": ind["unit"],
                    "category_shares": iid in partes,
                    "stage": ctx.parametros["rotulo"],
                }
            )
    return casos, esperados, contagem


def _entradas_casos(ctx: Contexto) -> dict[str, Any]:
    lista = _p(ctx, "candidatas")
    return {
        "candidatas": _sha(lista),
        "portal": _sha(_p(ctx, "portal_remessa")),
        "decisoes": (
            _sha(Path(ctx.parametros["decisoes_percentuais"]))
            if ctx.parametros.get("decisoes_percentuais")
            else None
        ),
        "arquivos": [_sha(_local(ctx, "file://" + c)) for c in _json(lista)],
    }


def _percentuais_unidos(ctx: Contexto) -> tuple[set[str], set[str]]:
    """Pares unidos pela ADR-0056 no pacote: o % sai do portal e a básica ganha as partes.

    Sem ``--decisoes-percentuais`` (remessas sem prova automática), nenhum par unido.
    """
    valor = ctx.parametros.get("decisoes_percentuais")
    if not valor:
        return set(), set()
    pares = [p for p in _json(Path(valor))["pares"] if p["decisao"] == "unir"]
    return {p["percentual"] for p in pares}, {p["basica"] for p in pares}


def preparar_casos(ctx: Contexto) -> dict[str, Any]:
    """Um recorte por indicador exposto e nível, congelado das candidatas da remessa."""
    portal = _json(_p(ctx, "portal_remessa"))
    expostos = {k["indicator"] for t in portal["themes"] for s in t["subthemes"] for k in s["kpis"]}
    unidos, partes = _percentuais_unidos(ctx)
    expostos -= unidos
    pasta = _limpar(ctx.pasta / "expected")
    casos: list[dict[str, Any]] = []
    prova: dict[str, Any] = {
        "tag": ctx.parametros["rotulo"],
        "tables": [],
        "rows": 0,
        "indicators": 0,
    }
    for caminho in _json(_p(ctx, "candidatas")):
        arquivo = _local(ctx, "file://" + caminho)
        candidata = _json(arquivo)
        if candidata["state"] != "gold_isolada_reconciliada":
            msg = f"{arquivo}: candidata não reconciliada ({candidata['state']})"
            raise DadoError(msg, tabela=candidata.get("table"))
        semantica = _json(arquivo.parent / "semantic.json")
        novos, esperados, contagem = _casos_da_candidata(
            ctx, candidata, semantica, expostos, partes
        )
        if not contagem:
            msg = f"{candidata['table']}: nenhum indicador exposto no portal da remessa"
            raise DadoError(msg, tabela=candidata["table"])
        for nome, quadro in esperados.items():
            quadro.write_parquet(pasta / f"{nome}.parquet")
        casos += novos
        prova["tables"].append(
            {
                "table": candidata["table"],
                "rows": candidata["rows"],
                "indicators_tested": contagem,
                "candidate_sha256": _sha(arquivo),
                "unique_coordinates": True,
                "decimal": "Decimal(38,13)",
            }
        )
        prova["rows"] += candidata["rows"]
        prova["indicators"] += contagem
    nomes = [c["name"] for c in casos]
    ctx.checar(afirmar("qa.casos.unicos", len(set(nomes)) == len(nomes), "casos sem repetição"))
    _gravar(ctx.pasta / "cases.json", casos)
    _gravar(ctx.pasta / "preparacao.json", prova)
    return {
        "casos": len(casos),
        "linhas": sum(c["rows"] for c in casos),
        "tabelas": len(prova["tables"]),
        "indicadores": prova["indicators"],
    }


# ---------------------------------------------------------------- E9.2 serviços


def _bind(origem: Path, alvo: str) -> dict[str, Any]:
    return {"type": "bind", "source": str(origem), "target": alvo, "read_only": True}


def _gold_integrada(raiz: Path) -> list[dict[str, Any]]:
    """Raiz integrada em /lakehouse/gold e cada pasta oficial por subcaminho, só leitura."""
    return [
        _bind(raiz, "/lakehouse/gold"),
        *(
            {
                "type": "volume",
                "source": "opendatabrasil_lake_gold",
                "target": f"/lakehouse/gold/{pasta}",
                "read_only": True,
                "volume": {"subpath": pasta},
            }
            for pasta in OFICIAIS
        ),
    ]


def _api(
    ctx: Contexto,
    *,
    release: str,
    portal: Path,
    catalogo: Path,
    gold: list[dict[str, Any]],
    unidades: Path | None,
    raizes_extras: Sequence[tuple[Path, str]] = (),
) -> dict[str, Any]:
    scripts = _p(ctx, "codigo_pacote") / "infrastructure" / "scripts"
    ambiente = {
        "ODB_ENV": "dev",
        "ODB_LOG_LEVEL": "INFO",
        "ODB_CONFIG_DIR": "/app/configs/environments",
        "ODB_PG_HOST": str(ctx.parametros["pg_host"]),
        "ODB_PG_DATABASE": "odb",
        "ODB_PG_USER": "odb_reader",
        "ODB_PG_PASSWORD": "${ODB_READER_PASSWORD:?}",
        "ODB_LAKEHOUSE_ROOT_URI": "file:///lakehouse",
        "ODB_DUCKDB_EXTENSION_DIRECTORY": "/opt/duckdb/extensions",
        "ODB_DUCKDB_MEMORY_LIMIT": "2GB",
        "ODB_DUCKDB_TEMP_DIRECTORY": "/tmp/duckdb",  # noqa: S108 - tmpfs do contêiner
        "ODB_API_PORTAL_CONFIG_DIR": "/app/configs/portal-beta",
        "ODB_PORTAL_CONFIG_DIR": "/app/configs/portal-beta",
        "ODB_API_PANORAMA_PATH": "/app/configs/catalog/panorama-beta.toml",
        "ODB_PANORAMA_PATH": "/app/configs/catalog/panorama-beta.toml",
        "ODB_API_DISPLAY_UNITS_PATH": "/app/configs/catalog/unidades.toml",
        "ODB_API_CONTAS_RELEASE_ID": str(ctx.parametros["contas_release"]),
        "ODB_API_CORS_ORIGINS": '["http://localhost:3020"]',
        "ODB_API_METADATA_INDEX_DIR": "/catalogo",
        "ODB_REVIEW_RELEASE_ID": release,
        "ODB_REVIEW_PORTAL_JSON": "/s/portal-combinado.json",
        "ODB_REVIEW_PANORAMA_JSON": "/s/panorama-combinado.json",
    }
    if raizes_extras:
        ambiente["ODB_REVIEW_EXTRA_ROOTS"] = ",".join(f"file://{a}/gold" for _, a in raizes_extras)
    volumes = [
        *gold,
        *(_bind(origem, alvo) for origem, alvo in raizes_extras),
        _bind(scripts, "/m"),
        _bind(portal, "/s"),
        _bind(_p(ctx, "portal_curado"), "/app/configs/portal-beta"),
        _bind(_p(ctx, "panorama_curado"), "/app/configs/catalog/panorama-beta.toml"),
        _bind(catalogo, "/catalogo"),
    ]
    if unidades is not None:  # sem arquivo, valem as unidades da própria imagem
        volumes.append(_bind(unidades, "/app/configs/catalog/unidades.toml"))
    return {
        "image": str(ctx.parametros["imagem_worker"]),
        "command": [
            "uvicorn",
            "--app-dir",
            "/m",
            "serve_combinado:app",
            "--host",
            "0.0.0.0",  # noqa: S104 - dentro do contêiner; o host publica só em 127.0.0.1
            "--port",
            "8000",
            "--no-access-log",
        ],
        "environment": ambiente,
        "volumes": volumes,
        "tmpfs": ["/tmp"],  # noqa: S108 - temporários do DuckDB, dentro do contêiner
        "mem_limit": "6g",
        "cpus": 4,
        "networks": ["default", "catalogo"],
        "restart": "unless-stopped",
    }


def _montagens_referencia(ctx: Contexto) -> list[tuple[Path, str]]:
    """``PASTA=/ALVO`` de ``--montar-referencia``: pacotes de onde o release de referência
    lê tabelas fora do volume Gold (ex.: o 428d em ``file:///c8/gold``)."""
    saida = []
    for item in ctx.parametros.get("montar_referencia") or []:
        origem, sep, alvo = str(item).partition("=")
        if not sep or not alvo.startswith("/") or alvo.startswith("/lakehouse"):
            msg = f"--montar-referencia {item!r}: use PASTA=/ALVO fora de /lakehouse"
            raise ContratoError(msg)
        saida.append((Path(origem), alvo.rstrip("/")))
    return saida


def compose_revisao(ctx: Contexto) -> dict[str, Any]:
    """Compose da revisão: candidata em 3020/8020 e a API de referência, sem porta no host."""
    pacote = _pacote(ctx)
    oficial = {
        "type": "volume",
        "source": "opendatabrasil_lake_gold",
        "target": "/lakehouse/gold",
        "read_only": True,
    }
    # Na inserção real a raiz integrada é uma pasta do próprio volume Gold (D-I1):
    # a candidata lê o volume inteiro, só leitura, como a referência.
    raiz = ctx.parametros.get("raiz_gold")
    api = _api(
        ctx,
        release=_release(ctx),
        portal=pacote / "portal",
        catalogo=pacote / "catalogo",
        gold=_gold_integrada(Path(raiz)) if raiz else [oficial],
        unidades=_p(ctx, "unidades"),
    )
    api["ports"] = ["127.0.0.1:8020:8000"]
    referencia = _api(
        ctx,
        release=str(ctx.parametros["release_referencia"]),
        portal=_p(ctx, "portal_referencia"),
        catalogo=_p(ctx, "catalogo_publicado"),
        gold=[oficial],
        unidades=None,
        raizes_extras=_montagens_referencia(ctx),
    )
    return {
        "name": PROJETO,
        "services": {
            "api": api,
            "api-referencia": referencia,
            "portal": {
                "image": str(ctx.parametros["imagem_portal"]),
                "environment": {
                    "ODB_API_INTERNAL_URL": "http://api:8000",
                    "ODB_CATALOG_DIR": "/catalogo",
                },
                "volumes": [_bind(pacote / "catalogo", "/catalogo")],
                "ports": ["127.0.0.1:3020:3000"],
                "mem_limit": "2g",
                "cpus": 2,
                "depends_on": ["api"],
                "restart": "unless-stopped",
            },
        },
        "networks": {
            "default": {},
            "catalogo": {"external": True, "name": str(ctx.parametros["rede_catalogo"])},
        },
        "volumes": {"opendatabrasil_lake_gold": {"external": True}},
    }


def _compose(ctx: Contexto) -> list[str]:
    return [
        "docker",
        "compose",
        "--env-file",
        str(_p(ctx, "env_pg")),
        "-p",
        PROJETO,
        "-f",
        str(ctx.pasta / "compose-revisao.json"),
    ]


def _abrir(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=10) as r:  # noqa: S310 - endereço local fixo
        return json.load(r) if url.endswith("/health") else r.status


def _esperar(url: str, aceita: Callable[[Any], bool], tentativas: int) -> Any:
    obtido: Any = None
    for _ in range(tentativas):
        try:
            obtido = _abrir(url)
            if aceita(obtido):
                return obtido
        except OSError:
            pass
        time.sleep(2)
    msg = f"{url} não respondeu como esperado: {obtido}"
    raise InfraestruturaError(msg)


def subir_revisao(ctx: Contexto) -> dict[str, Any]:
    """Sobe a candidata em 3020/8020 e a referência só na rede interna; espera a saúde."""
    _gravar(ctx.pasta / "compose-revisao.json", compose_revisao(ctx))
    _docker(ctx, "config", [*_compose(ctx), "config", "--quiet"])
    _docker(ctx, "up", [*_compose(ctx), "up", "-d", "--force-recreate"])
    release = _release(ctx)
    tentativas = int(ctx.parametros["espera_saude_s"]) // 2
    saude = _esperar(
        f"{API_LOCAL}/health",
        lambda s: s.get("release_id") == release and s.get("status") == "ok",
        tentativas,
    )
    _gravar(ctx.evidencias() / "health.json", saude)
    ctx.checar(comparar("qa.revisao.release", release, saude["release_id"], "API da 8020"))
    status = _esperar(PORTAL_LOCAL + "/", lambda s: s == HTTP_OK, tentativas)
    ctx.checar(comparar("qa.revisao.portal", HTTP_OK, status, "portal da 3020 responde"))
    publicadas = _docker(ctx, "publicadas", [*_compose(ctx), "ps", "--format", "json"])
    portas = sorted(
        (p.get("URL"), p.get("PublishedPort"))
        for linha in publicadas.splitlines()
        if linha.strip().startswith("{")
        for p in json.loads(linha).get("Publishers") or []
        if p.get("PublishedPort")
    )
    ctx.checar(
        comparar(
            "qa.revisao.portas",
            [("127.0.0.1", 3020), ("127.0.0.1", 8020)],
            portas,
            "só 3020 e 8020 publicadas, em 127.0.0.1; a referência fica na rede interna",
        )
    )
    return {"release_id": release, "health": saude}


# ---------------------------------------------------------------- E9.3 a E9.5


def exportacoes(ctx: Contexto) -> dict[str, Any]:
    """Fichas e exportações reais nos quatro formatos, pela rede da revisão."""
    _limpar(ctx.pasta / "exportacoes")
    prova = _qa_http(ctx, "baixar", "resultado.json", {})
    ctx.checar(
        comparar("qa.exportacoes.estado", "downloads_conferidos", prova["state"], "downloads")
    )
    casos = len(_json(ctx.pasta / "cases.json"))
    ctx.checar(comparar("qa.exportacoes.casos", casos, len(prova["cases"]), "um por caso"))
    return {"casos": len(prova["cases"]), "fichas": len(prova["fichas"])}


def _tuplas(linhas: list[dict[str, Any]], caso: dict[str, Any]) -> list[tuple[Any, ...]]:
    def chave(r: dict[str, Any]) -> tuple[Any, ...]:
        cats = sorted(
            r[d + "_category_key"]
            for d in caso["dimensions"]
            if r.get(d + "_category_key") and r[d + "_category_key"] not in caso["total_keys"]
        )
        valor = None if r.get("value_exact") in (None, "") else str(r["value_exact"])
        return (r["geography_key"], r["periodo"], cats, valor, r["status"])

    return sorted(chave(r) for r in linhas)


def _folha_xlsx(caminho: Path | io.BytesIO, folha: str) -> list[dict[str, Any]]:
    with zipfile.ZipFile(caminho) as z:
        textos = [
            "".join(si.itertext())
            for si in ET.fromstring(z.read("xl/sharedStrings.xml"))  # noqa: S314
        ]

        def celula(c: ET.Element) -> str | None:
            v = c.find("s:v", NS)
            if v is None or v.text is None:
                return None
            return textos[int(v.text)] if c.attrib.get("t") == "s" else v.text

        def coluna(c: ET.Element) -> str:
            return c.attrib["r"].rstrip("0123456789")

        livro = ET.fromstring(z.read("xl/workbook.xml"))  # noqa: S314
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))  # noqa: S314
        folhas = livro.find("s:sheets", NS)
        if folhas is None:
            msg = f"{caminho}: XLSX sem folhas"
            raise DadoError(msg)
        rid = next(s for s in folhas if s.attrib["name"] == folha).attrib["{" + REL_NS + "}id"]
        alvo = next(r.attrib["Target"] for r in rels if r.attrib["Id"] == rid)
        xml = ET.fromstring(z.read(posixpath.normpath(posixpath.join("xl", alvo))))  # noqa: S314
        linhas = xml.find("s:sheetData", NS)
        if linhas is None or len(linhas) == 0:
            return []
        cabecalho = {coluna(c): celula(c) or "" for c in linhas[0]}
        return [
            {cabecalho[coluna(c)]: celula(c) for c in linha if coluna(c) in cabecalho}
            for linha in linhas[1:]
        ]


def _membro(pasta: Path, formato: str, nome: str) -> bytes:
    """Um arquivo de dentro do pacote ZIP do formato (ADR-0068)."""
    pacote = pasta / f"{formato}.zip"
    if not pacote.is_file():
        msg = f"{pacote}: exportação ausente ou gravada antes do contrato odb-export/2.0.0"
        raise DadoError(msg)
    with zipfile.ZipFile(pacote) as z:
        return z.read(nome)


def _linhas(pasta: Path) -> dict[str, list[dict[str, Any]]]:
    """Linhas de dados de cada formato exportado."""
    texto = _membro(pasta, "csv", "dados.csv").decode("utf-8-sig")
    return {
        "json": json.loads(_membro(pasta, "json", "dados.json")),
        "csv": list(csv.DictReader(io.StringIO(texto))),
        "parquet": pl.read_parquet(_membro(pasta, "parquet", "dados.parquet")).to_dicts(),
        "xlsx": _folha_xlsx(io.BytesIO(_membro(pasta, "xlsx", "dados.xlsx")), "dados"),
    }


def _metadados(pasta: Path) -> dict[str, dict[str, Any]]:
    """Metadados de cada formato: o ``metadados.json`` do pacote.

    O Parquet e o XLSX também os levam dentro do arquivo de dados, que pode circular sem o
    ZIP: as duas cópias têm de dizer o mesmo.
    """
    metas: dict[str, dict[str, Any]] = {
        formato: json.loads(_membro(pasta, formato, "metadados.json")) for formato in FORMATOS
    }
    parquet = io.BytesIO(_membro(pasta, "parquet", "dados.parquet"))
    rodape = json.loads(pl.read_parquet_metadata(parquet)["odb_metadata"])
    # O rodapé não lista arquivos: não pode conter o SHA-256 do próprio Parquet.
    if {**rodape, "arquivos": []} != {**metas["parquet"], "arquivos": []}:
        msg = f"{pasta}: rodapé do Parquet diferente do metadados.json"
        raise DadoError(msg)
    folha = _folha_xlsx(io.BytesIO(_membro(pasta, "xlsx", "dados.xlsx")), "proveniencia")
    releases = [r.get("valor") for r in folha if r.get("campo") == "Release"]
    if releases != [metas["xlsx"]["release"]["release_id"]]:
        msg = f"{pasta}: aba proveniencia com release diferente do metadados.json"
        raise DadoError(msg)
    return metas


def _entradas_exportadas(ctx: Contexto) -> dict[str, Any]:
    return {"resultado": _sha(ctx.pasta / "resultado.json")}


def reconciliar(ctx: Contexto) -> dict[str, Any]:
    """Todas as coordenadas exportadas, nos quatro formatos, iguais às da Gold."""
    relatorio = _json(ctx.pasta / "resultado.json")
    prova: dict[str, Any] = {
        "release_id": relatorio["release_id"],
        "cases": {},
        "total_rows_per_format": 0,
        "office_rendering": False,
    }
    divergentes = []
    for nome, caso in relatorio["cases"].items():
        esperado = pl.read_parquet(ctx.pasta / "expected" / f"{nome}.parquet")
        exatos = esperado.with_columns(decimal_text(pl.col("value")).alias("exato"))
        referencia = sorted(
            (g, p, list(c), e, s)
            for g, p, c, e, s in exatos.select(
                "geography_key", "period", "category_keys", "exato", "value_status"
            ).iter_rows()
        )
        for formato, linhas in _linhas(ctx.pasta / "exportacoes" / nome).items():
            if _tuplas(linhas, caso) != referencia:
                divergentes.append(f"{nome}.{formato}")
        prova["cases"][nome] = {
            "rows": esperado.height,
            "four_formats_equal_to_gold": True,
            "metadata_validated": True,
        }
        prova["total_rows_per_format"] += esperado.height
    ctx.checar(
        comparar(
            "qa.reconciliacao.coordenadas",
            [],
            divergentes,
            f"{len(prova['cases'])} casos x 4 formatos iguais à Gold, coordenada a coordenada",
        )
    )
    _gravar(ctx.pasta / "prova-integral-quatro-formatos.json", prova)
    return {"casos": len(prova["cases"]), "linhas_por_formato": prova["total_rows_per_format"]}


def _versoes_citadas(meta: dict[str, Any]) -> list[tuple[str, int]]:
    """(tabela, versão Delta) citadas no release e na proveniência de cada bloco."""
    listas = [meta["release"].get("tables") or []]
    listas += [(b.get("provenance") or {}).get("tables") or [] for b in meta.get("blocos") or []]
    return [(t["table_id"], t["delta_version"]) for lista in listas for t in lista]


def auditar_metadados(ctx: Contexto) -> dict[str, Any]:
    """Metadados de cada formato iguais ao recorte pedido, sem derivação nem truncamento."""
    relatorio = _json(ctx.pasta / "resultado.json")
    release = relatorio["release_id"]
    prova: dict[str, Any] = {
        "release_id": release,
        "cases": [],
        "formats": 0,
        "office_rendering": False,
    }
    # Versões Delta do manifesto integrado do release (E7), que a API deve citar.
    versoes = _estado_pacote(ctx)["etapas"]["montar_manifesto"]["saidas"]["versoes"]
    erros = []
    for nome, caso in relatorio["cases"].items():
        variavel = caso["kpi_id"].split("_v")[1].split("_m")[0]
        for formato, meta in _metadados(ctx.pasta / "exportacoes" / nome).items():
            ind, filtros, rel = meta["indicador"], meta["filtros"], meta["release"]
            condicoes = {
                "release": rel["release_id"] == release,
                "derivado": rel.get("derived") is False,
                "truncado": rel.get("truncated") is False,
                "codificacao": meta.get("codificacao") is None,
                "indicador": ind["indicator_id"] == caso["kpi_id"],
                "tabela": ind["source_table_id"] == caso["table"],
                "variavel": ind["source_variable_id"] == variavel,
                "unidade": ind["unit"] == caso["unit"],
                "nivel": filtros["level"] == caso["level"],
                "correcao": filtros["correction"] is None,
                **{
                    f: set(filtros[f]) == set(caso[f])
                    for f in ("periods", "dimensions", "categories")
                },
            }
            erros += [f"{nome}.{formato}.{k}" for k, ok in condicoes.items() if not ok]
            erros += [
                f"{nome}.{formato}.versao.{tabela}={versao}"
                for tabela, versao in _versoes_citadas(meta)
                if versoes.get(tabela) != versao
            ]
            prova["formats"] += 1
        prova["cases"].append(nome)
    ctx.checar(
        comparar(
            "qa.metadados.recorte",
            [],
            erros,
            f"{prova['formats']} arquivos com metadados iguais ao recorte pedido",
        )
    )
    _gravar(ctx.pasta / "prova-metadados-quatro-formatos.json", prova)
    return {"arquivos": prova["formats"]}


# ---------------------------------------------------------------- E9.6 e E9.7


def _familias_release(ctx: Contexto) -> Path:
    return _pacote(ctx) / "catalogo" / _release(ctx) / "familias.json"


def _entradas_regressao(ctx: Contexto) -> dict[str, Any]:
    return {
        "familias": _sha(_familias_release(ctx)),
        "semantica": _sha(_p(ctx, "semantica_nominais")),
        "mensais": _sha(_p(ctx, "series_mensais")),
    }


def regressao_api(ctx: Contexto) -> dict[str, Any]:
    """Universos, nominais iguais aos da referência e séries mensais retidas."""
    prova = _qa_http(
        ctx,
        "regressao",
        "prova-regressao-api.json",
        {
            "/e/familias.json": _familias_release(ctx),
            "/e/semantica.json": _p(ctx, "semantica_nominais"),
            "/e/mensais.json": _p(ctx, "series_mensais"),
        },
        "--referencia",
        "http://api-referencia:8000",
        "--familias",
        "/e/familias.json",
        "--semantica-nominais",
        "/e/semantica.json",
        "--series-mensais",
        "/e/mensais.json",
    )
    ctx.checar(afirmar("qa.regressao.passou", prova.get("passed") is True, "regressão da API"))
    return {k: v for k, v in prova.items() if not isinstance(v, (dict, list))}


def _entradas_familias(ctx: Contexto) -> dict[str, Any]:
    return {
        "familias": _sha(_familias_release(ctx)),
        "anteriores": _sha(_p(ctx, "familias_anteriores")),
    }


def familias_api(ctx: Contexto) -> dict[str, Any]:
    """Família x membro: a série pela família é a do membro que a publica."""
    prova = _qa_http(
        ctx,
        "familias",
        "prova-familias-api.json",
        {
            "/e/familias.json": _familias_release(ctx),
            "/e/anteriores.json": _p(ctx, "familias_anteriores"),
        },
        "--familias",
        "/e/familias.json",
        "--familias-anteriores",
        "/e/anteriores.json",
    )
    ctx.checar(
        comparar("qa.familias.diferentes", [], prova["diferentes"], "consultas iguais ao membro")
    )
    ctx.checar(
        afirmar(
            "qa.familias.consultas",
            prova["consultas"] > 0 and prova["iguais"] == prova["consultas"],
            f"{prova['iguais']} de {prova['consultas']} consultas iguais",
        )
    )
    return {k: v for k, v in prova.items() if not isinstance(v, (dict, list))}


# ---------------------------------------------------------------- E9.8 navegador


def _navegador(ctx: Contexto, nome: str, pasta: Path, script: str) -> None:
    argv = [
        "docker",
        "run",
        "--rm",
        "--name",
        f"odb-orquestrador-qa-{nome}-{uuid.uuid4().hex[:6]}",
        "--network",
        _rede(),
        "--ipc=host",
        "--memory",
        "4g",
        "--user",
        "1000:1000",
        "-e",
        "HOME=/tmp",
        "-e",
        "PORTAL_URL=http://portal:3000",
        "-e",
        f"RELEASE_ID={_release(ctx)}",
        "-v",
        f"{_p(ctx, 'portal_node')}:/portal:ro",
        "-v",
        f"{pasta}:/out",
        str(ctx.parametros["imagem_navegador"]),
        "node",
        f"/out/{script}",
    ]
    _docker(ctx, nome, argv)


def _entradas_navegador(ctx: Contexto) -> dict[str, Any]:
    piloto = _p(ctx, "navegador_piloto")
    return {
        "scripts": {s.name: _sha(s) for s in sorted(SCRIPTS_NAVEGADOR.glob("*.cjs"))},
        "casos": _sha(ctx.pasta / "cases.json"),
        "piloto": {n: _sha(piloto / n) for n in ("cases.json", "universos.json")},
        "unidos": _unidos_base(ctx),
    }


def _checar_navegador(ctx: Contexto, prefixo: str, resultado: dict[str, Any], casos: int) -> None:
    ctx.checar(comparar(f"{prefixo}.release", _release(ctx), resultado["release_id"], "release"))
    ctx.checar(comparar(f"{prefixo}.casos", casos, len(resultado["cases"]), "casos conferidos"))
    ctx.checar(comparar(f"{prefixo}.erros", [], resultado["errors"], "sem erro na página"))
    ctx.checar(comparar(f"{prefixo}.http", [], resultado["httpErrors"], "sem erro HTTP"))
    estourados = [c["name"] for c in resultado["cases"] if c.get("overflow")]
    ctx.checar(comparar(f"{prefixo}.overflow", [], estourados, "sem estouro horizontal"))
    ctx.checar(afirmar(f"{prefixo}.passou", resultado.get("passed") is True, "navegador"))


def selecionar_acrescimos(casos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Primeiro caso por (tabela, nível), em larguras e esquemas alternados (como a 024d)."""
    escolhidos: dict[tuple[str, str], dict[str, Any]] = {}
    for caso in casos:
        escolhidos.setdefault((caso["table"], caso["level"]), caso)
    return [
        {**c, "width": LARGURAS[i % len(LARGURAS)], "scheme": ESQUEMAS[i % len(ESQUEMAS)]}
        for i, c in enumerate(escolhidos.values())
    ]


def navegador_acrescimos(ctx: Contexto) -> dict[str, Any]:
    """Um caso por tabela e nível no portal da 3020."""
    pasta = _limpar(ctx.pasta / "navegador")
    selecao = selecionar_acrescimos(_json(ctx.pasta / "cases.json"))
    _gravar(pasta / "acrescimos.json", selecao)
    shutil.copyfile(SCRIPTS_NAVEGADOR / "acrescimos.cjs", pasta / "acrescimos.cjs")
    _navegador(ctx, "acrescimos", pasta, "acrescimos.cjs")
    resultado = _json(pasta / "acrescimos-resultado.json")
    _checar_navegador(ctx, "qa.navegador.acrescimos", resultado, len(selecao))
    return {"casos": len(resultado["cases"])}


def _unidos_base(ctx: Contexto) -> dict[str, str]:
    """% unido → básica, nas decisões herdadas (``--decisoes-percentuais-base``) e nas do
    pacote; sem os arquivos, nada."""
    unidos: dict[str, str] = {}
    for nome in ("decisoes_percentuais_base", "decisoes_percentuais"):
        if ctx.parametros.get(nome):
            for par in _json(Path(ctx.parametros[nome]))["pares"]:
                if par["decisao"] == "unir":
                    unidos[par["percentual"]] = par["basica"]
    return unidos


def remapear_unidos(
    casos: list[dict[str, Any]], unidos: dict[str, str]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Casos do piloto anteriores à ADR-0056 cujo % foi unido: o KPI do % deixou de
    existir; o caso passa à básica e confere só os fragmentos não numéricos (os números
    do % aparecem no modo de partes, fora da URL)."""
    saida, remapeados = [], []
    for caso in casos:
        basica = unidos.get(str(caso.get("kpi_id")))
        if basica is None:
            saida.append(caso)
            continue
        fragmentos = [f for f in caso["expected_fragments"] if not any(ch.isdigit() for ch in f)]
        if not fragmentos:
            msg = f"{caso['name']}: % unido sem fragmento não numérico para conferir"
            raise ContratoError(msg)
        saida.append({**caso, "kpi_id": basica, "unit": None, "expected_fragments": fragmentos})
        remapeados.append(f"{caso['name']}: {caso['kpi_id']} -> {basica}")
    return saida, remapeados


def navegador_regressao(ctx: Contexto) -> dict[str, Any]:
    """Recortes e transições do piloto, na revisão do release novo."""
    pasta = _limpar(ctx.pasta / "regressao-portal")
    (pasta / "navegador").mkdir()
    piloto = _p(ctx, "navegador_piloto")
    shutil.copyfile(piloto / "universos.json", pasta / "navegador" / "universos.json")
    casos_piloto, remapeados = remapear_unidos(_json(piloto / "cases.json"), _unidos_base(ctx))
    _gravar(pasta / "navegador" / "cases.json", casos_piloto)
    ctx.checar(
        afirmar(
            "qa.navegador.regressao.remapeados",
            True,
            f"casos de % unido (ADR-0056) conferidos na básica: {remapeados or 'nenhum'}",
        )
    )
    shutil.copyfile(SCRIPTS_NAVEGADOR / "regressao-portal.cjs", pasta / "conferir.cjs")
    _navegador(ctx, "regressao-portal", pasta, "conferir.cjs")
    resultado = _json(pasta / "navegador" / "resultado.json")
    # O script confere cada caso do piloto em duas telas (1440 claro e 390 escuro).
    casos = len(_json(pasta / "navegador" / "cases.json")) * TELAS_REGRESSAO
    _checar_navegador(ctx, "qa.navegador.regressao", resultado, casos)
    return {"casos": len(resultado["cases"]), "remapeados_adr0056": remapeados}


# ---------------------------------------------------------------- E9.9 comparação


def normalizar(obj: Any, trocas: dict[str, str], ignorar: frozenset[str] = INSTANTES) -> Any:
    """Tira as chaves ignoradas e troca, em textos, o release da referência pelo nosso."""
    if isinstance(obj, dict):
        return {k: normalizar(v, trocas, ignorar) for k, v in obj.items() if k not in ignorar}
    if isinstance(obj, list):
        return [normalizar(v, trocas, ignorar) for v in obj]
    if isinstance(obj, str):
        for antigo, novo in trocas.items():
            obj = obj.replace(antigo, novo)
    return obj


PROVAS = (
    "preparacao.json",
    "cases.json",
    "resultado.json",
    "prova-integral-quatro-formatos.json",
    "prova-metadados-quatro-formatos.json",
    "prova-regressao-api.json",
    "prova-familias-api.json",
    "navegador/acrescimos.json",
    "navegador/acrescimos-resultado.json",
    "regressao-portal/navegador/resultado.json",
)


def comparar_qa(ctx: Contexto) -> dict[str, Any]:
    """Provas, recortes e exportações iguais aos da QA de referência, com o release trocado."""
    ref = _p(ctx, "referencia_qa")
    antigo = str(_json(ref / "resultado.json")["release_id"])
    novo = _release(ctx)
    trocas = {antigo: novo, antigo[:8]: novo[:8]}
    diferentes = [
        nome
        for nome in PROVAS
        if normalizar(_json(ref / nome), trocas, SO_DA_EXECUCAO)
        != normalizar(_json(ctx.pasta / nome), {}, SO_DA_EXECUCAO)
    ]
    ctx.checar(comparar("qa.referencia.provas", [], diferentes, f"{len(PROVAS)} provas iguais"))
    casos = [c["name"] for c in _json(ctx.pasta / "cases.json")]
    recortes = [
        n
        for n in casos
        if not pl.read_parquet(ref / "expected" / f"{n}.parquet").equals(
            pl.read_parquet(ctx.pasta / "expected" / f"{n}.parquet")
        )
    ]
    ctx.checar(comparar("qa.referencia.recortes", [], recortes, f"{len(casos)} recortes iguais"))
    linhas, metas = [], []
    for n in casos:
        # A QA de referência gravou as exportações direto na pasta, uma pasta por caso.
        a, b = ref / n, ctx.pasta / "exportacoes" / n
        if normalizar(_linhas(a), trocas) != normalizar(_linhas(b), {}):
            linhas.append(n)
        if normalizar(_metadados(a), trocas, SO_DA_EXPORTACAO) != normalizar(
            _metadados(b), {}, SO_DA_EXPORTACAO
        ):
            metas.append(n)
    ctx.checar(comparar("qa.referencia.linhas", [], linhas, "linhas exportadas iguais"))
    ctx.checar(comparar("qa.referencia.metadados", [], metas, "metadados exportados iguais"))
    return {"provas": len(PROVAS), "casos": len(casos), "release_referencia": antigo}


# ---------------------------------------------------------------- perfil


def etapas(*, comparar_referencia: bool) -> list[Etapa]:
    """Sequência da E9; a comparação só entra quando há QA de referência."""
    sequencia = [
        Etapa("prevoo_qa", "pacote, release, Docker e portas", prevoo_qa, _entradas_pacote),
        Etapa("preparar_casos", "recortes das candidatas", preparar_casos, _entradas_casos),
        Etapa("subir_revisao", "candidata na 3020/8020", subir_revisao, _entradas_pacote),
        Etapa("exportacoes", "fichas e quatro formatos", exportacoes, _entradas_exportacoes),
        Etapa("reconciliar", "quatro formatos = Gold", reconciliar, _entradas_exportadas),
        Etapa("auditar_metadados", "metadados = recorte", auditar_metadados, _entradas_exportadas),
        Etapa("regressao_api", "universos, nominais, mensais", regressao_api, _entradas_regressao),
        Etapa("familias_api", "família x membro", familias_api, _entradas_familias),
        Etapa(
            "navegador_acrescimos", "portal: acréscimos", navegador_acrescimos, _entradas_navegador
        ),
        Etapa("navegador_regressao", "portal: regressão", navegador_regressao, _entradas_navegador),
    ]
    if comparar_referencia:
        sequencia.append(Etapa("comparar_qa", "igual à QA de referência", comparar_qa))
    return sequencia


def _numeros(estado: dict[str, Any]) -> list[tuple[str, Any, Any]]:
    s = {k: v.get("saidas") or {} for k, v in estado["etapas"].items()}
    linhas: list[tuple[str, Any, Any]] = [
        ("Casos (indicador x nível)", "—", s.get("preparar_casos", {}).get("casos")),
        ("Linhas dos recortes", "—", s.get("preparar_casos", {}).get("linhas")),
        ("Arquivos com metadados conferidos", "—", s.get("auditar_metadados", {}).get("arquivos")),
        ("Consultas de família", "—", s.get("familias_api", {}).get("consultas")),
        ("Casos no navegador (acréscimos)", "—", s.get("navegador_acrescimos", {}).get("casos")),
        ("Casos no navegador (regressão)", "—", s.get("navegador_regressao", {}).get("casos")),
    ]
    for etapa, dados in estado["etapas"].items():
        duracao = (dados.get("recursos") or {}).get("duracao_s")
        if duracao is not None:
            linhas.append((f"Duração de {etapa} (s)", "—", round(duracao, 1)))
    return linhas


def main() -> None:
    """Linha de comando da E9 (executada no host, porque usa o Docker)."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pasta", required=True, type=Path)
    p.add_argument("--rotulo", required=True, help="remessa, por exemplo 024d")
    p.add_argument("--execucao-pacote", required=True, help="execução que fez a E7 e a E8")
    p.add_argument("--codigo-pacote", required=True, help="árvore de código do release")
    p.add_argument(
        "--raiz-gold",
        help="pasta do host com a raiz integrada (reprodução); sem ela, o volume Gold inteiro",
    )
    p.add_argument("--candidatas", required=True, help="lista das candidatas da remessa")
    p.add_argument("--portal-remessa", required=True, help="portal.json da remessa")
    p.add_argument(
        "--decisoes-percentuais-base",
        help="decisões herdadas da ADR-0056: casos do piloto com % unido vão à básica",
    )
    p.add_argument(
        "--decisoes-percentuais",
        help="decisoes-percentuais.json do pacote (ADR-0056); sem ele, nenhum % unido",
    )
    p.add_argument("--mapear", action="append", default=[], help="PREFIXO=PASTA das URIs")
    p.add_argument("--unidades", required=True, help="unidades de exibição do release")
    p.add_argument("--portal-curado", required=True)
    p.add_argument("--panorama-curado", required=True)
    p.add_argument("--contas-release", required=True)
    p.add_argument("--pg-host", required=True, help="PG do catálogo, na --rede-catalogo")
    p.add_argument("--rede-catalogo", required=True)
    p.add_argument("--env-pg", required=True, help="arquivo com ODB_READER_PASSWORD")
    p.add_argument("--release-referencia", required=True, help="release da API de referência")
    p.add_argument("--portal-referencia", required=True)
    p.add_argument(
        "--montar-referencia",
        action="append",
        default=[],
        help="PASTA=/ALVO só leitura na API de referência, com /ALVO/gold permitida",
    )
    p.add_argument("--catalogo-publicado", required=True, help="catálogo da referência")
    p.add_argument("--semantica-nominais", required=True)
    p.add_argument("--series-mensais", required=True)
    p.add_argument("--familias-anteriores", required=True)
    p.add_argument("--navegador-piloto", required=True, help="cases.json e universos.json")
    p.add_argument("--portal-node", required=True, help="apps/portal com node_modules")
    p.add_argument("--imagem-worker", required=True)
    p.add_argument("--imagem-portal", required=True)
    p.add_argument("--imagem-navegador", required=True, help="Playwright, por digest")
    p.add_argument("--referencia-qa", help="QA de referência para comparar (opcional)")
    p.add_argument("--espera-saude-s", type=int, default=240)
    p.add_argument("--memoria-minima-gib", type=int, default=8)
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
        if k not in {"pasta", "avisos", "trava", "execucao", "estado_pg"}
    }
    args.pasta.mkdir(parents=True, exist_ok=True)
    execucao = args.execucao or f"qa-{args.rotulo}-{uuid.uuid4().hex[:8]}"
    orq = Orquestrador(
        args.pasta,
        execucao,
        "qa",
        parametros,
        avisos=AvisosConhecidos.carregar(args.avisos),
        trava=args.trava,
        estado_pg=EstadoPostgres.do_ambiente() if args.estado_pg else None,
    )
    estado = orq.executar(etapas(comparar_referencia=bool(args.referencia_qa)))
    notas = [
        "Revisão própria do orquestrador: candidata em 127.0.0.1:3020/8020; a API de "
        "referência só na rede interna. Nada foi ativado.",
        "As consultas HTTP rodam em contêiner na rede da revisão (qa_http); o navegador é o "
        "Playwright por digest, com os node_modules do portal.",
        "Contagens derivadas das entradas: casos das candidatas, nominais da semântica, "
        "células mensais do esperado e recusas pelo número de tabelas.",
    ]
    print(gerar(args.pasta, estado, Veredito.PRONTA, _numeros(estado), notas))


if __name__ == "__main__":
    main()
