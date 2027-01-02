"""Inventário B0 da Bronze, com gravação restrita ao diretório do relatório."""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import zlib
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from os import stat_result
from pathlib import Path
from stat import S_ISREG
from time import perf_counter
from typing import Any, Literal

from odb_ingestion.bronze import QUARANTINE_DIR, sha256_file
from odb_ingestion.corpo import (
    NOMES_CORPO,
    CorpoDivergenteError,
    Localizadores,
    abrir_corpo,
    localizar_promocao,
)

_SIDRA = "ibge-sidra-integral"
_TABELA = re.compile(r"(t[0-9]+)(?:-vars-[0-9a-f]{8})?")
# Nas capturas em lote a pasta da tabela pode ter prefixo ou sufixo (`t2609-history`,
# `preflight-t472-inicial`); o recibo confirma a tabela em `partition.table`.
_TABELA_CAPTURA = re.compile(r"(?:[a-z0-9]+-)*(t[0-9]+)(?:-[a-z0-9]+)*")
_SNAPSHOT = re.compile(r"[0-9]{8}t[0-9]{6}z-[0-9a-f]{8}")
_SHA = re.compile(r"[0-9a-f]{64}")
# Campos do capture.json guardados em `origem` (ADR-0070 §2.2), incluindo os cabeçalhos
# HTTP e as notas de revalidação que alguns recibos registram.
_CAMPOS_ORIGEM = (
    "url",
    "partition",
    "retrieved_at",
    "http_status",
    "headers",
    "headers_original_recorded",
    "headers_note",
    "revalidated_from",
    "reason",
)
_PASTAS_VOLUME = 3
_PASTAS_QUARENTENA = 4


class InventarioInvalidoError(ValueError):
    """Entrada inconsistente para o inventário B0."""


@dataclass(frozen=True)
class _Arquivo:
    caminho: Path
    info: stat_result

    @property
    def inode(self) -> tuple[int, int]:
        return _inode(self.info)


@dataclass(frozen=True)
class _Artefato:
    arquivo: _Arquivo
    source_id: str
    dataset_id: str
    capture_key: str
    sha256: str
    size_bytes: int
    stored_as: Literal["original", "gzip"]
    stored_sha256: str
    sha_conferido: bool
    origem: dict[str, object]
    recibos: tuple[Path, ...] = ()
    lote: Path | None = None

    def linha(self, backup: Path | None, integrado: bool | None) -> dict[str, object]:
        return {
            "source_id": self.source_id,
            "dataset_id": self.dataset_id,
            "capture_key": self.capture_key,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "stored_as": self.stored_as,
            "stored_sha256": self.stored_sha256,
            "stored_bytes": self.arquivo.info.st_size,
            "locator_primary": str(self.arquivo.caminho),
            "locator_backup": str(backup) if backup else None,
            "origem": self.origem,
            "lote": str(self.lote) if self.lote else None,
            "integrado": integrado,
            "sha_conferido": self.sha_conferido,
            "recibos": [str(recibo) for recibo in self.recibos],
        }


def _propagar_erro(erro: OSError) -> None:
    raise erro


