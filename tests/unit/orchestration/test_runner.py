from __future__ import annotations

import fcntl
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from odb_orchestration.checks import AvisosConhecidos, afirmar, comparar
from odb_orchestration.model import (
    FonteError,
    InfraestruturaError,
    Severidade,
    Veredito,
)
from odb_orchestration.report import gerar
from odb_orchestration.runner import Contexto, Etapa, Orquestrador


def _orq(tmp_path: Path, avisos: AvisosConhecidos | None = None) -> Orquestrador:
    return Orquestrador(
        tmp_path / "exec",
        "exec-1",
        "teste",
        {"p": 1},
        avisos=avisos or AvisosConhecidos({}),
        trava=tmp_path / "trava.lock",
    )


def _erros(tmp_path: Path) -> list[dict[str, Any]]:
    texto = (tmp_path / "exec" / "erros.jsonl").read_text(encoding="utf-8")
    return [json.loads(x) for x in texto.splitlines()]


def test_etapa_concluida_e_pulada_com_as_mesmas_entradas(tmp_path: Path) -> None:
    chamadas: list[int] = []

    def rodar(ctx: Contexto) -> dict[str, Any]:
        chamadas.append(1)
        ctx.checar(afirmar("t.ok", True, "ok"))
        return {"n": 1}

    etapas = [Etapa("a", "teste", rodar)]
    assert _orq(tmp_path).executar(etapas)["estado"] == "concluida"
    estado = _orq(tmp_path).executar(etapas)
    assert chamadas == [1]
    assert estado["etapas"]["a"]["estado"] == "pulada_mesmas_entradas"


def test_infraestrutura_repete_uma_vez_sem_rede(tmp_path: Path) -> None:
    tentativas: list[int] = []

    def rodar(_ctx: Contexto) -> dict[str, Any]:
        tentativas.append(1)
        if len(tentativas) == 1:
            raise InfraestruturaError("segfault simulado")
        return {}

    estado = _orq(tmp_path).executar([Etapa("a", "teste", rodar)])
    assert estado["estado"] == "concluida"
    assert len(tentativas) == 2
    assert [e["classe"] for e in _erros(tmp_path)] == ["infraestrutura"]


def test_infraestrutura_com_rede_nao_repete(tmp_path: Path) -> None:
    def rodar(_ctx: Contexto) -> dict[str, Any]:
        raise InfraestruturaError("queda")

    estado = _orq(tmp_path).executar([Etapa("a", "captura", rodar, usa_rede=True)])
    assert estado["parou_em"] == "a"
    assert estado["etapas"]["a"]["tentativas"] == 1


def test_fonte_nunca_repete_e_para_a_sequencia(tmp_path: Path) -> None:
    depois: list[int] = []

    def captura(_ctx: Contexto) -> dict[str, Any]:
        raise FonteError("HTTP 429", tabela="1234")

    def seguinte(_ctx: Contexto) -> dict[str, Any]:
        depois.append(1)
        return {}

    estado = _orq(tmp_path).executar(
        [Etapa("captura", "c", captura, usa_rede=True), Etapa("b", "b", seguinte)]
    )
    assert estado["parou_em"] == "captura"
    assert depois == []
    erro = _erros(tmp_path)[0]
    assert (erro["classe"], erro["acao"], erro["tabela"]) == ("fonte", "investigar", "1234")


def test_checagem_bloqueante_reprovada_interrompe(tmp_path: Path) -> None:
    def rodar(ctx: Contexto) -> dict[str, Any]:
        ctx.checar(comparar("t.linhas", 10, 9, "linhas"))
        return {}

    estado = _orq(tmp_path).executar([Etapa("a", "a", rodar), Etapa("b", "b", rodar)])
    assert estado["parou_em"] == "a"
    assert _erros(tmp_path)[0]["check_id"] == "t.linhas"


def test_aviso_desconhecido_bloqueia_e_conhecido_passa(tmp_path: Path) -> None:
    avisos = AvisosConhecidos({"t.d3": {"motivo": "pares D-3 diferentes", "desde": "2026-12-08"}})

    def rodar(ctx: Contexto) -> dict[str, Any]:
        ctx.checar(comparar("t.d3", 0, 10, "pares", severidade=Severidade.AVISO))
        ctx.checar(comparar("t.novo", 0, 1, "novo", severidade=Severidade.AVISO))
        return {}

    estado = _orq(tmp_path, avisos).executar([Etapa("a", "a", rodar)])
    por_id = {c["id"]: c for c in estado["checagens"]}
    assert por_id["t.d3"]["resultado"] == "warn"
    assert por_id["t.d3"]["aviso_conhecido"] == "t.d3"
    assert por_id["t.novo"]["resultado"] == "fail"
    assert estado["parou_em"] == "a"


