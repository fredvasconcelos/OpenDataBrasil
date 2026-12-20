"""Medição de recursos por etapa: pico de memória do cgroup, RSS, disco e duração."""

from __future__ import annotations

import resource
import shutil
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

CGROUP_PEAK = Path("/sys/fs/cgroup/memory.peak")
MEMINFO = Path("/proc/meminfo")


def memoria_disponivel() -> int:
    """``MemAvailable`` em bytes (o que o pré-voo compara com 26 GiB)."""
    for linha in MEMINFO.read_text(encoding="ascii").splitlines():
        if linha.startswith("MemAvailable:"):
            return int(linha.split()[1]) * 1024
    msg = "MemAvailable ausente em /proc/meminfo"
    raise RuntimeError(msg)


def _ler_pico() -> int | None:
    try:
        return int(CGROUP_PEAK.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None


def _zerar_pico() -> bool:
    """Zera o pico do cgroup (kernel ≥ 6.12 aceita escrita); falso se não for possível."""
    try:
        CGROUP_PEAK.write_text("0", encoding="ascii")
    except OSError:
        return False
    return True


@contextmanager
def medir(pasta_disco: Path) -> Iterator[dict[str, Any]]:
    """Mede a etapa; o pico é por etapa quando o cgroup permite zerar, senão acumulado."""
    zerado = _zerar_pico()
    inicio = time.monotonic()
    medida: dict[str, Any] = {}
    try:
        yield medida
    finally:
        medida.update(
            {
                "duracao_s": round(time.monotonic() - inicio, 3),
                "cgroup_pico_bytes": _ler_pico(),
                "cgroup_pico_por_etapa": zerado,
                # ru_maxrss é o máximo do processo inteiro (KiB no Linux), não da etapa.
                "rss_max_processo_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
                "disco_livre_bytes": shutil.disk_usage(pasta_disco).free,
            }
        )
