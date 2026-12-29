#!/usr/bin/env python3
"""Exercita a RAM com stress-ng e compara a leitura em cache com o manifesto."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import IO, Any

import guarda_termica as termica

NOME = "odb-estresse-memoria"
ERRO_STRESS = re.compile(
    r"^(?:stress-ng:\s*)?(?:fail|error):|"
    r"\b(?:verification (?:failed|error)|verify (?:failed|error)|segmentation fault|"
    r"skipping stressor|no available memory)\b",
    re.IGNORECASE | re.MULTILINE,
)
LINHA_MANIFESTO = re.compile(r"(\\?)([0-9a-fA-F]{64}) [ *](.+)")
BLOCO = 1024 * 1024


def md5_errados(texto: str) -> set[str]:
    """Extrai os arquivos cujo terceiro caractere de dpkg -V acusa MD5 inválido."""
    return {linha[12:] for linha in texto.splitlines() if linha[2:3] == "5" and len(linha) > 12}


def verificar_dpkg(log: IO[str]) -> set[str]:
    """Verifica pacotes legíveis e registra as limitações de permissão."""
    processo = subprocess.run(
        ["dpkg", "-V"],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=600,
        start_new_session=True,
        env={**os.environ, "LC_ALL": "C"},
        check=False,
    )
    log.write(processo.stdout + processo.stderr)
    erros = processo.stderr.splitlines()
    outros = [linha for linha in erros if "Permission denied" not in linha]
    if outros or (processo.returncode and not erros):
        raise RuntimeError("dpkg -V falhou. Consulte log.txt")
    return md5_errados(processo.stdout)


def ler_manifesto(caminho: Path, raiz: Path) -> list[tuple[Path, str]]:
    """Lê o manifesto sha256sum e verifica que cada caminho está dentro da raiz."""
    entradas = []
    for numero, linha in enumerate(caminho.read_text(encoding="utf-8").split("\n"), 1):
        if not linha:
            continue
        match = LINHA_MANIFESTO.fullmatch(linha)
        if not match:
            raise ValueError(f"linha {numero} inválida no manifesto")
        escapes, esperado, nome = match.groups()
        if escapes:
            nome = re.sub(r"\\([nr\\])", lambda m: {"n": "\n", "r": "\r", "\\": "\\"}[m[1]], nome)
        relativo = Path(nome)
        if relativo.is_absolute() or not (raiz / relativo).resolve().is_relative_to(raiz):
            raise ValueError(f"caminho fora da raiz na linha {numero}")
        entradas.append((relativo, esperado.lower()))
    if not entradas:
        raise ValueError("manifesto vazio")
    return entradas


def calcular_sha256(arquivo: IO[bytes], interrompido: threading.Event) -> str:
    """Calcula o SHA-256 em blocos e permite interromper entre leituras."""
    digest = hashlib.sha256()
    while not interrompido.is_set():
        bloco = arquivo.read(BLOCO)
        if not bloco:
            return digest.hexdigest()
        digest.update(bloco)
    raise InterruptedError("verificação interrompida por sinal")


def hash_direto(arquivo: Path, interrompido: threading.Event) -> str:
    """Relê com O_DIRECT e distingue falha de leitura de SHA-256 diferente."""
    with subprocess.Popen(  # noqa: S603 - caminho verificado na raiz do manifesto
        ["dd", f"if={arquivo}", "iflag=direct", "bs=1M", "status=none"],  # noqa: S607
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as processo:
        try:
            assert processo.stdout is not None
            digest = calcular_sha256(processo.stdout, interrompido)
            codigo = processo.wait(timeout=15)
        except BaseException:
            processo.kill()
            raise
        if codigo:
            raise OSError("dd iflag=direct falhou")
    return digest


def verificar_integridade(
    entradas: list[tuple[Path, str]],
    raiz: Path,
    interrompido: threading.Event,
    fase: dict[str, Any],
) -> None:
    """Confere em cache e classifica divergências pelo resultado da releitura direta."""
    for caminho, esperado in entradas:
        arquivo = raiz / caminho
        try:
            with arquivo.open("rb") as fluxo:
                observado = calcular_sha256(fluxo, interrompido)
        except InterruptedError:
            raise
        except OSError as erro:
            fase["divergencias"].append(
                {"arquivo": str(caminho), "classe": "leitura-falhou", "erro": str(erro)}
            )
            continue
        fase["verificados"] += 1
        if observado == esperado:
            continue
        detalhe = {"arquivo": str(caminho), "esperado": esperado, "cache_sha256": observado}
        try:
            direto = hash_direto(arquivo, interrompido)
        except InterruptedError:
            raise
        except (OSError, subprocess.SubprocessError) as erro:
            detalhe.update(classe="direto-falhou", erro=str(erro))
        else:
            detalhe.update(classe="cache" if direto == esperado else "disco", direto_sha256=direto)
        fase["divergencias"].append(detalhe)


def comando_stress(args: argparse.Namespace) -> list[str]:
    """Monta o contêiner limitado e o comando de verificação de memória."""
    comando = [
        "docker",
        "create",
        "--rm",
        "--pull",
        "never",
        "--name",
        NOME,
        "--network",
        "none",
        "--memory",
        args.memoria,
        "--memory-swap",
        args.memoria,
        "--cpus",
        str(args.cpus),
        "--",
        args.imagem,
        "stress-ng",
        "--vm",
        str(args.vm),
        "--vm-bytes",
        args.vm_bytes,
        "--vm-method",
        "all",
        "--verify",
        "--timeout",
        args.timeout,
        "--metrics-brief",
    ]
    if args.cpu:
        comando.extend(["--cpu", str(args.cpu)])
    return comando


def preparar_imagem(imagem: str, log: IO[str]) -> None:
    """Constrói a imagem local quando a inspeção não a encontra."""
    existe = subprocess.run(  # noqa: S603 - nome da imagem após o delimitador de opções
        ["docker", "image", "inspect", "--", imagem],  # noqa: S607
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
        start_new_session=True,
        timeout=15,
    )
    if existe.returncode:
        pasta = Path(__file__).resolve().parent
        comando = [
            "docker",
            "build",
            "-t",
            imagem,
            "-f",
            str(pasta / "Dockerfile.stress-ng"),
            str(pasta),
        ]
        subprocess.run(  # noqa: S603 - argumentos Docker montados sem shell
            comando,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            start_new_session=True,
            timeout=600,
        )


def esperar_inicio(limite: float, interrompido: threading.Event) -> float:
    """Espera até cinco minutos pela condição térmica para iniciar."""
    fim = time.monotonic() + 300
    while not interrompido.is_set() and time.monotonic() < fim:
        temperatura, idade = termica.ler_prometheus()
        if (
            temperatura is not None
            and termica.pode_comecar(temperatura, idade, limite)
            and time.monotonic() < fim
            and not interrompido.is_set()
        ):
            return temperatura
        interrompido.wait(min(termica.INTERVALO, max(0, fim - time.monotonic())))
    raise RuntimeError("sinal" if interrompido.is_set() else "condicao-termica-inicial")


def salvar(saida: Path, resultado: dict[str, Any]) -> None:
    """Atualiza a evidência parcial sem substituir o JSON por um arquivo truncado."""
    temporario = saida / "resultado.json.tmp"
    temporario.write_text(json.dumps(resultado, ensure_ascii=False, indent=2) + "\n")
    temporario.replace(saida / "resultado.json")


def rodar(args: argparse.Namespace, interrompido: threading.Event) -> int:
    """Executa as fases, preservando a evidência em caso de falha ou sinal."""
    args.saida.mkdir(parents=True, exist_ok=True)
    resultado: dict[str, Any] = {"integridade": [], "ok": False}
    with (args.saida / "log.txt").open("w+", encoding="utf-8") as log:
        try:
            executar_fases(args, interrompido, resultado, log)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as erro:
            resultado["erro"] = "sinal" if interrompido.is_set() else str(erro)
            log.write(f"\nFalha: {resultado['erro']}\n")
        finally:
            if interrompido.is_set():
                resultado.update(ok=False, erro="sinal")
            salvar(args.saida, resultado)
    return 0 if resultado["ok"] else 1


def executar_fases(
    args: argparse.Namespace,
    interrompido: threading.Event,
    resultado: dict[str, Any],
    log: IO[str],
) -> None:
    """Registra as fases na ordem de execução, incluindo diferenças do dpkg."""
    raiz = args.raiz.resolve()
    entradas = ler_manifesto(args.manifesto, raiz)
    if args.amostra:
        entradas = random.Random(args.semente).sample(  # noqa: S311 - amostra reprodutível
            entradas, min(args.amostra, len(entradas))
        )
    entradas = entradas[: args.limite_arquivos]
    limite = termica.ler_limite(args.limite)
    log.write("Antes do estresse\n")
    antes = verificar_dpkg(log)
    livre = subprocess.run(
        ["free", "-b"],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
        start_new_session=True,
        timeout=15,
    ).stdout
    log.write(livre)
    resultado["antes"] = {"md5_errados": len(antes), "free_b": livre}
    salvar(args.saida, resultado)

    if interrompido.is_set():
        raise InterruptedError("sinal")
    preparar_imagem(args.imagem, log)
    inicial = esperar_inicio(limite, interrompido)
    log.write("\nSaída do stress-ng\n")
    log.flush()
    inicio_saida = log.tell()
    stress = termica.executar_container(
        comando_stress(args),
        log,
        interrompido,
        inicial=inicial,
        limite=limite,
        prazo_s=args.prazo,
    )
    log.seek(inicio_saida)
    stress["falha"] = (
        stress["codigo"] != 0
        or bool(stress["motivo_parada"])
        or bool(ERRO_STRESS.search(log.read()))
    )
    log.seek(0, 2)
    resultado["stress_ng"] = stress
    salvar(args.saida, resultado)
    if interrompido.is_set():
        raise InterruptedError("sinal")
    if stress["motivo_parada"]:
        return

    for rodada in range(1, args.repeticoes + 1):
        fase: dict[str, Any] = {"rodada": rodada, "verificados": 0, "divergencias": []}
        resultado["integridade"].append(fase)
        verificar_integridade(entradas, raiz, interrompido, fase)
        salvar(args.saida, resultado)

    log.write("\nDepois do estresse\n")
    depois = verificar_dpkg(log)
    novos = sorted(depois - antes)
    resultado["depois"] = {"md5_errados": len(depois), "md5_novos": novos}
    resultado["ok"] = (
        not interrompido.is_set()
        and not stress["falha"]
        and not novos
        and not any(fase["divergencias"] for fase in resultado["integridade"])
    )


def main() -> int:
    """Valida os argumentos locais e executa o ensaio sob captura de sinais."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--saida", required=True, type=Path)
    parser.add_argument("--manifesto", required=True, type=Path)
    parser.add_argument("--raiz", required=True, type=Path)
    parser.add_argument("--limite", default=termica.LIMITE_PADRAO, type=Path)
    parser.add_argument("--imagem", default="odb-stress-ng:local")
    parser.add_argument("--memoria", default="24g")
    parser.add_argument("--cpus", default=12, type=float)
    parser.add_argument("--vm", default=8, type=int)
    parser.add_argument("--vm-bytes", default="70%")
    parser.add_argument("--timeout", default="20m")
    parser.add_argument("--cpu", default=0, type=int)
    parser.add_argument("--limite-arquivos", type=int)
    parser.add_argument("--amostra", type=int, help="Quantidade de arquivos sorteados")
    parser.add_argument("--semente", default=0, type=int)
    parser.add_argument("--repeticoes", default=2, type=int)
    args = parser.parse_args()
    tempo = re.fullmatch(r"([1-9][0-9]*)([smhd]?)", args.timeout)
    if not tempo:
        parser.error("--timeout deve ser um inteiro positivo, com sufixo opcional s, m, h ou d")
    args.prazo = int(tempo[1]) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[tempo[2]] + 30
    if (
        args.vm < 1
        or not math.isfinite(args.cpus)
        or args.cpus <= 0
        or args.cpu < 0
        or args.repeticoes < 2
        or any(n is not None and n < 1 for n in (args.amostra, args.limite_arquivos))
    ):
        parser.error("use limites positivos, --cpu não negativo e pelo menos duas repetições")
    with termica.captar_sinais() as interrompido:
        return rodar(args, interrompido)


if __name__ == "__main__":
    raise SystemExit(main())
