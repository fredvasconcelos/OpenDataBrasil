"""Estado do orquestrador em ``operations.orchestration_*`` (migração 0006)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from odb_orchestration.checks import AvisosConhecidos, afirmar
from odb_orchestration.estado_pg import EstadoPostgres
from odb_orchestration.model import InfraestruturaError
from odb_orchestration.runner import Contexto, Etapa, Orquestrador

pytestmark = pytest.mark.integration


def _aprova(ctx: Contexto) -> dict[str, Any]:
    ctx.checar(afirmar("t.ok", True, "passa"))
    return {"linhas": 3}


def _reprova(ctx: Contexto) -> dict[str, Any]:
    ctx.checar(afirmar("t.ruim", False, "reprova"))
    return {}


def _executar(engine: Engine, pasta: Path, etapas: list[Etapa]) -> dict[str, Any]:
    orq = Orquestrador(
        pasta,
        "exec-pg-1",
        "teste",
        {"rotulo": "x"},
        avisos=AvisosConhecidos({}),
        trava=pasta.parent / "trava",
        estado_pg=EstadoPostgres(engine),
    )
    return orq.executar(etapas)


def test_execucao_gravada_e_retomada(pipeline_engine: Engine, tmp_path: Path) -> None:
    pasta = tmp_path / "exec"
    estado = _executar(
        pipeline_engine, pasta, [Etapa("a", "aprova", _aprova), Etapa("b", "reprova", _reprova)]
    )
    assert estado["estado"] == "interrompida"
    pg = EstadoPostgres(pipeline_engine)
    assert pg.resumo("exec-pg-1") == {
        "estado": "interrompida",
        "etapas": 2,
        "checagens": 2,
        "falhas": 1,
        "erros": 1,
    }
    # Retomada com a etapa corrigida: as checagens dela são substituídas, o erro fica.
    estado = _executar(
        pipeline_engine, pasta, [Etapa("a", "aprova", _aprova), Etapa("b", "aprova", _aprova)]
    )
    assert estado["estado"] == "concluida"
    assert pg.resumo("exec-pg-1") == {
        "estado": "concluida",
        "etapas": 2,
        "checagens": 2,
        "falhas": 0,
        "erros": 1,
    }
    with pipeline_engine.connect() as conn:
        etapas = conn.execute(
            text(
                "SELECT step_id, status, outputs FROM operations.orchestration_step "
                "WHERE run_id = 'exec-pg-1' ORDER BY position"
            )
        ).all()
        parametros = conn.execute(
            text("SELECT parameters FROM operations.orchestration_run WHERE run_id = 'exec-pg-1'")
        ).scalar()
    assert [(e[0], e[1]) for e in etapas] == [("a", "pulada_mesmas_entradas"), ("b", "concluida")]
    assert etapas[0][2] == {"linhas": 3}
    assert parametros == {"rotulo": "x"}


def test_sincronizar_pasta_e_idempotente(engine: Engine, tmp_path: Path) -> None:
    pasta = tmp_path / "exec"
    _executar(engine, pasta, [Etapa("b", "reprova", _reprova)])
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM operations.orchestration_run"))
    pg = EstadoPostgres(engine)
    for _ in range(2):
        assert pg.sincronizar_pasta(pasta) == {
            "execucao": "exec-pg-1",
            "etapas": 1,
            "checagens": 1,
            "erros": 1,
        }
    assert pg.resumo("exec-pg-1")["erros"] == 1


def test_mesma_execucao_com_outro_perfil_e_recusada(engine: Engine, tmp_path: Path) -> None:
    pasta = tmp_path / "exec"
    _executar(engine, pasta, [Etapa("a", "aprova", _aprova)])
    dados = json.loads((pasta / "estado.json").read_text(encoding="utf-8"))
    with pytest.raises(InfraestruturaError, match="outro perfil"):
        EstadoPostgres(engine).sincronizar({**dados, "perfil": "outro"}, pasta)


def test_restricoes_do_estado(engine: Engine) -> None:
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO operations.orchestration_run (run_id, profile, status, folder, "
                "started_at) VALUES ('r', 'teste', 'concluida', '/x', now())"
            )
        )


def test_leitor_nao_le_o_estado(reader_engine: Engine) -> None:
    with (
        pytest.raises(ProgrammingError, match="permission denied"),
        reader_engine.connect() as conn,
    ):
        conn.execute(text("SELECT * FROM operations.orchestration_run"))
