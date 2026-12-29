# ruff: noqa: S603, S607 - argv montado pelo perfil, sem shell; o docker vem do PATH
"""Inserção de um lote SIDRA, do contrato à revisão 3020/8020 (O3, ADR-0061/0062/0063).

Roda no host, porque cada etapa é um contêiner Docker com as montagens e a rede da vez:

1. ``prevoo``: memória, disco, Docker, imagem, catálogo vivo e lote ainda não capturado;
2. ``capturar`` (com rede): o capturador congelado no contrato do lote, um pedido a cada
   2 s, uma tentativa; 403, 405 e 429 param a execução (``FonteError``), sem contorno;
3. ``provar``: candidatas reconciliadas, tabelas e indicadores novos, Decimal(38,13),
   coordenadas únicas e versões Delta legíveis;
4. ``preparar_remessa``: ``preparar_onda_sidra.py`` num PostgreSQL descartável (rede
   interna, tmpfs), com release ``validated``;
5. ``exportar_remessa``: manifesto, metadados (só ``INSERT ... ON CONFLICT DO NOTHING``,
   sem sequências) e checagens sem ids; o PostgreSQL descartável é removido;
6. ``backup_catalogo``: ``pg_dump`` do catálogo vivo antes da importação;
7. ``integrar_sem_rede``: E7 do perfil ``reproducao`` em modo real (``--ate
   verificar_integral``), sem rede, com só a raiz permanente gravável;
8. ``integrar_catalogo``: a mesma execução, na rede do catálogo vivo e com a Gold só
   leitura: junção, importação, registro do release ``validated`` e E8 incremental;
9. ``qa``: E9 na revisão própria 3020/8020, que fica no ar para o aceite.

Nada é ativado, nada vai para a beta, nenhum dado é apagado. Os contêineres criados por
uma etapa são removidos por ela; a revisão 3020/8020 continua no ar.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import polars as pl

from odb_orchestration import preflight
from odb_orchestration.checks import AvisosConhecidos, afirmar, comparar
from odb_orchestration.estado_pg import EstadoPostgres
from odb_orchestration.model import (
    ContratoError,
    DadoError,
    FonteError,
    InfraestruturaError,
    Veredito,
)
from odb_orchestration.profiles.reproducao import argumentos_layout
from odb_orchestration.report import gerar
from odb_orchestration.runner import Contexto, Etapa, Orquestrador

GIB = 1024**3
TAMANHO_UUID = 36
DUMP_MINIMO = 1_000_000
PICO_MAXIMO = 22 * GIB
DENTRO = "/insercao"
PG_IMAGEM = "opendatabrasil/postgres:dev"
PG_BANCO = "odb_sidra_onda"
TABELAS_METADADOS = (
    "catalog.dataset",
    "catalog.indicator",
    "operations.bronze_artifact",
    "operations.gold_build",
    "operations.ingestion",
    "operations.transformation_run",
    "operations.watermark",
    "publication.release",
    "publication.release_table",
)
CHECAGENS = (
    (
        "gold",
        "gold_check_result",
        "build_id,scope,check_id,status,message,observed,expected,details,created_at",
    ),
    (
        "silver",
        "check_result",
        "run_id,dataset_id,check_id,status,message,observed,expected,details,created_at",
    ),
)
STATUS_FONTE = ("HTTP 403", "HTTP 405", "HTTP 429", "403 Forbidden", "429 Too Many")


# ---------------------------------------------------------------- utilitários


def _p(ctx: Contexto, nome: str) -> Path:
    valor = ctx.parametros.get(nome)
    if not valor:
        msg = f"parâmetro --{nome.replace('_', '-')} ausente"
        raise ContratoError(msg)
    return Path(valor)


def _json(caminho: Path) -> Any:
    return json.loads(caminho.read_text(encoding="utf-8"))


def _gravar(caminho: Path, dados: Any) -> str:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps(dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return hashlib.sha256(caminho.read_bytes()).hexdigest()


def _sha(caminho: Path) -> str:
    return hashlib.sha256(caminho.read_bytes()).hexdigest()


def _lote(ctx: Contexto) -> Path:
    """Pasta do lote planejado (``contrato.json`` e ``selecao.json`` da fila SIDRA)."""
    return _p(ctx, "lote")


def _selecao(ctx: Contexto) -> list[dict[str, Any]]:
    dados: list[dict[str, Any]] = _json(_lote(ctx) / "selecao.json")
    return dados


def _nome(ctx: Contexto, etapa: str) -> str:
    """Nome do contêiner: único por execução, com o sufixo dos meus contêineres."""
    return f"odb-o3-{ctx.parametros['rotulo']}-{etapa}-claude"


def _comando(
    ctx: Contexto, nome: str, argv: list[str], *, erro: type[Exception] = DadoError
) -> str:
    """Executa um comando com o log nas evidências; código diferente de zero é ``erro``."""
    log = ctx.evidencias() / f"{nome}.log"
    with log.open("wb") as saida:
        r = subprocess.run(argv, stdout=saida, stderr=subprocess.STDOUT, check=False)
    texto = log.read_text(encoding="utf-8", errors="replace")
    if r.returncode != 0:
        fim = " | ".join(texto.strip().splitlines()[-6:])
        msg = f"{nome}: saiu com {r.returncode}; {fim}"
        raise erro(msg)
    return texto


def _remover(nome: str) -> None:
    """Remove um contêiner meu, se existir (nunca os da pilha ou de outra sessão)."""
    if not nome.endswith("-claude"):
        msg = f"recuso remover contêiner que não é meu: {nome}"
        raise ContratoError(msg)
    subprocess.run(["docker", "rm", "-f", nome], capture_output=True, check=False)


def _medido(script: str) -> list[str]:
    """Roda no contêiner e grava o pico do cgroup em ``/insercao/.pico-<etapa>``."""
    return [
        "sh",
        "-c",
        script + '; rc=$?; cat /sys/fs/cgroup/memory.peak > "$ODB_PICO" 2>/dev/null; exit $rc',
    ]


def _rodar_medido(
    ctx: Contexto,
    etapa: str,
    *,
    rede: str,
    montagens: list[str],
    ambiente: list[str],
    script: str,
    erro: type[Exception] = DadoError,
    memoria: str = "24g",
) -> dict[str, Any]:
    """Contêiner da etapa com limites, pico medido, OOM conferido e remoção ao fim."""
    nome = _nome(ctx, etapa)
    _remover(nome)
    pico = Path(ctx.pasta) / f".pico-{etapa}"
    pico.unlink(missing_ok=True)
    argv = [
        "docker",
        "run",
        "--name",
        nome,
        "--network",
        rede,
        "--memory",
        memoria,
        "--cpus",
        "8",
        "-e",
        "POLARS_MAX_THREADS=4",
        "-e",
        "ODB_DUCKDB_EXTENSION_DIRECTORY=/opt/duckdb/extensions",
        "-e",
        f"ODB_PICO={DENTRO}/.pico-{etapa}",
        *ambiente,
        "-v",
        f"{ctx.pasta}:{DENTRO}",
        *montagens,
        str(ctx.parametros["imagem"]),
        *_medido(script),
    ]
    inicio = time.monotonic()
    try:
        _comando(ctx, etapa, argv, erro=erro)
    finally:
        estado = subprocess.run(
            ["docker", "inspect", nome, "--format", "{{json .State}}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if estado.returncode == 0:
            (ctx.evidencias() / f"{etapa}-docker-state.json").write_text(estado.stdout)
        _remover(nome)
    estado_docker = json.loads(estado.stdout) if estado.returncode == 0 else {}
    pico_bytes = int(pico.read_text().strip()) if pico.exists() else None
    ctx.checar(afirmar(f"{etapa}.sem_oom", not estado_docker.get("OOMKilled"), "contêiner sem OOM"))
    ctx.checar(
        afirmar(
            f"{etapa}.pico_cgroup",
            pico_bytes is not None and pico_bytes < PICO_MAXIMO,
            f"pico do cgroup {pico_bytes} < {PICO_MAXIMO} bytes",
        )
    )
    return {"segundos": round(time.monotonic() - inicio, 1), "pico_cgroup_bytes": pico_bytes}


def _montagens_base(ctx: Contexto, *, gold_gravavel: bool) -> list[str]:
    """Código do produto, repositório de operação, pacote da base e a Gold."""
    m = [
        "-v",
        f"{_p(ctx, 'ops')}:/ops:ro",
        "-v",
        f"{_p(ctx, 'base_pacote')}:/base:ro",
        "--mount",
        "type=volume,src=opendatabrasil_lake_gold,dst=/lakehouse/gold,readonly",
    ]
    if gold_gravavel:
        m += [
            "--mount",
            "type=volume,src=opendatabrasil_lake_gold,dst=/lakehouse/gold/integrado,"
            "volume-subpath=integrado",
        ]
    return m


# ---------------------------------------------------------------- E0


def prevoo(ctx: Contexto) -> dict[str, Any]:
    """Recursos, Docker, imagem, catálogo vivo, lote planejado e nada capturado ainda."""
    ctx.checar(preflight.memoria(int(ctx.parametros["memoria_minima_gib"]) * GIB))
    ctx.checar(preflight.disco(ctx.pasta, int(ctx.parametros["reserva_disco_gib"]) * GIB))
    ctx.checar(afirmar("prevoo.docker", shutil.which("docker") is not None, "Docker no host"))
    imagem = _comando(
        ctx,
        "imagem",
        ["docker", "image", "inspect", str(ctx.parametros["imagem"]), "--format", "{{.Id}}"],
    ).strip()
    pg = _comando(
        ctx,
        "catalogo",
        ["docker", "inspect", str(ctx.parametros["pg_vivo"]), "--format", "{{.State.Running}}"],
        erro=InfraestruturaError,
    ).strip()
    ctx.checar(comparar("prevoo.catalogo_vivo", "true", pg, "PostgreSQL do catálogo vivo no ar"))
    lote = _lote(ctx)
    for nome in ("contrato.json", "selecao.json"):
        ctx.checar(preflight.existe(lote / nome, f"lote.{nome}"))
    selecao = _selecao(ctx)
    celulas = sum(int(e["cells"]) for e in selecao)
    ctx.checar(
        afirmar(
            "prevoo.lote.orcamento",
            bool(selecao) and celulas <= int(ctx.parametros["teto_celulas"]),
            f"{len(selecao)} tabelas, {celulas} células (teto {ctx.parametros['teto_celulas']})",
        )
    )
    capturada = ctx.estado.dados["etapas"].get("capturar", {}).get("estado") in {
        "concluida",
        "pulada_mesmas_entradas",
    }
    ctx.checar(
        afirmar(
            "prevoo.captura.nova",
            capturada or not (ctx.pasta / "captura").exists(),
            "a captura deste lote ainda não começou (ou é desta execução)",
        )
    )
    for chave in ("base_pacote", "ops", "segredos"):
        ctx.checar(preflight.existe(_p(ctx, chave), chave))
    return {"imagem_id": imagem, "tabelas": [e["table"] for e in selecao], "celulas": celulas}


# ---------------------------------------------------------------- E4 captura


def capturar(ctx: Contexto) -> dict[str, Any]:
    """Capturador congelado no contrato do lote; falha de fonte para tudo, sem retentativa."""
    selecao = _selecao(ctx)
    tabelas = [str(e["table"]) for e in selecao]
    celulas = sum(int(e["cells"]) for e in selecao)
    shutil.copyfile(_lote(ctx) / "contrato.json", ctx.pasta / "contrato.json")
    shutil.copyfile(_lote(ctx) / "selecao.json", ctx.pasta / "selecao.json")
    script = " ".join(
        [
            "sleep 2;",  # cadência entre workers, além da do HttpClient
            "python -I /app/infrastructure/scripts/carga_sidra_contratos.py",
            f"--root /ops --out {DENTRO}/captura",
            f"--reviewed-notes {DENTRO}/contrato.json",
            f"--max-periods {int(ctx.parametros['max_periodos'])}",
            f"--max-table-values {celulas}",
            "--max-url-chars 4000 --allow-decimals --native-calendars",
            "--tables " + " ".join(tabelas),
            "--execute",
        ]
    )
    try:
        medida = _rodar_medido(
            ctx,
            "capturar",
            rede="bridge",
            montagens=["-v", f"{_p(ctx, 'ops')}:/ops:ro"],
            ambiente=[],
            script=script,
            erro=FonteError,
        )
    except FonteError as exc:
        texto = str(exc)
        bloqueio = next((s for s in STATUS_FONTE if s in texto), None)
        if bloqueio:
            msg = f"fonte recusou ({bloqueio}); parar e avisar, sem contorno: {texto}"
            raise FonteError(msg) from exc
        raise
    fila = _json(ctx.pasta / "captura" / "queue.json")
    resultados = {t: fila.get(t, {}) for t in tabelas}
    _gravar(ctx.evidencias() / "resultados.json", resultados)
    completas = [t for t, r in resultados.items() if r.get("state") == "gold_isolada_reconciliada"]
    ctx.checar(
        comparar(
            "captura.reconciliadas",
            sorted(tabelas),
            sorted(completas),
            "todas as tabelas do lote reconciliadas na Gold isolada",
        )
    )
    linhas = sum(int(resultados[t].get("rows", 0)) for t in completas)
    return {**medida, "tabelas": completas, "linhas": linhas, "celulas_planejadas": celulas}


# ---------------------------------------------------------------- E5 prova e remessa


def _local(ctx: Contexto, uri: str) -> Path:
    """URI de dentro do contêiner (``file:///insercao/...``) → caminho no host."""
    if not uri.startswith(f"file://{DENTRO}/"):
        msg = f"URI da candidata fora da pasta da inserção: {uri}"
        raise ContratoError(msg)
    return ctx.pasta / uri.removeprefix(f"file://{DENTRO}/")


def provar(ctx: Contexto) -> dict[str, Any]:
    """Tabelas e indicadores novos sobre a base, com contrato, unicidade e versões legíveis."""
    base = _p(ctx, "base_pacote")
    rid = str(ctx.parametros["release_base"])
    cobertura = json.loads(
        gzip.decompress((base / "catalogo" / rid / "indice-metadados.json.gz").read_bytes())
    )["coverage"]
    origens = {t for linhas in cobertura.values() for t in linhas}
    manifesto = {t["table_id"] for t in _json(_p(ctx, "manifesto_base"))}
    candidatas = []
    linhas_total = 0
    for caminho in sorted((ctx.pasta / "captura").glob("t*/candidate.json")):
        c = _json(caminho)
        tid = str(c["table"])
        ctx.checar(
            comparar(f"prova.{tid}.estado", "gold_isolada_reconciliada", c["state"], "candidata")
        )
        ctx.checar(afirmar(f"prova.{tid}.origem_nova", tid not in origens, "tabela nova"))
        ctx.checar(
            afirmar(
                f"prova.{tid}.fato_novo",
                f"fact_onda_t{tid}" not in manifesto,
                "fato nativo ainda não está na base",
            )
        )
        obs = c["versions"]["indicator_observation"]
        quadro = pl.read_delta(str(_local(ctx, obs["uri"])), version=obs["delta_version"])
        ids = set(quadro["indicator_id"].unique().to_list())
        ctx.checar(
            comparar(
                f"prova.{tid}.indicadores_novos",
                [],
                sorted(ids & cobertura.keys())[:20],
                "nenhum indicador da candidata já está na base",
            )
        )
        ctx.checar(comparar(f"prova.{tid}.linhas", int(c["rows"]), quadro.height, "linhas"))
        ctx.checar(
            comparar(
                f"prova.{tid}.decimal",
                str(pl.Decimal(38, 13)),
                str(quadro.schema["value"]),
                "valor em Decimal(38,13)",
            )
        )
        chave = pl.struct("indicator_id", "geography_key", "period", "breakdown_key")
        ctx.checar(
            comparar(
                f"prova.{tid}.coordenadas_unicas",
                quadro.height,
                quadro.select(chave.n_unique()).item(),
                "coordenadas únicas",
            )
        )
        for nome, ref in c["versions"].items():
            pasta = _local(ctx, ref["uri"])
            pl.scan_delta(str(pasta), version=ref["delta_version"]).collect_schema()
            ctx.checar(preflight.existe(pasta / "_delta_log", f"prova.{tid}.{nome}.delta"))
        linhas_total += quadro.height
        candidatas.append(f"{DENTRO}/" + str(caminho.relative_to(ctx.pasta)))
    ctx.checar(
        comparar(
            "prova.candidatas",
            sorted(ctx.saidas["capturar"]["tabelas"]),
            sorted(Path(c).parent.name.removeprefix("t") for c in candidatas),
            "uma candidata por tabela capturada",
        )
    )
    _gravar(ctx.pasta / "candidatas.json", candidatas)
    return {"candidatas": len(candidatas), "linhas": linhas_total}


def _pg_descartavel(ctx: Contexto) -> tuple[str, str, Path]:
    """Rede interna, contêiner e arquivo de senhas (chmod 600) do PG da remessa."""
    rede = _nome(ctx, "remessa-rede")
    pg = _nome(ctx, "remessa-pg")
    env = _p(ctx, "segredos") / f"{ctx.parametros['rotulo']}-remessa-pg.env"
    return rede, pg, env


def preparar_remessa(ctx: Contexto) -> dict[str, Any]:
    """Remessa validated num PostgreSQL descartável (rede interna, dados em tmpfs)."""
    rede, pg, env = _pg_descartavel(ctx)
    _remover(pg)
    subprocess.run(["docker", "network", "rm", rede], capture_output=True, check=False)
    if not env.exists():
        env.touch(mode=0o600)
        nomes = (
            "POSTGRES_PASSWORD",
            "ODB_OWNER_PASSWORD",
            "ODB_PIPELINE_PASSWORD",
            "ODB_READER_PASSWORD",
            "ODB_METRICS_WRITER_PASSWORD",
            "ODB_METRICS_READER_PASSWORD",
        )
        env.write_text("".join(f"{n}={secrets.token_hex(24)}\n" for n in nomes))
    os.chmod(env, 0o600)
    _comando(ctx, "rede", ["docker", "network", "create", "--internal", rede])
    _comando(
        ctx,
        "pg",
        [
            "docker",
            "run",
            "-d",
            "--name",
            pg,
            "--network",
            rede,
            "--memory",
            "2g",
            "--cpus",
            "2",
            "--tmpfs",
            "/var/lib/postgresql/data",
            "--env-file",
            str(env),
            "-e",
            "POSTGRES_USER=postgres",
            "-e",
            f"POSTGRES_DB={PG_BANCO}",
            PG_IMAGEM,
        ],
        erro=InfraestruturaError,
    )
    for _ in range(60):
        pronto = subprocess.run(
            ["docker", "exec", pg, "pg_isready", "-U", "postgres", "-d", PG_BANCO],
            capture_output=True,
            check=False,
        )
        if pronto.returncode == 0:
            break
        time.sleep(2)
    else:
        msg = "PostgreSQL descartável não ficou pronto"
        raise InfraestruturaError(msg)
    script = " ".join(
        [
            "python -I /app/infrastructure/scripts/preparar_onda_sidra.py",
            f"--out {DENTRO} --root /ops --snapshot remessa",
            f"--include-candidates-file {DENTRO}/candidatas.json",
        ]
    )
    medida = _rodar_medido(
        ctx,
        "preparar_remessa",
        rede=rede,
        montagens=_montagens_base(ctx, gold_gravavel=False),
        ambiente=[
            "--env-file",
            str(env),
            "-e",
            f"ODB_PG_HOST={pg}",
            "-e",
            f"ODB_PG_DATABASE={PG_BANCO}",
            "-e",
            "ODB_PG_USER=postgres",
            "-e",
            "ODB_CONFIG_DIR=/app/configs/environments",
            "-e",
            "ODB_LAKEHOUSE_ROOT_URI=file:///lakehouse",
        ],
        script=f'export ODB_PG_PASSWORD="$POSTGRES_PASSWORD"; {script}',
    )
    release = _json(ctx.pasta / "remessa" / "release.json")
    ctx.checar(comparar("remessa.status", "validated", release["status"], "release da remessa"))
    ctx.checar(comparar("remessa.ativo", False, release["active"], "nada ativado"))
    ctx.checar(
        comparar("remessa.linhas", ctx.saidas["provar"]["linhas"], release["rows"], "linhas")
    )
    return {**medida, "release_id": release["release_id"], "linhas": release["rows"]}


def _psql(pg: str, sql: str) -> bytes:
    r = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            pg,
            "psql",
            "-X",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "postgres",
            "-d",
            PG_BANCO,
            "-At",
        ],
        input=sql.encode(),
        capture_output=True,
        check=True,
    )
    return r.stdout