def _inode(info: stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _ler_raiz(raiz: Path) -> tuple[list[_Arquivo], list[Path]]:
    arquivos = []
    lakehouses = []
    for pasta, diretorios, nomes in raiz.walk(on_error=_propagar_erro):
        diretorios.sort()
        if (
            "lakehouse" in diretorios
            and pasta.parent.name == "captura"
            and _TABELA.fullmatch(pasta.name)
        ):
            lakehouses.append(pasta / "lakehouse")
        for nome in sorted(nomes):
            caminho = pasta / nome
            info = caminho.lstat()
            if S_ISREG(info.st_mode):
                arquivos.append(_Arquivo(caminho, info))
    return arquivos, lakehouses


def _totais(arquivos: Iterable[_Arquivo]) -> dict[str, int]:
    tamanhos = {arquivo.inode: arquivo.info.st_size for arquivo in arquivos}
    return {"contagem": len(tamanhos), "bytes": sum(tamanhos.values())}


def _json(caminho: Path) -> Any:
    try:
        return json.loads(caminho.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise InventarioInvalidoError(f"JSON inválido em {caminho}") from exc


def _lotes_integrados(caminho: Path | None) -> set[Path] | None:
    if caminho is None:
        return None
    lotes = _json(caminho)
    if not isinstance(lotes, list) or not all(isinstance(lote, str) and lote for lote in lotes):
        raise InventarioInvalidoError(
            "--lotes-integrados deve ser uma lista JSON de caminhos de lote"
        )
    return {Path(lote).resolve() for lote in lotes}


def _integrado(lote: Path | None, lotes: set[Path] | None) -> bool | None:
    return lote in lotes if lote is not None and lotes is not None else None


def _conferir_gzip(caminho: Path, sha: str, tamanho: int, *, legado: bool) -> None:
    if legado:
        # O B0 também aceita gzip anterior ao campo stored_as do manifesto.
        with gzip.open(caminho, "rb") as fluxo:
            obtido = hashlib.file_digest(fluxo, "sha256").hexdigest()
            tamanho_lido = fluxo.tell()
    else:
        try:
            tamanho_lido = len(abrir_corpo(caminho.parent, sha256_esperado=sha))
        except CorpoDivergenteError as exc:
            raise InventarioInvalidoError(
                f"SHA-256 físico ou descompactado diverge: {exc}"
            ) from exc
        obtido = sha
    if (obtido, tamanho_lido) != (sha, tamanho):
        raise InventarioInvalidoError(f"SHA-256 ou tamanho descompactado diverge em {caminho}")


def _metadados_armazenados(
    corpo: _Arquivo, dados: dict[str, Any], sha: str, tamanho: int, conferir_sha: bool
) -> tuple[Literal["original", "gzip"], str]:
    caminho = corpo.caminho
    formato: Literal["original", "gzip"] = (
        "gzip" if caminho.name == "values.json.gz" else "original"
    )
    if dados.get("stored_as", formato) != formato:
        raise InventarioInvalidoError(f"Formato armazenado diverge do recibo em {caminho}")
    tamanho_armazenado = corpo.info.st_size
    esperado = dados.get("stored_sha256", sha if formato == "original" else None)
    if esperado is not None and (not isinstance(esperado, str) or not _SHA.fullmatch(esperado)):
        raise InventarioInvalidoError(f"SHA-256 armazenado inválido em {caminho}")
    if dados.get("stored_bytes", tamanho_armazenado) != tamanho_armazenado:
        raise InventarioInvalidoError(f"Tamanho armazenado diverge do recibo em {caminho}")

    if formato == "original" and (tamanho != tamanho_armazenado or esperado != sha):
        raise InventarioInvalidoError(f"Tamanho ou SHA-256 original diverge do recibo em {caminho}")
    if conferir_sha and formato == "gzip":
        _conferir_gzip(caminho, sha, tamanho, legado="stored_as" not in dados)
        if "stored_as" in dados and esperado is not None:
            return formato, esperado
    armazenado = sha256_file(caminho) if conferir_sha or esperado is None else esperado
    if esperado is not None and armazenado != esperado:
        raise InventarioInvalidoError(f"SHA-256 armazenado diverge do recibo em {caminho}")
    return formato, armazenado


def _particao(
    arquivos: list[_Arquivo], dataset: str, lote: Path | None, conferir_sha: bool
) -> _Artefato | None:
    por_nome = {arquivo.caminho.name: arquivo for arquivo in arquivos}
    recibo = por_nome.get("capture.json")
    corpos = [por_nome[nome] for nome in NOMES_CORPO if nome in por_nome]
    if recibo is None or not corpos:
        return None
    if len(corpos) != 1:
        raise InventarioInvalidoError(f"Partição com dois corpos em {recibo.caminho.parent}")

    dados = _json(recibo.caminho)
    if not isinstance(dados, dict):
        raise InventarioInvalidoError(f"Recibo de captura inválido em {recibo.caminho}")
    chave, sha, tamanho = (dados.get(campo) for campo in ("partition_sha256", "sha256", "bytes"))
    particao = dados.get("partition")
    if (
        not isinstance(chave, str)
        or not _SHA.fullmatch(chave)
        or not isinstance(sha, str)
        or not _SHA.fullmatch(sha)
        or not isinstance(tamanho, int)
        or isinstance(tamanho, bool)
        or tamanho < 0
        or not isinstance(particao, dict)
        or f"t{particao.get('table')}" != dataset
    ):
        raise InventarioInvalidoError(f"Metadados de captura inválidos em {recibo.caminho}")
    corpo = corpos[0]
    formato, armazenado = _metadados_armazenados(corpo, dados, sha, tamanho, conferir_sha)
    return _Artefato(
        corpo,
        _SIDRA,
        dataset,
        chave,
        sha,
        tamanho,
        formato,
        armazenado,
        conferir_sha,
        {campo: dados[campo] for campo in _CAMPOS_ORIGEM if campo in dados},
        (recibo.caminho, *(a.caminho for a in arquivos if a.caminho.match("attempt-*.json"))),
        lote,
    )


def particoes_captura(caminhos: Iterable[Path]) -> Iterator[tuple[Path, str, Path]]:
    """Identifica pasta, tabela canônica e lote inclusive depois da saída do corpo."""
    for caminho in caminhos:
        if caminho.name != "capture.json" or caminho.parent.parent.name != "bronze":
            continue
        tabela = caminho.parents[2]
        if id_tabela := _TABELA_CAPTURA.fullmatch(tabela.name):
            lote = tabela.parent
            yield caminho.parent, id_tabela[1], lote.parent if lote.name == "captura" else lote


def _capturas(
    raiz: Path, arquivos: list[_Arquivo], lakehouses: list[Path], conferir_sha: bool
) -> tuple[list[_Artefato], dict[Path, list[_Arquivo]], set[Path]]:
    particoes: dict[Path, list[_Arquivo]] = defaultdict(list)
    derivados: dict[Path, list[_Arquivo]] = {pasta: [] for pasta in lakehouses}

    for arquivo in arquivos:
        caminho = arquivo.caminho
        if caminho.parent.parent.name == "bronze":
            particoes[caminho.parent].append(arquivo)
        for ancestral in caminho.parents:
            if ancestral in derivados:
                derivados[ancestral].append(arquivo)
                break
            if ancestral == raiz:
                break

    artefatos = []
    promovidas = set()
    indices: dict[Path, Localizadores] = {}
    for pasta, dataset, lote in particoes_captura(a.caminho for a in arquivos):
        artefato = _particao(particoes[pasta], dataset, lote, conferir_sha)
        if artefato is not None:
            artefatos.append(artefato)
            continue
        try:
            if localizar_promocao(pasta, indices=indices) is not None:
                promovidas.add(pasta)
        except (ValueError, KeyError) as exc:
            raise InventarioInvalidoError(f"Localizador inválido em {pasta}: {exc}") from exc
    return artefatos, derivados, promovidas


def _ler_sha_tamanho_gzip(caminho: Path) -> tuple[str, int]:
    """Descompacta em fluxo para obter o SHA-256 e o tamanho do conteúdo original."""
    digest = hashlib.sha256()
    tamanho = 0
    try:
        with gzip.open(caminho, "rb") as fluxo:
            while bloco := fluxo.read(1024 * 1024):
                digest.update(bloco)
                tamanho += len(bloco)
    except (gzip.BadGzipFile, EOFError, zlib.error) as exc:
        raise InventarioInvalidoError(f"Gzip inválido ou incompleto em {caminho}") from exc
    return digest.hexdigest(), tamanho


def _volume(raiz: Path, arquivos: list[_Arquivo], conferir_sha: bool) -> list[_Artefato]:
    artefatos = []
    particoes: dict[Path, list[_Arquivo]] = defaultdict(list)
    recibos: dict[Path, list[Path]] = defaultdict(list)
    originais = {arquivo.caminho for arquivo in arquivos}
    for arquivo in arquivos:
        relativo = arquivo.caminho.relative_to(raiz)
        pastas = relativo.parts[:-1]
        if (
            len(pastas) == _PASTAS_VOLUME + 2
            and pastas[0] == _SIDRA
            and pastas[_PASTAS_VOLUME] == "recibos"
            and (relativo.name == "capture.json" or relativo.match("attempt-*.json"))
        ):
            recibos[arquivo.caminho.parents[2]].append(arquivo.caminho)
            continue
        if len(pastas) == _PASTAS_VOLUME and pastas[0] == _SIDRA and _TABELA.fullmatch(pastas[1]):
            particoes[arquivo.caminho.parent].append(arquivo)
            continue
        if len(pastas) == _PASTAS_QUARENTENA and pastas[2] == QUARANTINE_DIR:
            pastas = (*pastas[:2], pastas[3])
        if len(pastas) == _PASTAS_VOLUME and _SNAPSHOT.fullmatch(pastas[2]):
            # Só o JSON que a B4 comprimiu; um .gz original de outra fonte segue como artefato.
            if relativo.name.endswith(".json.gz"):
                original = arquivo.caminho.with_name(relativo.name.removesuffix(".gz"))
                if original in originais:
                    # Janela da compressão (B4): inventaria o original e ignora o .gz ao lado.
                    continue
                sha_fisico = sha256_file(arquivo.caminho)
                sha, tamanho = _ler_sha_tamanho_gzip(arquivo.caminho)
                artefatos.append(
                    _Artefato(
                        arquivo,
                        pastas[0],
                        pastas[1],
                        Path(*relativo.parts[2:-1], original.name).as_posix(),
                        sha,
                        tamanho,
                        "gzip",
                        sha_fisico,
                        True,
                        {},
                    )
                )
                continue
            sha = sha256_file(arquivo.caminho)
            artefatos.append(
                _Artefato(
                    arquivo,
                    pastas[0],
                    pastas[1],
                    Path(*relativo.parts[2:]).as_posix(),
                    sha,
                    arquivo.info.st_size,
                    "original",
                    sha,
                    True,
                    {},
                )
            )
    for pasta, itens in particoes.items():
        artefato = _particao(itens, pasta.parent.name, None, conferir_sha)
        if artefato is not None:
            artefatos.append(replace(artefato, recibos=(*artefato.recibos, *recibos[pasta])))
    return artefatos


def _diretorio(caminho: Path) -> Path:
    resolvido = caminho.resolve(strict=True)
    if not resolvido.is_dir():
        raise InventarioInvalidoError(f"Raiz deve ser um diretório em {caminho}")
    return resolvido


def _validar_saida(saida: Path, raizes: Iterable[Path]) -> Path:
    resolvida = saida.resolve()
    ancestrais = {_inode(p.stat()) for p in resolvida.parents if p.exists()}
    if any(resolvida.is_relative_to(raiz) or _inode(raiz.stat()) in ancestrais for raiz in raizes):
        raise InventarioInvalidoError("--saida deve ficar fora das raízes inspecionadas")
    if saida.exists(follow_symlinks=False):
        raise InventarioInvalidoError("--saida deve ser um diretório novo")
    return resolvida


def _jsonl(caminho: Path, linhas: Iterable[dict[str, object]]) -> None:
    with caminho.open("x", encoding="utf-8") as destino:
        for linha in linhas:
            destino.write(json.dumps(linha, ensure_ascii=False) + "\n")


def inventariar(
    *,
    capturas: Iterable[Path],
    bronze: Path,
    saida: Path,
    backup: Path | None = None,
    lotes_integrados: Path | None = None,
    conferir_sha: bool = False,
) -> None:
    """Publica o resumo após os JSONL.

    Os totais por raiz incluem todos os arquivos regulares. As classes medem
    corpos primários e derivados, e a classe de repetidos se sobrepõe às classes
    de originais. O backup fornece localizadores para os corpos primários.
    """
    inicio = perf_counter()
    raizes_capturas = dict.fromkeys(_diretorio(raiz) for raiz in capturas)
    raiz_bronze = _diretorio(bronze)
    raiz_backup = _diretorio(backup) if backup is not None else None
    caminhos = dict.fromkeys([*raizes_capturas, raiz_bronze])
    if raiz_backup is not None:
        caminhos[raiz_backup] = None
    _validar_saida(saida, caminhos)
    lotes = _lotes_integrados(lotes_integrados)
    leituras = {raiz: _ler_raiz(raiz) for raiz in caminhos}
    raizes = {raiz: leitura[0] for raiz, leitura in leituras.items()}
    artefatos = {
        a.arquivo.caminho: a for a in _volume(raiz_bronze, raizes[raiz_bronze], conferir_sha)
    }
    derivados: dict[Path, list[_Arquivo]] = {}
    promovidas: set[Path] = set()
    for raiz in raizes_capturas:
        capturados, gerados, referencias = _capturas(raiz, *leituras[raiz], conferir_sha)
        promovidas.update(referencias)
        artefatos.update((a.arquivo.caminho, a) for a in capturados)
        derivados.update(gerados)

    copias: dict[str, list[_Artefato]] = defaultdict(list)
    if raiz_backup is not None:
        for copia in _volume(raiz_backup, raizes[raiz_backup], conferir_sha):
            copias[copia.sha256].append(copia)

    grupos: dict[str, list[_Arquivo]] = defaultdict(list)
    originais: dict[bool, list[_Arquivo]] = {False: [], True: []}
    linhas_artefatos = []
    for artefato in artefatos.values():
        arquivo = artefato.arquivo
        grupos[artefato.sha256].append(arquivo)
        local_backup = next(
            (
                a.arquivo.caminho
                for a in copias.get(artefato.sha256, ())
                if a.arquivo.inode != arquivo.inode
            ),
            None,
        )
        originais[local_backup is not None].append(arquivo)
        linhas_artefatos.append(artefato.linha(local_backup, _integrado(artefato.lote, lotes)))

    linhas_derivados: list[dict[str, object]] = []
    for pasta, itens in derivados.items():
        lote = pasta.parents[2]
        integrado = _integrado(lote, lotes)
        linhas_derivados.append(
            {
                "caminho": str(pasta),
                "lote": str(lote),
                "integrado": integrado,
                "candidato_b1": integrado is True,
                **_totais(itens),
            }
        )

    repetidos = {sha: itens for sha, itens in grupos.items() if len(itens) > 1}
    saida = _validar_saida(saida, caminhos)
    saida.mkdir()
    _jsonl(saida / "artefatos.jsonl", linhas_artefatos)
    _jsonl(saida / "derivados.jsonl", linhas_derivados)
    _jsonl(
        saida / "repetidos.jsonl",
        (
            {"sha256": sha, "caminhos": sorted(str(a.caminho) for a in itens), **_totais(itens)}
            for sha, itens in sorted(repetidos.items())
        ),
    )
    classes = {
        "original_sem_segunda_copia": _totais(originais[False]),
        "original_com_backup": _totais(originais[True]),
        "derivado": _totais(a for itens in derivados.values() for a in itens),
        "repetido": _totais(a for itens in repetidos.values() for a in itens),
    }
    if promovidas:
        # Os bytes e o artefato pertencem somente ao volume Bronze.
        classes["promovida"] = {"contagem": len(promovidas), "bytes": 0}
    resumo = {
        "raizes": {str(raiz): _totais(itens) for raiz, itens in raizes.items()},
        "total": _totais(arquivo for itens in raizes.values() for arquivo in itens),
        "classes": classes,
        "duracao_segundos": perf_counter() - inicio,
        "codigo_sha256": sha256_file(Path(__file__)),
        "gerado_em": datetime.now(UTC).isoformat(),
    }
    with (saida / "resumo.json").open("x", encoding="utf-8") as destino:
        json.dump(resumo, destino, ensure_ascii=False, indent=2)
        destino.write("\n")
