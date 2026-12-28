"""Estado do orquestrador no PostgreSQL de operação (ADR-0061, item 5; migração 0006).

A pasta da execução guarda ``estado.json`` e ``erros.jsonl``, e cada gravação do estado
é repetida aqui numa só transação: a execução e as etapas por *upsert*, e as checagens
substituídas por inteiro, como no arquivo. Os erros só se acrescentam, numerados pela
linha de ``erros.jsonl``. Repetir a sincronização não muda nada, e por isso
``odb orquestrar sincronizar`` restaura o banco a partir da pasta.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text

from odb_orchestration.model import InfraestruturaError

_RUN = text(
    """
    INSERT INTO operations.orchestration_run
        (run_id, profile, status, stopped_at, folder, parameters, started_at, finished_at,
         synced_at)
    VALUES (:run_id, :profile, :status, :stopped_at, :folder, CAST(:parameters AS jsonb),
            CAST(:started_at AS timestamptz), CAST(:finished_at AS timestamptz), now())
    ON CONFLICT (run_id) DO UPDATE SET
        status = EXCLUDED.status, stopped_at = EXCLUDED.stopped_at,
        folder = EXCLUDED.folder, parameters = EXCLUDED.parameters,
        finished_at = EXCLUDED.finished_at, synced_at = now()
    WHERE operations.orchestration_run.profile = EXCLUDED.profile
    """
)
_STEP = text(
    """
    INSERT INTO operations.orchestration_step
        (run_id, step_id, position, status, description, fingerprint, uses_network, attempts,
         resources, outputs, error, started_at, finished_at)
    VALUES (:run_id, :step_id, :position, :status, :description, :fingerprint, :uses_network,
            :attempts, CAST(:resources AS jsonb), CAST(:outputs AS jsonb), :error,
            CAST(:started_at AS timestamptz), CAST(:finished_at AS timestamptz))
    ON CONFLICT (run_id, step_id) DO UPDATE SET
        position = EXCLUDED.position, status = EXCLUDED.status,
        description = EXCLUDED.description, fingerprint = EXCLUDED.fingerprint,
        uses_network = EXCLUDED.uses_network, attempts = EXCLUDED.attempts,
        resources = EXCLUDED.resources, outputs = EXCLUDED.outputs, error = EXCLUDED.error,
        started_at = EXCLUDED.started_at, finished_at = EXCLUDED.finished_at
    """
)
_CHECK = text(
    """
    INSERT INTO operations.orchestration_check
        (run_id, position, step_id, check_id, severity, result, expected, observed, message,
         evidence, known_warning)
    VALUES (:run_id, :position, :step_id, :check_id, :severity, :result,
            CAST(:expected AS jsonb), CAST(:observed AS jsonb), :message, :evidence,
            :known_warning)
    """
)
_ERROR = text(
    """
    INSERT INTO operations.orchestration_error
        (run_id, seq, step_id, error_class, action, message, table_id, check_id, evidence,
         occurred_at)
    VALUES (:run_id, :seq, :step_id, :error_class, :action, :message, :table_id, :check_id,
            :evidence, CAST(:occurred_at AS timestamptz))
    ON CONFLICT (run_id, seq) DO NOTHING
    """
)


def _j(valor: Any) -> str:
    return json.dumps(valor, ensure_ascii=False, default=str)


def _linhas_run(dados: dict[str, Any], pasta: Path) -> dict[str, Any]:
    return {
        "run_id": dados["execucao"],
        "profile": dados["perfil"],
        "status": dados["estado"],
        "stopped_at": dados.get("parou_em"),
        "folder": str(pasta),
        "parameters": _j(dados.get("parametros") or {}),
        "started_at": dados["iniciado_em"],
        "finished_at": dados.get("terminado_em") if dados["estado"] != "executando" else None,
    }


def _linhas_etapas(dados: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "run_id": dados["execucao"],
            "step_id": etapa,
            "position": posicao,
            "status": r.get("estado", "pendente"),
            "description": r.get("descricao"),
            "fingerprint": r.get("impressao"),
            "uses_network": bool(r.get("usa_rede", False)),
            "attempts": int(r.get("tentativas", 0)),
            "resources": _j(r.get("recursos") or {}),
            "outputs": _j(r.get("saidas") or {}),
            "error": r.get("erro"),
            "started_at": r.get("inicio"),
            "finished_at": r.get("fim"),
        }
        for posicao, (etapa, r) in enumerate(dados["etapas"].items())
    ]


def _linhas_checagens(dados: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "run_id": dados["execucao"],
            "position": posicao,
            "step_id": c.get("etapa"),
            "check_id": c["id"],
            "severity": c["severidade"],
            "result": c["resultado"],
            "expected": _j(c.get("esperado")),
            "observed": _j(c.get("obtido")),
            "message": c["mensagem"],
            "evidence": c.get("evidencia"),
            "known_warning": c.get("aviso_conhecido"),
        }
        for posicao, c in enumerate(dados["checagens"])
    ]


def linha_erro(execucao: str, seq: int, erro: dict[str, Any]) -> dict[str, Any]:
    """Parâmetros de uma linha de ``erros.jsonl`` para ``operations.orchestration_error``."""
    return {
        "run_id": execucao,
        "seq": seq,
        "step_id": erro["etapa"],
        "error_class": erro["classe"],
        "action": erro["acao"],
        "message": erro["mensagem"],
        "table_id": erro.get("tabela"),
        "check_id": erro.get("check_id"),
        "evidence": erro.get("evidencia"),
        "occurred_at": erro["instante"],
    }


class EstadoPostgres:
    """Grava o estado de uma execução em ``operations.orchestration_*``."""

    def __init__(self, engine: Engine) -> None:
        """Usa o engine do papel de pipeline (``odb_pipeline``)."""
        self.engine = engine

    @classmethod
    def do_ambiente(cls) -> EstadoPostgres:
        """Conexão pelas variáveis ``ODB_PG_*`` (como os demais comandos ``odb``)."""
        from odb_catalog import make_engine  # noqa: PLC0415 - só quando o espelho é pedido
        from odb_common.settings import load_settings  # noqa: PLC0415

        return cls(make_engine(load_settings(), pool_size=1))

    def sincronizar(self, dados: dict[str, Any], pasta: Path) -> None:
        """Execução, etapas e checagens numa só transação."""
        with self.engine.begin() as conn:
            resultado = conn.execute(_RUN, _linhas_run(dados, pasta))
            if resultado.rowcount != 1:
                msg = f"a execução {dados['execucao']} já existe no PG com outro perfil"
                raise InfraestruturaError(msg)
            etapas = _linhas_etapas(dados)
            if etapas:
                conn.execute(_STEP, etapas)
            conn.execute(
                text("DELETE FROM operations.orchestration_check WHERE run_id = :r"),
                {"r": dados["execucao"]},
            )
            checagens = _linhas_checagens(dados)
            if checagens:
                conn.execute(_CHECK, checagens)

    def acrescentar_erros(self, execucao: str, erros: list[tuple[int, dict[str, Any]]]) -> None:
        """Linhas de ``erros.jsonl`` (``seq`` = número da linha); repetidas são ignoradas."""
        if not erros:
            return
        with self.engine.begin() as conn:
            conn.execute(_ERROR, [linha_erro(execucao, seq, e) for seq, e in erros])

    def sincronizar_pasta(self, pasta: Path) -> dict[str, Any]:
        """Restaura o banco a partir da pasta (estado.json + erros.jsonl)."""
        dados = json.loads((pasta / "estado.json").read_text(encoding="utf-8"))
        self.sincronizar(dados, pasta)
        arquivo = pasta / "erros.jsonl"
        linhas = arquivo.read_text(encoding="utf-8").splitlines() if arquivo.exists() else []
        erros = [(i, json.loads(t)) for i, t in enumerate(linhas, start=1) if t.strip()]
        self.acrescentar_erros(dados["execucao"], erros)
        return {
            "execucao": dados["execucao"],
            "etapas": len(dados["etapas"]),
            "checagens": len(dados["checagens"]),
            "erros": len(erros),
        }

    def resumo(self, execucao: str) -> dict[str, Any]:
        """Contagens gravadas no banco para uma execução (para conferência)."""
        with self.engine.connect() as conn:
            linha = conn.execute(
                text(
                    """
                    SELECT r.status,
                        (SELECT count(*) FROM operations.orchestration_step s
                          WHERE s.run_id = r.run_id),
                        (SELECT count(*) FROM operations.orchestration_check c
                          WHERE c.run_id = r.run_id),
                        (SELECT count(*) FROM operations.orchestration_check c
                          WHERE c.run_id = r.run_id AND c.result = 'fail'),
                        (SELECT count(*) FROM operations.orchestration_error e
                          WHERE e.run_id = r.run_id)
                    FROM operations.orchestration_run r WHERE r.run_id = :r
                    """
                ),
                {"r": execucao},
            ).one_or_none()
        if linha is None:
            return {}
        estado, etapas, checagens, falhas, erros = linha
        return {
            "estado": estado,
            "etapas": etapas,
            "checagens": checagens,
            "falhas": falhas,
            "erros": erros,
        }
