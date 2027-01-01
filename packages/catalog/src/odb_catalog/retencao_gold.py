"""Inventário de retenção da Gold (ADR-0069), sem alterar o catálogo ou a Gold."""

from __future__ import annotations

import fcntl
import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from stat import S_ISREG
from time import perf_counter
from urllib.parse import unquote, urlsplit

from deltalake import DeltaTable
from deltalake.exceptions import DeltaError
from sqlalchemy import URL, Engine, create_engine, make_url, text
from sqlalchemy.exc import SQLAlchemyError

from odb_catalog.migrate import current_revision
from odb_catalog.publication import PublicationService
from odb_common.locking import lock_key
from odb_common.storage import uri_to_local_path
from odb_ingestion.bronze import sha256_file
from odb_lakehouse import DeltaReader

type Linha = dict[str, object]
type Prefixos = dict[Path, Path]


class RetencaoError(ValueError):
    """O inventário não pode ser produzido com as entradas fornecidas."""


@dataclass(frozen=True, slots=True)
class Referencia:
    """Uma versão citada por um catálogo (numeração a partir de 1)."""

    catalogo: int
    release_id: str
    table_id: str
    storage_uri: str
    delta_version: int


@dataclass
class Catalogos:
    """Papéis e travas do catálogo vivo, referências de todos os catálogos."""

    nomes: list[str] = field(default_factory=list)
    papeis: dict[str, list[str]] = field(default_factory=dict)
    travas: set[int] = field(default_factory=set)
    referencias: list[Referencia] = field(default_factory=list)
    releases_vivo: set[str] = field(default_factory=set)


def _ler_vivo(engine: Engine, dados: Catalogos) -> None:
    revisao = current_revision(engine)
    with engine.connect() as conn:
        migrado = conn.scalar(
            text(
                "SELECT to_regclass('publication.release_storage') IS NOT NULL "
                "AND to_regclass('publication.release_role') IS NOT NULL"
            )
        )
        if not revisao or revisao < "0007" or not migrado:
            raise RetencaoError("O catálogo vivo exige a migração 0007.")
        # pg_locks divide a chave bigint em duas metades sem sinal.
        chaves = conn.execute(
            text(
                "SELECT classid::bigint, objid::bigint FROM pg_locks "
                "WHERE locktype = 'advisory' AND objsubid = 1 AND granted "
                "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
            )
        )
        dados.travas = {(alta << 32) | baixa for alta, baixa in chaves}
        releases = conn.execute(
            text(
                "SELECT release_id::text, status = :ativo FROM publication.release "
                "ORDER BY release_id"
            ),
            {"ativo": "active"},
        )
        ativos = []
        for rid, ativo in releases:
            dados.releases_vivo.add(rid)
            if ativo:
                ativos.append(rid)
    servico = PublicationService(engine, DeltaReader(), actor="odb gold retencao relatorio")
    dados.papeis = {r.release_id: list(r.papeis) for r in servico.papeis()}
    for rid in ativos:
        dados.papeis.setdefault(rid, []).append("ativo")


def _url_catalogo(valor: str) -> URL:
    try:
        url = make_url(valor)
    except (SQLAlchemyError, ValueError):
        raise RetencaoError("URL de catálogo inválida.") from None
    if url.get_backend_name() != "postgresql":
        raise RetencaoError("O catálogo deve ser PostgreSQL.")
    return url.set(drivername="postgresql+psycopg") if url.drivername == "postgresql" else url


def normalizar_servidos(servidos: Sequence[str]) -> list[str]:
    """Forma canônica dos IDs servidos: minúsculos, sem repetição e ordenados."""
    return sorted({valor.strip().lower() for valor in servidos})


