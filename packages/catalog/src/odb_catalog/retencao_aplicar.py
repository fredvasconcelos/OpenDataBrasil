"""Aplicação por tabela de uma lista aprovada da Gold (ADR-0069, onda R1)."""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
from collections import defaultdict
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from stat import S_ISREG
from tempfile import NamedTemporaryFile
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from odb_catalog import retencao_gold as gold
from odb_catalog.publication import PublicationError, PublicationService
from odb_catalog.retencao_gold import RetencaoError
from odb_common.locking import lock_key
from odb_ingestion.bronze import sha256_file
from odb_lakehouse import DeltaReader

type Registro = dict[str, Any]
type Grupo = dict[Path, list[Arquivo]]


def _json(valor: object) -> bytes:
    return json.dumps(valor, sort_keys=True, ensure_ascii=False, default=str).encode()


def _linha(linha: bytes) -> Registro:
    valor = json.loads(linha)
    if not isinstance(valor, dict):
        raise RetencaoError("Linha inválida no inventário.")
    return valor


@dataclass(frozen=True)
class Arquivo:
    caminho: Path
    tabela: Path
    classe: str
    releases: tuple[str, ...]
    tamanho: int
    mtime_ns: int
    sha256: str | None

    @property
    def log(self) -> bool:
        return "_delta_log" in self.caminho.relative_to(self.tabela).parts

    def conferir(self, info: os.stat_result) -> None:
        if not S_ISREG(info.st_mode) or (info.st_size, info.st_mtime_ns) != (
            self.tamanho,
            self.mtime_ns,
        ):
            raise RetencaoError(f"Tipo, bytes ou mtime_ns divergente: {self.caminho}")


def _arquivo(linha: Registro, raiz: Path) -> Arquivo:
    caminho, tabela = Path(linha["caminho"]), Path(linha["tabela"])
    if (
        raiz not in tabela.parents
        or tabela not in caminho.parents
        or ".." in caminho.parts
        or caminho.resolve() != caminho
        or "_delta_log" in tabela.parts
    ):
        raise RetencaoError(f"Caminho fora da Gold ou com link: {caminho}")
    item = Arquivo(
        caminho,
        tabela,
        linha["classe"],
        tuple(linha["releases"]),
        linha["bytes"],
        linha["mtime_ns"],
        linha.get("sha256"),
    )
    if item.classe == "sobra_de_versao" and item.log:
        raise RetencaoError("Sobra de versão não pode incluir _delta_log.")
    return item


def _lotes(lista: bytes, relatorio: Path, raiz: Path) -> dict[Path, Grupo]:
    """Um lote é a pasta que contém as tabelas (ex.: combinado/<release>/, sidra_nativo/).

    Refazer o inventário por tabela custaria ~40 s x milhares de tabelas; por pasta, são
    poucas dezenas de lotes, e a bateria da API cabe entre eles (ADR-0069, §2.6).
    """
    with (relatorio / "elegiveis.jsonl").open("rb") as arquivo:
        elegiveis = {_json(_linha(linha)) for linha in arquivo}
    vistos: set[Path] = set()
    lotes: dict[Path, list[Arquivo]] = defaultdict(list)
    for entrada in lista.splitlines():
        linha = _linha(entrada)
        if _json(linha) not in elegiveis:
            raise RetencaoError("Linha da lista ausente em elegiveis.jsonl.")
        item = _arquivo(linha, raiz)
        if item.caminho in vistos:
            raise RetencaoError(f"Caminho repetido: {item.caminho}")
        vistos.add(item.caminho)
        lotes[item.tabela].append(item)
    grupos: dict[Path, Grupo] = defaultdict(dict)
    for tabela, lote in lotes.items():
        lote.sort(key=lambda a: (a.log, str(a.caminho)))
        grupos[tabela.parent][tabela] = lote
    return {g: dict(sorted(t.items(), key=lambda kv: str(kv[0]))) for g, t in grupos.items()}


