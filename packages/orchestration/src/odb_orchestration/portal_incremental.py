"""Portal e panorama combinados por acréscimo (ADR-0063).

O combinado da base (curado + nativo, com o que veio depois: Sinesp, união dos % da
ADR-0056) fica como está. Só os KPIs nativos novos da remessa entram, cada um no tema e
no subtema que o portal nativo unido dá a ele, na mesma posição que a combinação
completa (``combinar_portal_sidra.py``) daria. Os filtros (suporte, substituídas, pares
D-3) e o rótulo do % vêm do próprio script, carregado da árvore do release.

Um KPI novo que já exista na base, um subtema novo que coincida com um curado ou um
tema nativo sem lugar interrompem: nada é inferido.
"""

from __future__ import annotations

import csv
import json
import re
import runpy
from pathlib import Path
from typing import Any

_TABELA = re.compile(r"^sidra_t(\d+)_v")
_VARIAVEL = re.compile(r"_v(\d+)(?:_m\d+)?$")


class AcrescimoInvalidoError(ValueError):
    """O acréscimo não tem lugar único no combinado da base."""


def _kpis(portal: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {k["id"]: k for t in portal["themes"] for s in t["subthemes"] for k in s["kpis"]}


def _inserir(lista: list[Any], item: Any, depois_de: Any | None) -> None:
    """Insere ``item`` logo depois de ``depois_de`` (ou no começo)."""
    lista.insert(0 if depois_de is None else lista.index(depois_de) + 1, item)


def _tema_da_base(combinado: dict[str, Any], nativo_base: set[str], tid: str) -> str | None:
    """Id do tema nativo no combinado da base: o próprio ou ``sidra_<id>`` se renomeado."""
    ids = {t["id"] for t in combinado["themes"]}
    if "sidra_" + tid in ids:
        return "sidra_" + tid
    if tid in ids and tid in nativo_base:
        return tid
    return None


def acrescentar(  # noqa: PLR0912, PLR0915 - uma passada, com relatório
    *,
    script: Path,
    portal_base: dict[str, Any],
    panorama_base: dict[str, Any],
    nativo_base: dict[str, Any],
    nativo_novo: dict[str, Any],
    semantica_nova: dict[str, Any],
    pares: Path,
    substituidas: Path,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Combinado da base + KPIs nativos novos; devolve portal, panorama e relatório."""
    regras = runpy.run_path(str(script))
    suporte, tabela_nativa = regras["SUPPORT"], regras["native_table"]
    rotulo = regras["native_measure_label"]
    superadas = regras["load_superseded"](str(substituidas))
    with pares.open(newline="") as f:
        alias = {r["nativo"]: r["curado"] for r in csv.DictReader(f)}
    indicadores = {i["id"]: i for i in semantica_nova["indicators"]}
    pesquisa = {
        i["id"]: (i["path"][1] if len(i["path"]) > 1 else i["path"][0])
        for i in semantica_nova["indicators"]
    }
    portal = json.loads(json.dumps(portal_base))
    panorama = json.loads(json.dumps(panorama_base))
    ja = _kpis(portal)
    antigos = set(_kpis(nativo_base))
    temas_nativos_base = {t["id"] for t in nativo_base["themes"]}
    rel: dict[str, Any] = {
        "kpis_novos": [],
        "suporte_removido": 0,
        "substituidas_removidas": {},
        "duplicados_removidos": [],
        "percentuais_com_rotulo_explicito": [],
        "subtemas_novos": [],
        "temas_novos": [],
    }
    anterior_tema: str | None = None
    for tema in nativo_novo["themes"]:
        destino_id = _tema_da_base(portal, temas_nativos_base, tema["id"])
        novos_do_tema = []
        for sub in tema["subthemes"]:
            kpis = []
            for k in sub["kpis"]:
                if k["id"] in antigos:
                    continue
                if suporte.search(k["label"]):
                    rel["suporte_removido"] += 1
                    continue
                origem = tabela_nativa(k["id"])
                if origem is not None and origem in superadas:
                    rel["substituidas_removidas"][k["id"]] = superadas[origem]
                    continue
                if k["id"] in alias:
                    rel["duplicados_removidos"].append(k["id"])
                    continue
                if k["id"] in ja:
                    msg = f"KPI novo já está no combinado da base: {k['id']}"
                    raise AcrescimoInvalidoError(msg)
                texto = rotulo(k, indicadores.get(k["indicator"], {}))
                if texto != k["label"]:
                    rel["percentuais_com_rotulo_explicito"].append(k["id"])
                kpis.append({**k, "label": texto, "category_shares": False})
            if kpis:
                novos_do_tema.append((sub, kpis))
        if destino_id is None and not novos_do_tema:
            continue
        if destino_id is None:
            ids = {t["id"] for t in portal["themes"]}
            destino_id = "sidra_" + tema["id"] if tema["id"] in ids else tema["id"]
            alvo = {**tema, "id": destino_id, "subthemes": []}
            pos = (
                next(t for t in portal["themes"] if t["id"] == anterior_tema)
                if anterior_tema
                else None
            )
            _inserir(portal["themes"], alvo, pos)
            pan_alvo = {"id": destino_id, "label": tema["label"], "subtemas": []}
            pan_pos = (
                next(t for t in panorama["temas"] if t["id"] == anterior_tema)
                if anterior_tema
                else None
            )
            _inserir(panorama["temas"], pan_alvo, pan_pos)
            rel["temas_novos"].append(destino_id)
        anterior_tema = destino_id
        alvo = next(t for t in portal["themes"] if t["id"] == destino_id)
        pan_alvo = next(t for t in panorama["temas"] if t["id"] == destino_id)
        ordem_subs = [s["id"] for s in tema["subthemes"]]
        for sub, kpis in novos_do_tema:
            existente = next((s for s in alvo["subthemes"] if s["id"] == sub["id"]), None)
            pan_sub = next((s for s in pan_alvo["subtemas"] if s["id"] == sub["id"]), None)
            if existente is None:
                if any(s["id"] == sub["id"] for t in portal["themes"] for s in t["subthemes"]):
                    msg = f"subtema novo coincide com outro tema: {sub['id']}"
                    raise AcrescimoInvalidoError(msg)
                anteriores = ordem_subs[: ordem_subs.index(sub["id"])]
                pos = next((s for s in reversed(alvo["subthemes"]) if s["id"] in anteriores), None)
                existente = {**sub, "kpis": []}
                _inserir(alvo["subthemes"], existente, pos)
                pan_pos = next(
                    (s for s in reversed(pan_alvo["subtemas"]) if s["id"] in anteriores), None
                )
                pan_sub = {"id": sub["id"], "label": sub["label"], "kpis": []}
                _inserir(pan_alvo["subtemas"], pan_sub, pan_pos)
                rel["subtemas_novos"].append(sub["id"])
            assert pan_sub is not None  # noqa: S101 - mantido junto com o do portal
            ordem = [k["id"] for k in sub["kpis"]]
            for k in kpis:
                anteriores_k = ordem[: ordem.index(k["id"])]
                pos = next(
                    (x for x in reversed(existente["kpis"]) if x["id"] in anteriores_k), None
                )
                _inserir(existente["kpis"], k, pos)
                item = {
                    "id": k["id"],
                    "label": k["label"],
                    "tabela": _TABELA.match(k["id"]).group(1),  # type: ignore[union-attr]
                    "variavel": _VARIAVEL.search(k["id"]).group(1),  # type: ignore[union-attr]
                    "pesquisa": pesquisa[k["id"]],
                }
                pan_pos = next(
                    (x for x in reversed(pan_sub["kpis"]) if x["id"] in anteriores_k), None
                )
                _inserir(pan_sub["kpis"], item, pan_pos)
                rel["kpis_novos"].append(k["id"])
    # Cada dimensão nova entra logo depois da que a antecede no nativo unido (antes das
    # dimensões das séries, que a combinação completa põe no fim).
    ordem_dim = list(portal.get("dimension_order", []))
    nativas = list(nativo_novo.get("dimension_order", []))
    for n, d in enumerate(nativas):
        if d in ordem_dim:
            continue
        antes = next((x for x in reversed(nativas[:n]) if x in ordem_dim), None)
        _inserir(ordem_dim, d, antes)
    portal["dimension_order"] = ordem_dim
    rel["duplicados_removidos"].sort()
    return portal, panorama, rel