def exportar_remessa(ctx: Contexto) -> dict[str, Any]:
    """Manifesto, metadados e checagens da remessa; depois o PG descartável sai."""
    rede, pg, _ = _pg_descartavel(ctx)
    rid = str(ctx.saidas["preparar_remessa"]["release_id"])
    if len(rid) != TAMANHO_UUID or not set(rid) <= set("0123456789abcdef-"):
        msg = f"release da remessa inválido: {rid}"
        raise ContratoError(msg)
    # O id foi conferido acima (UUID); as colunas e tabelas são constantes do perfil.
    sql = (
        "SELECT json_agg(json_build_object('table_id',table_id,'uri',storage_uri,'version',"
        "delta_version,'contract',contract_version,'quality',quality_status) ORDER BY table_id) "
        "FROM publication.release_table WHERE release_id='" + rid + "';"
    )
    linhas = json.loads(_psql(pg, sql))
    ctx.checar(
        afirmar(
            "exportacao.manifesto",
            bool(linhas) and all(r["quality"] == "passed" for r in linhas),
            f"{len(linhas)} tabelas, todas passed",
        )
    )
    _gravar(ctx.pasta / "remessa" / "manifesto.json", linhas)
    pasta = ctx.pasta / "metadados"
    pasta.mkdir(exist_ok=True)
    dump = subprocess.run(
        [
            "docker",
            "exec",
            pg,
            "pg_dump",
            "-U",
            "postgres",
            "-d",
            PG_BANCO,
            "--data-only",
            "--column-inserts",
            "--on-conflict-do-nothing",
            "--no-owner",
            "--no-acl",
            *[a for t in TABELAS_METADADOS for a in ("-t", t)],
        ],
        capture_output=True,
        check=True,
    ).stdout
    ctx.checar(
        afirmar(
            "exportacao.sem_sequencias",
            b"SEQUENCE SET" not in dump and b"pg_catalog.setval" not in dump,
            "metadados sem sequências",
        )
    )
    (pasta / "catalogo-remessa-dados.sql").write_bytes(dump)
    for alias, tabela, colunas in CHECAGENS:
        consulta = "COPY (SELECT " + colunas + " FROM quality." + tabela + ") TO STDOUT"  # noqa: S608 - constantes do perfil
        csv = _psql(pg, consulta + " WITH (FORMAT CSV,HEADER true);")
        (pasta / f"{alias}-checks-sem-id.csv").write_bytes(csv)
    _remover(pg)
    subprocess.run(["docker", "network", "rm", rede], capture_output=True, check=False)
    return {
        "tabelas": len(linhas),
        "sha256": {p.name: _sha(p) for p in sorted(pasta.iterdir())},
    }


