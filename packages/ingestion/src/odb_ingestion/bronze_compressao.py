"""Compressão reversível dos JSON da Bronze curada e conferência do volume (ADR-0070, B4).

Cada artefato ``<nome>.json`` listado em JSONL passa a ser guardado ao lado como
``<nome>.json.gz`` (gzip da biblioteca padrão, nível 6, ``mtime=0``), com releitura
e conferência do SHA-256 antes de renomear e antes de remover o original. As URIs
em ``operations.bronze_artifact`` não mudam: os leitores usam ``abrir_artefato``.

A conferência do volume (``conferir_volume``) aceita uma lista no formato do
``sha256sum`` (``<sha256>  <caminho relativo à raiz>``) e confere cada arquivo
pelo original ou pelo ``.gz`` ao lado.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from time import perf_counter
from typing import TextIO

from odb_common.storage import StorageError, uri_to_local_path
from odb_ingestion.bronze import sha256_file
from odb_ingestion.corpo import (
    CorpoAusenteError,
    CorpoDivergenteError,
    _ler_gzip,
    abrir_artefato,
)

ESTADOS = ("comprimido", "ja_comprimido", "ausente", "divergente", "ensaio")
MAX_EXEMPLOS = 20
_SHA = re.compile(r"[0-9a-f]{64}")


class CompressaoInvalidaError(ValueError):
    """Lista, raiz, caminho ou destino inválido para compressão ou conferência."""


@dataclass(frozen=True)
class ItemCompressao:
    """Entrada da lista JSONL de compressão."""

    storage_uri: str
    sha256: str
    bytes: int


@dataclass
class RelatorioCompressao:
    """Resumo da execução (ou do ensaio) de compressão em lote."""

    executado: bool
    itens: int = 0
    por_estado: dict[str, int] = field(default_factory=lambda: dict.fromkeys(ESTADOS, 0))
    bytes_originais: int = 0
    bytes_gzip: int = 0
    duracao_segundos: float = 0.0

    @property
    def ok(self) -> bool:
        return self.por_estado["divergente"] == 0 and self.por_estado["ausente"] == 0


@dataclass
class RelatorioConferenciaVolume:
    """Resumo da conferência do volume Bronze contra uma lista ``sha256sum``."""

    total: int = 0
    conferidos: int = 0
    ausentes: int = 0
    divergentes: int = 0
    exemplos_ausentes: list[str] = field(default_factory=list)
    exemplos_divergentes: list[str] = field(default_factory=list)
    duracao_segundos: float = 0.0

    @property
    def ok(self) -> bool:
        return self.ausentes == 0 and self.divergentes == 0


def _agora() -> str:
    return datetime.now(UTC).isoformat()


def _sincronizar(caminho: Path) -> None:
    fd = os.open(caminho, os.O_RDONLY)
    try:
        os.fsync(fd)
    except OSError:
        # Alguns sistemas montados (9p/drvfs) recusam fsync em diretório.
        pass
    finally:
        os.close(fd)


def _registrar_diario(arquivo: TextIO, linha: Mapping[str, object]) -> None:
    arquivo.write(json.dumps(linha, ensure_ascii=False) + "\n")
    arquivo.flush()
    os.fsync(arquivo.fileno())


def _validar_raiz(raiz: Path) -> Path:
    if raiz.is_symlink() or not raiz.is_dir():
        raise CompressaoInvalidaError(f"Raiz Bronze ausente, inválida ou link simbólico: {raiz}")
    return raiz.resolve(strict=True)


def _sem_symlink_intermediario(caminho: Path, raizes: tuple[Path, ...]) -> None:
    for base in raizes:
        if caminho.is_relative_to(base):
            atual = base
            for parte in caminho.relative_to(base).parts:
                atual = atual / parte
                if atual.is_symlink():
                    raise CompressaoInvalidaError(f"Link simbólico recusado: {atual}")
            return


def _validar_caminho_json(storage_uri: str, raiz: Path, raiz_resolvida: Path) -> Path:
    try:
        caminho = Path(uri_to_local_path(storage_uri))
    except StorageError as exc:
        raise CompressaoInvalidaError(str(exc)) from exc
    if not caminho.name.endswith(".json"):
        raise CompressaoInvalidaError(f"Artefato não termina em .json: {storage_uri}")
    if caminho.is_symlink():
        raise CompressaoInvalidaError(f"Link simbólico recusado: {caminho}")
    _sem_symlink_intermediario(caminho, (raiz, raiz_resolvida))
    resolvido = caminho.resolve(strict=False)
    if not resolvido.is_relative_to(raiz_resolvida) or resolvido == raiz_resolvida:
        raise CompressaoInvalidaError(f"Caminho fora da raiz Bronze: {storage_uri}")
    gz = resolvido.with_name(f"{resolvido.name}.gz")
    parcial = resolvido.with_name(f"{resolvido.name}.gz.parcial")
    if gz.is_symlink() or parcial.is_symlink():
        raise CompressaoInvalidaError(f"Link simbólico recusado: {gz}")
    if not gz.resolve(strict=False).is_relative_to(raiz_resolvida):
        raise CompressaoInvalidaError(f"Destino fora da raiz Bronze: {gz}")
    return resolvido


def ler_lista_compressao(caminho: Path, *, limite: int | None = None) -> list[ItemCompressao]:
    """Lê o JSONL de artefatos candidatos à compressão."""
    if limite is not None and limite < 0:
        raise CompressaoInvalidaError(f"Limite inválido: {limite}")
    itens: list[ItemCompressao] = []
    with caminho.open(encoding="utf-8") as arquivo:
        for numero, bruta in enumerate(arquivo, start=1):
            texto = bruta.strip()
            if not texto:
                continue
            try:
                dados = json.loads(texto)
            except ValueError as exc:
                raise CompressaoInvalidaError(f"JSON inválido em {caminho}:{numero}") from exc
            if not isinstance(dados, dict):
                raise CompressaoInvalidaError(f"Entrada inválida em {caminho}:{numero}")
            uri = dados.get("storage_uri")
            sha = dados.get("sha256")
            tamanho = dados.get("bytes")
            if (
                not isinstance(uri, str)
                or not isinstance(sha, str)
                or not _SHA.fullmatch(sha)
                or not isinstance(tamanho, int)
                or isinstance(tamanho, bool)
                or tamanho < 0
            ):
                raise CompressaoInvalidaError(f"Campos inválidos em {caminho}:{numero}")
            itens.append(ItemCompressao(storage_uri=uri, sha256=sha, bytes=tamanho))
            if limite is not None and len(itens) >= limite:
                break
    return itens


def _conferir_gz(caminho: Path, esperado_sha: str, esperado_bytes: int) -> tuple[bool, int, str]:
    try:
        conteudo = _ler_gzip(caminho, {})
    except CorpoDivergenteError:
        return False, 0, ""
    if hashlib.sha256(conteudo).hexdigest() != esperado_sha or len(conteudo) != esperado_bytes:
        return False, 0, ""
    return True, caminho.stat().st_size, sha256_file(caminho)


def _gravar_gz(
    original: Path, gz: Path, item: ItemCompressao, comprimido: bytes
) -> tuple[str, int]:
    parcial = original.with_name(f"{original.name}.gz.parcial")
    criou_parcial = False
    try:
        with parcial.open("xb") as saida:
            criou_parcial = True
            saida.write(comprimido)
            saida.flush()
            os.fsync(saida.fileno())
        relido = _ler_gzip(parcial, {})
        if hashlib.sha256(relido).hexdigest() != item.sha256 or len(relido) != item.bytes:
            raise CompressaoInvalidaError(f"Releitura do parcial divergiu: {parcial}")
        if gz.exists():
            # Outro processo ou tentativa anterior deixou o .gz: só descarta o parcial se válido.
            ok, stored_bytes, stored_sha = _conferir_gz(gz, item.sha256, item.bytes)
            if not ok:
                raise CompressaoInvalidaError(f"Destino .gz existente diverge da lista: {gz}")
            parcial.unlink()
            criou_parcial = False
        else:
            os.rename(parcial, gz)
            criou_parcial = False
            stored_sha = hashlib.sha256(comprimido).hexdigest()
            stored_bytes = len(comprimido)
        os.chmod(gz, 0o444)
        _sincronizar(original.parent)
        original.unlink()
        _sincronizar(original.parent)
        return stored_sha, stored_bytes
    except BaseException:
        if criou_parcial:
            parcial.unlink(missing_ok=True)
        raise


def _processar_item(
    item: ItemCompressao, original: Path, *, executar: bool
) -> tuple[str, str | None, int | None]:
    gz = original.with_name(f"{original.name}.gz")
    if original.is_file():
        conteudo = original.read_bytes()
        if hashlib.sha256(conteudo).hexdigest() != item.sha256 or len(conteudo) != item.bytes:
            return "divergente", None, None
        comprimido = gzip.compress(conteudo, compresslevel=6, mtime=0)
        if not executar:
            return "ensaio", hashlib.sha256(comprimido).hexdigest(), len(comprimido)
        stored_sha, stored_bytes = _gravar_gz(original, gz, item, comprimido)
        return "comprimido", stored_sha, stored_bytes
    if gz.is_file():
        ok, stored_bytes, stored_sha = _conferir_gz(gz, item.sha256, item.bytes)
        if not ok:
            return "divergente", None, None
        return "ja_comprimido", stored_sha, stored_bytes
    return "ausente", None, None


def comprimir_lista(
    lista: Path,
    *,
    raiz: Path,
    diario: Path | None = None,
    executar: bool = False,
    limite: int | None = None,
) -> RelatorioCompressao:
    """Comprime (ou ensaia) os JSON listados em ``lista`` dentro de ``raiz``."""
    inicio = perf_counter()
    if executar and diario is None:
        raise CompressaoInvalidaError("--diario é obrigatório com --executar")
    raiz_resolvida = _validar_raiz(raiz)
    itens = ler_lista_compressao(lista, limite=limite)
    caminhos = [_validar_caminho_json(item.storage_uri, raiz, raiz_resolvida) for item in itens]
    relatorio = RelatorioCompressao(executado=executar)
    arquivo_diario: TextIO | None = None
    try:
        if diario is not None:
            diario.parent.mkdir(parents=True, exist_ok=True)
            arquivo_diario = diario.open("a", encoding="utf-8")
        for item, original in zip(itens, caminhos, strict=True):
            estado, stored_sha, stored_bytes = _processar_item(item, original, executar=executar)
            relatorio.itens += 1
            relatorio.por_estado[estado] += 1
            if stored_bytes is not None:
                relatorio.bytes_originais += item.bytes
                relatorio.bytes_gzip += stored_bytes
            if arquivo_diario is not None:
                _registrar_diario(
                    arquivo_diario,
                    {
                        "storage_uri": item.storage_uri,
                        "sha256": item.sha256,
                        "bytes": item.bytes,
                        "stored_sha256": stored_sha,
                        "stored_bytes": stored_bytes,
                        "estado": estado,
                        "instante": _agora(),
                    },
                )
    finally:
        if arquivo_diario is not None:
            arquivo_diario.close()
    relatorio.duracao_segundos = perf_counter() - inicio
    return relatorio


def _ler_lista_somas(lista: Path) -> list[tuple[str, str]]:
    entradas: list[tuple[str, str]] = []
    with lista.open(encoding="utf-8") as arquivo:
        for numero, bruta in enumerate(arquivo, start=1):
            linha = bruta.rstrip("\r\n")
            if not linha:
                continue
            sha, sep, relativo = linha.partition("  ")
            if not sep or not _SHA.fullmatch(sha) or not relativo:
                raise CompressaoInvalidaError(f"Linha inválida em {lista}:{numero}")
            posix = PurePosixPath(relativo)
            if posix.is_absolute() or ".." in posix.parts:
                raise CompressaoInvalidaError(f"Caminho inválido em {lista}:{numero}: {relativo!r}")
            entradas.append((sha, posix.as_posix()))
    return entradas


def conferir_volume(lista: Path, *, raiz: Path) -> RelatorioConferenciaVolume:
    """Confere cada artefato listado em formato ``sha256sum`` contra o volume Bronze."""
    inicio = perf_counter()
    raiz_resolvida = _validar_raiz(raiz)
    entradas = _ler_lista_somas(lista)
    relatorio = RelatorioConferenciaVolume(total=len(entradas))
    for sha, relativo in entradas:
        caminho = raiz_resolvida / relativo
        if caminho.is_symlink():
            raise CompressaoInvalidaError(f"Link simbólico recusado: {caminho}")
        _sem_symlink_intermediario(caminho, (raiz, raiz_resolvida))
        resolvido = caminho.resolve(strict=False)
        if not resolvido.is_relative_to(raiz_resolvida):
            raise CompressaoInvalidaError(f"Caminho fora da raiz Bronze: {relativo!r}")
        if resolvido.with_name(f"{resolvido.name}.gz").is_symlink():
            raise CompressaoInvalidaError(f"Link simbólico recusado: {relativo}.gz")
        try:
            abrir_artefato(resolvido, sha256_esperado=sha)
        except CorpoAusenteError:
            relatorio.ausentes += 1
            if len(relatorio.exemplos_ausentes) < MAX_EXEMPLOS:
                relatorio.exemplos_ausentes.append(relativo)
        except CorpoDivergenteError:
            relatorio.divergentes += 1
            if len(relatorio.exemplos_divergentes) < MAX_EXEMPLOS:
                relatorio.exemplos_divergentes.append(relativo)
        else:
            relatorio.conferidos += 1
    relatorio.duracao_segundos = perf_counter() - inicio
    return relatorio


def relatorio_como_dict(
    relatorio: RelatorioCompressao | RelatorioConferenciaVolume,
) -> dict[str, object]:
    """Serializa um relatório de compressão ou conferência para JSON."""
    return {**asdict(relatorio), "ok": relatorio.ok}
