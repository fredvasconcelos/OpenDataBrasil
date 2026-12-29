#!/usr/bin/env python3
"""Executa os perfis E2 na pilha de homologação e limpa a identidade de ensaio."""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

PASTA = Path(__file__).resolve().parent
# Nome do projeto do Compose da pilha de ensaio; o ambiente de operação define o seu.
PROJETO = os.environ.get("ODB_E2_PROJETO", "odb-e2")
PERFIS = ("conformidade", "escada", "bi")
IMAGEM = "grafana/k6@sha256:2dd4756ec6e14e62778916e1eb850108e4b499304c02df56760fa0bdb0fba0b8"
PREFIXO = re.compile(r"[a-z2-7]{8}")
TOKEN = re.compile(r"odb_([a-z2-7]{8})_[a-zA-Z0-9_-]{43}")
MOTIVO_LIMPEZA = "encerramento do ensaio E2"
UNIDADES_MIB = {"B": 1 / 1024**2, "KiB": 1 / 1024, "MiB": 1, "GiB": 1024, "TiB": 1024**2}

spec = importlib.util.spec_from_file_location(
    "guarda_termica", PASTA.parent / "estresse" / "guarda_termica.py"
)
if spec is None or spec.loader is None:
    raise RuntimeError("módulo da guarda térmica indisponível")
termica = importlib.util.module_from_spec(spec)
spec.loader.exec_module(termica)


def executar(comando: list[str], prazo: float = 30) -> str:
    """Captura a saída sem expor argumentos, stderr ou segredos nas exceções."""
    try:
        processo = subprocess.run(  # noqa: S603 - argumentos Docker montados sem shell
            comando,
            text=True,
            capture_output=True,
            timeout=prazo,
            check=False,
            start_new_session=True,
        )
    except (OSError, subprocess.SubprocessError) as erro:
        raise RuntimeError("comando Docker indisponível ou fora do prazo") from erro
    if processo.returncode:
        raise RuntimeError(f"comando Docker retornou código {processo.returncode}")
    return processo.stdout


def compose(pilha: Path) -> list[str]:
    """Usa os arquivos da pilha e o projeto fixado pelo ensaio."""
    return [
        "docker",
        "compose",
        "--project-name",
        PROJETO,
        "--project-directory",
        str(pilha),
        "--env-file",
        str(pilha / ".env"),
        "-f",
        str(pilha / "compose.yaml"),
    ]


def admin(pilha: Path, *argumentos: str) -> str:
    """Executa a CLI do serviço e descarta seu contêiner mesmo após timeout."""
    nome = f"{PROJETO}-cli-{uuid4().hex}"
    try:
        return executar(
            [
                *compose(pilha),
                "--profile",
                "cli",
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "--name",
                nome,
                "access-admin",
                *argumentos,
            ],
            prazo=90,
        )
    except RuntimeError:
        try:
            termica.remover_container(nome)
        except (OSError, RuntimeError, subprocess.SubprocessError) as erro:
            raise RuntimeError("falha ao limpar o contêiner access-admin") from erro
        raise


def escolher_plano(pilha: Path, pedido: str | None) -> str:
    """Valida o plano pedido ou escolhe a maior quota de requisições."""
    planos = json.loads(admin(pilha, "planos", "--json"))["planos"]
    if pedido is not None:
        if pedido not in planos:
            raise ValueError("plano solicitado indisponível na pilha")
        return pedido

    def quota(nome: str) -> tuple[int, int, int, int, str]:
        """Ordena por requisições por minuto e usa as demais quotas como desempate."""
        plano = planos[nome]
        return (
            plano["requests_per_minute"],
            plano["requests_per_day"],
            plano["rows_per_day"],
            plano["burst"],
            nome,
        )

    return max(planos, key=quota)


