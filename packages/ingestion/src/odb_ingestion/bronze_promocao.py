"""Promoção retomável de capturas SIDRA de lotes integrados (ADR-0070, §2.2 e §2.3)."""

from __future__ import annotations

import fcntl
import gzip
import json
import os
import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter
from typing import Any, BinaryIO

from odb_ingestion.bronze import sha256_file
from odb_ingestion.bronze_inventario import _SIDRA, _ler_raiz, particoes_captura
from odb_ingestion.corpo import (
    INDICE,
    NIVEIS_INDICE,
    Localizadores,
    abrir_corpo,
    ler_indice,
)


@dataclass(frozen=True)
class PromocaoParticao:
    origem: Path
    destino: Path
    sha256: str
    stored_sha256: str
    stored_bytes: int
    verificado_em: datetime

    def localizador(self) -> dict[str, object]:
        return {
            "destino": self.destino.as_uri(),
            "sha256": self.sha256,
            "stored_sha256": self.stored_sha256,
            "stored_bytes": self.stored_bytes,
            "promovido_em": self.verificado_em.isoformat(),
        }


@dataclass
class RelatorioLote:
    lote: str
    particoes: int = 0
    promovidas: int = 0
    ja_promovidas: int = 0
    repetidas: int = 0
    de_outro_lote: int = 0
    erros: list[dict[str, str]] = field(default_factory=list)
    bytes_originais: int = 0
    bytes_gzip: int = 0
    duracao_segundos: float = 0


