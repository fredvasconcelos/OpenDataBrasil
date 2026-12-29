"""Prova automática da ADR-0056 para os % oficiais de tabelas novas.

Regra aprovada em 13/12/2026 (ADR-0056) e aplicada sem decisão nova (mantenedor, 20/12):
o % oficial SIDRA ("percentual do total geral", Id = básica + 1.000.000) é unido ao KPI
da básica quando, em **todas** as células publicadas do %,

    round(100 * básica / básica[primeira categoria do descritor em cada classificação], 5)

reproduz o valor oficial até uma unidade da 5ª casa, na mesma unidade territorial e no
mesmo período, sem perder nenhum valor publicado. Quando não, o % fica separado, com o
motivo, e vai para a fila de decisões do relatório. A base de cada dimensão é
``published_total`` se a primeira categoria for o Total da Gold, senão
``published_group`` com essa categoria. A decisão sai no formato
``percentuais-oficiais/1``, o mesmo que ``unir_percentuais_oficiais.py`` aplica.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import polars as pl

DESLOCAMENTO = 1_000_000
TOLERANCIA = 1.000001e-5
_PCT = re.compile(r"^sidra_t(\d+)_v(\d+)$")
MOTIVOS_SEPARADO = (
    "sem_basica",
    "classificacao_fora_do_descritor",
    "classificacao_sem_total",
    "pct_em_recorte_sem_basica",
    "denominador_ausente_em_parte",
    "diverge",
)


def basica_de(percentual: str) -> str | None:
    """KPI da básica de um % oficial nativo, ou ``None`` se não for um."""
    m = _PCT.match(percentual)
    if m is None or int(m.group(2)) < DESLOCAMENTO:
        return None
    return f"sidra_t{m.group(1)}_v{int(m.group(2)) - DESLOCAMENTO}"


def primeiras_categorias(descritor: Mapping[str, Any]) -> dict[str, str]:
    """Classificação → primeira categoria do descritor (``tNcC:categoria``)."""
    t = descritor["Id"]
    return {
        f"t{t}c{c['Id']}": f"t{t}c{c['Id']}:{c['Categorias'][0]['Id']}"
        for c in descritor["Classificacoes"]
        if c.get("Categorias")
    }


def provar(  # noqa: PLR0911 - uma saída por regra, na ordem da ADR-0056
    percentual: str,
    *,
    kpi_basica: Mapping[str, Any] | None,
    primeiras: Mapping[str, str],
    totais_gold: Mapping[str, str],
    observacoes: pl.DataFrame,
) -> dict[str, Any]:
    """Decisão ``percentuais-oficiais/1`` de um % e as contagens da prova.

    ``observacoes`` tem as células do % e da básica: ``indicator_id``,
    ``geography_key``, ``period``, ``breakdown_key`` e ``value`` (nulo onde a fonte
    não publica valor).
    """
    basica = basica_de(percentual)
    if basica is None:
        msg = f"{percentual} não é um % oficial"
        raise ValueError(msg)
    t, v = _PCT.match(percentual).groups()  # type: ignore[union-attr]
    registro: dict[str, Any] = {
        "percentual": percentual,
        "basica": basica,
        "tabela": t,
        "variavel_percentual": v,
        "variavel_basica": str(int(v) - DESLOCAMENTO),
    }

    def separado(motivo: str, **prova: Any) -> dict[str, Any]:
        return {**registro, "decisao": "manter_separado", "motivo": motivo, "prova": prova}

    if kpi_basica is None:
        return separado("sem_basica")
    dimensoes = []
    for dim in kpi_basica["dimensions"]:
        c = dim["classification"]
        if c not in primeiras:
            return separado(f"classificacao_fora_do_descritor:{c}")
        if not dim["total_published"]:
            return separado(f"classificacao_sem_total:{c}")
        f = primeiras[c]
        total = f == totais_gold.get(c)
        dimensoes.append(
            {
                "classification": c,
                "share_basis": "published_total" if total else "published_group",
                "share_base_category": None if total else f,
            }
        )
    chave = ["geography_key", "period", "breakdown_key"]
    obs = observacoes.select(
        "indicator_id", *chave, pl.col("value").cast(pl.Float64).alias("value")
    )
    pct = obs.filter(pl.col("indicator_id") == percentual, pl.col("value").is_not_null()).drop(
        "indicator_id"
    )
    bas = obs.filter(pl.col("indicator_id") == basica).drop("indicator_id")
    # A chave do recorte é comparada como conjunto de componentes (a ordem é da Gold).
    denominador = "|".join(sorted(primeiras[d["classification"]] for d in kpi_basica["dimensions"]))
    normalizada = pl.col("breakdown_key").str.split("|").list.sort().list.join("|")
    den = bas.filter(normalizada == denominador).select(
        "geography_key", "period", pl.col("value").alias("den")
    )
    j = (
        pct.rename({"value": "pct"})
        .join(bas.rename({"value": "v"}), on=chave, how="left")
        .join(den, on=["geography_key", "period"], how="left")
    )
    publicadas = j.height
    sem_basica = j.filter(pl.col("v").is_null()).height
    # 0 % sobre Total 0 é o que a fonte publica quando não há base: não é perda.
    zero_sobre_zero = j.filter(
        pl.col("v").is_not_null() & (pl.col("den") == 0) & (pl.col("pct") == 0)
    ).height
    sem_den = (
        j.filter(
            pl.col("v").is_not_null() & (pl.col("den").is_null() | (pl.col("den") == 0))
        ).height
        - zero_sobre_zero
    )
    cmp = j.filter(pl.col("v").is_not_null() & pl.col("den").is_not_null() & (pl.col("den") != 0))
    iguais = cmp.filter(
        ((100 * pl.col("v") / pl.col("den")).round(5) - pl.col("pct")).abs() <= TOLERANCIA
    ).height
    prova = {
        "celulas_publicadas": publicadas,
        "sem_celula_basica": sem_basica,
        "sem_denominador": sem_den,
        "zero_sobre_zero": zero_sobre_zero,
        "comparadas": cmp.height,
        "iguais": iguais,
        "denominador": denominador,
    }
    if publicadas == 0:
        return separado("pct_em_recorte_sem_basica", **prova)
    if sem_basica:
        return separado("pct_em_recorte_sem_basica", **prova)
    if sem_den:
        return separado("denominador_ausente_em_parte", **prova)
    if iguais != cmp.height:
        return separado("diverge", **prova)
    motivo = (
        "unir_total"
        if all(d["share_basis"] == "published_total" for d in dimensoes)
        else "unir_primeira_categoria"
    )
    return {**registro, "decisao": "unir", "motivo": motivo, "dimensoes": dimensoes, "prova": prova}


def decisoes_para_aplicar(
    anteriores: Mapping[str, Any], novas: list[dict[str, Any]], kpis_portal: set[str]
) -> dict[str, Any]:
    """Arquivo de decisões para o portal acrescido.

    As decisões anteriores ``unir`` já foram aplicadas na base: o % delas não pode estar
    no portal. As ``manter_separado`` continuam valendo para os % que seguem no portal.
    As novas não podem repetir uma anterior.
    """
    antigas = {d["percentual"]: d for d in anteriores["pares"]}
    repetidas = sorted(set(antigas) & {d["percentual"] for d in novas})
    if repetidas:
        msg = f"decisão nova para % já decidido: {repetidas[:10]}"
        raise ValueError(msg)
    voltaram = sorted(p for p, d in antigas.items() if d["decisao"] == "unir" and p in kpis_portal)
    if voltaram:
        msg = f"% já unido de volta ao portal: {voltaram[:10]}"
        raise ValueError(msg)
    mantidas = [d for p, d in antigas.items() if p in kpis_portal]
    return {
        **{k: v for k, v in anteriores.items() if k != "pares"},
        "pares": mantidas + [{k: v for k, v in d.items() if k != "prova"} for d in novas],
    }
