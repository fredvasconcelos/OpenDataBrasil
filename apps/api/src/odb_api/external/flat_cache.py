"""Arquivos Parquet dos dados planos prontos por uma hora (ADR-0067).

O conector Parquet do Power BI lê o arquivo aos saltos, com pedidos ``Range``: primeiro o
rodapé, depois as colunas. Sem um arquivo pronto, cada salto geraria o recorte de novo.
O cache não é fonte oficial: guarda só o que a Gold do release informado produziu, e o
endereço inclui o release, o plano e a consulta inteira.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from collections.abc import Callable, Iterable
from pathlib import Path

SUFFIX = ".parquet"
FLAT_CACHE_VERSION = "odb-flat/2"


def flat_key(release_id: str, plan: str, path: str, query: Iterable[tuple[str, str]]) -> str:
    """SHA-256 da versão do contrato, release, plano, caminho e parâmetros na ordem recebida."""
    canonical = json.dumps(
        [FLAT_CACHE_VERSION, release_id, plan, path, list(query)], ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


class FlatCache:
    """Pasta com um arquivo por consulta, apagado após ``ttl`` segundos sem uso."""

    def __init__(self, root: Path, ttl: float, clock: Callable[[], float] = time.time) -> None:
        self.root = root
        self.ttl = ttl
        self.clock = clock

    def _path(self, key: str) -> Path:
        return self.root / f"{key}{SUFFIX}"

    def get(self, key: str) -> Path | None:
        """Arquivo pronto e dentro do prazo. A leitura renova o prazo."""
        path = self._path(key)
        try:
            if path.stat().st_mtime + self.ttl <= self.clock():
                path.unlink(missing_ok=True)
                return None
            now = self.clock()
            os.utime(path, (now, now))
        except FileNotFoundError:
            return None
        return path

    def put(self, key: str, content: bytes) -> Path:
        """Grava em arquivo temporário e troca de nome, para nunca servir metade."""
        self.root.mkdir(parents=True, exist_ok=True)
        self.sweep()
        fd, tmp = tempfile.mkstemp(dir=self.root, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(content)
            path = self._path(key)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return path

    def sweep(self) -> None:
        """Apaga os arquivos vencidos e temporários esquecidos."""
        limit = self.clock() - self.ttl
        for entry in self.root.iterdir():
            try:
                if entry.stat().st_mtime < limit:
                    entry.unlink(missing_ok=True)
            except FileNotFoundError:
                continue