def backup_catalogo(ctx: Contexto) -> dict[str, Any]:
    """``pg_dump`` do catálogo vivo antes de importar os metadados da remessa."""
    destino = ctx.pasta / "backup" / "catalogo-antes.dump"
    destino.parent.mkdir(exist_ok=True)
    with destino.open("wb") as f:
        r = subprocess.run(
            [
                "docker",
                "exec",
                str(ctx.parametros["pg_vivo"]),
                "sh",
                "-c",
                'exec pg_dump -U "$POSTGRES_USER" -d odb -Fc --no-owner --no-acl',
            ],
            stdout=f,
            stderr=subprocess.PIPE,
            check=False,
        )
    if r.returncode != 0:
        msg = f"pg_dump do catálogo vivo falhou: {r.stderr.decode(errors='replace')[-300:]}"
        raise InfraestruturaError(msg)
    sha = _sha(destino)
    (destino.parent / "catalogo-antes.dump.sha256").write_text(f"{sha}  {destino.name}\n")
    ctx.checar(afirmar("backup.tamanho", destino.stat().st_size > DUMP_MINIMO, "dump não vazio"))
    return {"bytes": destino.stat().st_size, "sha256": sha}


# ---------------------------------------------------------------- E7 e E8


def _argumentos_e7(ctx: Contexto) -> list[str]:
    """Os mesmos argumentos nas duas fases: só ``--ate`` muda, fora da impressão."""
    b = "/base"
    rid = str(ctx.parametros["release_base"])
    a = [
        f"--pasta {DENTRO}/e7",
        f"--execucao {ctx.parametros['rotulo']}-e7",
        f"--rotulo {ctx.parametros['rotulo']}",
        "--gold /lakehouse/gold --raiz-permanente /lakehouse/gold/integrado",
        f"--manifesto-base {DENTRO}/entradas/manifesto-base.json",
        f"--mapear {ctx.parametros['mapear_base']}",
        f"--manifesto-remessa {DENTRO}/remessa/manifesto.json",
        f"--semantica-remessa {DENTRO}/remessa/semantic.json",
        f"--pares-anteriores {ctx.parametros['pares_anteriores']}",
        "--catalogo",
        f"--catalogo-base {ctx.parametros['catalogo_base']}",
        f"--metadados-remessa {DENTRO}/metadados",
        f"--release-base {rid}",
        f"--release-remessa {ctx.saidas['preparar_remessa']['release_id']}",
        '--code-version "$ODB_CODE_VERSION"',
        "--pacote --codigo-pacote /app",
        f"--portal-curado {b}/config/portal --panorama-curado {b}/config/panorama.toml",
        f"--series-unificadas {ctx.parametros['series_unificadas']}",
        f"--acrescimo-series {ctx.parametros['acrescimo_series']}",
        "--descritores /ops/data/logs/dimensionamento-sidra-20261202/"
        "indice-entradas-dimensionamento.json --raiz-descritores /ops",
        f"--familias-anteriores {b}/catalogo/{rid}/familias.json",
        f"--contador-publico {b}/config/contador-publico.json",
        f"--unidades-display {b}/config/unidades.toml",
        f"--contas-release {ctx.parametros['contas_release']}",
        f"--portal-combinado-base {b}/config/portal-combinado.json",
        f"--panorama-combinado-base {b}/config/panorama-combinado.json",
        f"--decisoes-percentuais-base {ctx.parametros['decisoes_percentuais_base']}",
        "--revisar-totais-base" if ctx.parametros.get("revisar_totais_base") else "",
        "--sem-manter-layout" if ctx.parametros.get("manter_layout") is False else "",
        "--ordenar-recortes" if ctx.parametros.get("ordenar_recortes") else "",
        "--avisos /app/configs/orchestration/avisos-conhecidos.toml",
        f"--trava {DENTRO}/e7.trava",
        "--estado-pg" if ctx.parametros.get("estado_pg") else "",
    ]
    for nome in ("layout_target_size", "layout_max_spill_size"):
        valor = ctx.parametros.get(nome)
        if valor is not None:
            a.append(f"--{nome.replace('_', '-')} {int(valor)}")
    return [x for x in a if x]


