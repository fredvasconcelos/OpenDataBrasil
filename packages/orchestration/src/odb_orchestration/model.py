"""Tipos do orquestrador: severidades, resultados, classes de erro e estados (ADR-0061)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


class Severidade(StrEnum):
    """Peso de uma checagem no veredito."""

    BLOQUEIA = "bloqueia"
    AVISO = "aviso"
    INFO = "info"


class Resultado(StrEnum):
    """Resultado de uma checagem."""

    PASS = "pass"  # noqa: S105 - resultado de checagem, não é senha
    WARN = "warn"
    FAIL = "fail"


class ClasseErro(StrEnum):
    """Origem de uma falha; decide a reação automática (ADR-0061, item 7)."""

    FONTE = "fonte"
    INFRAESTRUTURA = "infraestrutura"
    DADO = "dado"
    CONTRATO = "contrato"
    DECISAO = "decisao"


class Acao(StrEnum):
    """O que o leitor do relatório deve fazer com um erro."""

    RETOMAR = "retomar"
    DECIDIR = "decidir"
    INVESTIGAR = "investigar"


class EstadoEtapa(StrEnum):
    """Estado de uma etapa numa execução."""

    PENDENTE = "pendente"
    EXECUTANDO = "executando"
    CONCLUIDA = "concluida"
    PULADA = "pulada_mesmas_entradas"
    FALHOU = "falhou"
    RETIDA = "retida_decisao"


class Veredito(StrEnum):
    """Primeira linha do relatório."""

    PRONTA = "CANDIDATA PRONTA PARA ACEITE"
    PARCIAL = "PARCIAL"
    BLOQUEADA = "BLOQUEADA"
    FALHOU = "FALHOU"
    REPRODUZIDA = "REPRODUÇÃO CONFERIDA"
    CONSOLIDADA = "BASE CONSOLIDADA"
    CONFRONTADA = "CONFRONTO INTEGRAL APROVADO"
    INTEGRADA = "REMESSA INTEGRADA"
    FASE = "FASE CONCLUÍDA"


ACAO_POR_CLASSE: dict[ClasseErro, Acao] = {
    ClasseErro.FONTE: Acao.INVESTIGAR,
    ClasseErro.INFRAESTRUTURA: Acao.RETOMAR,
    ClasseErro.DADO: Acao.INVESTIGAR,
    ClasseErro.CONTRATO: Acao.DECIDIR,
    ClasseErro.DECISAO: Acao.DECIDIR,
}


class OrquestradorError(RuntimeError):
    """Falha classificada; a classe define a reação e a ação sugerida."""

    classe: ClasseErro = ClasseErro.DADO

    def __init__(self, mensagem: str, *, tabela: str | None = None) -> None:
        """Guarda a mensagem e, quando houver, a tabela afetada."""
        super().__init__(mensagem)
        self.tabela = tabela


class FonteError(OrquestradorError):
    """A fonte recusou ou limitou (403/405/429): nunca repetir nem contornar (§7.3)."""

    classe = ClasseErro.FONTE


class InfraestruturaError(OrquestradorError):
    """Memória, disco, Docker ou falha de máquina: pode repetir uma vez se sem rede."""

    classe = ClasseErro.INFRAESTRUTURA


class DadoError(OrquestradorError):
    """Os dados não conferem: a tabela vai para quarentena."""

    classe = ClasseErro.DADO


class ContratoError(OrquestradorError):
    """Contrato ausente, ambíguo ou violado: depende de decisão do mantenedor."""

    classe = ClasseErro.CONTRATO


class DecisaoError(OrquestradorError):
    """Falta uma decisão (nota, regra, autorização)."""

    classe = ClasseErro.DECISAO


def agora() -> str:
    """Instante atual em UTC, ISO 8601 com fuso explícito (§6.3)."""
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class CheckResult:
    """Resultado de uma checagem com id estável e evidência."""

    id: str
    severidade: Severidade
    resultado: Resultado
    esperado: Any
    obtido: Any
    mensagem: str
    etapa: str | None = None
    evidencia: str | None = None
    aviso_conhecido: str | None = None

    def to_json(self) -> dict[str, Any]:
        """Representação serializável."""
        return {k: (str(v) if isinstance(v, StrEnum) else v) for k, v in asdict(self).items()}


@dataclass(frozen=True)
class ErroRegistro:
    """Uma linha de ``erros.jsonl``."""

    execucao: str
    etapa: str
    classe: ClasseErro
    mensagem: str
    acao: Acao
    tabela: str | None = None
    check_id: str | None = None
    evidencia: str | None = None
    instante: str = field(default_factory=agora)

    def to_json(self) -> dict[str, Any]:
        """Representação serializável."""
        return {k: (str(v) if isinstance(v, StrEnum) else v) for k, v in asdict(self).items()}
