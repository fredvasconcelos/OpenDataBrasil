"""Backup da Bronze em outro meio, com manifesto, releitura e restauração (ADR-0070, B5).

Um conjunto de backup é um diretório com fatias ``fatia-NNNN.tar`` (formato PAX, sem
compressão extra: o conteúdo já vem comprimido quando vale a pena), um ``manifesto.jsonl``
com nome, tamanho, SHA-256 e fatia de cada arquivo, um ``resumo.json`` e um ``SHA256SUMS``
das fatias e do manifesto. Poucos arquivos grandes atravessam bem um disco exFAT montado
no WSL, que não guarda permissões nem aceita todo nome de arquivo.

O conjunto é gravado em ``<nome>.parcial`` e só ganha o nome final depois de tudo escrito
e sincronizado. Um conjunto existente nunca é sobrescrito. A conferência relê cada fatia
inteira e compara cada arquivo com o manifesto; a restauração extrai por prefixo, recusa
caminhos fora do alvo e confere o SHA de cada arquivo restaurado.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import shutil
import stat
import tarfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import IO, Any, cast

MANIFESTO = "manifesto.jsonl"
LINKS = "links.jsonl"
RESUMO = "resumo.json"
SOMAS = "SHA256SUMS"
FATIA_PADRAO = 4 * 1024**3
_BLOCO = 1024 * 1024
_TAMANHO_SHA = 64


class BackupInvalidoError(ValueError):
    """Entrada, destino ou conjunto de backup inválido."""


class ArquivoMudouError(BackupInvalidoError):
    """Um arquivo de origem mudou enquanto era copiado."""


@dataclass(frozen=True)
class Entrada:
    """Arquivo de origem e o nome que recebe dentro do conjunto."""

    origem: Path
    nome: str
    bytes: int


@dataclass
class RelatorioGravacao:
    """Resultado da gravação (ou do ensaio) de um conjunto."""

    conjunto: str
    executado: bool
    arquivos: int = 0
    bytes: int = 0
    fatias: int = 0
    links: int = 0
    duracao_segundos: float = 0.0


@dataclass
class RelatorioConferencia:
    """Resultado da releitura integral de um conjunto."""

    conjunto: str
    arquivos: int = 0
    bytes: int = 0
    fatias: int = 0
    conferidos: int = 0
    divergentes: list[str] = field(default_factory=list)
    ausentes: list[str] = field(default_factory=list)
    inesperados: list[str] = field(default_factory=list)
    fatias_divergentes: list[str] = field(default_factory=list)
    duracao_segundos: float = 0.0

    @property
    def ok(self) -> bool:
        return (
            not (self.divergentes or self.ausentes or self.inesperados or self.fatias_divergentes)
            and self.conferidos == self.arquivos
        )


@dataclass
class RelatorioRestauracao:
    """Resultado da restauração de um prefixo."""

    prefixo: str
    alvo: str
    arquivos: int = 0
    bytes: int = 0


def _nome_valido(nome: str) -> str:
    caminho = PurePosixPath(nome)
    if caminho.is_absolute() or not caminho.parts or ".." in caminho.parts:
        raise BackupInvalidoError(f"Nome inválido no conjunto: {nome!r}")
    return caminho.as_posix()


def _excluido(nome: str, excluir: Sequence[str]) -> bool:
    return any(nome == e.rstrip("/") or nome.startswith(e.rstrip("/") + "/") for e in excluir)


def listar_arquivos(
    raizes: Mapping[str, Path],
    *,
    incluir: Sequence[str] = (),
    excluir: Sequence[str] = (),
    links: list[dict[str, str]] | None = None,
) -> list[Entrada]:
    """Lista os arquivos regulares das raízes, em ordem, como ``rotulo/caminho``.

    ``incluir`` restringe pelo nome do arquivo (padrões ``fnmatch``); vazio inclui tudo.
    Links simbólicos nunca são seguidos: sem ``links`` são recusados; com uma lista, cada
    link é anotado nela (``nome`` e ``alvo``) para ir ao ``links.jsonl`` do conjunto.
    Arquivos especiais são sempre recusados. ``excluir`` tira pastas ou arquivos inteiros
    pelo nome no conjunto (``rotulo/caminho``), por exemplo um lote ainda em captura.
    """
    entradas: list[Entrada] = []
    for rotulo, raiz_dada in sorted(raizes.items()):
        _nome_valido(rotulo)
        if "/" in rotulo:
            raise BackupInvalidoError(f"Rótulo de raiz com barra: {rotulo!r}")
        raiz = Path(raiz_dada)
        if not raiz.is_dir() or raiz.is_symlink():
            raise BackupInvalidoError(f"Raiz ausente ou link: {raiz}")
        for atual, dirs, todos in os.walk(raiz):
            base = Path(atual).relative_to(raiz).as_posix()
            prefixo = rotulo if base == "." else f"{rotulo}/{base}"
            dirs[:] = sorted(d for d in dirs if not _excluido(f"{prefixo}/{d}", excluir))
            arquivos = [a for a in todos if not _excluido(f"{prefixo}/{a}", excluir)]
            for nome in sorted(arquivos + [d for d in dirs if (Path(atual) / d).is_symlink()]):
                caminho = Path(atual) / nome
                info = caminho.lstat()
                if stat.S_ISLNK(info.st_mode):
                    if links is None:
                        raise BackupInvalidoError(f"Link simbólico na origem: {caminho}")
                    relativo = caminho.relative_to(raiz).as_posix()
                    links.append(
                        {"nome": _nome_valido(f"{rotulo}/{relativo}"), "alvo": os.readlink(caminho)}
                    )
                    continue
                if not stat.S_ISREG(info.st_mode):
                    raise BackupInvalidoError(f"Arquivo especial na origem: {caminho}")
                if incluir and not any(fnmatch.fnmatchcase(nome, p) for p in incluir):
                    continue
                relativo = caminho.relative_to(raiz).as_posix()
                entradas.append(
                    Entrada(caminho, _nome_valido(f"{rotulo}/{relativo}"), info.st_size)
                )
    entradas.sort(key=lambda e: e.nome)
    if links is not None:
        links.sort(key=lambda link: link["nome"])
    return entradas


class _LeitorComHash:
    def __init__(self, arquivo: IO[bytes]) -> None:
        self._arquivo = arquivo
        self.hash = hashlib.sha256()
        self.lidos = 0

    def read(self, n: int = -1) -> bytes:
        dados = self._arquivo.read(n)
        self.hash.update(dados)
        self.lidos += len(dados)
        return dados


class _EscritorComHash:
    def __init__(self, arquivo: IO[bytes]) -> None:
        self._arquivo = arquivo
        self.hash = hashlib.sha256()
        self._posicao = 0

    def write(self, dados: bytes) -> int:
        self._arquivo.write(dados)
        self.hash.update(dados)
        self._posicao += len(dados)
        return len(dados)

    def tell(self) -> int:
        return self._posicao

    def flush(self) -> None:
        self._arquivo.flush()


def _sincronizar(caminho: Path) -> None:
    fd = os.open(caminho, os.O_RDONLY)
    try:
        os.fsync(fd)
    except OSError:
        # Alguns sistemas montados (9p/drvfs) recusam fsync em diretório.
        pass
    finally:
        os.close(fd)


def _agora() -> str:
    return datetime.now(UTC).isoformat()


def gravar_conjunto(
    entradas: Sequence[Entrada],
    destino: Path,
    *,
    nome: str,
    executar: bool = False,
    fatia_bytes: int = FATIA_PADRAO,
    links: Sequence[Mapping[str, str]] = (),
) -> RelatorioGravacao:
    """Grava as entradas no conjunto ``destino/nome``; sem ``executar``, só mede.

    ``links`` (de :func:`listar_arquivos`) vão para ``links.jsonl``, sem serem seguidos.
    """
    inicio = datetime.now(UTC)
    if "/" in nome or nome in {"", ".", ".."} or nome.endswith(".parcial"):
        raise BackupInvalidoError(f"Nome de conjunto inválido: {nome!r}")
    if fatia_bytes <= 0:
        raise BackupInvalidoError("O tamanho da fatia precisa ser positivo.")
    nomes = [e.nome for e in entradas]
    if len(set(nomes)) != len(nomes):
        raise BackupInvalidoError("Há nomes repetidos entre as entradas.")
    final = destino / nome
    parcial = destino / f"{nome}.parcial"
    if final.exists() or parcial.exists():
        raise BackupInvalidoError(f"O conjunto já existe: {final} (ou {parcial})")
    relatorio = RelatorioGravacao(conjunto=str(final), executado=executar)
    relatorio.arquivos = len(entradas)
    relatorio.bytes = sum(e.bytes for e in entradas)
    relatorio.fatias = len(_planejar_fatias(entradas, fatia_bytes))
    relatorio.links = len(links)
    if set(nomes) & {link["nome"] for link in links}:
        raise BackupInvalidoError("Um link tem o mesmo nome de um arquivo.")
    if not executar:
        return relatorio
    if not destino.is_dir():
        raise BackupInvalidoError(f"Destino ausente: {destino}")

    parcial.mkdir()
    try:
        somas = _gravar_fatias(parcial, entradas, fatia_bytes)
        _gravar_controle(parcial, nome, relatorio, somas, links)
        _sincronizar(parcial)
    except BaseException:
        # Só a cópia incompleta desta chamada é apagada; a origem nunca é tocada.
        shutil.rmtree(parcial, ignore_errors=True)
        raise
    parcial.rename(final)
    _sincronizar(destino)
    relatorio.duracao_segundos = (datetime.now(UTC) - inicio).total_seconds()
    return relatorio


def _gravar_fatias(parcial: Path, entradas: Sequence[Entrada], fatia_bytes: int) -> dict[str, str]:
    """Grava as fatias e o manifesto; devolve o SHA de cada fatia."""
    somas: dict[str, str] = {}
    with (parcial / MANIFESTO).open("w", encoding="utf-8") as manifesto:
        for indice, grupo in enumerate(_planejar_fatias(entradas, fatia_bytes), start=1):
            nome_fatia = f"fatia-{indice:04d}.tar"
            caminho_fatia = parcial / nome_fatia
            with caminho_fatia.open("xb") as bruto:
                escritor = _EscritorComHash(bruto)
                with tarfile.TarFile(
                    fileobj=cast(IO[bytes], escritor), mode="w", format=tarfile.PAX_FORMAT
                ) as tar:
                    for entrada in grupo:
                        sha = _adicionar(tar, entrada)
                        linha = {
                            "nome": entrada.nome,
                            "bytes": entrada.bytes,
                            "sha256": sha,
                            "fatia": nome_fatia,
                        }
                        manifesto.write(json.dumps(linha, ensure_ascii=False) + "\n")
                escritor.flush()
                bruto.flush()
                os.fsync(bruto.fileno())
            somas[nome_fatia] = escritor.hash.hexdigest()
        manifesto.flush()
        os.fsync(manifesto.fileno())
    return somas


def _gravar_controle(
    parcial: Path,
    nome: str,
    relatorio: RelatorioGravacao,
    somas: dict[str, str],
    links: Sequence[Mapping[str, str]],
) -> None:
    """Grava links, resumo e ``SHA256SUMS`` depois das fatias e do manifesto."""
    somas[MANIFESTO] = _sha_arquivo(parcial / MANIFESTO)
    if links:
        linhas = (
            json.dumps(
                {"nome": _nome_valido(link["nome"]), "alvo": link["alvo"]}, ensure_ascii=False
            )
            + "\n"
            for link in links
        )
        _gravar_texto(parcial / LINKS, "".join(linhas))
        somas[LINKS] = _sha_arquivo(parcial / LINKS)
    resumo = {
        "versao": 1,
        "conjunto": nome,
        "arquivos": relatorio.arquivos,
        "bytes": relatorio.bytes,
        "fatias": relatorio.fatias,
        "links": relatorio.links,
        "gravado_em": _agora(),
    }
    _gravar_texto(parcial / RESUMO, json.dumps(resumo, ensure_ascii=False, indent=1) + "\n")
    somas[RESUMO] = _sha_arquivo(parcial / RESUMO)
    _gravar_texto(parcial / SOMAS, "".join(f"{sha}  {arq}\n" for arq, sha in sorted(somas.items())))


def _planejar_fatias(entradas: Sequence[Entrada], fatia_bytes: int) -> list[list[Entrada]]:
    fatias: list[list[Entrada]] = []
    atual: list[Entrada] = []
    tamanho = 0
    for entrada in entradas:
        if atual and tamanho + entrada.bytes > fatia_bytes:
            fatias.append(atual)
            atual, tamanho = [], 0
        atual.append(entrada)
        tamanho += entrada.bytes
    if atual:
        fatias.append(atual)
    return fatias


def _adicionar(tar: tarfile.TarFile, entrada: Entrada) -> str:
    with entrada.origem.open("rb") as arquivo:
        antes = os.fstat(arquivo.fileno())
        if antes.st_size != entrada.bytes:
            raise ArquivoMudouError(f"Tamanho mudou desde a listagem: {entrada.origem}")
        info = tarfile.TarInfo(entrada.nome)
        info.size = antes.st_size
        info.mtime = int(antes.st_mtime)
        info.mode = 0o644
        leitor = _LeitorComHash(arquivo)
        tar.addfile(info, cast(IO[bytes], leitor))
        depois = os.fstat(arquivo.fileno())
    if (
        leitor.lidos != entrada.bytes
        or depois.st_size != antes.st_size
        or depois.st_mtime_ns != antes.st_mtime_ns
    ):
        raise ArquivoMudouError(f"Arquivo mudou durante a cópia: {entrada.origem}")
    return leitor.hash.hexdigest()


def _gravar_texto(caminho: Path, texto: str) -> None:
    with caminho.open("x", encoding="utf-8") as arquivo:
        arquivo.write(texto)
        arquivo.flush()
        os.fsync(arquivo.fileno())


def _sha_arquivo(caminho: Path) -> str:
    h = hashlib.sha256()
    with caminho.open("rb") as arquivo:
        while bloco := arquivo.read(_BLOCO):
            h.update(bloco)
    return h.hexdigest()


def ler_somas(conjunto: Path) -> dict[str, str]:
    """Lê o ``SHA256SUMS`` do conjunto."""
    somas: dict[str, str] = {}
    for linha in (conjunto / SOMAS).read_text(encoding="utf-8").splitlines():
        sha, _, arquivo = linha.partition("  ")
        if len(sha) != _TAMANHO_SHA or not arquivo or "/" in arquivo:
            raise BackupInvalidoError(f"Linha inválida em {SOMAS}: {linha!r}")
        somas[arquivo] = sha
    return somas


def ler_manifesto(conjunto: Path) -> dict[str, dict[str, object]]:
    """Lê o manifesto do conjunto, indexado pelo nome do arquivo."""
    linhas: dict[str, dict[str, object]] = {}
    with (conjunto / MANIFESTO).open(encoding="utf-8") as manifesto:
        for linha in manifesto:
            dados = json.loads(linha)
            nome = _nome_valido(str(dados["nome"]))
            if nome in linhas:
                raise BackupInvalidoError(f"Nome repetido no manifesto: {nome}")
            linhas[nome] = dados
    return linhas


def conferir_conjunto(conjunto: Path) -> RelatorioConferencia:
    """Relê todas as fatias e compara cada arquivo e cada fatia com o registrado."""
    inicio = datetime.now(UTC)
    somas = ler_somas(conjunto)
    relatorio = RelatorioConferencia(conjunto=str(conjunto))
    controle = [MANIFESTO, RESUMO] + ([LINKS] if LINKS in somas else [])
    for arquivo in controle:
        if not (conjunto / arquivo).is_file() or _sha_arquivo(conjunto / arquivo) != somas.get(
            arquivo
        ):
            relatorio.fatias_divergentes.append(arquivo)
    manifesto = ler_manifesto(conjunto)
    relatorio.arquivos = len(manifesto)
    relatorio.bytes = sum(int(str(d["bytes"])) for d in manifesto.values())
    fatias = sorted(a for a in somas if a.startswith("fatia-"))
    relatorio.fatias = len(fatias)
    vistos: set[str] = set()
    for nome_fatia in fatias:
        with (conjunto / nome_fatia).open("rb") as bruto:
            leitor = _LeitorComHash(bruto)
            for membro, sha in _membros(leitor):
                esperado = manifesto.get(membro.name)
                if esperado is None or membro.name in vistos:
                    relatorio.inesperados.append(membro.name)
                    continue
                vistos.add(membro.name)
                if (
                    sha != esperado["sha256"]
                    or membro.size != esperado["bytes"]
                    or esperado["fatia"] != nome_fatia
                ):
                    relatorio.divergentes.append(membro.name)
                else:
                    relatorio.conferidos += 1
            while leitor.read(_BLOCO):
                pass
        if leitor.hash.hexdigest() != somas[nome_fatia]:
            relatorio.fatias_divergentes.append(nome_fatia)
    relatorio.ausentes = sorted(set(manifesto) - vistos)
    relatorio.duracao_segundos = (datetime.now(UTC) - inicio).total_seconds()
    return relatorio


def _membros(leitor: _LeitorComHash) -> Iterator[tuple[tarfile.TarInfo, str]]:
    with tarfile.open(fileobj=cast(IO[bytes], leitor), mode="r|") as tar:
        for membro in tar:
            if not membro.isfile():
                raise BackupInvalidoError(f"Membro que não é arquivo: {membro.name}")
            _nome_valido(membro.name)
            corpo = tar.extractfile(membro)
            if corpo is None:
                raise BackupInvalidoError(f"Membro sem corpo: {membro.name}")
            h = hashlib.sha256()
            while bloco := corpo.read(_BLOCO):
                h.update(bloco)
            yield membro, h.hexdigest()


def restaurar_prefixo(conjunto: Path, *, prefixo: str, alvo: Path) -> RelatorioRestauracao:
    """Extrai os arquivos cujo nome começa por ``prefixo`` para ``alvo`` e confere o SHA."""
    if alvo.exists() and any(alvo.iterdir()):
        raise BackupInvalidoError(f"O alvo da restauração precisa estar vazio: {alvo}")
    manifesto = ler_manifesto(conjunto)
    escolhidos = {n: d for n, d in manifesto.items() if n.startswith(prefixo)}
    if not escolhidos:
        raise BackupInvalidoError(f"Nenhum arquivo do conjunto começa por {prefixo!r}")
    alvo.mkdir(parents=True, exist_ok=True)
    raiz = alvo.resolve()
    relatorio = RelatorioRestauracao(prefixo=prefixo, alvo=str(alvo))
    fatias = sorted({str(d["fatia"]) for d in escolhidos.values()})
    for nome_fatia in fatias:
        with tarfile.open(conjunto / nome_fatia, mode="r|") as tar:
            for membro in tar:
                if membro.name not in escolhidos:
                    continue
                if not membro.isfile():
                    raise BackupInvalidoError(f"Membro que não é arquivo: {membro.name}")
                destino = (raiz / _nome_valido(membro.name)).resolve()
                if raiz not in destino.parents:
                    raise BackupInvalidoError(f"Caminho fora do alvo: {membro.name}")
                destino.parent.mkdir(parents=True, exist_ok=True)
                corpo = tar.extractfile(membro)
                if corpo is None:
                    raise BackupInvalidoError(f"Membro sem corpo: {membro.name}")
                h = hashlib.sha256()
                with destino.open("xb") as saida:
                    while bloco := corpo.read(_BLOCO):
                        h.update(bloco)
                        saida.write(bloco)
                if h.hexdigest() != escolhidos[membro.name]["sha256"]:
                    raise BackupInvalidoError(f"SHA divergente ao restaurar: {membro.name}")
                relatorio.arquivos += 1
                relatorio.bytes += membro.size
    if relatorio.arquivos != len(escolhidos):
        raise BackupInvalidoError(
            f"Restaurados {relatorio.arquivos} de {len(escolhidos)} arquivos de {prefixo!r}"
        )
    return relatorio


def comparar_esperados(
    conjunto: Path, esperados: Iterable[tuple[str, str]]
) -> dict[str, list[str]]:
    """Compara pares (nome, SHA) vindos de fora, como o catálogo, com o manifesto."""
    manifesto = ler_manifesto(conjunto)
    ausentes: list[str] = []
    divergentes: list[str] = []
    for nome, sha in esperados:
        dados = manifesto.get(nome)
        if dados is None:
            ausentes.append(nome)
        elif dados["sha256"] != sha:
            divergentes.append(nome)
    return {"ausentes": ausentes, "divergentes": divergentes}


def como_dict(relatorio: object) -> dict[str, object]:
    """Serializa um relatório para JSON."""
    dados: dict[str, object] = asdict(cast(Any, relatorio))
    if isinstance(relatorio, RelatorioConferencia):
        dados["ok"] = relatorio.ok
    return dados
