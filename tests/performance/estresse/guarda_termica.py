#!/usr/bin/env python3
"""Aplica a política térmica dos ensaios locais da Vitrine."""

from __future__ import annotations

import argparse
import json
import math
import signal
import subprocess
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from http.client import HTTPException
from pathlib import Path
from typing import IO
from urllib.parse import urlencode
from urllib.request import urlopen

LIMITE_PADRAO = Path(__file__).resolve().parents[1] / "k6" / "limite-termico.toml"
PROMETHEUS = "http://127.0.0.1:9091"
# Corte por persistência (decisão do mantenedor em 29/12/2026): o sensor do pacote, o mesmo que o
# Cooler Boost lê, precisa ficar no limite por cerca de 10 s. Com a coleta do node_exporter a cada
# 5 s, o mínimo de 15 s cobre três leituras seguidas. Um núcleo isolado não corta antes de
# CORTE_IMEDIATO_C.
TEMPERATURA = (
    'min(min_over_time(node_hwmon_temp_celsius{chip=~"platform_coretemp_.*",sensor="temp1"}[15s]))'
)
PICO = "max(max_over_time(node_hwmon_temp_celsius[15s]))"
CORTE_IMEDIATO_C = 100.0
IDADE_CPU = 'max(time()-timestamp(node_hwmon_temp_celsius{chip=~"platform_coretemp_.*"}))'
TELEMETRIA_INVALIDA = "telemetria-ausente-ou-invalida"
IDADE_MAXIMA = 45
TEMPERATURA_INICIAL = 65
INTERVALO = 3
PRAZO_SEM_SINAL = 180

type Amostra = tuple[float | None, float | None]


def ler_limite(caminho: Path = LIMITE_PADRAO) -> float:
    """Lê o limite versionado e rejeita políticas inválidas."""
    with caminho.open("rb") as arquivo:
        limite = tomllib.load(arquivo).get("stop_temperature_c")
    if type(limite) not in (int, float) or not math.isfinite(limite) or limite <= 0:
        raise ValueError("stop_temperature_c deve ser um número finito positivo")
    return float(limite)


def decidir(temperatura_max: float | None, idade_s: float | None, limite: float) -> str | None:
    """Indica o motivo de corte para uma amostra térmica."""
    if (
        temperatura_max is None
        or idade_s is None
        or not math.isfinite(temperatura_max)
        or not math.isfinite(idade_s)
        or not 0 <= idade_s <= IDADE_MAXIMA
    ):
        return TELEMETRIA_INVALIDA
    return "limite-termico" if temperatura_max >= limite else None


def pode_comecar(temperatura_max: float | None, idade_s: float | None, limite: float) -> bool:
    """Exige telemetria válida e temperatura estritamente abaixo de 65 °C."""
    return (
        decidir(temperatura_max, idade_s, limite) is None
        and temperatura_max is not None
        and temperatura_max < TEMPERATURA_INICIAL
    )


def consultar(url: str, expressao: str) -> float:
    """Consulta o valor escalar de uma agregação instantânea do Prometheus."""
    consulta = f"{url.rstrip('/')}/api/v1/query?" + urlencode({"query": expressao})
    with urlopen(consulta, timeout=8) as resposta:  # noqa: S310 - Prometheus local
        payload = json.load(resposta)
    if payload["status"] != "success":
        raise ValueError("consulta térmica malsucedida")
    (serie,) = payload["data"]["result"]
    valor = float(serie["value"][1])
    if not math.isfinite(valor):
        raise ValueError("amostra térmica não finita")
    return valor


def efetiva(persistente: float, pico: float) -> float:
    """Temperatura comparada ao limite: a persistente do pacote, ou o pico de qualquer sensor
    quando ele chega a CORTE_IMEDIATO_C."""
    return pico if pico >= CORTE_IMEDIATO_C else persistente


def ler_prometheus(url: str = PROMETHEUS) -> Amostra:
    """Retorna valores ausentes quando alguma consulta falha."""
    temperatura = None
    try:
        temperatura = efetiva(consultar(url, TEMPERATURA), consultar(url, PICO))
        return temperatura, consultar(url, IDADE_CPU)
    except (OSError, HTTPException, ValueError, TypeError, KeyError, IndexError, OverflowError):
        return temperatura, None


