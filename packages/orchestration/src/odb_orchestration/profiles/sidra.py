"""Regras do perfil SIDRA que não pertencem ao núcleo do orquestrador (§3.3).

- **Pares D-3:** um indicador curado e um nativo (``ibge-onda-*``) da mesma tabela e
  variável do SIDRA. A precedência é do curado; a remessa não pode tocar um nativo já
  pareado, e o conjunto de pares de uma remessa a outra só muda com reconciliação nova.
- **Fatos nativos:** cada ``fact_onda_t*`` da remessa é uma tabela Delta própria,
  promovida por cópia da pasta inteira e conferida por um hash da árvore.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import polars as pl

from odb_orchestration.incremental import sha256_arquivo
from odb_orchestration.model import ContratoError

PREFIXO_NATIVO = "ibge-onda-"
PREFIXO_FATO_NATIVO = "fact_onda_t"
COLUNAS_PARES = ["curado", "t", "v", "unit_c", "nativo", "unit_n"]


def pares_d3(dim_indicator: pl.DataFrame) -> pl.DataFrame:
    """Pares curado e nativo pela tabela e variável de origem."""
    nativo = dim_indicator.filter(pl.col("dataset_id").str.starts_with(PREFIXO_NATIVO))
    curado = dim_indicator.filter(~pl.col("dataset_id").str.starts_with(PREFIXO_NATIVO))
    return curado.select(
        curado="indicator_id", t="source_table_id", v="source_variable_id", unit_c="unit"
    ).join(
        nativo.select(
            nativo="indicator_id", t="source_table_id", v="source_variable_id", unit_n="unit"
        ),
        on=["t", "v"],
    )


def ler_pares(csv: Path, schema: pl.Schema) -> pl.DataFrame:
    """Pares gravados pela integração anterior, no schema dos pares atuais."""
    return pl.read_csv(csv, infer_schema=False).select(list(schema)).cast(schema)


def mesmos_pares(atuais: pl.DataFrame, anteriores: pl.DataFrame) -> bool:
    """Conjuntos iguais, independentemente da ordem."""
    return atuais.sort("curado", "nativo").equals(anteriores.sort("curado", "nativo"))


def hash_arvore(pasta: Path) -> str:
    """SHA-256 da árvore: caminho relativo e SHA-256 de cada arquivo, em ordem."""
    digest = hashlib.sha256()
    for p in sorted(x for x in pasta.rglob("*") if x.is_file()):
        digest.update(str(p.relative_to(pasta)).encode())
        digest.update(sha256_arquivo(p).encode())
    return digest.hexdigest()


def promover_fato(origem: Path, destino: Path) -> str:
    """Copia a tabela Delta inteira e devolve o hash da árvore, igual nos dois lados."""
    if destino.exists():
        msg = f"{destino} já existe; a promoção não sobrescreve"
        raise ContratoError(msg)
    shutil.copytree(origem, destino)
    h_origem, h_destino = hash_arvore(origem), hash_arvore(destino)
    if h_origem != h_destino:
        msg = f"cópia divergente de {origem.name}"
        raise ContratoError(msg)
    return h_destino
