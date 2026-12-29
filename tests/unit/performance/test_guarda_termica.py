"""Verifica a política térmica sem consultar um servidor."""

import importlib.util
import threading
from pathlib import Path
from urllib.error import URLError

import pytest

CAMINHO = Path(__file__).resolve().parents[2] / "performance" / "estresse" / "guarda_termica.py"
spec = importlib.util.spec_from_file_location("guarda_termica", CAMINHO)
assert spec is not None
assert spec.loader is not None
guarda = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guarda)


@pytest.mark.parametrize(
    ("temp", "idade", "motivo"),
    [
        (97.9, 45, None),
        (98, 1, "limite-termico"),
        (99, 1, "limite-termico"),
        (float("nan"), 1, guarda.TELEMETRIA_INVALIDA),
        (60, float("inf"), guarda.TELEMETRIA_INVALIDA),
        (60, 46, guarda.TELEMETRIA_INVALIDA),
        (60, -0.5, guarda.TELEMETRIA_INVALIDA),
    ],
)
def test_decidir(temp, idade, motivo):
    assert guarda.decidir(temp, idade, guarda.ler_limite()) == motivo


def test_pode_comecar():
    assert guarda.pode_comecar(64.9, 0, 98)
    assert not guarda.pode_comecar(65, 0, 98)
    assert not guarda.pode_comecar(60, 46, 98)


def test_prometheus_indisponivel(monkeypatch):
    def fora_do_ar(_url, *, timeout):
        assert timeout == 8
        raise URLError("conexão recusada")

    monkeypatch.setattr(guarda, "urlopen", fora_do_ar)
    amostra = guarda.ler_prometheus("http://192.0.2.1:9091")
    assert guarda.decidir(*amostra, 98) == guarda.TELEMETRIA_INVALIDA


def test_vigia_interrompe_uma_vez(monkeypatch):
    amostras = iter([(97.9, 1), (98, 2)])
    monkeypatch.setattr(guarda, "ler_prometheus", lambda _url: next(amostras))
    motivos = []
    sinal = threading.Event()

    def parar(motivo):
        motivos.append(motivo)
        sinal.set()

    with guarda.vigiar(parar, intervalo=0.01, prazo_s=1, limite=98) as vigia:
        assert sinal.wait(1)
        assert vigia.pico == 98
    assert motivos == ["limite-termico"]


def test_vigia_prazo_independente_da_consulta(monkeypatch):
    consulta = threading.Event()
    expirou = threading.Event()
    monkeypatch.setattr(guarda, "ler_prometheus", lambda _url: consulta.wait(1) and (60, 0))
    with guarda.vigiar(lambda _motivo: expirou.set(), prazo_s=0.03, limite=98) as vigia:
        try:
            assert expirou.wait(1)
            assert vigia.motivo == "prazo-maximo"
        finally:
            consulta.set()


def test_vigia_encerra_sem_sinal(monkeypatch):
    consulta = threading.Event()
    expirou = threading.Event()
    monkeypatch.setattr(guarda, "PRAZO_SEM_SINAL", 0.02)

    def leitura_bloqueada(_url):
        consulta.wait(1)
        return 60, 1

    monkeypatch.setattr(guarda, "ler_prometheus", leitura_bloqueada)
    with guarda.vigiar(lambda _motivo: expirou.set(), prazo_s=1, limite=98) as vigia:
        try:
            assert expirou.wait(1)
            assert vigia.motivo == "sem-sinal"
        finally:
            consulta.set()


def test_container_morto_e_removido_no_corte(monkeypatch, tmp_path):
    comandos = []
    estourou = threading.Event()

    def run(comando, **_kwargs):
        comandos.append(comando)
        if comando[1] == "create":
            Path(comando[comando.index("--cidfile") + 1]).write_text("container-proprio")
        if comando[1] == "kill":
            estourou.set()
        return guarda.subprocess.CompletedProcess(comando, 0, "", "")

    class Container:
        def __init__(self, comando, **_kwargs):
            comandos.append(comando)
            self.returncode = None

        def poll(self):
            if estourou.is_set():
                self.returncode = 130
            return self.returncode

        def wait(self, timeout=None):
            return self.poll()

    leituras = iter([(60, 1), (98, 1)])
    monkeypatch.setattr(guarda, "ler_prometheus", lambda *_args: next(leituras))
    monkeypatch.setattr(guarda.subprocess, "run", run)
    monkeypatch.setattr(guarda.subprocess, "Popen", Container)
    with (tmp_path / "log").open("w") as log:
        resultado = guarda.executar_container(
            ["docker", "create", "--rm", "imagem"],
            log,
            threading.Event(),
            inicial=60,
            limite=98,
            prazo_s=1,
        )
    assert resultado["motivo_parada"] == "limite-termico"
    assert resultado["temperatura_max_c"] == 98
    # SIGINT primeiro, para o k6 gravar o resumo; o contêiner saiu, então não há KILL.
    assert comandos[-2:] == [
        ["docker", "kill", "--signal", "INT", "container-proprio"],
        ["docker", "rm", "-f", "container-proprio"],
    ]


def test_esperar_resfriamento_aguarda_ate_poder_comecar(monkeypatch):
    leituras = iter([(86.0, 1.0), (70.0, 1.0), (60.0, 1.0)])
    monkeypatch.setattr(guarda, "ler_prometheus", lambda url=guarda.PROMETHEUS: next(leituras))
    monkeypatch.setattr(guarda, "INTERVALO", 0)
    assert guarda.esperar_resfriamento(98.0, threading.Event(), 5) == (60.0, 1.0)


def test_esperar_resfriamento_desiste_no_prazo(monkeypatch):
    monkeypatch.setattr(guarda, "ler_prometheus", lambda url=guarda.PROMETHEUS: (86.0, 1.0))
    monkeypatch.setattr(guarda, "INTERVALO", 0)
    assert guarda.esperar_resfriamento(98.0, threading.Event(), 0) == (86.0, 1.0)


@pytest.mark.parametrize(
    ("persistente", "pico", "esperada"),
    [
        (97.0, 99.0, 97.0),  # pico de um núcleo abaixo de 100 °C não corta
        (98.0, 99.0, 98.0),  # pacote ~10 s no limite corta
        (90.0, 100.0, 100.0),  # qualquer sensor a 100 °C corta na hora
    ],
)
def test_efetiva(persistente, pico, esperada):
    assert guarda.efetiva(persistente, pico) == esperada


def test_ler_prometheus_combina_consultas(monkeypatch):
    valores = {guarda.TEMPERATURA: 97.0, guarda.PICO: 99.0, guarda.IDADE_CPU: 4.0}
    monkeypatch.setattr(guarda, "consultar", lambda _url, expressao: valores[expressao])
    assert guarda.ler_prometheus() == (97.0, 4.0)
    assert guarda.decidir(*guarda.ler_prometheus(), 98) is None
    valores[guarda.PICO] = 100.0
    assert guarda.decidir(*guarda.ler_prometheus(), 98) == "limite-termico"
