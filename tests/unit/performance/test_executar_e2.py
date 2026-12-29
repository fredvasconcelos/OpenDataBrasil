"""Testa comandos, evidência e limpeza da E2 sem executar Docker."""

import importlib.util
import json
import stat
import subprocess
import threading
from argparse import Namespace
from pathlib import Path

import pytest

CAMINHO = Path(__file__).resolve().parents[2] / "performance" / "k6" / "executar_e2.py"
spec = importlib.util.spec_from_file_location("executar_e2", CAMINHO)
assert spec is not None
assert spec.loader is not None
e2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e2)


def test_monta_docker_e_k6(tmp_path):
    args = Namespace(imagem_k6=e2.IMAGEM, alvos="2,4", plato="2m", rampa="30s")
    comando = e2.comando_k6(
        args, "ensaio", "rede-descoberta", "escada", chaves=tmp_path / "chaves", resumo=tmp_path
    )
    assert comando[:2] == ["docker", "create"]
    assert comando[comando.index("--network") + 1] == "rede-descoberta"
    assert f"type=bind,src={tmp_path / 'chaves'},dst=/s/chaves.txt,readonly" in comando
    assert "BASE=http://api-externa:8000" in comando
    assert "PERFIL=escada" in comando
    assert "ALVOS=2,4" in comando
    assert "--summary-export=/out/resumo.json" in comando
    assert comando[comando.index(e2.IMAGEM) + 1] == "run"


@pytest.mark.parametrize("aninhado", [False, True])
def test_summary_export(tmp_path, aninhado):
    metricas = {
        "http_req_duration": {"med": 5, "p(95)": 10, "p(99)": 30},
        "http_reqs": {"count": 100, "rate": 25},
        "erro_real": {"count": 2},
        "recusa_429": {"count": 3},
        "recusa_503_cara": {"count": 1},
    }
    if aninhado:
        metricas = {nome: {"values": valor} for nome, valor in metricas.items()}
    resumo = tmp_path / "resumo.json"
    resumo.write_text(json.dumps({"metrics": metricas}))
    assert e2.resumir(json.loads(resumo.read_text())) == {
        "p50_ms": 5,
        "p95_ms": 10,
        "p99_ms": 30,
        "taxa_erros_reais": 0.02,
        "recusas_429": 3,
        "recusas_503": 1,
        "recusas_503_ocupado": 0,
        "respostas_4xx_inesperadas": 0,
        "vazao_req_s": 25,
    }


class DockerFalso:
    """Simula os subcomandos usados pela E2, incluindo um k6 com saída 99."""

    rede = "rede-com-nome-personalizado"
    segredo = ("teste-" * 8)[:43]
    token = "odb_" + "abcdefgh" + "_" + segredo

    def __init__(self, falha_emissao):
        self.falha_emissao = falha_emissao
        self.chamadas = []
        self.arquivos = []

    def admin(self, pedido):
        self.chamadas.append(pedido)
        acao = pedido[:2]
        if acao == ["planos", "--json"]:
            dados = {
                "requests_per_minute": 30,
                "requests_per_day": 2000,
                "rows_per_day": 50000,
                "burst": 5,
            }
            return 0, json.dumps(
                {"planos": {"piloto": dados, "superior": {**dados, "requests_per_minute": 40}}}
            )
        if acao == ["chaves", "emitir"]:
            return (1, "") if self.falha_emissao else (0, self.token + "\n")
        if acao == ["chaves", "listar"]:
            return 0, json.dumps([{"prefix": "abcdefgh", "revoked_at": None}])
        return 0, ""

    def criar(self, comando):
        montagem = next(item for item in comando if "dst=/s/chaves.txt" in item)
        arquivo = Path(montagem.split(",")[1].removeprefix("src="))
        self.arquivos.append(arquivo)
        assert arquivo.read_text() == self.token + "\n"
        assert stat.S_IMODE(arquivo.stat().st_mode) == 0o600
        assert stat.S_IMODE(arquivo.parent.stat().st_mode) == 0o700
        Path(comando[comando.index("--cidfile") + 1]).write_text("k6-teste")

    def run(self, comando, **_kwargs):
        codigo, resposta = 0, ""
        if "access-admin" in comando:
            codigo, resposta = self.admin(comando[comando.index("access-admin") + 1 :])
        elif comando[-2:] == ["-q", "api-externa"]:
            resposta = "identificador\n"
        elif comando[:3] == ["docker", "network", "ls"]:
            resposta = self.rede + "\n"
        elif comando[:3] == ["docker", "network", "inspect"]:
            resposta = "true\n"
        elif comando[:2] == ["docker", "inspect"]:
            resposta = json.dumps(
                [
                    {
                        "Id": "identificador",
                        "Name": "/api-externa",
                        "State": {"OOMKilled": False},
                        "RestartCount": 0,
                        "NetworkSettings": {"Networks": {self.rede: {}}},
                    }
                ]
            )
        elif comando[:2] == ["docker", "create"]:
            self.criar(comando)
        else:
            assert tuple(comando[1:3]) in {("image", "inspect"), ("rm", "-f"), ("ps", "--format")}
        return subprocess.CompletedProcess(comando, codigo, resposta, "")


class K6Falhou:
    """Representa o contêiner iniciado que terminou com falha de limiar."""

    returncode = 99

    def __init__(self, comando, **_kwargs):
        assert comando == ["docker", "start", "--attach", "k6-teste"]

    def poll(self):
        return self.returncode


@pytest.mark.parametrize("falha_emissao", [False, True])
def test_finally_revoga_e_suspende(monkeypatch, tmp_path, falha_emissao):
    docker = DockerFalso(falha_emissao)
    monkeypatch.setattr(subprocess, "run", docker.run)
    monkeypatch.setattr(subprocess, "Popen", K6Falhou)
    monkeypatch.setattr(e2.termica, "ler_prometheus", lambda *_args: (60, 1))
    args = Namespace(
        pilha=tmp_path,
        saida=tmp_path / "saida",
        plano=None,
        chaves=1,
        perfis=["conformidade", "bi"],
        alvos="2,4",
        plato="2m",
        rampa="30s",
        imagem_k6=e2.IMAGEM,
        limite=e2.termica.LIMITE_PADRAO,
    )
    assert e2.rodar(args, threading.Event()) == 1
    assert [pedido[:2] for pedido in docker.chamadas[-3:]] == [
        ["chaves", "listar"],
        ["chaves", "revogar"],
        ["contas", "suspender"],
    ]
    assert docker.chamadas[-2][2] == "abcdefgh"
    criar = next(pedido for pedido in docker.chamadas if pedido[:2] == ["contas", "criar"])
    assert criar[-1] == "superior"
    assert criar[3].startswith("ensaio-e2+")
    assert criar[3].endswith("@example.invalid")
    texto = (args.saida / "resultado.json").read_text()
    assert docker.segredo not in texto
    resultado = json.loads(texto)
    assert resultado["prefixos"] == ["abcdefgh"]
    assert resultado["api_estavel"] is True
    assert len(resultado["perfis"]) == (0 if falha_emissao else 1)
    if not falha_emissao:
        assert resultado["perfis"][0]["codigo"] == 99
        assert resultado["perfis"][0]["motivo_parada"] == "k6-codigo-nao-zero"
        assert not docker.arquivos[0].exists()