class Guarda:
    """Acompanha o último valor, o pico e o primeiro motivo de parada."""

    def __init__(self, parar: Callable[[str], None], inicial: float | None) -> None:
        self.parar = parar
        self.encerrada = threading.Event()
        self.tranca = threading.Lock()
        self.motivo: str | None = None
        self.temperatura = self.pico = inicial

    def interromper(self, motivo: str) -> None:
        """Publica uma única parada, inclusive na corrida com o prazo."""
        with self.tranca:
            if self.encerrada.is_set():
                return
            self.motivo = motivo
            self.encerrada.set()
        self.parar(motivo)


@contextmanager
def vigiar(
    parar: Callable[[str], None],
    intervalo: float = INTERVALO,
    prazo_s: float = 180,
    *,
    limite: float,
    url: str = PROMETHEUS,
    inicial: float | None = None,
    observar: Callable[[float | None], None] | None = None,
) -> Iterator[Guarda]:
    """Vigia em segundo plano, com prazo independente das consultas HTTP."""
    guarda = Guarda(parar, inicial)
    inicio = ultima_consulta = time.monotonic()

    def consultar_periodicamente() -> None:
        """Consulta em cadência fixa enquanto o ensaio estiver ativo."""
        nonlocal ultima_consulta
        instante = time.monotonic()
        while not guarda.encerrada.is_set():
            temperatura, idade = ler_prometheus(url)
            if guarda.encerrada.is_set():
                return
            ultima_consulta = time.monotonic()
            guarda.temperatura = temperatura
            if observar is not None:
                observar(temperatura)
            if temperatura is not None:
                guarda.pico = max(temperatura, guarda.pico or temperatura)
            if motivo := decidir(temperatura, idade, limite):
                guarda.interromper(motivo)
                return
            instante += intervalo
            guarda.encerrada.wait(max(0, instante - time.monotonic()))

    def vigiar_prazos() -> None:
        """Corta pelo prazo do ensaio ou pela perda prolongada do monitor."""
        fim = inicio + prazo_s
        while not guarda.encerrada.is_set():
            agora = time.monotonic()
            restante_sinal = ultima_consulta + PRAZO_SEM_SINAL - agora
            if agora >= fim:
                guarda.interromper("prazo-maximo")
            elif restante_sinal <= 0:
                guarda.interromper("sem-sinal")
            else:
                guarda.encerrada.wait(min(fim - agora, restante_sinal))

    thread = threading.Thread(target=consultar_periodicamente, daemon=True)
    prazo = threading.Thread(target=vigiar_prazos, daemon=True)
    prazo.start()
    thread.start()
    try:
        yield guarda
    finally:
        with guarda.tranca:
            guarda.encerrada.set()
        prazo.join()


