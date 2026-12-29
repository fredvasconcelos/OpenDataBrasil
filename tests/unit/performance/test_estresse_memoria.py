"""Testa o ensaio de memória com conteúdo e processos controlados."""

import hashlib
import importlib.util
import io
import threading
from argparse import Namespace
from pathlib import Path

import pytest

PASTA = Path(__file__).resolve().parents[2] / "performance" / "estresse"


@pytest.fixture
def estresse(monkeypatch):
    monkeypatch.syspath_prepend(str(PASTA))
    spec = importlib.util.spec_from_file_location("estresse_memoria", PASTA / "estresse_memoria.py")
    assert spec is not None
    assert spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_parser_dpkg(estresse):
    saida = (
        "??5??????   /usr/lib/alterado com espaço\n"
        "??5?????? c /etc/alterado.conf\n"
        "?????????   /usr/lib/regular\n"
        "missing     /root/secreto (Permission denied)\n"
    )
    assert estresse.md5_errados(saida) == {"/usr/lib/alterado com espaço", "/etc/alterado.conf"}


def test_manifesto_e_releitura_direta(estresse, tmp_path, monkeypatch):
    esperado = hashlib.sha256(b"original").hexdigest()
    manifesto = tmp_path / "manifesto"
    manifesto.write_text(f"{esperado}  normal\n{esperado} *cache com espaço\n{esperado}  disco\n")
    (tmp_path / "normal").write_bytes(b"original")
    (tmp_path / "cache com espaço").write_bytes(b"corrompido")
    (tmp_path / "disco").write_bytes(b"corrompido")
    chamadas = []

    class DdFalso:
        def __init__(self, comando, **_kwargs):
            chamadas.append(comando)
            conteudo = b"original" if comando[1].endswith("cache com espaço") else b"alterado"
            self.stdout = io.BytesIO(conteudo)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            self.stdout.close()

        def wait(self, *, timeout):
            assert timeout == 15
            return 0

    monkeypatch.setattr(estresse.subprocess, "Popen", DdFalso)
    entradas = estresse.ler_manifesto(manifesto, tmp_path)
    assert entradas[1] == (Path("cache com espaço"), esperado)
    fase = {"verificados": 0, "divergencias": []}
    estresse.verificar_integridade(entradas, tmp_path, threading.Event(), fase)
    assert fase["verificados"] == 3
    assert [item["classe"] for item in fase["divergencias"]] == ["cache", "disco"]
    assert len(chamadas) == 2
    assert chamadas[0][:4] == [
        "dd",
        f"if={tmp_path / 'cache com espaço'}",
        "iflag=direct",
        "bs=1M",
    ]


def test_manifesto_rejeita_saida_da_raiz(estresse, tmp_path):
    manifesto = tmp_path / "manifesto"
    manifesto.write_text(f"{'0' * 64}  ../outro\n")
    with pytest.raises(ValueError, match="fora da raiz"):
        estresse.ler_manifesto(manifesto, tmp_path)


def test_comando_stress(estresse):
    args = Namespace(
        memoria="20g",
        cpus=10,
        imagem="odb-stress-ng:local",
        vm=8,
        vm_bytes="70%",
        timeout="20m",
        cpu=2,
    )
    comando = estresse.comando_stress(args)
    assert comando[:2] == ["docker", "create"]
    assert "--rm" in comando
    assert comando[comando.index("--name") + 1] == "odb-estresse-memoria"
    assert comando[comando.index("--memory") + 1] == "20g"
    assert comando[comando.index("--cpus") + 1] == "10"
    assert comando[comando.index("stress-ng") :] == [
        "stress-ng",
        "--vm",
        "8",
        "--vm-bytes",
        "70%",
        "--vm-method",
        "all",
        "--verify",
        "--timeout",
        "20m",
        "--metrics-brief",
        "--cpu",
        "2",
    ]


@pytest.mark.parametrize(
    ("linha", "falha"),
    [
        ("stress-ng: info: [1] successful run completed", False),
        ("stress-ng: info: [1] passed: 8: vm (8), failed: 0", False),
        ("stress-ng: fail: [1] vm: bit errors detected", True),
        ("stress-ng: error: [1] vm: verify failed", True),
    ],
)
def test_saida_stress(estresse, linha, falha):
    assert bool(estresse.ERRO_STRESS.search(linha)) is falha
