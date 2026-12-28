"""União de dimensões da Gold integrada (ADR-0062), comum ao combinar e ao orquestrador.

Regras, iguais às da combinação SIDRA (``combinar_releases_sidra.py``, M1 do merge):

- a união é pela chave do contrato; uma chave comum com atributos diferentes
  **interrompe**, com duas exceções documentadas;
- ``dim_indicator`` com acréscimo de coordenadas: um indicador presente nos dois lados
  só amplia níveis, períodos, contagem e ressalvas; identidade, unidade e método têm de
  coincidir;
- ``dim_indicator_node``: nas raízes comuns vale a base (rótulo e ordem); os caminhos do
  acréscimo sob essas raízes recebem o rótulo da base, e a ordem do acréscimo vem depois
  da ordem da base. Com a base já combinada, um nó interno comum só pode diferir na
  ordem e no rótulo herdado da raiz. A árvore é metadado de navegação, não valor.

As funções recebem DataFrames e não fazem E/S: quem chama lê as versões fixadas e grava.
"""

from __future__ import annotations

from typing import Any

import polars as pl

from odb_semantics.capture_notes import merge_scope_notes

NIVEIS_ACRESCIMO = {"brasil": 0, "regiao": 1, "uf": 2, "municipio": 3}


class IntegracaoError(RuntimeError):
    """Incompatibilidade que impede a integração."""


def exigir(condicao: bool, mensagem: str) -> None:
    """Interrompe a integração com ``mensagem`` quando ``condicao`` é falsa."""
    if not condicao:
        raise IntegracaoError(mensagem)


def unir_metadados_indicador(base: pl.DataFrame, adicional: pl.DataFrame) -> pl.DataFrame:
    """Amplia só cobertura e contagem; nomes, unidades e métodos devem coincidir."""
    key = "indicator_id"
    both = base.join(adicional, on=key, how="inner", suffix="_o")
    mutable = {"available_levels", "periods", "observation_count", "caveats"}
    fixed = [c for c in base.columns if c != key and c not in mutable]
    exigir(
        both.filter(
            pl.any_horizontal([~pl.col(c).eq_missing(pl.col(c + "_o")) for c in fixed])
        ).is_empty(),
        "dim_indicator: identidade, unidade ou método divergente no acréscimo",
    )
    updated = []
    for row in both.iter_rows(named=True):
        levels = set(row["available_levels"]) | set(row["available_levels_o"])
        exigir(
            levels <= NIVEIS_ACRESCIMO.keys(),
            "dim_indicator: nível fora do contrato de acréscimo",
        )
        record = {c: row[c] for c in base.columns}
        record.update(
            available_levels=sorted(levels, key=NIVEIS_ACRESCIMO.__getitem__),
            periods=sorted(set(row["periods"]) | set(row["periods_o"])),
            observation_count=row["observation_count"] + row["observation_count_o"],
            caveats=merge_scope_notes(row["caveats"], row["caveats_o"]),
        )
        updated.append(record)
    keys = both.select(key)
    return pl.concat(
        [
            base.join(keys, on=key, how="anti"),
            pl.DataFrame(updated, schema=base.schema),
            adicional.join(base.select(key), on=key, how="anti"),
        ]
    )


def _unir_arvore(
    base: pl.DataFrame,
    adicional: pl.DataFrame,
    key: list[str],
    diff: pl.DataFrame,
    cols: list[str],
    *,
    base_combinada: bool,
    info: dict[str, Any],
) -> pl.DataFrame:
    roots = diff.filter(pl.col("depth") == 0)
    inner = diff.filter(pl.col("depth") > 0)
    if base_combinada:
        # Base já combinada: um nó interno comum às duas ondas (a pesquisa sob um
        # assunto) só pode diferir na ordem e no caminho herdado do rótulo da raiz;
        # vale o da base, como nas raízes.
        fixed = [c for c in cols if c not in ("sort_order", "path_labels")]
        exigir(
            inner.filter(
                pl.any_horizontal([~pl.col(c).eq_missing(pl.col(c + "_o")) for c in fixed])
                | (pl.col("path_labels").list.slice(1) != pl.col("path_labels_o").list.slice(1))
            ).is_empty(),
            "dim_indicator_node: nó interno comum com conteúdo diferente",
        )
        info["nos_internos_comuns"] = inner.height
    else:
        exigir(inner.is_empty(), "dim_indicator_node: conflito fora das raízes")
    exigir(
        diff.filter(
            ~pl.col("parent_key").eq_missing(pl.col("parent_key_o"))
            | (pl.col("node_type") != pl.col("node_type_o"))
        ).is_empty(),
        "dim_indicator_node: raiz comum com estrutura diferente",
    )
    relabel = dict(zip(roots["node_key"], roots["label"], strict=True))
    offset = int(base.select(pl.col("sort_order").max()).item()) + 1
    root_of = pl.col("node_key").str.split("/").list.first()
    novos = adicional.join(base.select(key), on=key, how="anti").with_columns(
        pl.when(root_of.is_in(list(relabel)))
        .then(
            pl.concat_list(
                [
                    root_of.replace_strict(relabel, default=None),
                    pl.col("path_labels").list.slice(1),
                ]
            )
        )
        .otherwise(pl.col("path_labels"))
        .alias("path_labels"),
        (pl.col("sort_order") + offset).cast(pl.Int32),
    )
    info.update(
        raizes_resolvidas=sorted(relabel),
        rotulos_raiz_trocados={
            r["node_key"]: [r["label_o"], r["label"]]
            for r in roots.to_dicts()
            if r["label"] != r["label_o"]
        },
        deslocamento_ordem_onda=offset,
    )
    return novos


def unir_dimensao(
    nome: str,
    base: pl.DataFrame,
    adicional: pl.DataFrame,
    chave: list[str],
    *,
    acrescentar_coordenadas: bool = False,
    base_combinada: bool = False,
) -> tuple[pl.DataFrame, dict[str, Any]]:
    """Une ``adicional`` a ``base`` pela ``chave`` e devolve o resultado e a evidência.

    A base vem primeiro e com a mesma ordem; o acréscimo só traz chaves novas (com a
    exceção de ``dim_indicator`` em acréscimo de coordenadas, que amplia a linha comum).
    """
    exigir(base.schema == adicional.schema, f"{nome}: schema diferente")
    if nome == "dim_indicator" and acrescentar_coordenadas:
        combined = unir_metadados_indicador(base, adicional)
        return combined, {
            "curado": base.height,
            "onda": adicional.height,
            "comuns": base.join(adicional.select(chave), on=chave, how="semi").height,
            "combinado": combined.height,
        }
    both = base.join(adicional, on=chave, how="inner", suffix="_o")
    cols = [c for c in base.columns if c not in chave]
    diff = (
        both.filter(pl.any_horizontal([~pl.col(c).eq_missing(pl.col(c + "_o")) for c in cols]))
        if cols
        else both.head(0)
    )
    info: dict[str, Any] = {"curado": base.height, "onda": adicional.height, "comuns": both.height}
    if nome == "dim_indicator_node":
        novos = _unir_arvore(
            base, adicional, chave, diff, cols, base_combinada=base_combinada, info=info
        )
    else:
        exigir(diff.is_empty(), f"{nome}: {diff.height} chaves comuns com atributos diferentes")
        novos = adicional.join(base.select(chave), on=chave, how="anti")
    out = pl.concat([base, novos.select(base.columns)], how="vertical")
    exigir(out.select(chave).is_unique().all(), f"{nome}: chave repetida")
    info["combinado"] = out.height
    return out, info