@contextmanager
def captar_sinais() -> Iterator[threading.Event]:
    """Sinaliza a interrupção e deixa a rotina principal finalizar a limpeza."""
    interrompido = threading.Event()

    def receber(_numero: int, _quadro: object) -> None:
        """Anota o sinal sem interromper a criação de recursos ou a limpeza."""
        interrompido.set()

    anteriores = {sig: signal.signal(sig, receber) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield interrompido
    finally:
        for sig, anterior in anteriores.items():
            signal.signal(sig, anterior)


def executar_container(
    criacao: list[str],
    log: IO[str],
    interrompido: threading.Event,
    *,
    inicial: float,
    limite: float,
    prazo_s: float,
    observar: Callable[[float | None], None] | None = None,
    espera_inicio_s: float = 300,
) -> dict[str, int | float | str | None]:
    """Cria um contêiner inativo, vigia sua execução e limpa pelo ID que recebeu."""
    with tempfile.TemporaryDirectory(prefix="odb-container-") as pasta:
        cid = Path(pasta) / "cid"
        processo = None
        evidencia: dict[str, int | float | str | None] = {}
        try:
            subprocess.run(  # noqa: S603 - argumentos Docker montados sem shell
                [*criacao[:2], "--cidfile", str(cid), *criacao[2:]],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=30,
                start_new_session=True,
            )
            container = cid.read_text(encoding="ascii").strip()
            temperatura, idade = esperar_resfriamento(limite, interrompido, espera_inicio_s)
            if interrompido.is_set() or not pode_comecar(temperatura, idade, limite):
                motivo = (
                    "sinal"
                    if interrompido.is_set()
                    else decidir(temperatura, idade, limite) or "temperatura-inicial"
                )
                evidencia.update(codigo=None, temperatura_max_c=temperatura, motivo_parada=motivo)
                return evidencia

            alarme = threading.Event()
            with vigiar(
                lambda _motivo: alarme.set(),
                limite=limite,
                prazo_s=prazo_s,
                inicial=temperatura if temperatura is not None else inicial,
                observar=observar,
            ) as guarda:
                processo = subprocess.Popen(  # noqa: S603 - ID do próprio contêiner
                    ["docker", "start", "--attach", container],  # noqa: S607
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                while processo.poll() is None:
                    if alarme.wait(0.2) or interrompido.is_set():
                        matar_container(container, processo)
                        break
            evidencia.update(
                codigo=processo.returncode,
                temperatura_max_c=guarda.pico,
                motivo_parada=guarda.motivo or ("sinal" if interrompido.is_set() else None),
            )
            return evidencia
        finally:
            try:
                if cid.is_file():
                    remover_container(cid.read_text(encoding="ascii").strip())
            except (OSError, RuntimeError, subprocess.SubprocessError):
                if not evidencia:
                    raise
                evidencia["erro_limpeza"] = "falha ao remover contêiner do ensaio"
                if not evidencia["motivo_parada"]:
                    evidencia["motivo_parada"] = "falha-limpeza-container"
            finally:
                if processo is not None and processo.poll() is None:
                    processo.kill()
                    processo.wait()


def esperar_resfriamento(limite: float, interrompido: threading.Event, espera_s: float) -> Amostra:
    """Espera até `espera_s` pela condição de início; devolve a última amostra lida."""
    fim = time.monotonic() + espera_s
    temperatura, idade = None, None
    while not interrompido.is_set():
        temperatura, idade = ler_prometheus()
        if pode_comecar(temperatura, idade, limite) or time.monotonic() >= fim:
            break
        interrompido.wait(min(INTERVALO, max(0, fim - time.monotonic())))
    return temperatura, idade


def matar_container(container: str, processo: subprocess.Popen[bytes] | None = None) -> None:
    """Pede parada com SIGINT (o k6 grava o resumo) e força o kill após 15 s."""
    # A remoção forçada ainda será tentada no finally se os comandos excederem o prazo.
    for sinal in ("INT", "KILL"):
        with suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(  # noqa: S603 - ID do próprio contêiner
                ["docker", "kill", "--signal", sinal, container],  # noqa: S607
                capture_output=True,
                timeout=5,
                check=False,
                start_new_session=True,
            )
        if processo is None:
            continue
        with suppress(subprocess.TimeoutExpired):
            processo.wait(timeout=15)
            return


def remover_container(container: str) -> None:
    """Remove o contêiner próprio se o modo --rm ainda não o removeu."""
    resultado = subprocess.run(  # noqa: S603 - ID ou nome do contêiner próprio
        ["docker", "rm", "-f", container],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
        start_new_session=True,
    )
    if resultado.returncode and "No such container" not in resultado.stderr:
        raise RuntimeError("falha ao remover contêiner do ensaio")


def main() -> None:
    """Imprime a leitura atual, a decisão e a condição de início."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("acao", choices=["agora"])
    parser.add_argument("--limite", type=Path, default=LIMITE_PADRAO)
    args = parser.parse_args()
    limite = ler_limite(args.limite)
    temperatura, idade = ler_prometheus()
    print(
        json.dumps(
            {
                "temperatura_max_c": temperatura,
                "idade_s": idade,
                "decisao": decidir(temperatura, idade, limite),
                "pode_comecar": pode_comecar(temperatura, idade, limite),
            },
            ensure_ascii=False,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