def _veredito_e7(ctx: Contexto, esperado: str) -> dict[str, Any]:
    estado = _json(ctx.pasta / "e7" / "estado.json")
    primeira = (ctx.pasta / "e7" / "relatorio.md").read_text(encoding="utf-8").splitlines()[0]
    ctx.checar(comparar(f"{ctx.etapa_atual}.veredito", f"# {esperado}", primeira, "veredito da E7"))
    manifesto = estado["etapas"].get("montar_manifesto", {}).get("saidas", {})
    return {
        "estado": estado.get("estado"),
        "parou_em": estado.get("parou_em"),
        "versoes": manifesto.get("versoes", {}),
    }


def integrar_sem_rede(ctx: Contexto) -> dict[str, Any]:
    """E7 até o confronto integral: sem rede, só a raiz permanente gravável."""
    entradas = ctx.pasta / "entradas"
    entradas.mkdir(exist_ok=True)
    shutil.copyfile(_p(ctx, "manifesto_base"), entradas / "manifesto-base.json")
    medida = _rodar_medido(
        ctx,
        "integrar_sem_rede",
        rede="none",
        montagens=_montagens_base(ctx, gold_gravavel=True),
        ambiente=[],
        script="odb orquestrar reproduzir "
        + " ".join(_argumentos_e7(ctx)).replace(" --estado-pg", "")
        + " --ate verificar_integral",
    )
    return {**medida, **_veredito_e7(ctx, str(Veredito.FASE))}


