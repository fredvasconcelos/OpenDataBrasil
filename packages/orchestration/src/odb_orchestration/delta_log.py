"""Leitura do log Delta para provas proporcionais ao acréscimo (ADR-0062).

As provas de retenção, contagem e disjunção usam só o log: os arquivos ativos de cada
versão, suas partições e ``numRecords``. Nenhum dado é varrido.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import deltalake as dl
import pyarrow as pa

from odb_orchestration.model import ContratoError


@dataclass(frozen=True)
class ArquivoAtivo:
    """Um arquivo ativo numa versão Delta."""

    path: str
    size_bytes: int
    num_records: int | None
    particao: dict[str, str | None]


def caminho_local(uri: str) -> Path:
    """Converte ``file:///…`` em caminho local; outras URIs são recusadas."""
    if uri.startswith("file://"):
        return Path(uri.removeprefix("file://"))
    if "://" in uri:
        msg = f"URI não local: {uri}; o orquestrador executa só nesta máquina (ADR-0061)"
        raise ContratoError(msg)
    return Path(uri)


def arquivos_ativos(tabela: Path, versao: int) -> dict[str, ArquivoAtivo]:
    """Arquivos ativos de ``tabela`` na ``versao`` (inclui checkpoints, via delta-rs)."""
    dt = dl.DeltaTable(str(tabela), version=versao)
    acoes = pa.table(dt.get_add_actions(flatten=True)).to_pylist()
    colunas_particao = dt.metadata().partition_columns
    saida: dict[str, ArquivoAtivo] = {}
    for acao in acoes:
        saida[acao["path"]] = ArquivoAtivo(
            path=acao["path"],
            size_bytes=int(acao["size_bytes"]),
            num_records=None if acao.get("num_records") is None else int(acao["num_records"]),
            particao={c: acao.get(f"partition.{c}") for c in colunas_particao},
        )
    return saida


def acoes_do_commit(tabela: Path, versao: int) -> list[dict[str, Any]]:
    """Ações do arquivo JSON de um commit específico."""
    arquivo = tabela / "_delta_log" / f"{versao:020d}.json"
    if not arquivo.exists():
        msg = f"{tabela}: commit {versao} sem JSON no log; não é possível provar o acréscimo"
        raise ContratoError(msg)
    return [json.loads(linha) for linha in arquivo.read_text(encoding="utf-8").splitlines()]


def estatisticas_por_arquivo(tabela: Path, versao: int) -> dict[str, dict[str, Any]]:
    """Ações ``add`` completas (com ``stats``) dos arquivos ativos, relendo os commits JSON.

    Usado para registrar numa tabela integrada os arquivos de uma remessa sem regravá-los:
    as estatísticas originais acompanham o arquivo copiado byte a byte.
    """
    ativos = arquivos_ativos(tabela, versao)
    adds: dict[str, dict[str, Any]] = {}
    for v in range(versao + 1):
        for acao in acoes_do_commit(tabela, v):
            if "add" in acao:
                adds[acao["add"]["path"]] = acao["add"]
            elif "remove" in acao:
                adds.pop(acao["remove"]["path"], None)
    faltando = set(ativos) - set(adds)
    if faltando:
        msg = f"{tabela}: {len(faltando)} arquivos ativos sem ação add no JSON do log"
        raise ContratoError(msg)
    return {p: adds[p] for p in ativos}


def linhas(arquivos: dict[str, ArquivoAtivo]) -> int:
    """Soma de ``numRecords``; exige estatística em todos os arquivos."""
    sem = [a.path for a in arquivos.values() if a.num_records is None]
    if sem:
        msg = f"{len(sem)} arquivos sem numRecords; a contagem pelo log não é possível"
        raise ContratoError(msg)
    return sum(a.num_records or 0 for a in arquivos.values())
