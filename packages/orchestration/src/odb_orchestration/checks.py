"""Registro de checagens e avisos conhecidos (ADR-0061, item 4).

Uma checagem compara um valor esperado **derivado** (nunca digitado por remessa) com o
obtido. Um aviso só deixa a candidata passar se estiver em ``avisos-conhecidos.toml``.
"""

from __future__ import annotations

import tomllib
from dataclasses import replace
from pathlib import Path
from typing import Any

from odb_orchestration.model import CheckResult, Resultado, Severidade


def comparar(
    check_id: str,
    esperado: Any,
    obtido: Any,
    mensagem: str,
    *,
    severidade: Severidade = Severidade.BLOQUEIA,
    evidencia: str | None = None,
) -> CheckResult:
    """Compara por igualdade: diferença vira ``fail`` (bloqueia) ou ``warn`` (aviso)."""
    if esperado == obtido:
        resultado = Resultado.PASS
    elif severidade is Severidade.BLOQUEIA:
        resultado = Resultado.FAIL
    else:
        resultado = Resultado.WARN
    return CheckResult(
        id=check_id,
        severidade=severidade,
        resultado=resultado,
        esperado=esperado,
        obtido=obtido,
        mensagem=mensagem,
        evidencia=evidencia,
    )


def afirmar(
    check_id: str,
    condicao: bool,
    mensagem: str,
    *,
    severidade: Severidade = Severidade.BLOQUEIA,
    evidencia: str | None = None,
) -> CheckResult:
    """Checagem booleana: ``condicao`` verdadeira passa."""
    return comparar(
        check_id, True, bool(condicao), mensagem, severidade=severidade, evidencia=evidencia
    )


class AvisosConhecidos:
    """Lista versionada de avisos aceitos, com motivo e data."""

    def __init__(self, avisos: dict[str, dict[str, str]]) -> None:
        """Recebe ``{id: {motivo, desde}}``."""
        self.avisos = avisos

    @classmethod
    def carregar(cls, caminho: Path | None) -> AvisosConhecidos:
        """Lê ``[[aviso]] id/motivo/desde``; ausência do arquivo significa lista vazia."""
        if caminho is None or not caminho.exists():
            return cls({})
        dados = tomllib.loads(caminho.read_text(encoding="utf-8"))
        avisos: dict[str, dict[str, str]] = {}
        for item in dados.get("aviso", []):
            for campo in ("id", "motivo", "desde"):
                if not item.get(campo):
                    msg = f"{caminho}: aviso sem '{campo}'; registre id, motivo e data"
                    raise ValueError(msg)
            avisos[item["id"]] = {"motivo": item["motivo"], "desde": item["desde"]}
        return cls(avisos)

    def aplicar(self, resultado: CheckResult) -> CheckResult:
        """Marca o aviso conhecido; aviso desconhecido vira bloqueio."""
        if resultado.resultado is not Resultado.WARN:
            return resultado
        if resultado.id in self.avisos:
            return replace(resultado, aviso_conhecido=resultado.id)
        return replace(
            resultado,
            severidade=Severidade.BLOQUEIA,
            resultado=Resultado.FAIL,
            mensagem=resultado.mensagem + " (aviso fora de avisos-conhecidos.toml)",
        )
