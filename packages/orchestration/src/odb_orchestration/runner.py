"""Executor de etapas: impressão de entradas, pulo idempotente, retomada e reação por classe.

Regras (ADR-0061):
- etapa já concluída com a mesma impressão (parâmetros + entradas) é pulada;
- falha de infraestrutura em etapa sem rede e idempotente repete **uma** vez;
- falha de fonte nunca repete (403/405/429 não são contornados, §7.3);
- checagem bloqueante reprovada interrompe a sequência depois da etapa;
- o relatório é gerado sempre, inclusive depois de uma falha.
"""

from __future__ import annotations

import fcntl
import hashlib
import inspect
import json
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from odb_orchestration.checks import AvisosConhecidos
from odb_orchestration.model import (
    ACAO_POR_CLASSE,
    CheckResult,
    ClasseErro,
    ErroRegistro,
    EstadoEtapa,
    InfraestruturaError,
    OrquestradorError,
    Resultado,
    Severidade,
    agora,
)
from odb_orchestration.resources import medir
from odb_orchestration.store import EstadoExecucao

if TYPE_CHECKING:
    from odb_orchestration.estado_pg import EstadoPostgres


@dataclass
class Contexto:
    """O que uma etapa recebe: parâmetros, saídas anteriores e registro de checagens."""

    pasta: Path
    execucao: str
    parametros: dict[str, Any]
    estado: EstadoExecucao
    avisos: AvisosConhecidos
    saidas: dict[str, dict[str, Any]] = field(default_factory=dict)
    etapa_atual: str = ""

    def checar(self, resultado: CheckResult) -> CheckResult:
        """Aplica avisos conhecidos, associa à etapa e registra."""
        final = replace(self.avisos.aplicar(resultado), etapa=self.etapa_atual)
        self.estado.registrar_checagem(final)
        return final

    def pedir_decisao(
        self, mensagem: str, *, tabela: str | None = None, evidencia: str | None = None
    ) -> None:
        """Põe um item na fila de decisões do relatório sem parar a execução.

        Só para o que uma regra aprovada já resolve provisoriamente (por exemplo, o %
        oficial mantido separado pela ADR-0056) e o mantenedor ainda pode rever.
        """
        self.estado.pedir_decisao(
            self.etapa_atual,
            {
                "etapa": self.etapa_atual,
                "tabela": tabela,
                "mensagem": mensagem,
                "evidencia": evidencia,
            },
        )

    def evidencias(self) -> Path:
        """Pasta de evidências da etapa atual."""
        pasta = self.pasta / "evidencias" / self.etapa_atual
        pasta.mkdir(parents=True, exist_ok=True)
        return pasta


def _sem_entradas(_contexto: Contexto) -> dict[str, Any]:
    return {}


@dataclass(frozen=True)
class Etapa:
    """Uma etapa declarada pelo perfil."""

    id: str
    descricao: str
    executar: Callable[[Contexto], dict[str, Any]]
    entradas: Callable[[Contexto], dict[str, Any]] = _sem_entradas
    usa_rede: bool = False
    idempotente: bool = True


def _fontes(funcao: Callable[..., Any], vistas: set[str]) -> list[str]:
    """Fonte da função e das funções do mesmo módulo que ela chama, recursivamente."""
    nome = f"{funcao.__module__}.{funcao.__qualname__}"
    if nome in vistas:
        return []
    vistas.add(nome)
    try:
        fontes = [inspect.getsource(funcao)]
    except (OSError, TypeError):
        return []
    globais = getattr(funcao, "__globals__", {})
    for usado in funcao.__code__.co_names:
        alvo = globais.get(usado)
        if inspect.isfunction(alvo) and alvo.__module__ == funcao.__module__:
            fontes += _fontes(alvo, vistas)
    return fontes


def codigo_da_etapa(etapa: Etapa) -> str | None:
    """SHA-256 do código da etapa e dos auxiliares do mesmo módulo que ela usa.

    Código alterado não reaproveita resultado; etapas cujo código não mudou continuam
    puladas numa retomada. Dependências de outros pacotes entram pela versão do código.
    """
    fontes = _fontes(etapa.executar, set())
    if not fontes:
        return None
    return hashlib.sha256("\n".join(fontes).encode("utf-8")).hexdigest()


