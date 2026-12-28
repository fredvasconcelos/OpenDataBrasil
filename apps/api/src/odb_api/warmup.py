"""Aquecimento do release na partida de cada processo da API.

Achado da beta (14/12/2026): montar a navegação, o índice e as fichas do release integral
leva ~19 s de CPU. Sem aquecimento, isso acontece no primeiro pedido de cada processo
novo, e a resposta acima de 10 s faz o Caddy tirar a API do ar por 10 s (503 em tudo).

Com ``ODB_API_WARM_ON_START``, o processo monta o release antes de aceitar pedidos (o
uvicorn só abre o atendimento depois da partida da aplicação). Uma trava de arquivo faz os
processos do mesmo contêiner aquecerem **um de cada vez**, para não somar o pico de memória
e CPU; enquanto um aquece, os outros já prontos atendem. A trava é do sistema operacional
(``flock``): um processo que morre aquecendo a solta sozinho.

Falha no aquecimento não impede a partida: fica no log e o release é montado no primeiro
pedido, como antes. A troca de release com a API no ar não é coberta aqui.
"""

from __future__ import annotations

import fcntl
import logging
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from odb_api.deps import ApiDeps

logger = logging.getLogger(__name__)


@contextmanager
def exclusive(lock_path: Path) -> Iterator[float]:
    """Trava exclusiva entre processos; devolve quantos segundos esperou por ela."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        start = time.perf_counter()
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield time.perf_counter() - start
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def warm(deps: ApiDeps, lock_path: Path) -> bool:
    """Monta o índice do release ativo (e, junto, a navegação e as fichas).

    Devolve ``True`` quando aqueceu; ``False`` quando falhou (o erro vai para o log).
    """
    pid = os.getpid()
    try:
        with exclusive(lock_path) as waited:
            start = time.perf_counter()
            ctx = deps.resolver.current()
            deps.kpis.serialized_index(ctx)
            logger.info(
                "release aquecido",
                extra={
                    "pid": pid,
                    "release_id": ctx.release_id,
                    "wait_s": round(waited, 2),
                    "warm_s": round(time.perf_counter() - start, 2),
                },
            )
    except Exception:
        logger.exception("aquecimento falhou; o release será montado no primeiro pedido")
        return False
    return True
