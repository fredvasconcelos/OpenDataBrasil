"""Total sem valor na fonte e KPI vazio (ADR-0064), no pacote do catálogo.

O SIDRA às vezes publica a célula de abertura de um indicador (todas as classificações
no Total) com ``..`` ("não se aplica") em todos os níveis e períodos, embora haja
valores ao detalhar uma classificação. O portal abre o KPI nessa célula e mostra só
"não se aplica". A regra:

- **abertura sem valor:** todas as células de abertura do indicador são
  ``not_applicable``. As classificações do menor conjunto que, detalhado sozinho, tem
  valor passam a "Total não publicado" no portal (caso 3 da D-R2 da ADR-0053): sem
  soma e sem participação nessa classificação; a API abre na primeira categoria;
- **KPI sem valor:** nenhuma célula do indicador tem valor; o KPI sai do portal e do
  panorama.

Nada muda na Gold: o ``..`` da fonte continua registrado. Só o pacote muda.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from functools import partial
from typing import Any

import polars as pl

# Estados que são valor publicado (ADR-0007): o zero verdadeiro e o arredondado contam.
COM_VALOR = ("valid", "true_zero", "rounded_zero")
NAO_SE_APLICA = "not_applicable"


def aberturas(celulas_abertura: pl.LazyFrame) -> pl.DataFrame:
    """Por indicador, as células de abertura: quantas e quantas ``..``.

    ``celulas_abertura`` traz ``indicator_id`` e ``value_status`` só das células com
    todas as classificações no Total (a leitura barata, sem a lista de classificações).
    """
    return (
        celulas_abertura.group_by("indicator_id")
        .agg(
            celulas=pl.len(),
            nao_se_aplica=(pl.col("value_status") == NAO_SE_APLICA).sum(),
        )
        .collect(engine="streaming")
    )


def avaliar(celulas: pl.DataFrame, ordem: Mapping[str, Sequence[str]]) -> dict[str, dict[str, Any]]:
    """Decisão por indicador com abertura sem valor (todas ``..``).

    ``celulas``: todas as células desses indicadores, com ``detalhadas``. ``ordem``: as
    classificações de cada indicador, na ordem do KPI (desempate final).
    Devolve ``{"acao": "detalhar", "classificacoes": [...], ...}`` ou ``{"acao": "retirar"}``.
    """
    marcadas = celulas.with_columns(
        tem=pl.col("value_status").is_in(COM_VALOR),
        conjunto=pl.col("detalhadas").list.unique().list.sort(),
    )
    saida: dict[str, dict[str, Any]] = {}
    for (chave_iid,), parte in marcadas.group_by("indicator_id", maintain_order=True):
        iid = str(chave_iid)
        abertura = parte.filter(pl.col("conjunto").list.len() == 0)
        if abertura.height == 0 or (abertura["value_status"] != NAO_SE_APLICA).any():
            continue
        if not parte["tem"].any():
            saida[iid] = {"acao": "retirar", "celulas": parte.height}
            continue
        posicao = {c: i for i, c in enumerate(ordem.get(iid, ()))}
        candidatos = (
            parte.filter(pl.col("tem")).group_by("conjunto").agg(com_valor=pl.len()).to_dicts()
        )

        melhor = min(candidatos, key=partial(_prioridade, posicao=posicao))
        classificacoes = sorted(melhor["conjunto"], key=lambda x: posicao.get(x, len(posicao)))
        saida[iid] = {
            "acao": "detalhar",
            "classificacoes": classificacoes,
            "celulas_com_valor_no_conjunto": int(melhor["com_valor"]),
            "celulas_abertura": abertura.height,
        }
    return saida


def _prioridade(candidato: Mapping[str, Any], posicao: Mapping[str, int]) -> tuple[Any, ...]:
    """Menos classificações, depois mais células com valor, depois a ordem do KPI."""
    pos = sorted(posicao.get(x, len(posicao)) for x in candidato["conjunto"])
    return (len(candidato["conjunto"]), -int(candidato["com_valor"]), pos)


def _kpis(portal: Mapping[str, Any]) -> Iterable[dict[str, Any]]:
    for tema in portal["themes"]:
        for sub in tema["subthemes"]:
            yield from sub["kpis"]


def _remover_do_panorama(panorama: dict[str, Any], removidos: set[str]) -> int:
    total = 0
    for tema in panorama.get("temas", []):
        for sub in tema.get("subtemas", []):
            antes = len(sub.get("kpis", []))
            sub["kpis"] = [
                k for k in sub.get("kpis", []) if k.get("kpi", k.get("id")) not in removidos
            ]
            total += antes - len(sub["kpis"])
        tema["subtemas"] = [s for s in tema.get("subtemas", []) if s.get("kpis")]
    if "temas" in panorama:
        panorama["temas"] = [t for t in panorama["temas"] if t["subtemas"]]
    return total


def aplicar(
    portal: Mapping[str, Any],
    panorama: Mapping[str, Any],
    decisoes: Mapping[str, Mapping[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Portal e panorama com a regra aplicada aos KPIs dos indicadores decididos.

    Não altera as entradas. Uma decisão que não casa com as dimensões do KPI é recusada.
    """
    novo_portal: dict[str, Any] = json.loads(json.dumps(portal))
    novo_panorama: dict[str, Any] = json.loads(json.dumps(panorama))
    detalhados: list[dict[str, Any]] = []
    retirados: set[str] = set()
    for kpi in _kpis(novo_portal):
        d = decisoes.get(str(kpi["indicator"]))
        if d is None:
            continue
        if d["acao"] == "retirar":
            retirados.add(str(kpi["id"]))
            continue
        alvo = set(d["classificacoes"])
        dims = {str(x["classification"]): x for x in kpi["dimensions"]}
        faltam = sorted(alvo - set(dims))
        if faltam:
            msg = f"{kpi['id']}: classificações da decisão fora do KPI: {faltam}"
            raise ValueError(msg)
        for c in sorted(alvo):
            dim = dims[c]
            dim["total_published"] = False
            dim["sum_categories"] = False
            dim["share_basis"] = "none"
            dim["share_base_category"] = None
        partes = [
            x
            for x in kpi["dimensions"]
            if x.get("total_published", True) and x.get("share_basis") != "none"
        ]
        if kpi.get("category_shares") and not partes:
            kpi["category_shares"] = False
        detalhados.append({"kpi": kpi["id"], "classificacoes": sorted(alvo)})
    for tema in novo_portal["themes"]:
        for sub in tema["subthemes"]:
            sub["kpis"] = [k for k in sub["kpis"] if k["id"] not in retirados]
        tema["subthemes"] = [s for s in tema["subthemes"] if s["kpis"]]
    novo_portal["themes"] = [t for t in novo_portal["themes"] if t["subthemes"]]
    no_panorama = _remover_do_panorama(novo_panorama, retirados)
    relatorio: dict[str, Any] = {
        "detalhados": detalhados,
        "retirados": sorted(retirados),
        "retirados_do_panorama": no_panorama,
    }
    return novo_portal, novo_panorama, relatorio