def _ler_catalogos(urls: Sequence[str], servidos: Sequence[str] = ()) -> Catalogos:
    if not urls:
        raise RetencaoError("Informe pelo menos um catálogo.")
    dados = Catalogos()
    conhecidos: set[str] = set()
    for numero, valor in enumerate(urls, 1):
        try:
            url = _url_catalogo(valor)
            engine = create_engine(url, execution_options={"postgresql_readonly": True})
            try:
                if numero == 1:
                    _ler_vivo(engine, dados)
                with engine.connect() as conn:
                    linhas = conn.execute(
                        text(
                            "SELECT release_id::text, table_id, storage_uri, delta_version "
                            "FROM publication.release "
                            "LEFT JOIN publication.release_table USING (release_id) "
                            "ORDER BY release_id, table_id"
                        )
                    )
                    for rid, tabela, uri, versao in linhas:
                        conhecidos.add(rid)
                        if tabela is not None:
                            dados.referencias.append(Referencia(numero, rid, tabela, uri, versao))
                publico = URL.create(
                    url.drivername, host=url.host, port=url.port, database=url.database
                )
                dados.nomes.append(str(publico))
            finally:
                engine.dispose()
        except (SQLAlchemyError, ImportError) as exc:
            msg = f"Falha ao ler o catálogo {numero} ({type(exc).__name__})."
            raise RetencaoError(msg) from None
    for rid in normalizar_servidos(servidos):
        if rid not in conhecidos:
            raise RetencaoError(
                f"Release servido não encontrado nos catálogos: {rid}. Informe o UUID completo."
            )
        dados.papeis.setdefault(rid, []).append("servido")
    return dados


def _local(valor: str) -> Path:
    if valor.startswith("/"):
        caminho = Path(valor)
    else:
        partes = urlsplit(valor)
        if partes.query or partes.fragment:
            raise RetencaoError("URI com consulta ou fragmento.")
        caminho = Path(uri_to_local_path(valor))
    if ".." in caminho.parts or "\x00" in str(caminho):
        raise RetencaoError("Caminho inválido.")
    return caminho


def _prefixos(valores: Sequence[str]) -> Prefixos:
    montagens: Prefixos = {}
    for valor in valores:
        origem, _, destino = valor.partition("=")
        if not origem or not destino:
            raise RetencaoError("Use --prefixo ORIGEM=DESTINO.")
        try:
            base = _local(origem)
        except ValueError as exc:
            raise RetencaoError("Origem de --prefixo inválida.") from exc
        pasta = Path(destino).resolve()
        if base in montagens and montagens[base] != pasta:
            raise RetencaoError(f"Destinos conflitantes para {base}.")
        montagens[base] = pasta
    return montagens


def _resolver(uri: str, montagens: Prefixos) -> Path | None:
    try:
        caminho = _local(uri)
    except ValueError:
        return None
    # Do mais específico ao mais amplo, sempre por segmentos completos.
    for base in (caminho, *caminho.parents):
        if base in montagens:
            destino = montagens[base]
            tabela = destino / caminho.relative_to(base)
            return tabela if tabela.resolve() == tabela else None
    return None


def _validar_saida(saida: Path, raizes: Iterable[Path]) -> Path:
    if saida.exists(follow_symlinks=False):
        raise RetencaoError("--saida deve ser um diretório novo.")
    destino = saida.resolve()
    pais = [p for p in destino.parents if p.exists()]
    for raiz in raizes:
        if destino.is_relative_to(raiz) or (raiz.exists() and any(raiz.samefile(p) for p in pais)):
            raise RetencaoError("--saida deve ficar fora da Gold.")
    return destino


def _propagar(erro: OSError) -> None:
    raise erro


def _listar(raiz: Path, travas: set[Path]) -> dict[Path, list[Path]]:
    tabelas: dict[Path, list[Path]] = {}
    for pasta, diretorios, nomes in raiz.walk(on_error=_propagar):
        if "_delta_log" in diretorios and "_delta_log" not in pasta.relative_to(raiz).parts:
            tabelas[pasta] = []
        tabela = next((p for p in (pasta, *pasta.parents) if p in tabelas), None)
        for nome in sorted(nomes):
            arquivo = pasta / nome
            if not S_ISREG(arquivo.lstat().st_mode):
                raise RetencaoError(f"Entrada não regular na Gold: {arquivo}")
            if arquivo.suffix == ".trava":
                travas.add(arquivo)
            if tabela is not None:
                tabelas[tabela].append(arquivo)
    return tabelas