def _repassar_decisoes(ctx: Contexto, estado: dict[str, Any]) -> None:
    """A fila de decisões da E7 (ex.: % mantido separado) sobe para o relatório do lote."""
    for etapa, pedidos in sorted(estado.get("decisoes", {}).items()):
        for pedido in pedidos:
            evidencia = pedido.get("evidencia")
            if evidencia and (evidencia == DENTRO or evidencia.startswith(DENTRO + "/")):
                evidencia = str(ctx.pasta) + evidencia[len(DENTRO) :]
            ctx.pedir_decisao(
                f"E7 `{etapa}`: {pedido['mensagem']}",
                tabela=pedido.get("tabela"),
                evidencia=evidencia,
            )


def integrar_catalogo(ctx: Contexto) -> dict[str, Any]:
    """A mesma execução na rede do catálogo vivo: registro validated e E8 incremental."""
    medida = _rodar_medido(
        ctx,
        "integrar_catalogo",
        rede=str(ctx.parametros["rede_catalogo"]),
        montagens=_montagens_base(ctx, gold_gravavel=False),
        ambiente=["--env-file", str(_p(ctx, "env_catalogo"))],
        script="odb orquestrar reproduzir " + " ".join(_argumentos_e7(ctx)),
    )
    saida = _veredito_e7(ctx, str(Veredito.INTEGRADA))
    estado = _json(ctx.pasta / "e7" / "estado.json")
    _repassar_decisoes(ctx, estado)
    registro = estado["etapas"]["registrar_release"]["saidas"]
    ctx.checar(comparar("integracao.status", "validated", registro["status"], "release"))
    return {**medida, **saida, "release_id": registro["release_id"]}


