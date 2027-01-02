"""Leitura dos bytes originais de uma partição de captura (ADR-0070)."""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import zlib
from io import BytesIO
from pathlib import Path
from typing import Any

from odb_common.storage import uri_to_local_path

NOMES_CORPO = ("values.json", "values.json.gz")
INDICE = "captura-localizadores.json"
NIVEIS_INDICE = 6
type Localizadores = dict[str, dict[str, Any]]


class CorpoAmbiguoError(ValueError):
    """Há duas representações do corpo na mesma partição."""


class CorpoAusenteError(FileNotFoundError):
    """Falta o corpo esperado na partição."""


class CorpoDivergenteError(ValueError):
    """Os bytes armazenados ou originais não conferem com a captura."""


def corpo_existe(diretorio: Path) -> bool:
    """Detecta bytes, mesmo em capturas interrompidas antes do manifesto."""
    return any((diretorio / nome).is_file() for nome in NOMES_CORPO)


def _caminho_local(diretorio: Path) -> Path:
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


def ler_indice(caminho: Path) -> Localizadores:
    """Lê o índice do lote sem substituir silenciosamente uma versão desconhecida."""
    dados = json.loads(caminho.read_bytes())
    if (
        not isinstance(dados, dict)
        or dados.get("versao") != 1
        or not isinstance(dados.get("particoes"), dict)
        or not all(isinstance(item, dict) for item in dados["particoes"].values())
    ):
        raise CorpoDivergenteError(f"Índice de capturas inválido em {caminho}")
    particoes: Localizadores = dados["particoes"]
    return particoes


def localizar_promocao(
    diretorio: Path, *, indices: dict[Path, Localizadores] | None = None
) -> tuple[Path, str] | None:
    """Confere a referência contra o recibo histórico, sem seguir cadeias de índices."""
    diretorio = diretorio.absolute()
    recibo = diretorio / "capture.json"
    if not recibo.is_file():
        return None
    for pai in diretorio.parents[:NIVEIS_INDICE]:
        caminho = pai / INDICE
        if not caminho.is_file():
            continue
        if indices is not None and caminho in indices:
            particoes = indices[caminho]
        else:
            particoes = ler_indice(caminho)
            if indices is not None:
                indices[caminho] = particoes
        entrada = particoes.get(diretorio.relative_to(pai).as_posix())
        if entrada is not None:
            origem = json.loads(recibo.read_bytes())
            if not isinstance(entrada.get("destino"), str) or not isinstance(
                entrada.get("sha256"), str
            ):
                raise CorpoDivergenteError(f"Localizador inválido em {caminho} para {diretorio}")
            _conferir(caminho, origem["sha256"], entrada["sha256"])
            return Path(uri_to_local_path(entrada["destino"])), origem["sha256"]
    return None


def _resolver(diretorio: Path) -> tuple[Path, str | None]:
    try:
        return _caminho_local(diretorio), None
    except CorpoAusenteError:
        referencia = localizar_promocao(diretorio)
        if referencia is None:
            raise
    destino, sha = referencia
    return _caminho_local(destino), sha


def caminho_corpo(diretorio: Path) -> Path:
    """Localiza o arquivo físico para os leitores que registram o caminho ou a URI."""
    return _resolver(diretorio)[0]


def abrir_corpo(diretorio: Path, *, sha256_esperado: str | None = None) -> bytes:
    """Prioriza o corpo local. Na ausência dele, exige também o SHA do recibo histórico."""
    caminho, sha_origem = _resolver(diretorio)
    manifesto = json.loads((caminho.parent / "capture.json").read_bytes())
    comprimido = manifesto.get("stored_as") == "gzip"
    esperado = "values.json.gz" if comprimido else "values.json"
    if caminho.name != esperado:
        raise CorpoAusenteError(
            f"Corpo declarado no manifesto ausente: {caminho.parent / esperado}"
        )
    conteudo = _ler_gzip(caminho, manifesto) if comprimido else caminho.read_bytes()
    obtido = hashlib.sha256(conteudo).hexdigest()
    _conferir(caminho, manifesto["sha256"], obtido)
    if sha_origem is not None:
        _conferir(caminho, sha_origem, obtido)
    if sha256_esperado is not None:
        _conferir(caminho, sha256_esperado, obtido)
    return conteudo


def caminho_guardado(caminho: Path) -> Path:
    """Devolve o original se existir; senão ``<nome>.gz`` ao lado; senão erro."""
    if caminho.is_file():
        return caminho
    comprimido = caminho.with_name(f"{caminho.name}.gz")
    if comprimido.is_file():
        return comprimido
    raise CorpoAusenteError(f"Artefato ausente: {caminho} (nem {comprimido.name})")


def abrir_artefato(caminho: Path, *, sha256_esperado: str) -> bytes:
    """Lê o artefato (original ou ``.gz``) sem manifesto e confere o SHA-256 do conteúdo."""
    guardado = caminho_guardado(caminho)
    conteudo = _ler_gzip(guardado, {}) if guardado != caminho else guardado.read_bytes()
    _conferir(guardado, sha256_esperado, hashlib.sha256(conteudo).hexdigest())
    return conteudo


def tamanho_artefato(caminho: Path) -> int:
    """Tamanho do conteúdo original (descompactando o ``.gz`` em fluxo quando necessário)."""
    guardado = caminho_guardado(caminho)
    if guardado == caminho:
        return guardado.stat().st_size
    total = 0
    try:
        with gzip.open(guardado, "rb") as fluxo:
            while bloco := fluxo.read(1024 * 1024):
                total += len(bloco)
    except (gzip.BadGzipFile, EOFError, zlib.error) as exc:
        raise CorpoDivergenteError(f"{guardado}: gzip inválido ou incompleto") from exc
    return total