def limpar_conta(pilha: Path, email: str, prefixos: set[str]) -> list[str]:
    """Reconcilia emissões incompletas, tenta todas as revogações e suspende a conta."""
    erros = []
    try:
        emitidas = json.loads(admin(pilha, "chaves", "listar", email, "--json"))
        prefixos.update(
            item["prefix"]
            for item in emitidas
            if item["revoked_at"] is None and PREFIXO.fullmatch(item["prefix"])
        )
    except (RuntimeError, ValueError, TypeError, KeyError):
        erros.append("falha ao listar chaves da conta")
    for prefixo in sorted(prefixos):
        try:
            admin(pilha, "chaves", "revogar", prefixo, "--motivo", MOTIVO_LIMPEZA)
        except RuntimeError:
            erros.append(f"falha ao revogar prefixo {prefixo}")
    try:
        admin(pilha, "contas", "suspender", email, "--motivo", MOTIVO_LIMPEZA)
    except RuntimeError:
        erros.append("falha ao suspender a conta")
    return erros


def emitir_chaves(
    args: argparse.Namespace,
    email: str,
    arquivo: Path,
    prefixos: set[str],
    interrompido: threading.Event,
) -> None:
    """Escreve tokens emitidos somente no arquivo de permissão 0600."""
    fd = os.open(arquivo, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fluxo:
        for numero in range(1, args.chaves + 1):
            if interrompido.is_set():
                raise RuntimeError("sinal")
            token = admin(args.pilha, "chaves", "emitir", email, "--rotulo", f"E2 {numero}").strip()
            chave = TOKEN.fullmatch(token)
            if chave is None:
                raise RuntimeError("saída inesperada ao emitir chave")
            prefixos.add(chave[1])
            fluxo.write(token + "\n")


def estado_api(pilha: Path) -> dict[str, Any]:
    """Inspeciona a única réplica da API, incluindo sua identidade para detectar trocas."""
    ids = executar([*compose(pilha), "ps", "-q", "api-externa"]).split()
    if len(ids) != 1:
        raise RuntimeError("esperada uma réplica em execução de api-externa")
    (estado,) = json.loads(executar(["docker", "inspect", ids[0]]))
    return {
        "id": estado["Id"],
        "nome": estado["Name"].lstrip("/"),
        "oom_killed": estado["State"]["OOMKilled"],
        "reinicios": estado["RestartCount"],
        "redes": list(estado["NetworkSettings"]["Networks"]),
    }


def descobrir_rede(api: dict[str, Any]) -> str:
    """Localiza a rede lógica interna pelas labels Compose e verifica a API nela."""
    redes = executar(
        [
            "docker",
            "network",
            "ls",
            "--filter",
            f"label=com.docker.compose.project={PROJETO}",
            "--filter",
            "label=com.docker.compose.network=interna",
            "--format",
            "{{.Name}}",
        ]
    ).splitlines()
    if len(redes) != 1 or redes[0] not in api["redes"]:
        raise RuntimeError("rede lógica interna da pilha não encontrada na api-externa")
    if (
        executar(["docker", "network", "inspect", "--format", "{{.Internal}}", redes[0]]).strip()
        != "true"
    ):
        raise RuntimeError("a rede encontrada não é interna")
    return redes[0]


def comando_k6(
    args: argparse.Namespace,
    nome: str,
    rede: str,
    perfil: str,
    *,
    chaves: Path,
    resumo: Path,
) -> list[str]:
    """Isola os mounts e dá ao k6 acesso ao arquivo 0600 pelo UID/GID do executor."""
    return [
        "docker",
        "create",
        "--rm",
        "--pull",
        "never",
        "--name",
        nome,
        "--network",
        rede,
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "--mount",
        f"type=bind,src={PASTA / 'api-externa.js'},dst=/w/api-externa.js,readonly",
        "--mount",
        f"type=bind,src={chaves},dst=/s/chaves.txt,readonly",
        "--mount",
        f"type=bind,src={resumo},dst=/out",
        "--workdir",
        "/w",
        "--",
        args.imagem_k6,
        "run",
        "-e",
        "BASE=http://api-externa:8000",
        "-e",
        "CHAVES=/s/chaves.txt",
        "-e",
        f"PERFIL={perfil}",
        "-e",
        f"ALVOS={args.alvos}",
        "-e",
        f"PLATO={args.plato}",
        "-e",
        f"RAMPA={args.rampa}",
        "--summary-export=/out/resumo.json",
        "api-externa.js",
    ]


def resumir(dados: dict[str, Any]) -> dict[str, int | float | None]:
    """Extrai métricas do summary-export, inclusive o formato plano do k6."""
    metricas = dados.get("metrics", {})

    def valor(nome: str, campo: str, padrao: int | None = None) -> int | float | None:
        """Lê uma estatística numérica de uma métrica, se disponível."""
        metrica = metricas.get(nome, {})
        return metrica.get("values", metrica).get(campo, padrao)

    total = valor("http_reqs", "count", 0)
    erros = valor("erro_real", "count", 0)
    return {
        "p50_ms": valor("http_req_duration", "med"),
        "p95_ms": valor("http_req_duration", "p(95)"),
        "p99_ms": valor("http_req_duration", "p(99)"),
        "taxa_erros_reais": erros / total if erros is not None and total else None,
        "recusas_429": valor("recusa_429", "count", 0) if total else None,
        "recusas_503": valor("recusa_503_cara", "count", 0) if total else None,
        "recusas_503_ocupado": valor("recusa_503_ocupado", "count", 0) if total else None,
        "respostas_4xx_inesperadas": valor("resposta_4xx_inesperada", "count", 0)
        if total
        else None,
        "vazao_req_s": valor("http_reqs", "rate"),
    }


def stats() -> list[tuple[str, float, float]]:
    """Coleta CPU e memória dos contêineres em execução pertencentes às duas pilhas."""
    linhas = executar(
        ["docker", "ps", "--format", '{{.Names}}\t{{.Label "com.docker.compose.project"}}'],
        prazo=4,
    ).splitlines()
    nomes = [
        nome
        for nome, _, projeto in (linha.partition("\t") for linha in linhas)
        if projeto == PROJETO or nome.startswith("odb-vitrine-")
    ]
    if not nomes:
        return []
    saida = executar(["docker", "stats", "--no-stream", "--format", "{{json .}}", *nomes], prazo=4)
    amostras = []
    for linha in saida.splitlines():
        dados = json.loads(linha)
        memoria = dados["MemUsage"].split("/")[0].strip()
        match = re.fullmatch(r"([0-9.]+)([a-zA-Z]+)", memoria)
        if match and match[2] in UNIDADES_MIB:
            amostras.append(
                (
                    dados["Name"],
                    float(dados["CPUPerc"].rstrip("%")),
                    float(match[1]) * UNIDADES_MIB[match[2]],
                )
            )
    return amostras


@contextmanager
def amostrar(
    saida: Path,
    nome_api: str,
    temperatura: Callable[[], float | None],
) -> Iterator[dict[str, Any]]:
    """Registra CSV e picos em uma thread durante um perfil."""
    parar = threading.Event()
    picos: dict[str, Any] = {
        "pico_cpu_api_pct": None,
        "pico_mem_api_mib": None,
        "falhas_amostragem": 0,
    }

    def coletar() -> None:
        """Registra uma coleta a cada cinco segundos enquanto houver perfil."""
        instante = time.monotonic()
        with (saida / "amostras.csv").open("a", encoding="utf-8", newline="") as fluxo:
            csv_saida = csv.writer(fluxo)
            while not parar.is_set():
                ts = datetime.now(UTC).isoformat()
                temp_c = temperatura()
                try:
                    amostras = stats()
                except (RuntimeError, ValueError, KeyError):
                    amostras = []
                    picos["falhas_amostragem"] += 1
                for nome, cpu, memoria in amostras:
                    csv_saida.writerow((ts, nome, cpu, memoria, temp_c))
                    if nome == nome_api:
                        for chave, valor in (
                            ("pico_cpu_api_pct", cpu),
                            ("pico_mem_api_mib", memoria),
                        ):
                            picos[chave] = max(picos[chave] or 0, valor)
                fluxo.flush()
                instante += 5
                parar.wait(max(0, instante - time.monotonic()))

    thread = threading.Thread(target=coletar)
    thread.start()
    try:
        yield picos
    finally:
        parar.set()
        thread.join()


def duracao(valor: str) -> float:
    """Converte durações positivas em segundos para calcular o prazo térmico."""
    partes = re.findall(r"([0-9]+(?:\.[0-9]+)?)(ms|[hms])", valor)
    if not partes or "".join(n + unidade for n, unidade in partes) != valor:
        raise argparse.ArgumentTypeError("duração inválida, use h, m, s ou ms")
    total = sum(float(n) * {"h": 3600, "m": 60, "s": 1, "ms": 0.001}[u] for n, u in partes)
    if not 0 < total < float("inf"):
        raise argparse.ArgumentTypeError("duração deve ser positiva e finita")
    return total


def perfis_e2(
    args: argparse.Namespace,
    temporario: Path,
    chaves: Path,
    api: dict[str, Any],
    rede: str,
    *,
    resultado: dict[str, Any],
    interrompido: threading.Event,
) -> None:
    """Executa um perfil por vez e interrompe a sequência na primeira falha."""
    limite = termica.ler_limite(args.limite)
    tempos = {
        "conformidade": 180,
        "bi": 120,
        "escada": len(args.alvos.split(",")) * (duracao(args.rampa) + duracao(args.plato)) + 30,
    }
    for perfil in args.perfis:
        registro = {
            "perfil": perfil,
            **resumir({}),
            "codigo": None,
            "temperatura_max_c": None,
            "pico_cpu_api_pct": None,
            "pico_mem_api_mib": None,
            "motivo_parada": None,
        }
        resultado["perfis"].append(registro)
        if interrompido.is_set():
            registro["motivo_parada"] = "sinal"
            return
        inicial, idade = termica.esperar_resfriamento(limite, interrompido, 300)
        if inicial is None or not termica.pode_comecar(inicial, idade, limite):
            registro["temperatura_max_c"] = inicial
            registro["motivo_parada"] = (
                termica.decidir(inicial, idade, limite) or "temperatura-inicial"
            )
            return

        resumo = temporario / perfil
        resumo.mkdir(mode=0o700)
        nome = f"{PROJETO}-k6-{uuid4().hex}"
        comando = comando_k6(args, nome, rede, perfil, chaves=chaves, resumo=resumo)
        ultima: list[float | None] = [inicial]
        with amostrar(args.saida, api["nome"], lambda ultima=ultima: ultima[0]) as picos:
            try:
                with open(os.devnull, "w") as log:
                    registro.update(
                        termica.executar_container(
                            comando,
                            log,
                            interrompido,
                            inicial=inicial,
                            limite=limite,
                            prazo_s=tempos[perfil] + 120 + 30 + 15,
                            observar=lambda valor, ultima=ultima: ultima.__setitem__(0, valor),
                        )
                    )
            except (OSError, RuntimeError, subprocess.SubprocessError):
                registro.update(
                    motivo_parada="falha-no-docker" if not interrompido.is_set() else "sinal"
                )
        registro.update(picos)
        bruto = resumo / "resumo.json"
        if bruto.is_file():
            texto = TOKEN.sub(r"\1", bruto.read_text(encoding="utf-8"))
            registro.update(resumir(json.loads(texto)))
            (args.saida / f"resumo-{perfil}.json").write_text(texto, encoding="utf-8")
        if not registro["motivo_parada"]:
            if registro["codigo"] != 0:
                registro["motivo_parada"] = "k6-codigo-nao-zero"
            elif not bruto.is_file():
                registro["motivo_parada"] = "resumo-ausente"
        if registro["codigo"] != 0 or registro["motivo_parada"]:
            return


def rodar(args: argparse.Namespace, interrompido: threading.Event) -> int:
    """Prepara a identidade, mede a API e grava o resultado mesmo quando o k6 falha."""
    args.saida.mkdir(parents=True, exist_ok=True)
    (args.saida / "amostras.csv").write_text(
        "ts,servico,cpu_pct,mem_mib,temp_c\n", encoding="utf-8"
    )
    resultado: dict[str, Any] = {"perfis": [], "ok": False}
    prefixos: set[str] = set()
    email = f"ensaio-e2+{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}@example.invalid"
    criacao_tentada = False
    fase = "inspecionar api-externa"
    try:
        antes = estado_api(args.pilha)
        resultado["api_antes"] = antes
        fase = "descobrir a rede interna"
        rede = descobrir_rede(antes)
        fase = "selecionar o plano da conta"
        plano = escolher_plano(args.pilha, args.plano)
        resultado.update(plano=plano, rede=rede)
        if interrompido.is_set():
            raise RuntimeError("sinal")
        fase = "preparar a imagem do k6"
        try:
            executar(["docker", "image", "inspect", "--", args.imagem_k6])
        except RuntimeError:
            executar(["docker", "pull", "--", args.imagem_k6], prazo=180)
        if interrompido.is_set():
            raise RuntimeError("sinal")
        fase = "preparar a identidade do ensaio"
        with tempfile.TemporaryDirectory(prefix="odb-e2-") as pasta:
            temporario = Path(pasta)
            chaves = temporario / "chaves.txt"
            criacao_tentada = True
            admin(
                args.pilha,
                "contas",
                "criar",
                "--email",
                email,
                "--nome",
                "Ensaio E2",
                "--plano",
                plano,
            )
            emitir_chaves(args, email, chaves, prefixos, interrompido)
            fase = "executar os perfis e ler os resumos"
            perfis_e2(
                args,
                temporario,
                chaves,
                antes,
                rede,
                resultado=resultado,
                interrompido=interrompido,
            )
    except (RuntimeError, OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        # A saída bruta de ferramentas externas pode conter credenciais.
        resultado["erro"] = "sinal" if interrompido.is_set() else f"falha ao {fase}"
    finally:
        if criacao_tentada:
            resultado["erros_limpeza"] = limpar_conta(args.pilha, email, prefixos)
            resultado["prefixos"] = sorted(prefixos)
        if antes := resultado.get("api_antes"):
            registrar_estado_final(args, antes, resultado)
        if interrompido.is_set():
            resultado["erro"] = "sinal"
        resultado["ok"] = (
            not interrompido.is_set()
            and not resultado.get("erro")
            and not resultado.get("erros_limpeza")
            and resultado.get("api_estavel") is True
            and len(resultado["perfis"]) == len(args.perfis)
            and all(
                p.get("codigo") == 0
                and not p["motivo_parada"]
                and p["pico_cpu_api_pct"] is not None
                and p["pico_mem_api_mib"] is not None
                for p in resultado["perfis"]
            )
        )
        (args.saida / "resultado.json").write_text(
            json.dumps(resultado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return 0 if resultado["ok"] else 1


def registrar_estado_final(
    args: argparse.Namespace,
    antes: dict[str, Any],
    resultado: dict[str, Any],
) -> None:
    """Confere identidade, OOM e mudança da contagem de reinícios."""
    try:
        depois = estado_api(args.pilha)
        resultado["api_depois"] = depois
        resultado["api_estavel"] = (
            antes["id"] == depois["id"]
            and not antes["oom_killed"]
            and not depois["oom_killed"]
            and antes["reinicios"] == depois["reinicios"]
        )
    except (RuntimeError, ValueError, KeyError, TypeError):
        resultado["api_estavel"] = False
        resultado["erro_api_depois"] = "falha ao inspecionar api-externa após o ensaio"


def main() -> int:
    """Valida os parâmetros da pilha e inicia o executor."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilha", required=True, type=Path)
    parser.add_argument("--saida", required=True, type=Path)
    parser.add_argument("--perfis", default=",".join(PERFIS))
    parser.add_argument("--alvos", default="2,4,8,16,32")
    parser.add_argument("--plato", default="2m")
    parser.add_argument("--rampa", default="30s")
    parser.add_argument("--chaves", default=4, type=int)
    parser.add_argument("--plano")
    parser.add_argument("--imagem-k6", default=IMAGEM)
    parser.add_argument("--limite", default=termica.LIMITE_PADRAO, type=Path)
    args = parser.parse_args()
    args.pilha = args.pilha.resolve()
    args.perfis = args.perfis.split(",")
    if (
        not args.perfis
        or any(p not in PERFIS for p in args.perfis)
        or len(set(args.perfis)) != len(args.perfis)
    ):
        parser.error("--perfis deve conter perfis distintos: conformidade,escada,bi")
    if args.chaves < 1 or not re.fullmatch(r"[1-9][0-9]*(?:,[1-9][0-9]*)*", args.alvos):
        parser.error("--chaves e os valores de --alvos devem ser inteiros positivos")
    for valor in (args.rampa, args.plato):
        try:
            duracao(valor)
        except argparse.ArgumentTypeError as erro:
            parser.error(str(erro))
    if not all((args.pilha / nome).is_file() for nome in ("compose.yaml", ".env")):
        parser.error("--pilha deve conter compose.yaml e .env")
    with termica.captar_sinais() as interrompido:
        return rodar(args, interrompido)


if __name__ == "__main__":
    raise SystemExit(main())
