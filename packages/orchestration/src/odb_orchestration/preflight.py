"""Pré-voo (E0): guardas de memória, disco, isolamento de rede e Gold oficial só leitura."""

from __future__ import annotations

import os
import shutil
import socket
from pathlib import Path

from odb_orchestration.checks import afirmar, comparar
from odb_orchestration.model import CheckResult, Severidade
from odb_orchestration.resources import memoria_disponivel

GIB = 1024**3


def memoria(minimo_bytes: int) -> CheckResult:
    """``MemAvailable`` acima do mínimo (26 GiB na operação SIDRA)."""
    livre = memoria_disponivel()
    return afirmar(
        "prevoo.memoria_disponivel",
        livre >= minimo_bytes,
        f"MemAvailable {livre / GIB:.1f} GiB; mínimo {minimo_bytes / GIB:.0f} GiB",
    )


def disco(pasta: Path, reserva_bytes: int) -> CheckResult:
    """Disco livre acima da reserva operacional (100 GiB)."""
    livre = shutil.disk_usage(pasta).free
    return afirmar(
        "prevoo.disco_reserva",
        livre >= reserva_bytes,
        f"{livre / GIB:.0f} GiB livres em {pasta}; reserva {reserva_bytes / GIB:.0f} GiB",
    )


def somente_leitura(caminho: Path, rotulo: str) -> CheckResult:
    """A Gold oficial precisa estar montada só para leitura nesta execução."""
    return afirmar(
        f"prevoo.somente_leitura.{rotulo}",
        caminho.exists() and not os.access(caminho, os.W_OK),
        f"{caminho} deve existir e não aceitar escrita",
    )


def escrevivel(caminho: Path, rotulo: str) -> CheckResult:
    """A pasta que a etapa grava precisa existir e aceitar escrita."""
    return afirmar(
        f"prevoo.escrevivel.{rotulo}",
        caminho.is_dir() and os.access(caminho, os.W_OK),
        f"{caminho} deve existir e aceitar escrita",
    )


def sem_rede(host: str = "1.1.1.1", porta: int = 53) -> CheckResult:
    """Etapas sem rede rodam sem rede: uma conexão externa precisa falhar."""
    try:
        with socket.create_connection((host, porta), timeout=2):
            conectou = True
    except OSError:
        conectou = False
    return afirmar(
        "prevoo.sem_rede", not conectou, "nenhuma conexão externa possível nesta execução"
    )


def existe(caminho: Path, rotulo: str) -> CheckResult:
    """Entrada declarada presente."""
    return comparar(
        f"prevoo.entrada.{rotulo}",
        True,
        caminho.exists(),
        f"entrada {caminho}",
        severidade=Severidade.BLOQUEIA,
    )