def _anotar(destino: Path, linha: Registro) -> None:
    with destino.open("ab") as arquivo:
        arquivo.write(_json(linha) + b"\n")
        arquivo.flush()
        os.fsync(arquivo.fileno())


@dataclass
class Diario:
    pasta: Path
    estado: Registro
    descritor: int

    def salvar(self) -> None:
        with NamedTemporaryFile(dir=self.pasta, delete=False) as temporario:
            temporario.write(_json(self.estado) + b"\n")
            temporario.flush()
            os.fsync(temporario.fileno())
        os.replace(temporario.name, self.pasta / "estado.json")
        os.fsync(self.descritor)

    def iniciar(self, identidade: Registro) -> None:
        caminho = self.pasta / "estado.json"
        if caminho.exists():
            self.estado = json.loads(caminho.read_bytes())
            for chave, valor in identidade.items():
                if self.estado.get(chave) != valor:
                    raise RetencaoError(f"Retomada com {chave} diferente do estado.json.")
        else:
            if any(self.pasta.iterdir()):
                raise RetencaoError("Registro não vazio sem estado.json.")
            self.estado = {**identidade, "lotes_feitos": [], "ensaiados": [], "avisos": []}
            self.salvar()
        for nome in ("aplicados.jsonl", "lotes.jsonl", "nao_marcados.jsonl"):
            with (self.pasta / nome).open("ab"):
                pass
        os.fsync(self.descritor)

    def aplicados(self) -> dict[Path, Registro]:
        resultado: dict[Path, Registro] = {}
        with (self.pasta / "aplicados.jsonl").open("rb") as arquivo:
            while linha := arquivo.readline():
                registro = json.loads(linha)
                registro["fim"] = arquivo.tell()
                resultado[Path(registro["caminho"])] = registro
        return resultado

    def nao_marcados(self, tabela: Path, releases: list[str]) -> None:
        destino = self.pasta / "nao_marcados.jsonl"
        with destino.open("rb") as arquivo:
            anotados = {
                r["release_id"]
                for linha in arquivo
                if (r := _linha(linha))["tabela"] == str(tabela)
            }
        for rid in releases:
            if rid not in anotados:
                _anotar(destino, {"release_id": rid, "tabela": tabela})

    def apagar(self, item: Arquivo, pasta: int | None, sha: str, anterior: Registro | None) -> None:
        # O estado é o último campo e ocupa largura fixa. Só ele muda após o unlink.
        # Assim há uma linha por arquivo, sem reescrever o inventário a cada remoção.
        destino = self.pasta / "aplicados.jsonl"
        if anterior is None:
            linha = _json(
                {
                    "caminho": item.caminho,
                    "tabela": item.tabela,
                    "bytes": item.tamanho,
                    "sha256": sha,
                }
            )
            with destino.open("ab") as arquivo:
                arquivo.write(linha[:-1] + b', "estado": "apagando"}\n')
                arquivo.flush()
                os.fsync(arquivo.fileno())
                fim = arquivo.tell()
        else:
            fim = anterior["fim"]
        if pasta is not None:
            os.unlink(item.caminho.name, dir_fd=pasta)
            os.fsync(pasta)
        with destino.open("r+b") as arquivo:
            arquivo.seek(fim - len(b'"apagando"}\n'))
            arquivo.write(b'"apagado" ')
            arquivo.flush()
            os.fsync(arquivo.fileno())