# ---------------------------------------------------------------- E9


def _no_host(ctx: Contexto, caminho: str) -> str:
    """Caminho ``/ops/...`` (visto pelos contêineres) no host."""
    if caminho == "/ops" or caminho.startswith("/ops/"):
        return str(_p(ctx, "ops")) + caminho[len("/ops") :]
    return caminho


def _entradas_qa(_ctx: Contexto) -> dict[str, Any]:
    """O código da E9 roda em subprocesso: entra na impressão por SHA-256 dos arquivos."""
    raiz = Path(__file__).resolve().parents[1]
    return {
        nome: hashlib.sha256((raiz / nome).read_bytes()).hexdigest()
        for nome in ("profiles/qa.py", "qa_http.py")
    }


def qa(ctx: Contexto) -> dict[str, Any]:
    """E9 na revisão 3020/8020 (perfil ``qa``, no host); a revisão fica no ar."""
    host = ctx.pasta
    b = _p(ctx, "base_pacote")
    rid = str(ctx.parametros["release_base"])
    argv = [
        sys.executable,
        "-m",
        "odb_orchestration.profiles.qa",
        "--pasta",
        str(host / "qa"),
        "--execucao",
        f"{ctx.parametros['rotulo']}-qa",
        "--rotulo",
        str(ctx.parametros["rotulo"]),
        "--execucao-pacote",
        str(host / "e7"),
        "--codigo-pacote",
        str(_p(ctx, "codigo_host")),
        "--candidatas",
        str(host / "candidatas.json"),
        "--portal-remessa",
        str(host / "remessa" / "portal.json"),
        "--decisoes-percentuais",
        str(host / "e7" / "portal" / "decisoes-percentuais.json"),
        "--decisoes-percentuais-base",
        _no_host(ctx, str(ctx.parametros["decisoes_percentuais_base"])),
        "--mapear",
        f"file://{DENTRO}={host}",
        "--unidades",
        str(b / "config" / "unidades.toml"),
        "--portal-curado",
        str(b / "config" / "portal"),
        "--panorama-curado",
        str(b / "config" / "panorama.toml"),
        "--contas-release",
        str(ctx.parametros["contas_release"]),
        "--pg-host",
        str(ctx.parametros["pg_vivo"]),
        "--rede-catalogo",
        str(ctx.parametros["rede_catalogo"]),
        "--env-pg",
        str(_p(ctx, "env_leitor_qa")),
        "--release-referencia",
        rid,
        "--portal-referencia",
        str(b / "config"),
        # O release de referência lê 17 tabelas do próprio pacote (file:///c8/gold).
        "--montar-referencia",
        f"{b}=/c8",
        "--catalogo-publicado",
        str(b / "catalogo"),
        "--semantica-nominais",
        str(_p(ctx, "semantica_nominais")),
        "--series-mensais",
        str(_p(ctx, "series_mensais")),
        "--familias-anteriores",
        str(b / "catalogo" / rid / "familias.json"),
        "--navegador-piloto",
        str(_p(ctx, "navegador_piloto")),
        "--portal-node",
        str(_p(ctx, "portal_node")),
        "--imagem-worker",
        str(ctx.parametros["imagem"]),
        "--imagem-portal",
        str(ctx.parametros["imagem_portal"]),
        "--imagem-navegador",
        str(ctx.parametros["imagem_navegador"]),
        "--avisos",
        str(_p(ctx, "avisos_host")),
        "--trava",
        str(host / "qa.trava"),
    ]
    _comando(ctx, "qa", argv)
    primeira = (host / "qa" / "relatorio.md").read_text(encoding="utf-8").splitlines()[0]
    ctx.checar(comparar("qa.veredito", f"# {Veredito.PRONTA}", primeira, "veredito da E9"))
    return {"veredito": primeira.removeprefix("# ")}