@contextmanager
def _trava(lote: Path) -> Iterator[None]:
    with (lote / ".promocao.lock").open("a") as arquivo:
        try:
            fcntl.flock(arquivo, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise BlockingIOError(f"Promoção já em execução no lote {lote}") from exc
        yield


def _sincronizar(pasta: Path) -> None:
    fd = os.open(pasta, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _criar_pasta(pasta: Path) -> None:
    if not pasta.is_dir():
        _criar_pasta(pasta.parent)
        pasta.mkdir(exist_ok=True)
        _sincronizar(pasta.parent)


@contextmanager
def _trava_destino(pasta: Path) -> Iterator[None]:
    # Lotes distintos podem concorrer pela mesma chave.
    _criar_pasta(pasta)
    fd = os.open(pasta, os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _gravar(caminho: Path, dados: bytes | Path) -> None:
    """Publica bytes ou uma cópia de recibo somente depois de sincronizar o temporário."""
    with NamedTemporaryFile(dir=caminho.parent, delete=False) as arquivo:
        temporario = Path(arquivo.name)
    try:
        if isinstance(dados, Path):
            shutil.copy2(dados, temporario)
        else:
            temporario.write_bytes(dados)
        with temporario.open("rb") as leitura:
            os.fsync(leitura.fileno())
        os.replace(temporario, caminho)
        _sincronizar(caminho.parent)
    finally:
        temporario.unlink(missing_ok=True)


def _json(dados: object) -> bytes:
    return (json.dumps(dados, ensure_ascii=False) + "\n").encode()


def _slug(lote: Path, lote_captura: Path) -> str:
    logs = next((p for p in lote.parents if p.name == "logs"), lote.parent)
    base = lote_captura if lote_captura.is_relative_to(lote) else lote
    return "__".join(base.relative_to(logs).parts)


def _copiar_recibos(origem: Path, destino: Path, *, repetida: bool) -> None:
    arquivos = sorted(origem.glob("attempt-*.json"))
    if repetida:
        arquivos.append(origem / "capture.json")
    if destino.resolve() != destino:
        raise ValueError(f"Pasta de recibos com link simbólico em {destino}")
    _criar_pasta(destino)
    for arquivo in arquivos:
        copia = destino / arquivo.name
        if copia.exists():
            if copia.read_bytes() != arquivo.read_bytes():
                raise ValueError(f"Recibo divergente já existe em {copia}")
        else:
            _gravar(copia, arquivo)


def _armazenar(
    destino: Path,
    recibo: dict[str, Any],
    conteudo: bytes | None,
    *,
    executar: bool,
    indexada: bool,
) -> tuple[str, int, bool]:
    corpo = destino / "values.json.gz"
    manifesto = destino / "capture.json"
    sha = recibo["sha256"]
    if (destino / "values.json").exists() or corpo.is_symlink() or manifesto.is_symlink():
        raise ValueError(f"Destino incompatível com a promoção em {destino}")
    existente = corpo.is_file()
    if existente and manifesto.is_file():
        dados = json.loads(manifesto.read_bytes())
        if dados["sha256"] != sha or dados["bytes"] != recibo["bytes"]:
            raise ValueError(f"SHA-256 divergente no destino {destino}")
        if dados.get("stored_as") != "gzip" or dados["stored_bytes"] != corpo.stat().st_size:
            raise ValueError(f"Formato ou tamanho divergente no destino {destino}")
        if executar and not indexada:
            # Recusar até um gzip com SHA físico válido e conteúdo incorreto antes dos recibos.
            abrir_corpo(destino, sha256_esperado=sha)
            _sincronizar(destino)
        return dados["stored_sha256"], dados["stored_bytes"], True
    if indexada or conteudo is None or manifesto.exists():
        raise ValueError(f"Destino incompleto em {destino}")
    comprimido = gzip.compress(conteudo, compresslevel=6, mtime=0)
    armazenado = sha256(comprimido).hexdigest()
    tamanho = len(comprimido)
    # Queda após o primeiro replace: só completar se o gzip for exatamente o esperado.
    if existente and sha256_file(corpo) != armazenado:
        raise ValueError(f"SHA-256 divergente no destino {destino}")
    if executar:
        if not existente:
            _gravar(corpo, comprimido)
        dados = dict(recibo, stored_as="gzip", stored_sha256=armazenado, stored_bytes=tamanho)
        _gravar(manifesto, _json(dados))
    return armazenado, tamanho, False


def _identidade(arquivo: Path) -> tuple[int, int, int]:
    info = arquivo.lstat()
    return info.st_dev, info.st_ino, info.st_ctime_ns


def _origem(
    origem: Path, destino: Path, indexada: bool
) -> tuple[dict[str, Any], bytes | None, tuple[int, int, int] | None]:
    recibo = json.loads((origem / "capture.json").read_bytes())
    original = origem / "values.json"
    if "partition" in recibo and f"t{recibo['partition']['table']}" != destino.parent.name:
        raise ValueError(f"Tabela divergente no recibo em {origem}")
    if recibo.get("partition_sha256", origem.name) != origem.name:
        raise ValueError(f"Chave divergente no recibo em {origem}")
    if original.is_symlink() or destino.resolve() != destino:
        raise ValueError("Origem ou destino com link simbólico")
    if not original.is_file():
        if not indexada:
            raise ValueError(f"Corpo sem localizador em {origem}")
        return recibo, None, None
    info = _identidade(original)
    conteudo = abrir_corpo(origem, sha256_esperado=recibo["sha256"])
    if type(recibo.get("bytes")) is not int or len(conteudo) != recibo["bytes"]:
        raise ValueError(f"Tamanho divergente na origem {origem}")
    return recibo, conteudo, info


def _indexar(lote: Path, chave: str, indice: Localizadores, promocao: PromocaoParticao) -> None:
    atualizadas = {**indice, chave: promocao.localizador()}
    _gravar(lote / INDICE, _json({"versao": 1, "particoes": atualizadas}))
    indice[chave] = atualizadas[chave]


def _liberar_origem(
    promocao: PromocaoParticao,
    info: tuple[int, int, int] | None,
    ao_promover: Callable[[PromocaoParticao], None] | None,
) -> None:
    if ao_promover is not None:
        ao_promover(promocao)
    original = promocao.origem / "values.json"
    if _identidade(original) != info:
        raise ValueError(f"Origem alterada durante a promoção em {promocao.origem}")
    original.unlink()
    _sincronizar(promocao.origem)


def _promover(
    lote: Path,
    origem: Path,
    destino: Path,
    indice: Localizadores,
    *,
    slug: str,
    executar: bool,
    ao_promover: Callable[[PromocaoParticao], None] | None,
    simuladas: dict[Path, str],
) -> tuple[str, int, int]:
    relativo = origem.relative_to(lote)
    if len(relativo.parts) > NIVEIS_INDICE:
        raise ValueError(f"Índice fora do alcance da leitura em {origem}")
    chave = relativo.as_posix()
    entrada = indice.get(chave)
    recibo, conteudo, info = _origem(origem, destino, entrada is not None)
    if not executar and entrada is None and destino in simuladas:
        if simuladas[destino] != recibo["sha256"]:
            raise ValueError(f"SHA-256 divergente no destino previsto {destino}")
        return "repetida", recibo["bytes"], 0

    with _trava_destino(destino) if executar and entrada is None else nullcontext():
        armazenado, tamanho, repetida = _armazenar(
            destino, recibo, conteudo, executar=executar, indexada=entrada is not None
        )
        extras = destino / "recibos" / slug
        if executar and entrada is None:
            _copiar_recibos(origem, extras if repetida else destino, repetida=repetida)
        sha = recibo["sha256"]
        esperado = recibo["bytes"]
        if (executar or repetida) and len(abrir_corpo(destino, sha256_esperado=sha)) != esperado:
            raise ValueError(f"Tamanho descompactado divergente em {destino}")
        promocao = PromocaoParticao(origem, destino, sha, armazenado, tamanho, datetime.now(UTC))
        if entrada is not None:
            localizador = promocao.localizador()
            if any(entrada.get(k) != v for k, v in localizador.items() if k != "promovido_em"):
                raise ValueError(f"Localizador divergente em {origem}")
            if info is None:
                return "ja_promovida", 0, 0
            if executar:
                # O processo anterior pode ter parado entre o replace do índice e o fsync.
                _sincronizar(lote)
            repetida = (extras / "capture.json").is_file()
        elif executar:
            _indexar(lote, chave, indice, promocao)
        else:
            simuladas[destino] = promocao.sha256

    if executar:
        _liberar_origem(promocao, info, ao_promover)
    return (
        "repetida" if repetida else "promovida",
        recibo["bytes"],
        0 if repetida else promocao.stored_bytes,
    )


@contextmanager
def _abrir_diario(caminho: Path | None) -> Iterator[BinaryIO | None]:
    if caminho is None:
        yield None
        return
    if caminho.resolve().name.endswith((".json", ".json.gz")) or (
        caminho.exists() and caminho.stat().st_nlink > 1
    ):
        raise ValueError("O diário deve ser um arquivo separado dos corpos e recibos")
    with caminho.open("ab") as arquivo:
        yield arquivo


def promover_lote(
    lote: Path,
    *,
    destino_raiz: Path,
    executar: bool = False,
    ao_promover: Callable[[PromocaoParticao], None] | None = None,
    diario: Path | None = None,
    simuladas: dict[Path, str] | None = None,
) -> RelatorioLote:
    """Ensaia sem gravar ou promove, contabilizando bytes de origem e gzip novo.

    O chamador pode compartilhar ``simuladas`` entre lotes do mesmo ensaio para
    prever repetições. Em execução, o catálogo é atualizado por ``ao_promover``.
    """
    inicio = perf_counter()
    lote = lote.resolve(strict=True)
    destino_raiz = destino_raiz.resolve()
    relatorio = RelatorioLote(str(lote))
    if simuladas is None:
        simuladas = {}
    with (
        _trava(lote) if executar else nullcontext(),
        _abrir_diario(diario if executar else None) as registro,
    ):
        caminho = lote / INDICE
        indice = ler_indice(caminho) if caminho.exists() else {}
        arquivos, _ = _ler_raiz(lote)
        for origem, tabela, lote_captura in particoes_captura(a.caminho for a in arquivos):
            if lote_captura != lote:
                # Lote aninhado (ex.: recuperacao472/lote-001): promovido só por conta própria,
                # para que cada partição tenha o índice do próprio lote.
                relatorio.de_outro_lote += 1
                continue
            destino = destino_raiz / _SIDRA / tabela / origem.name
            relatorio.particoes += 1
            linha = {"lote": str(lote), "origem": str(origem), "destino": destino.as_uri()}
            try:
                estado, tamanho, gzip_novo = _promover(
                    lote,
                    origem,
                    destino,
                    indice,
                    slug=_slug(lote, lote_captura),
                    executar=executar,
                    ao_promover=ao_promover,
                    simuladas=simuladas,
                )
            except Exception as exc:
                linha.update(estado="erro", motivo=str(exc) or type(exc).__name__)
                relatorio.erros.append(linha)
            else:
                linha["estado"] = estado
                relatorio.promovidas += estado == "promovida"
                relatorio.ja_promovidas += estado == "ja_promovida"
                relatorio.repetidas += estado == "repetida"
                relatorio.bytes_originais += tamanho
                relatorio.bytes_gzip += gzip_novo
            if registro is not None:
                registro.write(_json(linha))
                registro.flush()
    relatorio.duracao_segundos = perf_counter() - inicio
    return relatorio