@contextmanager
def _diario(pasta: Path, raizes: Sequence[Path]) -> Iterator[Diario]:
    pasta = pasta.resolve()
    for raiz in raizes:
        if pasta.is_relative_to(raiz) or (
            raiz.exists() and any(p.exists() and raiz.samefile(p) for p in (pasta, *pasta.parents))
        ):
            raise RetencaoError("--registro deve ficar fora da Gold.")
    pasta.mkdir(parents=True, exist_ok=True)
    fd = os.open(pasta, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RetencaoError("Registro em uso.") from exc
        for arquivo in pasta.iterdir():
            info = arquivo.lstat()
            if not S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise RetencaoError(f"Entrada insegura no registro: {arquivo}")
        yield Diario(pasta, {}, fd)
    finally:
        os.close(fd)


@contextmanager
def _diretorio(raiz: Path, pasta: Path) -> Iterator[int]:
    """Abre cada componente sem seguir links, inclusive na hora do unlink."""
    flags = os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as pilha:
        fd = os.open(raiz, flags)
        pilha.callback(os.close, fd)
        for parte in pasta.relative_to(raiz).parts:
            fd = os.open(parte, flags, dir_fd=fd)
            pilha.callback(os.close, fd)
        yield fd


def _conferir_arquivo(
    raiz: Path, item: Arquivo, presentes: set[Path], anterior: Registro | None
) -> tuple[str, int | None]:
    caminho = item.caminho
    if not caminho.exists(follow_symlinks=False):
        if anterior is None or anterior["estado"] not in ("apagando", "apagado"):
            raise RetencaoError(f"Arquivo ausente sem registro: {caminho}")
        return anterior["sha256"], None
    if caminho not in presentes or (anterior and anterior["estado"] != "apagando"):
        raise RetencaoError(f"Arquivo fora da tabela ou reaparecido: {caminho}")
    with _diretorio(raiz, caminho.parent) as pasta:
        item.conferir(os.stat(caminho.name, dir_fd=pasta, follow_symlinks=False))
        with os.fdopen(os.open(caminho.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=pasta), "rb") as f:
            info = os.fstat(f.fileno())
            item.conferir(info)
            sha = hashlib.file_digest(f, "sha256").hexdigest()
    if (item.sha256 is not None and item.sha256 != sha) or (anterior and anterior["sha256"] != sha):
        raise RetencaoError(f"SHA-256 divergente: {caminho}")
    return sha, info.st_ctime_ns


def _limpar_pastas(raiz: Path, lote: list[Arquivo]) -> None:
    tabela = lote[0].tabela
    pastas = {p for item in lote for p in item.caminho.parents if p.is_relative_to(tabela)}
    for pasta in sorted(pastas, key=lambda p: len(p.parts), reverse=True):
        if not pasta.exists():
            continue
        with _diretorio(raiz, pasta.parent) as pai:
            try:
                os.rmdir(pasta.name, dir_fd=pai)
            except OSError as exc:
                if exc.errno != errno.ENOTEMPTY:
                    raise


def _remover(
    diario: Diario,
    raiz: Path,
    lote: list[Arquivo],
    conferidos: dict[Path, tuple[str, int | None]],
    anteriores: dict[Path, Registro],
    *,
    evento: Registro,
) -> None:
    for item in lote:
        sha, ctime = conferidos[item.caminho]
        anterior = anteriores.get(item.caminho)
        if ctime is None:
            if anterior and anterior["estado"] == "apagando":
                diario.apagar(item, None, sha, anterior)
            continue
        with _diretorio(raiz, item.caminho.parent) as pasta:
            info = os.stat(item.caminho.name, dir_fd=pasta, follow_symlinks=False)
            item.conferir(info)
            if info.st_ctime_ns != ctime:
                raise RetencaoError(f"Arquivo alterado após a conferência: {item.caminho}")
            diario.apagar(item, pasta, sha, anterior)
            evento["bytes"] += item.tamanho
    _limpar_pastas(raiz, lote)


def _protegidos(tabela: Path, titulares: list[Registro]) -> dict[str, list[bytes]]:
    return {
        titular["release_id"]: sorted(_json(ref) for ref in refs)
        for titular in titulares
        if (refs := [r for r in titular["tabelas"] if str(r["tabela"]) == str(tabela)])
    }


def _afetados(
    inv: gold._Inventario,
    lote: list[Arquivo],
    protegidos_relatorio: list[Registro],
    dados: gold.Catalogos,
) -> set[str]:
    tabela = lote[0].tabela
    if inv.bloqueada(tabela):
        raise RetencaoError(f"Bloqueio na tabela: {tabela}")
    refs = {r.release_id for r in inv.referencias[tabela]}
    # A U2 lista todas as referências da tabela, inclusive as versões preservadas.
    # Só se admite a mesma proteção que já existia no relatório de uma sobra.
    atuais = _protegidos(tabela, inv.protegidos)
    anteriores = _protegidos(tabela, protegidos_relatorio)
    if atuais != anteriores or (atuais and lote[0].classe != "sobra_de_versao"):
        raise RetencaoError(f"Release com papel novo ou proteção divergente: {tabela}")
    for item in lote:
        if not refs or tuple(sorted(refs)) != item.releases:
            raise RetencaoError(f"Releases divergentes: {tabela}")
        if gold._classe(inv, tabela, item.caminho) != item.classe:
            raise RetencaoError(f"Arquivo vivo ou classe divergente: {item.caminho}")
    afetados = refs.difference(atuais)
    if afetados.intersection(dados.papeis):
        raise RetencaoError(f"Release afetado ainda tem papel: {tabela}")
    return afetados


@contextmanager
def _servico(url: str, uris: set[str]) -> Iterator[PublicationService]:
    engine = create_engine(gold._url_catalogo(url))
    try:
        # Impede o início de uma escrita Delta por qualquer alias até o último unlink.
        with engine.begin() as conn:
            for chave in sorted({lock_key(uri) for uri in uris}):
                if not conn.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": chave}):
                    raise RetencaoError("Tabela em escrita.")
            yield PublicationService(engine, DeltaReader(), actor="odb gold retencao aplicar")
    finally:
        engine.dispose()


def _marcar(
    diario: Diario,
    servico: PublicationService,
    por_release: dict[str, list[Arquivo]],
    conferidos: dict[Path, tuple[str, int | None]],
    *,
    evento: Registro,
) -> None:
    """Uma chamada por lote; cada release soma só os arquivos das tabelas que cita."""
    estado = diario.estado
    afetados = set(por_release)
    # Persiste a base antes do primeiro commit. Na retomada, o destino é idêntico
    # mesmo se o processo caiu entre o commit da U1 e a primeira remoção.
    bases = estado.setdefault("bases", {})
    atuais: dict[str, Registro] = {}
    for rid in sorted(afetados):
        armazenamento = servico.armazenamento(rid)
        if armazenamento and armazenamento.papeis:
            raise RetencaoError(f"Release com papel: {rid}")
        atual = armazenamento.arquivos_removidos if armazenamento else {}
        if armazenamento and armazenamento.disponibilidade == "retirado":
            # Só atualiza uma retirada anterior para acumular os lotes deste diário.
            if rid not in bases and atual.get("registro") != str(diario.pasta):
                continue
            atuais[rid] = atual
        bases.setdefault(rid, atual)
    diario.salvar()
    for rid in sorted(afetados.intersection(bases)):
        lote = por_release[rid]
        inventario = [(str(a.caminho), a.tamanho, conferidos[a.caminho][0]) for a in lote]
        base = bases[rid]
        # Hash encadeado do inventário por release, na ordem dos lotes.
        digest = hashlib.sha256(_json([base.get("inventario_sha256"), inventario])).hexdigest()
        destino = {
            "contagem": base.get("contagem", 0) + len(lote),
            "bytes": base.get("bytes", 0) + sum(a.tamanho for a in lote),
            "inventario_sha256": digest,
            "registro": str(diario.pasta),
        }
        if atuais.get(rid) == destino:
            continue
        if rid in atuais and atuais[rid] != base:
            raise RetencaoError(f"Inventário de retirada divergente: {rid}")
        servico.marcar_disponibilidade(
            rid, "retirado", "Retenção da Gold (ADR-0069)", estado["aprovado_por"], destino
        )
        evento["releases_marcados"].append(rid)


def _travar(pilha: ExitStack, travas: set[Path]) -> None:
    for trava in sorted(travas):
        arquivo = pilha.enter_context(trava.open("rb"))
        try:
            fcntl.flock(arquivo, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RetencaoError(f"Trava ocupada: {trava}") from exc


@dataclass(frozen=True)
class Execucao:
    raiz: Path
    catalogos: Sequence[str]
    montagens: gold.Prefixos
    travas: set[Path]
    resumo: Registro
    relatorio: Path
    executar: bool

    def processar(
        self,
        diario: Diario,
        grupo: Grupo,
        anteriores: dict[Path, Registro],
        evento: Registro,
        pilha: ExitStack,
    ) -> None:
        _travar(pilha, self.travas)
        dados = gold._ler_catalogos(self.catalogos, self.resumo.get("servidos", []))
        if dados.nomes != self.resumo["catalogos"]:
            raise RetencaoError("Catálogos diferentes do relatório.")
        travas = self.travas.copy()
        # Um inventário completo por lote: o conjunto vivo é refeito antes de cada lote.
        inv, tabelas = gold._inventariar(self.raiz, self.montagens, dados, travas)
        _travar(pilha, travas - self.travas)
        protegidos = json.loads((self.relatorio / "protegidos.json").read_bytes())
        vivos = dados.releases_vivo | {r.release_id for r in dados.referencias if r.catalogo == 1}
        afetados: dict[Path, set[str]] = {}
        uris: set[str] = set()
        presentes: set[Path] = set()
        for tabela, lote in grupo.items():
            afetados[tabela] = _afetados(inv, lote, protegidos, dados)
            uris |= gold._uris(tabela, inv.referencias[tabela], self.montagens)
            presentes |= set(tabelas.get(tabela, []))
        todos = set().union(*afetados.values())
        evento["nao_marcados"] = sorted(todos - vivos)
        evento["releases_afetados"] = sorted(todos)
        if self.executar:
            servico = pilha.enter_context(_servico(self.catalogos[0], uris))
        conferidos = {
            a.caminho: _conferir_arquivo(self.raiz, a, presentes, anteriores.get(a.caminho))
            for lote in grupo.values()
            for a in lote
        }
        if not self.executar:
            evento["arquivos_previstos"] = [
                {"caminho": caminho, "sha256": sha}
                for caminho, (sha, ctime) in conferidos.items()
                if ctime is not None
            ]
            return
        por_release: dict[str, list[Arquivo]] = defaultdict(list)
        for tabela, lote in grupo.items():
            diario.nao_marcados(tabela, sorted(afetados[tabela] - vivos))
            for rid in afetados[tabela] & vivos:
                por_release[rid].extend(lote)
        _marcar(diario, servico, dict(por_release), conferidos, evento=evento)
        for lote in grupo.values():
            _remover(diario, self.raiz, lote, conferidos, anteriores, evento=evento)
        pasta = next(iter(grupo)).parent
        if pasta != self.raiz and pasta.exists():
            # A pasta do lote só sai vazia; nunca se sobe além dela.
            with _diretorio(self.raiz, pasta.parent) as pai:
                try:
                    os.rmdir(pasta.name, dir_fd=pai)
                except OSError as exc:
                    if exc.errno != errno.ENOTEMPTY:
                        raise

    def rodar(self, diario: Diario, lotes: dict[Path, Grupo], limite: int) -> Registro:
        estado = diario.estado
        feitos = estado["lotes_feitos"]
        pendentes = [
            t
            for t in sorted(lotes, key=str)
            if str(t) not in feitos and (self.executar or str(t) not in estado["ensaiados"])
        ]
        anteriores = diario.aplicados()
        marcados: set[str] = set()
        total = 0
        selecionados = pendentes[:limite]
        for pasta in selecionados:
            grupo = lotes[pasta]
            evento: Registro = {
                "inicio": datetime.now(UTC).isoformat(),
                "lote": pasta,
                "tabelas": len(grupo),
                "bytes": 0,
                "bytes_previstos": sum(a.tamanho for lote in grupo.values() for a in lote),
                "releases_marcados": [],
                "resultado": "interrompido",
                "executar": self.executar,
            }
            try:
                with ExitStack() as pilha:
                    self.processar(diario, grupo, anteriores, evento, pilha)
                if self.executar:
                    feitos.append(str(pasta))
                    estado.pop("bases", None)
                else:
                    estado["ensaiados"].append(str(pasta))
                diario.salvar()
                evento["resultado"] = "aplicado" if self.executar else "ensaio"
            finally:
                evento["fim"] = datetime.now(UTC).isoformat()
                _anotar(diario.pasta / "lotes.jsonl", evento)
            total += evento["bytes"]
            marcados.update(evento["releases_marcados"])
        return {
            "ensaio": not self.executar,
            "lotes_feitos": len(selecionados),
            "bytes_apagados": total,
            "releases_marcados": sorted(marcados),
            "lotes_restantes": len(pendentes) - len(selecionados),
            "avisos": estado["avisos"],
        }


def aplicar(
    *,
    lista: Path,
    relatorio: Path,
    aprovado_por: str,
    registro: Path,
    catalogos: Sequence[str],
    raiz_gold: Path,
    prefixos: Sequence[str],
    travas: Sequence[Path] = (),
    max_lotes: int = 1,
    executar: bool = False,
    servidos: Sequence[str] = (),
) -> Registro:
    """Reconfere e, somente com autorização explícita, aplica até max_lotes tabelas."""
    if not aprovado_por.strip() or max_lotes < 1:
        raise RetencaoError("Informe --aprovado-por não vazio e --max-lotes positivo.")
    raiz = raiz_gold.resolve(strict=True)
    montagens = gold._prefixos(prefixos)
    try:
        resumo = json.loads((relatorio / "resumo.json").read_bytes())
        if str(raiz) != resumo["raiz_gold"] or montagens != gold._prefixos(resumo["prefixos"]):
            raise RetencaoError("Raiz ou prefixos diferentes do relatório.")
        if gold.normalizar_servidos(servidos) != resumo.get("servidos", []):
            raise RetencaoError("Releases servidos diferentes do relatório.")
        conteudo = lista.read_bytes()
        identidade = {
            "lista": str(lista.resolve()),
            "lista_sha256": hashlib.sha256(conteudo).hexdigest(),
            "relatorio": str(relatorio.resolve()),
            "aprovado_por": aprovado_por,
        }
        lotes = _lotes(conteudo, relatorio, raiz)
        todas = set(travas) | {Path(p) for p in resumo["travas"]}
        execucao = Execucao(raiz, catalogos, montagens, todas, resumo, relatorio, executar)
        with _diario(registro, [raiz, *montagens.values()]) as diario:
            diario.iniciar(identidade)
            codigo = sha256_file(Path(gold.__file__))
            if resumo["codigo_sha256"] != codigo:
                aviso = f"codigo_sha256 divergente do relatório. Código atual: {codigo}"
                if aviso not in diario.estado["avisos"]:
                    diario.estado["avisos"].append(aviso)
                    diario.salvar()
            return execucao.rodar(diario, lotes, max_lotes)
    except (KeyError, TypeError, json.JSONDecodeError, UnicodeError) as exc:
        raise RetencaoError(f"Lista, relatório ou diário inválido ({type(exc).__name__}).") from exc
    except (SQLAlchemyError, PublicationError, ImportError) as exc:
        raise RetencaoError(f"Falha no catálogo vivo ({type(exc).__name__}).") from None
