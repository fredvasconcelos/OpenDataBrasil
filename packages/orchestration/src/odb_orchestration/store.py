"""Estado de uma execução, espelhado em JSON na pasta da execução (ADR-0061, item 5).

O arquivo é a fonte de leitura humana e de restauração. Com ``espelho``, cada gravação
se repete em ``operations.orchestration_*`` (``estado_pg``). A abertura do espelho é
estrita: sem banco, a execução não começa. Uma falha do banco no meio da execução não a
derruba: fica em ``estado_pg`` e no relatório, o espelho para, e
``odb orquestrar sincronizar`` o refaz a partir da pasta. Gravações em arquivo são
atômicas (arquivo temporário + ``replace``).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from odb_orchestration.model import CheckResult, ErroRegistro, InfraestruturaError, agora

if TYPE_CHECKING:
    from odb_orchestration.estado_pg import EstadoPostgres


class EstadoExecucao:
    """Lê e grava ``estado.json`` e ``erros.jsonl`` de uma execução."""

    def __init__(
        self,
        pasta: Path,
        execucao: str,
        perfil: str,
        *,
        espelho: EstadoPostgres | None = None,
    ) -> None:
        """Abre o estado existente ou cria um novo; ``espelho`` só vale após ``abrir_espelho``."""
        self.pasta = pasta
        self._espelho = espelho
        self._espelho_aberto = False
        self.caminho = pasta / "estado.json"
        self.erros = pasta / "erros.jsonl"
        pasta.mkdir(parents=True, exist_ok=True)
        if self.caminho.exists():
            self.dados: dict[str, Any] = json.loads(self.caminho.read_text(encoding="utf-8"))
            if self.dados["execucao"] != execucao or self.dados["perfil"] != perfil:
                msg = f"{self.caminho} pertence a outra execução; use uma pasta nova"
                raise ValueError(msg)
        else:
            self.dados = {
                "execucao": execucao,
                "perfil": perfil,
                "iniciado_em": agora(),
                "estado": "executando",
                "etapas": {},
                "checagens": [],
            }
            self.salvar()

    def salvar(self) -> None:
        """Grava o estado atomicamente."""
        temporario = self.caminho.with_suffix(".json.tmp")
        temporario.write_text(
            json.dumps(self.dados, ensure_ascii=False, indent=2, default=str) + "\n",
            encoding="utf-8",
        )
        temporario.replace(self.caminho)
        if self._espelho_aberto:
            self._no_espelho(lambda e: e.sincronizar(self.dados, self.pasta))

    def abrir_espelho(self) -> None:
        """Sincroniza a pasta inteira com o PG; sem banco, a execução não começa."""
        if self._espelho is None:
            return
        try:
            self._espelho.sincronizar_pasta(self.pasta)
        except Exception as exc:
            msg = f"estado no PostgreSQL indisponível: {type(exc).__name__}: {exc}"
            raise InfraestruturaError(msg) from exc
        self.dados["estado_pg"] = {"sincronizado": True}
        self._espelho_aberto = True

    def _no_espelho(self, acao: Callable[[EstadoPostgres], None]) -> None:
        """Repete a gravação no PG; a primeira falha desliga o espelho e fica registrada."""
        if self._espelho is None:
            return
        try:
            acao(self._espelho)
        except Exception as exc:  # o banco não derruba a execução; o arquivo segue completo
            self._espelho_aberto = False
            self.dados["estado_pg"] = {
                "sincronizado": False,
                "falhou_em": agora(),
                "erro": f"{type(exc).__name__}: {exc}"[:2000],
            }
            self.salvar()

    def etapa(self, etapa_id: str) -> dict[str, Any]:
        """Registro da etapa (vazio se nunca executada)."""
        registro: dict[str, Any] = self.dados["etapas"].setdefault(etapa_id, {})
        return registro

    def registrar_checagem(self, resultado: CheckResult) -> None:
        """Acrescenta uma checagem; uma reexecução da etapa substitui as anteriores dela."""
        self.dados["checagens"].append(resultado.to_json())
        self.salvar()

    def limpar_checagens(self, etapa_id: str) -> None:
        """Remove as checagens e os pedidos de decisão de uma etapa antes de reexecutá-la."""
        self.dados["checagens"] = [c for c in self.dados["checagens"] if c["etapa"] != etapa_id]
        self.dados.setdefault("decisoes", {}).pop(etapa_id, None)

    def pedir_decisao(self, etapa_id: str, pedido: dict[str, Any]) -> None:
        """Item da fila de decisões que não interrompe a execução (ex.: % separado)."""
        self.dados.setdefault("decisoes", {}).setdefault(etapa_id, []).append(pedido)

    def registrar_erro(self, erro: ErroRegistro) -> None:
        """Acrescenta uma linha a ``erros.jsonl`` (nunca reescreve as anteriores)."""
        linha = erro.to_json()
        with self.erros.open("a", encoding="utf-8") as arquivo:
            arquivo.write(json.dumps(linha, ensure_ascii=False) + "\n")
        if self._espelho_aberto:
            seq = sum(1 for t in self.erros.read_text(encoding="utf-8").splitlines() if t.strip())
            self._no_espelho(lambda e: e.acrescentar_erros(self.dados["execucao"], [(seq, linha)]))

    def checagens(self) -> list[dict[str, Any]]:
        """Checagens registradas."""
        resultado: list[dict[str, Any]] = self.dados["checagens"]
        return resultado