def test_segundo_ator_e_recusado(tmp_path: Path) -> None:
    trava = tmp_path / "trava.lock"
    with trava.open("a") as arquivo:
        fcntl.flock(arquivo, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(InfraestruturaError, match="outra execução"):
            _orq(tmp_path).executar([])


def test_relatorio_tem_veredito_numeros_e_erros(tmp_path: Path) -> None:
    def rodar(ctx: Contexto) -> dict[str, Any]:
        ctx.checar(comparar("t.linhas", 525_949_234, 525_949_234, "linhas"))
        return {}

    orq = _orq(tmp_path)
    estado = orq.executar([Etapa("a", "a", rodar)])
    final = gerar(
        tmp_path / "exec",
        estado,
        Veredito.REPRODUZIDA,
        [("Observações", 525_949_234, 525_949_234)],
        ["nota"],
    )
    texto = (tmp_path / "exec" / "relatorio.md").read_text(encoding="utf-8")
    assert final == "REPRODUÇÃO CONFERIDA"
    assert texto.startswith("# REPRODUÇÃO CONFERIDA")
    assert "525.949.234" in texto
    assert "1 pass, 0 warn, 0 fail" in texto
    assert (tmp_path / "exec" / "erros.jsonl").exists()


def test_avisos_conhecidos_exigem_motivo_e_data(tmp_path: Path) -> None:
    arquivo = tmp_path / "avisos.toml"
    arquivo.write_text('[[aviso]]\nid = "x"\nmotivo = ""\ndesde = "2026-12-20"\n')
    with pytest.raises(ValueError, match="motivo"):
        AvisosConhecidos.carregar(arquivo)


def test_codigo_alterado_nao_reaproveita_etapa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib  # noqa: PLC0415 - módulo gerado só neste teste

    pasta = tmp_path / "mod"
    pasta.mkdir()
    fonte = pasta / "etapa_gerada.py"
    fonte.write_text("def rodar(ctx):\n    return {'v': 1}\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(pasta))
    # Sem .pyc: o arquivo regravado no mesmo segundo e com o mesmo tamanho seria relido do cache.
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    modulo = importlib.import_module("etapa_gerada")
    _orq(tmp_path).executar([Etapa("e", "gerada", modulo.rodar)])
    fonte.write_text("def rodar(ctx):\n    return {'v': 2}\n", encoding="utf-8")
    modulo = importlib.reload(modulo)
    estado = _orq(tmp_path).executar([Etapa("e", "gerada", modulo.rodar)])
    assert estado["etapas"]["e"]["estado"] == "concluida"
    assert estado["etapas"]["e"]["saidas"] == {"v": 2}


def test_auxiliar_alterado_refaz_so_a_etapa_que_o_usa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib  # noqa: PLC0415 - módulo gerado só neste teste

    pasta = tmp_path / "mod"
    pasta.mkdir()
    fonte = pasta / "etapas_geradas.py"
    corpo = (
        "def _aux():\n    return {AUX}\n\n"
        "def usa(ctx):\n    return {'v': _aux()}\n\n"
        "def nao_usa(ctx):\n    return {'w': 0}\n"
    )
    monkeypatch.syspath_prepend(str(pasta))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    fonte.write_text(corpo.replace("{AUX}", "1"), encoding="utf-8")
    modulo = importlib.import_module("etapas_geradas")

    def sequencia() -> list[Etapa]:
        return [Etapa("a", "não usa", modulo.nao_usa), Etapa("b", "usa", modulo.usa)]

    _orq(tmp_path).executar(sequencia())
    fonte.write_text(corpo.replace("{AUX}", "2"), encoding="utf-8")
    modulo = importlib.reload(modulo)
    estado = _orq(tmp_path).executar(sequencia())
    assert estado["etapas"]["a"]["estado"] == "pulada_mesmas_entradas"
    assert estado["etapas"]["b"]["saidas"] == {"v": 2}


def test_parametro_novo_nao_informado_nao_refaz_etapas(tmp_path: Path) -> None:
    chamadas: list[int] = []

    def etapa(_ctx: Contexto) -> dict[str, Any]:
        chamadas.append(1)
        return {}

    def orquestrar(parametros: dict[str, Any]) -> dict[str, Any]:
        orq = Orquestrador(
            tmp_path / "exec",
            "exec-1",
            "teste",
            parametros,
            avisos=AvisosConhecidos({}),
            trava=tmp_path / "trava.lock",
        )
        return orq.executar([Etapa("e", "etapa", etapa)])

    orquestrar({"p": 1})
    estado = orquestrar({"p": 1, "opcao_nova": None})
    assert estado["etapas"]["e"]["estado"] == "pulada_mesmas_entradas"
    assert len(chamadas) == 1
    orquestrar({"p": 1, "opcao_nova": "valor"})
    assert len(chamadas) == 2
