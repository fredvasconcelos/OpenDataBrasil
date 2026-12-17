"""Substituição delimitada de observações numa candidata, com confronto da base."""

from __future__ import annotations

from collections.abc import Sequence

import polars as pl

KEY = ("indicator_id", "geography_key", "period", "breakdown_key", "source_table_id")


class ReplacementError(ValueError):
    """Subconjunto incompatível com a base que precisa permanecer reproduzível."""


def _require_empty(frame: pl.LazyFrame, message: str) -> None:
    """Interrompe na primeira violação sem carregar o conjunto completo."""
    if not frame.head(1).collect(engine="streaming").is_empty():
        raise ReplacementError(message)


def _compatible(frame: pl.LazyFrame, totals: Sequence[str]) -> pl.LazyFrame:
    """Seleciona o Total dos eixos novos e normaliza somente a ordem da chave."""
    element = pl.element()
    extra_detail = pl.lit(False)
    for total in totals:
        prefix = total.split(":", 1)[0] + ":"
        extra_detail = extra_detail | (element.str.starts_with(prefix) & (element != total))
    frame = frame.filter(~pl.col("breakdown_key").str.split("|").list.eval(extra_detail).list.any())
    key = (
        pl.col("breakdown_key")
        .str.split("|")
        .list.eval(element.filter((element != "none") & ~element.is_in(totals)))
        .list.sort()
        .list.join("|")
    )
    return frame.with_columns(
        pl.when(key == "").then(pl.lit("none")).otherwise(key).alias("breakdown_key")
    )


def replace_dataset_observations(
    base: pl.LazyFrame,
    candidate: pl.LazyFrame,
    *,
    dataset_id: str,
    added_total_categories: Sequence[str] = (),
) -> pl.LazyFrame:
    """Troca somente o dataset escolhido após conferir todas as células anteriores.

    Para a integração Sinesp da ADR-0059, ``abrangsinesp:T`` é removido apenas da
    chave de comparação com os seis indicadores anteriores. Detalhes novos não
    podem mascarar perda ou alteração de uma célula antiga. A função não escreve
    dados, não altera os manifestos e preserva linhas sem dataset identificado.
    """
    schema = base.collect_schema()
    if dict(schema) != dict(candidate.collect_schema()):
        raise ReplacementError("Schemas da base e do subconjunto candidato são diferentes")
    required = {"dataset_id", "value", "value_status", *KEY}
    if required - set(schema):
        raise ReplacementError("Observações sem os campos necessários ao confronto")
    owned = base.filter(pl.col("dataset_id").eq_missing(dataset_id))
    if owned.head(1).collect(engine="streaming").is_empty():
        raise ReplacementError("O dataset a substituir não existe na base")
    _require_empty(
        candidate.filter(~pl.col("dataset_id").eq_missing(dataset_id)),
        "Candidata contém observações fora do dataset autorizado",
    )
    other = base.filter(~pl.col("dataset_id").eq_missing(dataset_id))
    _require_empty(
        candidate.select("indicator_id")
        .unique()
        .join(other.select("indicator_id").unique(), on="indicator_id", how="semi"),
        "Identificador candidato colide com outro dataset preservado",
    )
    for frame in (owned, candidate):
        _require_empty(
            frame.group_by(list(KEY)).len().filter(pl.col("len") > 1),
            "Coordenadas duplicadas no subconjunto de observações",
        )
    old = _compatible(owned, added_total_categories).select(*KEY, "value", "value_status")
    new = _compatible(candidate, added_total_categories).select(*KEY, "value", "value_status")
    _require_empty(
        new.group_by(list(KEY)).len().filter(pl.col("len") > 1),
        "Projeções candidatas duplicam a coordenada de compatibilidade",
    )
    _require_empty(
        old.join(new, on=list(KEY), how="anti", nulls_equal=True),
        "Candidata perde coordenadas existentes da base",
    )
    compared = old.join(new, on=list(KEY), how="inner", suffix="_new", nulls_equal=True)
    _require_empty(
        compared.filter(
            ~pl.col("value").eq_missing(pl.col("value_new"))
            | ~pl.col("value_status").eq_missing(pl.col("value_status_new"))
        ),
        "Candidata altera valores ou estados anteriores sem contrato de revisão",
    )
    return pl.concat([other, candidate.select(schema.names())])