def _ocupada(trava: Path) -> bool:
    """Sonda o flock exclusivo do Orquestrador sem criar ou modificar o arquivo."""
    with trava.open("rb") as arquivo:
        try:
            fcntl.flock(arquivo, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def _ativos(tabela: Path, versao: int) -> set[Path]:
    if not (tabela / "_delta_log").is_dir():
        raise RetencaoError("Log Delta ausente.")
    delta = DeltaTable(str(tabela), version=versao)
    ativos: set[Path] = set()
    # O caminho add tem uma camada de escape a mais que o nome físico da partição.
    for valor in delta.get_add_actions().column("path").to_pylist():
        relativo = Path(unquote(valor, errors="strict"))
        arquivo = tabela / relativo
        if relativo.is_absolute() or ".." in relativo.parts or not arquivo.is_file():
            raise RetencaoError(f"Arquivo ativo ausente ou fora da tabela: {relativo}")
        ativos.add(arquivo)
    return ativos


@dataclass
class _Inventario:
    raiz: Path
    referencias: dict[Path, list[Referencia]] = field(default_factory=lambda: defaultdict(list))
    protegidos: list[Linha] = field(default_factory=list)
    bloqueios: list[Linha] = field(default_factory=list)
    bloqueadas: set[Path] = field(default_factory=set)
    vivos: set[Path] = field(default_factory=set)
    vivas: set[Path] = field(default_factory=set)

    def bloquear(self, prefixo: Path, motivo: str, **detalhes: object) -> None:
        self.bloqueadas.add(prefixo)
        self.bloqueios.append({"prefixo": prefixo, "motivo": motivo, **detalhes})

    def bloqueada(self, tabela: Path) -> bool:
        return any(p in self.bloqueadas for p in (tabela, *tabela.parents))


def _indexar(
    inv: _Inventario, dados: Catalogos, montagens: Prefixos, tabelas: Iterable[Path]
) -> None:
    por_nome: dict[str, list[Path]] = defaultdict(list)
    for tabela in sorted(tabelas):
        por_nome[tabela.name].append(tabela)
    por_release: dict[str, list[Linha]] = defaultdict(list)
    pendentes: dict[str, set[str]] = defaultdict(set)
    caminhos: dict[str, Path | None] = {}
    for ref in dados.referencias:
        if ref.storage_uri not in caminhos:
            caminhos[ref.storage_uri] = _resolver(ref.storage_uri, montagens)
        pasta = caminhos[ref.storage_uri]
        if pasta is None:
            pendentes[ref.storage_uri].add(ref.release_id)
        else:
            inv.referencias[pasta].append(ref)
        if ref.release_id in dados.papeis:
            por_release[ref.release_id].append({**asdict(ref), "tabela": pasta})
    for rid, papeis in dados.papeis.items():
        inv.protegidos.append({"release_id": rid, "papeis": papeis, "tabelas": por_release[rid]})
    for uri, releases in sorted(pendentes.items()):
        # Uma montagem desconhecida pode trocar todos os ancestrais da tabela.
        # Bloqueia cada homônima. Sem pista inequívoca, alcança a raiz inteira.
        try:
            nome = _local(uri).name
        except ValueError:
            nome = ""
        for prefixo in por_nome.get(nome, [inv.raiz]):
            inv.bloquear(prefixo, "uri_nao_resolvida", storage_uri=uri, releases=sorted(releases))


def _uris(tabela: Path, refs: Sequence[Referencia], montagens: Prefixos) -> set[str]:
    # O escritor pode enxergar a mesma tabela por outra montagem configurada.
    uris = {tabela.as_uri(), str(tabela), *(r.storage_uri for r in refs)}
    for origem, destino in montagens.items():
        if tabela.is_relative_to(destino):
            alias = origem / tabela.relative_to(destino)
            uris.update((str(alias), alias.as_uri()))
    return uris


def _proteger(inv: _Inventario, dados: Catalogos, montagens: Prefixos) -> None:
    for tabela, refs in sorted(inv.referencias.items()):
        if dados.travas and any(
            lock_key(uri) % (1 << 64) in dados.travas for uri in _uris(tabela, refs, montagens)
        ):
            inv.bloquear(tabela, "escrita_delta")
            continue
        versoes = {r.delta_version for r in refs if r.release_id in dados.papeis}
        if versoes:
            inv.vivas.add(tabela)
        if inv.bloqueada(tabela):
            continue
        for versao in sorted(versoes):
            try:
                inv.vivos.update(_ativos(tabela, versao))
            except (DeltaError, OSError, ValueError, OverflowError) as exc:
                inv.bloquear(tabela, "versao_indisponivel", delta_version=versao, erro=str(exc))


def _jsonl(caminho: Path, linhas: Iterable[Linha]) -> None:
    with caminho.open("x", encoding="utf-8") as destino:
        for linha in linhas:
            destino.write(json.dumps(linha, ensure_ascii=False, default=str) + "\n")


def _json(caminho: Path, valor: object) -> None:
    with caminho.open("x", encoding="utf-8") as destino:
        json.dump(valor, destino, ensure_ascii=False, default=str, indent=2)
        destino.write("\n")


def _classe(inv: _Inventario, tabela: Path, arquivo: Path) -> str | None:
    if arquivo in inv.vivos or arquivo.suffix == ".trava":
        return None
    if tabela in inv.vivas:
        if arquivo.suffix != ".parquet" or "_delta_log" in arquivo.parts:
            return None
        return "sobra_de_versao"
    return "tabela_aposentada"


def _classificar(
    inv: _Inventario, tabelas: dict[Path, list[Path]], saida: Path, conferir_sha: bool
) -> Linha:
    sem_referencia: list[Linha] = []
    classes: Counter[str] = Counter(sobra_de_versao=0, tabela_aposentada=0)
    pastas: Counter[str] = Counter()
    elegiveis: list[Linha] = []
    for tabela, arquivos in sorted(tabelas.items()):
        if tabela not in inv.referencias:
            sem_referencia.append(
                {"tabela": tabela, "bytes": sum(a.stat().st_size for a in arquivos)}
            )
            continue
        if inv.bloqueada(tabela):
            continue
        releases = sorted({r.release_id for r in inv.referencias[tabela]})
        for arquivo in sorted(arquivos):
            classe = _classe(inv, tabela, arquivo)
            if classe is None:
                continue
            info = arquivo.stat()
            linha: Linha = {
                "caminho": arquivo,
                "bytes": info.st_size,
                "mtime_ns": info.st_mtime_ns,
                "tabela": tabela,
                "classe": classe,
                "releases": releases,
            }
            if conferir_sha:
                linha["sha256"] = sha256_file(arquivo)
            elegiveis.append(linha)
            classes[classe] += info.st_size
            partes = arquivo.parent.relative_to(inv.raiz).parts
            for nivel in range(1, min(2, len(partes)) + 1):
                pastas["/".join(partes[:nivel])] += info.st_size
    _jsonl(saida / "elegiveis.jsonl", elegiveis)
    _jsonl(saida / "sem_referencia.jsonl", sem_referencia)
    return {
        "bytes_por_classe": classes,
        "bytes_por_pasta": pastas,
        "bytes_elegiveis": classes.total(),
        "arquivos_elegiveis": len(elegiveis),
        "tabelas_sem_referencia": len(sem_referencia),
    }


def _inventariar(
    raiz: Path, montagens: Prefixos, dados: Catalogos, arquivos_trava: set[Path]
) -> tuple[_Inventario, dict[Path, list[Path]]]:
    inv = _Inventario(raiz)
    tabelas = _listar(raiz, arquivos_trava)
    for trava in sorted(arquivos_trava):
        if _ocupada(trava):
            inv.bloquear(raiz, "orquestrador_em_execucao", trava=trava)
    _indexar(inv, dados, montagens, tabelas)
    _proteger(inv, dados, montagens)
    return inv, tabelas


def relatorio(
    *,
    catalogos: Sequence[str],
    raiz_gold: Path,
    prefixos: Sequence[str],
    saida: Path,
    conferir_sha: bool = False,
    travas: Sequence[Path] = (),
    servidos: Sequence[str] = (),
) -> Linha:
    """Grava o resumo por último. Os releases de cada linha citam a tabela física."""
    inicio = perf_counter()
    raiz = raiz_gold.resolve(strict=True)
    if not raiz.is_dir():
        raise RetencaoError("--raiz-gold deve ser um diretório.")
    montagens = _prefixos(prefixos)
    destino = _validar_saida(saida, [raiz, *montagens.values()])
    dados = _ler_catalogos(catalogos, servidos)
    arquivos_trava = set(travas)
    inv, tabelas = _inventariar(raiz, montagens, dados, arquivos_trava)
    destino.mkdir(parents=True)
    _json(destino / "protegidos.json", inv.protegidos)
    _jsonl(destino / "bloqueios.jsonl", inv.bloqueios)
    totais = _classificar(inv, tabelas, destino, conferir_sha)
    resumo = {
        **totais,
        "raiz_gold": raiz,
        "catalogos": dados.nomes,
        "servidos": normalizar_servidos(servidos),
        "bloqueios": len(inv.bloqueios),
        "prefixos": list(prefixos),
        "travas": sorted(arquivos_trava),
        "conferir_sha": conferir_sha,
        "codigo_sha256": sha256_file(Path(__file__)),
        "segundos": perf_counter() - inicio,
    }
    _json(destino / "resumo.json", resumo)
    return resumo
