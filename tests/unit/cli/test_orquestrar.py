"""``odb orquestrar``: leitura da pasta de uma execução (ADR-0061)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from typer.testing import CliRunner

from odb_cli.main import app
from odb_orchestration.checks import AvisosConhecidos, afirmar
from odb_orchestration.model import Veredito
from odb_orchestration.report import gerar
from odb_orchestration.runner import Contexto, Etapa, Orquestrador

runner = CliRunner()


def _executar(tmp_path: Path, *, passa: bool) -> Path:
    pasta = tmp_path / "exec"

    def etapa(ctx: Contexto) -> dict[str, Any]:
        ctx.checar(afirmar("teste.condicao", passa, "condição do teste"))
        return {}

    orq = Orquestrador(
        pasta, "exec-1", "teste", {}, avisos=AvisosConhecidos({}), trava=tmp_path / "t.lock"
    )
    estado = orq.executar([Etapa("unica", "etapa de teste", etapa)])
    gerar(pasta, estado, Veredito.REPRODUZIDA, [], [])
    return pasta


def test_status_aprovado_sai_com_zero(tmp_path: Path) -> None:
    pasta = _executar(tmp_path, passa=True)
    r = runner.invoke(app, ["orquestrar", "status", str(pasta)])
    assert r.exit_code == 0, r.output
    assert r.output.startswith(str(Veredito.REPRODUZIDA))
    assert "1 pass, 0 warn, 0 fail; erros pendentes: 0" in r.output


def test_status_e_erros_reprovados_saem_com_um(tmp_path: Path) -> None:
    pasta = _executar(tmp_path, passa=False)
    r = runner.invoke(app, ["orquestrar", "status", str(pasta)])
    assert r.exit_code == 1
    assert "FALHOU NA ETAPA unica" in r.output
    e = runner.invoke(app, ["orquestrar", "erros", str(pasta)])
    assert e.exit_code == 1
    assert "pendente\tunica\tdado\tinvestigar\tteste.condicao" in e.output


def test_pasta_sem_estado_e_recusada(tmp_path: Path) -> None:
    r = runner.invoke(app, ["orquestrar", "status", str(tmp_path)])
    assert r.exit_code == 2


def test_erros_sem_registro(tmp_path: Path) -> None:
    pasta = _executar(tmp_path, passa=True)
    r = runner.invoke(app, ["orquestrar", "erros", str(pasta)])
    assert r.exit_code == 0
    assert "nenhum erro registrado" in r.output


def test_erro_resolvido_na_retomada_nao_reprova(tmp_path: Path) -> None:
    pasta = tmp_path / "exec"
    tentativas = {"n": 0}

    def etapa(ctx: Contexto) -> dict[str, Any]:
        tentativas["n"] += 1
        if tentativas["n"] == 1:
            raise RuntimeError("falha passageira")
        return {}

    def orquestrar() -> None:
        orq = Orquestrador(
            pasta, "exec-1", "teste", {}, avisos=AvisosConhecidos({}), trava=tmp_path / "t.lock"
        )
        gerar(
            pasta,
            orq.executar([Etapa("unica", "etapa de teste", etapa)]),
            Veredito.REPRODUZIDA,
            [],
            [],
        )

    orquestrar()
    assert runner.invoke(app, ["orquestrar", "status", str(pasta)]).exit_code == 1
    assert json.loads((pasta / "estado.json").read_text(encoding="utf-8"))["parou_em"] == "unica"
    orquestrar()
    assert json.loads((pasta / "estado.json").read_text(encoding="utf-8"))["parou_em"] is None
    r = runner.invoke(app, ["orquestrar", "status", str(pasta)])
    assert r.exit_code == 0, r.output
    assert "erros pendentes: 0 (resolvidos na retomada: 1)" in r.output
    e = runner.invoke(app, ["orquestrar", "erros", str(pasta)])
    assert e.exit_code == 0
    assert e.output.startswith("resolvido\tunica")
    relatorio = (pasta / "relatorio.md").read_text(encoding="utf-8")
    assert "Erros pendentes: **0** (resolvidos na retomada: 1)" in relatorio
    assert "## Erros resolvidos na retomada" in relatorio
    assert len((pasta / "erros.jsonl").read_text(encoding="utf-8").splitlines()) == 1


class _PgFalso:
    def __init__(self, *, falha: bool = False, perde_erro: bool = False) -> None:
        self.falha = falha
        self.perde_erro = perde_erro

    def sincronizar_pasta(self, pasta: Path) -> dict[str, Any]:
        if self.falha:
            msg = "permission denied for schema operations\nDETALHE longo"
            raise RuntimeError(msg)
        return {"execucao": "exec-1", "etapas": 1, "checagens": 1, "erros": 1}

    def resumo(self, execucao: str) -> dict[str, Any]:
        erros = 0 if self.perde_erro else 1
        return {"estado": "concluida", "etapas": 1, "checagens": 1, "falhas": 1, "erros": erros}


def test_sincronizar_confere_o_banco_com_a_pasta(tmp_path: Path, monkeypatch: Any) -> None:
    from odb_orchestration import estado_pg  # noqa: PLC0415 - o alvo do monkeypatch

    pasta = _executar(tmp_path, passa=False)
    for falso, codigo, trecho in [
        (_PgFalso(), 0, "1 etapas, 1 checagens (1 fail), 1 erros"),
        (_PgFalso(perde_erro=True), 1, "o banco não confere com a pasta"),
        (_PgFalso(falha=True), 1, "falha ao gravar no PostgreSQL: RuntimeError: permission"),
    ]:
        monkeypatch.setattr(
            estado_pg.EstadoPostgres, "do_ambiente", classmethod(lambda _c, f=falso: f)
        )
        resultado = runner.invoke(app, ["orquestrar", "sincronizar", str(pasta)])
        assert resultado.exit_code == codigo, resultado.output
        assert trecho in resultado.output
        assert "DETALHE" not in resultado.output