def impressao(etapa: Etapa, contexto: Contexto) -> str:
    """SHA-256 do código, dos parâmetros, das entradas e das saídas anteriores."""
    corpo = {
        "etapa": etapa.id,
        "codigo": codigo_da_etapa(etapa),
        # Parâmetro não informado (None) equivale a ausente: uma opção nova do perfil
        # não invalida as etapas já feitas.
        "parametros": {k: v for k, v in contexto.parametros.items() if v is not None},
        "entradas": etapa.entradas(contexto),
        "anteriores": contexto.saidas,
    }
    texto = json.dumps(corpo, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def _classificar(exc: BaseException) -> tuple[ClasseErro, str | None]:
    if isinstance(exc, OrquestradorError):
        return exc.classe, exc.tabela
    if isinstance(exc, (MemoryError, OSError)):
        return ClasseErro.INFRAESTRUTURA, None
    return ClasseErro.DADO, None


class Orquestrador:
    """Executa a sequência de etapas de um perfil numa pasta de execução."""

    def __init__(
        self,
        pasta: Path,
        execucao: str,
        perfil: str,
        parametros: dict[str, Any],
        *,
        avisos: AvisosConhecidos,
        trava: Path,
        estado_pg: EstadoPostgres | None = None,
    ) -> None:
        """Prepara o estado; a trava é um arquivo comum a todas as execuções da fonte.

        Com ``estado_pg``, o estado também vai para ``operations.orchestration_*``.
        """
        self.estado = EstadoExecucao(pasta, execucao, perfil, espelho=estado_pg)
        self.contexto = Contexto(pasta, execucao, parametros, self.estado, avisos)
        self.trava = trava

    def _registrar_erro(
        self,
        etapa: str,
        *,
        classe: ClasseErro,
        mensagem: str,
        tabela: str | None = None,
        check_id: str | None = None,
    ) -> None:
        self.estado.registrar_erro(
            ErroRegistro(
                execucao=self.contexto.execucao,
                etapa=etapa,
                classe=classe,
                mensagem=mensagem,
                acao=ACAO_POR_CLASSE[classe],
                tabela=tabela,
                check_id=check_id,
                evidencia=str(self.contexto.pasta / "evidencias" / etapa),
            )
        )

    def _rodar(self, etapa: Etapa) -> bool:
        """Executa uma etapa; devolve falso quando a sequência deve parar."""
        ctx = self.contexto
        ctx.etapa_atual = etapa.id
        registro = self.estado.etapa(etapa.id)
        marca = impressao(etapa, ctx)
        if registro.get("estado") in {EstadoEtapa.CONCLUIDA, EstadoEtapa.PULADA} and (
            registro.get("impressao") == marca
        ):
            registro["estado"] = EstadoEtapa.PULADA
            ctx.saidas[etapa.id] = registro.get("saidas", {})
            self.estado.salvar()
            return True
        tentativas = 0
        while True:
            self.estado.limpar_checagens(etapa.id)
            registro.update(
                estado=EstadoEtapa.EXECUTANDO,
                inicio=agora(),
                impressao=marca,
                descricao=etapa.descricao,
                usa_rede=etapa.usa_rede,
                tentativas=tentativas + 1,
            )
            self.estado.salvar()
            with medir(ctx.pasta) as recursos:
                try:
                    saidas = etapa.executar(ctx)
                    falha: BaseException | None = None
                except Exception as exc:  # toda falha é classificada e registrada
                    saidas, falha = {}, exc
            registro["recursos"] = recursos
            registro["fim"] = agora()
            if falha is None:
                break
            classe, tabela = _classificar(falha)
            (ctx.evidencias() / f"falha-{tentativas + 1}.txt").write_text(
                "".join(traceback.format_exception(falha)), encoding="utf-8"
            )
            self._registrar_erro(
                etapa.id, classe=classe, mensagem=f"{type(falha).__name__}: {falha}", tabela=tabela
            )
            pode_repetir = (
                classe is ClasseErro.INFRAESTRUTURA
                and not etapa.usa_rede
                and etapa.idempotente
                and tentativas == 0
            )
            if pode_repetir:
                tentativas += 1
                continue
            registro.update(estado=EstadoEtapa.FALHOU, erro=f"{classe}: {falha}")
            self.estado.salvar()
            return False
        registro.update(estado=EstadoEtapa.CONCLUIDA, saidas=saidas)
        ctx.saidas[etapa.id] = saidas
        reprovadas = [
            c
            for c in self.estado.checagens()
            if c["etapa"] == etapa.id
            and c["resultado"] == Resultado.FAIL
            and c["severidade"] == Severidade.BLOQUEIA
        ]
        for c in reprovadas:
            self._registrar_erro(
                etapa.id, classe=ClasseErro.DADO, mensagem=c["mensagem"], check_id=c["id"]
            )
        self.estado.salvar()
        return not reprovadas

    def executar(self, etapas: list[Etapa]) -> dict[str, Any]:
        """Executa em ordem sob a trava da fonte; devolve o estado final."""
        self.trava.parent.mkdir(parents=True, exist_ok=True)
        with self.trava.open("a") as arquivo:
            try:
                fcntl.flock(arquivo, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                msg = f"outra execução detém {self.trava}; não iniciar um segundo ator"
                raise InfraestruturaError(msg) from exc
            # Uma retomada não carrega o desfecho da tentativa anterior.
            self.estado.dados.update(
                estado="executando",
                parou_em=None,
                terminado_em=None,
                parametros={k: v for k, v in self.contexto.parametros.items() if v is not None},
            )
            self.estado.salvar()
            self.estado.abrir_espelho()
            self.estado.salvar()
            parou = None
            for etapa in etapas:
                if not self._rodar(etapa):
                    parou = etapa.id
                    break
            self.estado.dados.update(
                estado="interrompida" if parou else "concluida",
                parou_em=parou,
                terminado_em=agora(),
            )
            self.estado.salvar()
        return self.estado.dados
