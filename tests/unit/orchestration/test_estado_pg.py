"""Espelho do estado no PostgreSQL (ADR-0061, item 5), sem banco: um espelho falso."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from odb_orchestration import estado_pg
from odb_orchestration.checks import AvisosConhecidos, afirmar
from odb_orchestration.model import InfraestruturaError, Veredito
from odb_orchestration.report import gerar
from odb_orchestration.runner import Contexto, Etapa, Orquestrador


class Falso:
    """Registra o que seria gravado; ``falhar_em`` faz a n-ésima sincronização falhar."""

    def __init__(self, falhar_em: int | None = None, *, abrir: bool = True) -> None:
        self.sincronizacoes: list[dict[str, Any]] = []
        self.erros: list[tuple[int, dict[str, Any]]] = []
        self.falhar_em = falhar_em
        self.abrir = abrir

    def sincronizar_pasta(self, pasta: Path) -> dict[str, Any]:
        if not self.abrir:
            msg = "conexão recusada"
            raise OSError(msg)
        return {}

    def sincronizar(self, dados: dict[str, Any], pasta: Path) -> None:
        if self.falhar_em is not None and len(self.sincronizacoes) + 1 == self.falhar_em:
            msg = "o servidor caiu"
            raise OSError(msg)
        self.sincronizacoes.append(json.loads(json.dumps(dados, default=str)))

    def acrescentar_erros(self, execucao: str, erros: list[tuple[int, dict[str, Any]]]) -> None:
        self.erros += erros


def _aprova(ctx: Contexto) -> dict[str, Any]:
    ctx.checar(afirmar("t.ok", True, "passa"))
    return {"n": 1}


def _reprova(ctx: Contexto) -> dict[str, Any]:
    ctx.checar(afirmar("t.ruim", False, "reprova"))
    return {}


def _orq(tmp_path: Path, falso: Falso) -> Orquestrador:
    return Orquestrador(
        tmp_path / "exec",
        "exec-1",
        "teste",
        {"x": 1, "y": None},
        avisos=AvisosConhecidos({}),
        trava=tmp_path / "trava",
        estado_pg=falso,  # type: ignore[arg-type]
    )


def test_espelho_recebe_estado_checagens_e_erros(tmp_path: Path) -> None:
    falso = Falso()
    orq = _orq(tmp_path, falso)
    estado = orq.executar([Etapa("a", "aprova", _aprova), Etapa("b", "reprova", _reprova)])
    ultimo = falso.sincronizacoes[-1]
    assert ultimo == json.loads(json.dumps(estado, default=str))
    assert ultimo["estado"] == "interrompida"
    assert ultimo["parou_em"] == "b"
    assert ultimo["parametros"] == {"x": 1}
    assert ultimo["estado_pg"] == {"sincronizado": True}
    assert [c["id"] for c in ultimo["checagens"]] == ["t.ok", "t.ruim"]
    assert [(seq, e["check_id"]) for seq, e in falso.erros] == [(1, "t.ruim")]


def test_sem_banco_a_execucao_nao_comeca(tmp_path: Path) -> None:
    executou: list[str] = []

    def etapa(_ctx: Contexto) -> dict[str, Any]:
        executou.append("a")
        return {}

    orq = _orq(tmp_path, Falso(abrir=False))
    with pytest.raises(InfraestruturaError, match="PostgreSQL indisponível"):
        orq.executar([Etapa("a", "nada", etapa)])
    assert executou == []


def test_falha_no_meio_desliga_o_espelho_e_aparece_no_relatorio(tmp_path: Path) -> None:
    falso = Falso(falhar_em=4)
    orq = _orq(tmp_path, falso)
    estado = orq.executar([Etapa("a", "aprova", _aprova), Etapa("c", "aprova", _aprova)])
    assert estado["estado"] == "concluida"
    assert estado["estado_pg"]["sincronizado"] is False
    assert "o servidor caiu" in estado["estado_pg"]["erro"]
    assert len(falso.sincronizacoes) == 3  # depois da falha, nada mais vai para o banco
    gerar(tmp_path / "exec", estado, Veredito.PRONTA, [], [])
    texto = (tmp_path / "exec" / "relatorio.md").read_text(encoding="utf-8")
    assert "Estado no PostgreSQL desatualizado" in texto
    assert "odb orquestrar sincronizar" in texto


def test_linhas_do_banco_derivadas_do_estado(tmp_path: Path) -> None:
    dados = {
        "execucao": "exec-1",
        "perfil": "teste",
        "estado": "executando",
        "iniciado_em": "2026-12-20T10:00:00+00:00",
        "terminado_em": "2026-12-20T09:00:00+00:00",
        "etapas": {
            "a": {"estado": "concluida", "tentativas": 1, "saidas": {"n": 1}},
            "b": {"estado": "falhou", "erro": "dado: x"},
        },
        "checagens": [
            {
                "id": "t.ok",
                "severidade": "bloqueia",
                "resultado": "pass",
                "esperado": [1],
                "obtido": [1],
                "mensagem": "m",
                "etapa": "a",
            }
        ],
    }
    run = estado_pg._linhas_run(dados, tmp_path)
    assert run["finished_at"] is None  # em execução não tem fim (restrição da tabela)
    assert run["parameters"] == "{}"
    etapas = estado_pg._linhas_etapas(dados)
    assert [(e["step_id"], e["position"], e["status"]) for e in etapas] == [
        ("a", 0, "concluida"),
        ("b", 1, "falhou"),
    ]
    assert json.loads(etapas[0]["outputs"]) == {"n": 1}
    (checagem,) = estado_pg._linhas_checagens(dados)
    assert json.loads(checagem["expected"]) == [1]
    erro = estado_pg.linha_erro(
        "exec-1",
        3,
        {
            "etapa": "b",
            "classe": "dado",
            "acao": "investigar",
            "mensagem": "x",
            "instante": "2026-12-20T10:01:00+00:00",
        },
    )
    assert erro["seq"] == 3
    assert erro["table_id"] is None