def etapas() -> list[Etapa]:
    """Sequência da inserção de um lote."""
    return [
        Etapa("prevoo", "guardas de execução", prevoo),
        Etapa(
            "capturar", "captura do lote no contrato", capturar, usa_rede=True, idempotente=False
        ),
        Etapa("provar", "candidatas novas e no contrato", provar),
        Etapa("preparar_remessa", "remessa validated em PG descartável", preparar_remessa),
        Etapa("exportar_remessa", "manifesto, metadados e checagens", exportar_remessa),
        Etapa("backup_catalogo", "pg_dump do catálogo vivo", backup_catalogo),
        Etapa("integrar_sem_rede", "E7 sem rede na raiz permanente", integrar_sem_rede),
        Etapa("integrar_catalogo", "registro validated e E8 incremental", integrar_catalogo),
        Etapa("qa", "E9 na revisão 3020/8020", qa, _entradas_qa),
    ]


def main() -> None:
    """Linha de comando da inserção de um lote (no host)."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pasta", required=True, type=Path)
    p.add_argument("--rotulo", required=True, help="identificador da inserção (ex.: o3l001)")
    p.add_argument("--lote", required=True, help="pasta do lote planejado pela fila SIDRA")
    p.add_argument("--teto-celulas", type=int, default=2_240_000)
    p.add_argument("--max-periodos", type=int, default=2000)
    p.add_argument("--imagem", required=True, help="imagem do worker (código do release)")
    p.add_argument("--codigo-host", required=True, help="árvore do código da imagem, no host")
    p.add_argument("--ops", required=True, help="repositório de operação (descritores)")
    p.add_argument("--base-pacote", required=True, help="pasta com config/ e catalogo/ da base")
    p.add_argument("--release-base", required=True)
    p.add_argument("--manifesto-base", required=True, help="manifesto da base (formato E7)")
    p.add_argument("--catalogo-base", required=True, help="portal.json e semantic.json nativos")
    p.add_argument("--pares-anteriores", required=True)
    p.add_argument("--series-unificadas", required=True)
    p.add_argument("--acrescimo-series", required=True)
    p.add_argument("--decisoes-percentuais-base", required=True)
    p.add_argument(
        "--revisar-totais-base",
        action="store_true",
        default=None,  # ausente fora da impressão das etapas já feitas
        help="ADR-0064 em todo o portal da base (uma vez, no release que corrige a base)",
    )
    p.add_argument("--contas-release", required=True)
    p.add_argument("--pg-vivo", required=True, help="contêiner do catálogo vivo")
    p.add_argument("--rede-catalogo", required=True)
    p.add_argument(
        "--env-catalogo",
        required=True,
        help="ODB_PG_* de quem registra no catálogo vivo, como na integração 024d (chmod 600)",
    )
    p.add_argument(
        "--mapear-base",
        default="file:///c8=/base",
        help="PREFIXO=PASTA das URIs do manifesto da base dentro do contêiner (/base)",
    )
    p.add_argument("--env-leitor-qa", required=True, help="ODB_READER_PASSWORD (chmod 600)")
    p.add_argument("--segredos", required=True, help="pasta das senhas descartáveis (chmod 600)")
    p.add_argument("--semantica-nominais", required=True)
    p.add_argument("--series-mensais", required=True)
    p.add_argument("--navegador-piloto", required=True)
    p.add_argument("--portal-node", required=True)
    p.add_argument("--imagem-portal", required=True)
    p.add_argument("--imagem-navegador", required=True)
    p.add_argument("--avisos-host", required=True)
    p.add_argument("--memoria-minima-gib", type=int, default=26)
    p.add_argument("--reserva-disco-gib", type=int, default=100)
    argumentos_layout(p)
    p.add_argument("--estado-pg", action="store_true")
    p.add_argument("--trava", type=Path, required=True)
    p.add_argument("--execucao")
    args = p.parse_args()
    parametros = {
        k: (str(v) if isinstance(v, Path) else v)
        for k, v in vars(args).items()
        if k not in {"pasta", "trava", "execucao"}
    }
    args.pasta.mkdir(parents=True, exist_ok=True)
    orq = Orquestrador(
        args.pasta.resolve(),
        args.execucao or f"insercao-{args.rotulo}-{uuid.uuid4().hex[:8]}",
        "insercao",
        parametros,
        avisos=AvisosConhecidos.carregar(Path(args.avisos_host)),
        trava=args.trava,
        estado_pg=EstadoPostgres.do_ambiente() if args.estado_pg else None,
    )
    estado = orq.executar(etapas())
    s = orq.contexto.saidas
    numeros = [
        ("Tabelas do lote", "—", len(s.get("prevoo", {}).get("tabelas", []))),
        ("Células planejadas", "—", s.get("prevoo", {}).get("celulas")),
        ("Linhas capturadas", "—", s.get("capturar", {}).get("linhas")),
        ("Release da remessa", "—", s.get("preparar_remessa", {}).get("release_id")),
        ("Release integrado (validated)", "—", s.get("integrar_catalogo", {}).get("release_id")),
        ("QA", "—", s.get("qa", {}).get("veredito")),
    ]
    notas = [
        "Nada ativado; a candidata fica em 127.0.0.1:3020/8020 para o aceite do mantenedor.",
        "Detalhes: e7/relatorio.md (E7 e E8) e qa/relatorio.md (E9).",
        "Os contêineres de cada etapa foram removidos; a revisão 3020/8020 continua no ar.",
        "O registro no catálogo vivo usa o mesmo usuário da integração 024d: o catálogo foi "
        "restaurado sem dono e o odb_pipeline não tem escrita nele.",
    ]
    print(gerar(args.pasta, estado, Veredito.PRONTA, numeros, notas))


if __name__ == "__main__":
    main()
