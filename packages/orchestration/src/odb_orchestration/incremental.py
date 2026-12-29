"""Integração incremental da Gold: cada remessa é um commit Delta novo (ADR-0062).

Antes (até a remessa 024d), integrar copiava e regravava a Gold inteira numa pasta nova:
20,8 GiB de pico e ~4,2 GB por remessa para acrescentar 99.186 células. Aqui a base não
é relida nem regravada: os arquivos da remessa são copiados byte a byte para a tabela
integrada e registrados num commit só com ações ``add``. As provas usam o log.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import deltalake as dl
import polars as pl
import pyarrow as pa
from deltalake.transaction import AddAction, RemoveAction

from odb_orchestration.delta_log import (
    acoes_do_commit,
    arquivos_ativos,
    estatisticas_por_arquivo,
    linhas,
)
from odb_orchestration.model import ContratoError, DadoError

ACOES_DE_ACRESCIMO = {"add", "commitInfo"}


@dataclass(frozen=True)
class ProvaAcrescimo:
    """O que o log prova sobre um commit de acréscimo."""

    tabela: str
    versao_base: int
    versao_nova: int
    arquivos_base: int
    arquivos_novos: int
    linhas_base: int
    linhas_novas: int
    linhas_total: int
    acoes_no_commit: list[str]
    base_contida: bool
    particoes_novas: list[str] = field(default_factory=list)
    particoes_comuns: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        """Representação serializável."""
        return asdict(self)


def sha256_arquivo(caminho: Path) -> str:
    """SHA-256 em blocos de 1 MiB."""
    h = hashlib.sha256()
    with caminho.open("rb") as arquivo:
        for bloco in iter(lambda: arquivo.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def _arquivo_fisico(raiz: Path, path_log: str) -> Path:
    """Arquivo no disco de um caminho do log (que pode vir codificado como URL)."""
    direto = raiz / path_log
    return direto if direto.exists() else raiz / unquote(path_log)


def _exigir_versao(tabela: Path, versao_base: int) -> dl.DeltaTable:
    dt = dl.DeltaTable(str(tabela))
    if dt.version() != versao_base:
        msg = (
            f"{tabela}: versão atual {dt.version()}, esperada {versao_base}; outra escrita "
            "ocorreu depois da base. Refaça o plano sobre a versão vigente."
        )
        raise ContratoError(msg)
    return dt


def _mesmo_schema(destino: dl.DeltaTable, origem: dl.DeltaTable, rotulo: str) -> None:
    if destino.schema() != origem.schema():
        msg = f"{rotulo}: schema Delta da remessa difere da tabela integrada; exige contrato"
        raise ContratoError(msg)
    if destino.metadata().partition_columns != origem.metadata().partition_columns:
        msg = f"{rotulo}: particionamento da remessa difere da tabela integrada"
        raise ContratoError(msg)


def provar_commit(
    tabela: Path,
    versao_base: int,
    arquivos_esperados: set[str] | None = None,
    particao: str | None = None,
) -> ProvaAcrescimo:
    """Prova pelo log que ``versao_base + 1`` só acrescentou arquivos.

    Exige: commit só com ``add``/``commitInfo``; todos os arquivos da base continuam
    ativos; os novos são exatamente os esperados (quando informados); contagem nova =
    base + acréscimo pelas estatísticas.
    """
    nova = versao_base + 1
    acoes = acoes_do_commit(tabela, nova)
    tipos = sorted({k for a in acoes for k in a})
    if not set(tipos) <= ACOES_DE_ACRESCIMO:
        msg = f"{tabela}: commit {nova} contém {tipos}; acréscimo só admite add"
        raise DadoError(msg)
    base = arquivos_ativos(tabela, versao_base)
    depois = arquivos_ativos(tabela, nova)
    contida = set(base) <= set(depois)
    if not contida:
        msg = f"{tabela}: {len(set(base) - set(depois))} arquivos da base sumiram no commit"
        raise DadoError(msg)
    novos = {p: depois[p] for p in set(depois) - set(base)}
    adicionados = {a["add"]["path"] for a in acoes if "add" in a}
    if set(novos) != adicionados:
        msg = f"{tabela}: arquivos novos do log não coincidem com as ações add do commit"
        raise DadoError(msg)
    if arquivos_esperados is not None and set(novos) != arquivos_esperados:
        msg = f"{tabela}: arquivos do commit diferem dos planejados"
        raise DadoError(msg)
    linhas_base, linhas_novas = linhas(base), linhas(novos)
    linhas_total = linhas(depois)
    if linhas_total != linhas_base + linhas_novas:
        msg = f"{tabela}: contagem {linhas_total} ≠ {linhas_base} + {linhas_novas}"
        raise DadoError(msg)
    part_base = {a.particao.get(particao) for a in base.values()} if particao else set()
    part_nova = {a.particao.get(particao) for a in novos.values()} if particao else set()
    return ProvaAcrescimo(
        tabela=str(tabela),
        versao_base=versao_base,
        versao_nova=nova,
        arquivos_base=len(base),
        arquivos_novos=len(novos),
        linhas_base=linhas_base,
        linhas_novas=linhas_novas,
        linhas_total=linhas_total,
        acoes_no_commit=tipos,
        base_contida=contida,
        particoes_novas=sorted(str(p) for p in part_nova - part_base),
        particoes_comuns=sorted(str(p) for p in part_nova & part_base),
    )


def _chaves_disjuntas(
    destino: Path,
    versao_base: int,
    origem: Path,
    versao_origem: int,
    *,
    chave: list[str],
    particao: str,
    comuns: set[str],
    rotulo: str,
) -> None:
    """Nas partições comuns, nenhuma chave da remessa pode existir na base."""
    filtro = pl.col(particao).is_in(sorted(comuns))
    repetidas = (
        pl.scan_delta(str(destino), version=versao_base)
        .filter(filtro)
        .select(chave)
        .join(
            pl.scan_delta(str(origem), version=versao_origem).filter(filtro).select(chave),
            on=chave,
            how="semi",
        )
        .head(1)
        .collect(engine="streaming")
    )
    if not repetidas.is_empty():
        msg = f"{rotulo}: coordenadas da remessa já presentes na base; não sobrescrever"
        raise DadoError(msg)


def acrescentar_arquivos(
    destino: Path,
    versao_base: int,
    origem: Path,
    versao_origem: int,
    *,
    chave: list[str],
    particao: str,
    rotulo: str,
) -> tuple[ProvaAcrescimo, list[dict[str, Any]]]:
    """Copia os arquivos da remessa para a tabela integrada e registra um commit ``add``.

    A remessa precisa ter o mesmo schema Delta e particionamento da tabela integrada.
    Partições comuns só são aceitas com chaves disjuntas (coordenadas novas).
    Devolve a prova e o inventário (caminho, bytes, SHA-256) dos arquivos copiados.
    """
    dt = _exigir_versao(destino, versao_base)
    origem_dt = dl.DeltaTable(str(origem), version=versao_origem)
    _mesmo_schema(dt, origem_dt, rotulo)
    adds = estatisticas_por_arquivo(origem, versao_origem)
    base = arquivos_ativos(destino, versao_base)
    repetidos = set(adds) & set(base)
    if repetidos:
        msg = f"{rotulo}: {len(repetidos)} arquivos da remessa já existem na tabela integrada"
        raise DadoError(msg)
    part_base = {a.particao.get(particao) for a in base.values()}
    part_origem = {str(a["partitionValues"].get(particao)) for a in adds.values()}
    comuns = {p for p in part_origem if p in part_base}
    if comuns:
        _chaves_disjuntas(
            destino,
            versao_base,
            origem,
            versao_origem,
            chave=chave,
            particao=particao,
            comuns=comuns,
            rotulo=rotulo,
        )
    inventario: list[dict[str, Any]] = []
    acoes: list[AddAction | RemoveAction] = []
    for path, add in sorted(adds.items()):
        fonte = _arquivo_fisico(origem, path)
        alvo = destino / unquote(path)
        if alvo.exists():
            msg = f"{rotulo}: {alvo} já existe; a cópia não sobrescreve arquivos"
            raise DadoError(msg)
        alvo.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(fonte, alvo)
        sha_fonte, sha_alvo = sha256_arquivo(fonte), sha256_arquivo(alvo)
        if sha_fonte != sha_alvo or alvo.stat().st_size != add["size"]:
            msg = f"{rotulo}: cópia divergente de {path}"
            raise DadoError(msg)
        inventario.append({"file": path, "sha256": sha_alvo, "bytes": add["size"]})
        acoes.append(
            AddAction(
                path=path,
                size=int(add["size"]),
                partition_values=add["partitionValues"],
                modification_time=int(add["modificationTime"]),
                data_change=True,
                stats=add.get("stats") or json.dumps({"numRecords": None}),
            )
        )
    dt.create_write_transaction(acoes, mode="append", schema=dt.schema(), partition_by=[particao])
    prova = provar_commit(destino, versao_base, set(adds), particao)
    return prova, inventario


def acrescentar_chaves_novas(
    destino: Path,
    versao_base: int,
    origem: Path,
    versao_origem: int,
    *,
    chave: list[str],
    rotulo: str,
) -> tuple[ProvaAcrescimo, int]:
    """Acrescenta só as linhas cujas chaves não existem na base (dimensões grandes).

    Mesma regra de ``combine_breakdown_on_base``: chave comum precisa ter conteúdo igual;
    só as chaves novas entram. A base é lida apenas filtrada pelas chaves da remessa,
    que é pequena. A unicidade vale por construção: base única + chaves novas disjuntas
    e únicas entre si.
    """
    dt = _exigir_versao(destino, versao_base)
    origem_dt = dl.DeltaTable(str(origem), version=versao_origem)
    _mesmo_schema(dt, origem_dt, rotulo)
    remessa = pl.read_delta(str(origem), version=versao_origem)
    if remessa.select(chave).is_duplicated().any():
        msg = f"{rotulo}: chave repetida dentro da remessa"
        raise DadoError(msg)
    na_base = (
        pl.scan_delta(str(destino), version=versao_base)
        .filter(pl.col(chave[0]).is_in(remessa[chave[0]].implode()))
        .collect(engine="streaming")
    )
    comuns = remessa.join(na_base, on=chave, how="inner", suffix="_base")
    for coluna in (c for c in remessa.columns if c not in chave):
        if not comuns.filter(~pl.col(coluna).eq_missing(pl.col(coluna + "_base"))).is_empty():
            msg = f"{rotulo}: chave comum com {coluna} diferente; não sobrescrever a base"
            raise DadoError(msg)
    novas = remessa.join(na_base.select(chave), on=chave, how="anti")
    if novas.is_empty():
        msg = f"{rotulo}: nenhuma chave nova; nada a acrescentar"
        raise DadoError(msg)
    esquema = pa.schema(dt.schema().to_arrow())
    dl.write_deltalake(
        str(destino), novas.to_arrow().select(esquema.names).cast(esquema), mode="append"
    )
    prova = provar_commit(destino, versao_base)
    if prova.linhas_novas != novas.height:
        msg = f"{rotulo}: commit gravou {prova.linhas_novas} linhas, esperadas {novas.height}"
        raise DadoError(msg)
    return prova, comuns.height


def copiar_versao(origem: Path, destino: Path, versao: int) -> list[dict[str, Any]]:
    """Copia os arquivos ativos e os commits JSON até ``versao``, conferindo SHA-256.

    É a consolidação (D-I1): a cópia nasce na mesma versão da origem, e só as versões a
    partir de ``versao`` são legíveis nela (arquivos já removidos antes não vêm).
    """
    if destino.exists():
        msg = f"{destino} já existe; a consolidação não sobrescreve uma tabela integrada"
        raise ContratoError(msg)
    (destino / "_delta_log").mkdir(parents=True)
    for v in range(versao + 1):
        nome = f"{v:020d}.json"
        shutil.copyfile(origem / "_delta_log" / nome, destino / "_delta_log" / nome)
    inventario = []
    for path, arquivo in sorted(arquivos_ativos(origem, versao).items()):
        alvo = destino / path
        alvo.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origem / path, alvo)
        sha_o, sha_d = sha256_arquivo(origem / path), sha256_arquivo(alvo)
        if sha_o != sha_d:
            msg = f"cópia divergente de {path}"
            raise ContratoError(msg)
        inventario.append({"file": path, "sha256": sha_d, "bytes": arquivo.size_bytes})
    return inventario
