"""Leitura dos bytes originais de uma partição de captura (ADR-0070)."""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import zlib
from io import BytesIO
from pathlib import Path

NOMES_CORPO = ("values.json", "values.json.gz")


class CorpoAmbiguoError(ValueError):
    """Há duas representações do corpo na mesma partição."""


class CorpoAusenteError(FileNotFoundError):
    """Falta o corpo esperado na partição."""


class CorpoDivergenteError(ValueError):
    """Os bytes armazenados ou originais não conferem com a captura."""


def corpo_existe(diretorio: Path) -> bool:
    """Detecta bytes, mesmo em capturas interrompidas antes do manifesto."""
    return any((diretorio / nome).is_file() for nome in NOMES_CORPO)


def caminho_corpo(diretorio: Path) -> Path:
    """Localiza o único arquivo físico, mesmo sem manifesto."""
    arquivos = [diretorio / nome for nome in NOMES_CORPO if (diretorio / nome).is_file()]
    if not arquivos:
        raise CorpoAusenteError(f"Corpo da captura ausente em {diretorio}")
    if len(arquivos) > 1:
        raise CorpoAmbiguoError(f"Corpos de captura simultâneos em {diretorio}: {NOMES_CORPO}")
    return arquivos[0]


def _conferir(caminho: Path, esperado: str, obtido: str) -> None:
    if obtido != esperado:
        raise CorpoDivergenteError(f"{caminho}: SHA-256 esperado {esperado}, obtido {obtido}")


def _ler_gzip(caminho: Path, manifesto: dict[str, object]) -> bytes:
    # Quando há SHA físico, descompactar os mesmos bytes já conferidos, sem reabrir o arquivo.
    origem: Path | BytesIO = caminho
    if "stored_sha256" in manifesto:
        armazenado = caminho.read_bytes()
        _conferir(caminho, str(manifesto["stored_sha256"]), hashlib.sha256(armazenado).hexdigest())
        origem = BytesIO(armazenado)
    try:
        with gzip.open(origem, "rb") as fluxo, BytesIO() as saida:
            shutil.copyfileobj(fluxo, saida)
            return saida.getvalue()
    except (gzip.BadGzipFile, EOFError, zlib.error) as exc:
        raise CorpoDivergenteError(f"{caminho}: gzip inválido ou incompleto") from exc


def abrir_corpo(diretorio: Path, *, sha256_esperado: str | None = None) -> bytes:
    """Confere o original contra o manifesto e, se informado, o SHA fixado pelo leitor."""
    caminho = caminho_corpo(diretorio)
    manifesto = json.loads((diretorio / "capture.json").read_bytes())
    comprimido = manifesto.get("stored_as") == "gzip"
    esperado = "values.json.gz" if comprimido else "values.json"
    if caminho.name != esperado:
        raise CorpoAusenteError(f"Corpo declarado no manifesto ausente: {diretorio / esperado}")
    conteudo = _ler_gzip(caminho, manifesto) if comprimido else caminho.read_bytes()
    obtido = hashlib.sha256(conteudo).hexdigest()
    _conferir(caminho, manifesto["sha256"], obtido)
    if sha256_esperado is not None:
        _conferir(caminho, sha256_esperado, obtido)
    return conteudo
