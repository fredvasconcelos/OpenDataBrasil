"""Associação do nome da grande região ao arquivo plano municipal."""

from __future__ import annotations

import polars as pl

from odb_api.gold import GoldGateway
from odb_api.release import ReleaseContext


def acrescentar_regiao(
    data: pl.DataFrame,
    *,
    gold: GoldGateway,
    ctx: ReleaseContext,
) -> pl.DataFrame:
    """Acrescenta o nome da grande região às linhas municipais.

    Consulta ``GoldGateway.geography_hierarchy`` apenas para os territórios presentes
    em ``data``, preservando a ordem e a quantidade de linhas. Não deduz região por
    prefixo do código territorial e falha se houver associação ambígua.
    """
    if data.is_empty():
        return data.with_columns(pl.lit(None, dtype=pl.String).alias("regiao"))

    chaves = sorted({chave for chave in data["geography_key"].to_list() if chave is not None})
    if not chaves:
        return data.with_columns(pl.lit(None, dtype=pl.String).alias("regiao"))

    regioes: dict[str, str | None] = {}
    for row in gold.geography_hierarchy(ctx, chaves):
        if row.get("ancestor_level") != "regiao":
            continue
        chave = row["geography_key"]
        if chave in regioes:
            msg = f"associação de região ambígua para o território {chave}"
            raise ValueError(msg)
        nome = row.get("ancestor_name")
        regioes[chave] = None if nome is None else str(nome)

    valores = [regioes.get(chave) for chave in data["geography_key"].to_list()]
    return data.with_columns(pl.Series("regiao", valores, dtype=pl.String))
