"""Combina a configuração do portal curada com a da carga nativa (M1 do merge).

- os temas, subtemas e KPIs curados ficam como estão;
- os KPIs nativos de suporte estatístico (coeficiente de variação, limites, intervalos)
  não viram KPI autônomo, como na revisão da onda;
- os KPIs nativos que duplicam um curado (mesma tabela e variável, D-3) saem da
  navegação; ficam registrados como alias do curado em ``aliases``;
- um tema nativo cujo id colide com um curado recebe o prefixo ``sidra_`` (D-11);
- os KPIs nativos de tabelas cobertas pela sucessora (``--substituidas``, D-12a) saem da
  navegação e da busca; a lista é aprovada pelo mantenedor e a Gold não muda;
- as séries unificadas (``--series``, ADR-0052) entram como subtema do tema nativo
  declarado no cadastro, um KPI por medida, com a classificação unificada;
- nenhum valor, unidade ou regra de detalhamento é alterado.

Uso: python -I combinar_portal_sidra.py --curado <dir portal-beta> --onda portal.json \
        --pares pares-d3.csv --saida portal-combinado.json --relatorio portal-relatorio.json \
        [--substituidas configs/catalog/tabelas-substituidas.toml]
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import tomllib
from pathlib import Path
from typing import Any

from odb_semantics.panorama import Panorama, load_panorama
from odb_semantics.portal import PortalConfig, load_portal

SUPPORT = re.compile(
    r"coeficiente de varia|limite (?:inferior|superior)|intervalo de confian", re.I
)
NATIVE_ID = re.compile(r"^sidra_t(\d+)_v\d+(?:_m\d+)?$")  # _m: medida por categoria (ADR-0053)


def load_superseded(path: str | None) -> dict[str, str]:
    """Tabela antiga → sucessora, da lista aprovada (D-12a). Sem arquivo, nada sai."""
    if not path:
        return {}
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for row in data.get("tabelas", []):
        old, new = str(row["tabela"]), str(row["sucessora"])
        if not old.isdigit() or not new.isdigit() or old == new:
            raise SystemExit(f"tabela substituída inválida: {old} → {new}")
        if old in out:
            raise SystemExit(f"tabela substituída repetida: {old}")
        if not row.get("aprovada_em") or not row.get("link_oficial"):
            raise SystemExit(f"tabela substituída sem aprovação ou link oficial: {old}")
        out[old] = new
    if set(out) & set(out.values()):
        raise SystemExit("uma tabela substituída não pode ser sucessora de outra na lista")
    return out


def series_subtheme(serie: dict[str, Any]) -> dict[str, Any]:
    """Subtema de uma série unificada: um KPI por medida, classes e produtos exploráveis."""
    total = next(c for c in serie["categorias"] if c["code"] == "0000")
    return {
        "id": serie["id"],
        "label": serie["label"],
        "kpis": [
            {
                "id": f"{serie['id']}_{m['id']}",
                "label": m["label"],
                "indicator": f"{serie['id']}_{m['id']}",
                "dimensions": [
                    {
                        "classification": serie["classificacao_id"],
                        "partition": "p" + total["key"].split(":")[1],
                        "label": "Classes da CNAE 2.0 e produtos (Prodlist)",
                        "share_basis": "none",
                        "native_categories": True,
                        "sum_categories": False,
                    }
                ],
                "category_shares": False,
            }
            for m in serie["medidas"]
        ],
    }


def native_table(kpi_id: str) -> str | None:
    """Número da tabela de origem de um KPI nativo (``sidra_t<tabela>_v<variável>``)."""
    m = NATIVE_ID.match(kpi_id)
    return m.group(1) if m else None


def native_measure_label(kpi: dict[str, Any], indicator: dict[str, Any]) -> str:
    """Distingue a derivada oficial no objetivo; unidade não vira qualificador.

    Só a combinação validada da D-5 (% e nota do contrato explícito) recebe o prefixo.
    O nome da variável de origem permanece na Gold e na ficha de proveniência.
    """
    label = str(kpi["label"])
    official = indicator.get("unit") == "%" and any(
        c.startswith("Percentual oficial publicado pelo SIDRA (D-5);")
        for c in indicator.get("caveats", [])
    )
    if official and not re.search(r"\bpercentual\b", label, re.I):
        return "Percentual oficial: " + label
    return label


def main() -> None:  # noqa: PLR0912, PLR0915 - etapas sequenciais com relatório
    p = argparse.ArgumentParser()
    p.add_argument("--curado", required=True)
    p.add_argument("--onda", required=True)
    p.add_argument("--pares", required=True)
    p.add_argument("--saida", required=True)
    p.add_argument("--relatorio", required=True)
    p.add_argument("--panorama", required=True, help="panorama curado (TOML)")
    p.add_argument("--semantica", required=True, help="semantic.json da carga nativa")
    p.add_argument("--panorama-saida", required=True)
    p.add_argument("--substituidas", help="tabelas cobertas pela sucessora (D-12a)")
    p.add_argument("--series", help="series-unificadas.json (ADR-0052)")
    args = p.parse_args()
    superseded = load_superseded(args.substituidas)
    cur = load_portal(args.curado, "demografia").model_dump(mode="json")
    ond = json.loads(Path(args.onda).read_text())
    semantic = json.loads(Path(args.semantica).read_text())
    indicators = {i["id"]: i for i in semantic["indicators"]}
    with open(args.pares, newline="") as f:
        pairs = list(csv.DictReader(f))
    alias: dict[str, str] = {}
    for row in pairs:
        alias.setdefault(row["nativo"], row["curado"])
    cur_theme_ids = {t["id"] for t in cur["themes"]}
    cur_sub_ids = {s["id"] for t in cur["themes"] for s in t["subthemes"]}
    cur_kpis = {k["id"] for t in cur["themes"] for s in t["subthemes"] for k in s["kpis"]}
    report: dict[str, Any] = {
        "suporte_removido": 0,
        "duplicados_removidos": [],
        "temas_renomeados": {},
        "subtemas_sem_kpi": 0,
        "substituidas_removidas": {},
    }
    native_tables = {
        native_table(k["id"]) for t in ond["themes"] for s in t["subthemes"] for k in s["kpis"]
    }
    pan_cur = load_panorama(args.panorama).model_dump(mode="json", exclude_defaults=True)
    curated_tables = {
        str(k.get("tabela"))
        for t in pan_cur["temas"]
        for s in t["subtemas"]
        for k in s["kpis"]
        if k.get("tabela")
    }
    # Tabela da lista sem KPI nativo: não foi capturada; a lista só impede a captura.
    report["substituidas_nao_capturadas"] = sorted(
        (old for old in superseded if old not in native_tables), key=int
    )
    for old, new in superseded.items():
        if old not in native_tables:
            continue
        if new not in native_tables and new not in curated_tables:
            # A antiga só sai se a sucessora continua servida (D-12a).
            raise SystemExit(f"sucessora {new} da tabela {old} não está no portal")
    series = json.loads(Path(args.series).read_text())["series"] if args.series else []
    series_by_theme: dict[str, list[dict[str, Any]]] = {}
    series_items: dict[str, dict[str, str]] = {}
    for serie in series:
        series_by_theme.setdefault(serie["tema_portal"], []).append(series_subtheme(serie))
        for medida in serie["medidas"]:
            last = [f["tabela"] for f in serie["fases"] if f["tabela"] in medida["variaveis"]][-1]
            series_items[f"{serie['id']}_{medida['id']}"] = {
                "tabela": last,
                "variavel": medida["variaveis"][last],
                "pesquisa": serie["pesquisa"],
            }
    unused = set(series_by_theme) - {t["id"] for t in ond["themes"]}
    if unused:
        raise SystemExit(f"série sem tema nativo: {sorted(unused)}")
    themes = []
    report["percentuais_com_rotulo_explicito"] = []
    for theme in ond["themes"]:
        subs = []
        for sub in theme["subthemes"]:
            kpis = []
            for k in sub["kpis"]:
                if SUPPORT.search(k["label"]):
                    report["suporte_removido"] += 1
                    continue
                origem = native_table(k["id"])
                if origem is not None and origem in superseded:
                    report["substituidas_removidas"][k["id"]] = superseded[origem]
                    continue
                if k["id"] in alias:
                    report["duplicados_removidos"].append(k["id"])
                    continue
                if k["id"] in cur_kpis:
                    raise SystemExit(f"KPI nos dois lados sem par registrado: {k['id']}")
                label = native_measure_label(k, indicators.get(k["indicator"], {}))
                if label != k["label"]:
                    report["percentuais_com_rotulo_explicito"].append(k["id"])
                kpis.append({**k, "label": label, "category_shares": False})
            if not kpis:
                report["subtemas_sem_kpi"] += 1
                continue
            if sub["id"] in cur_sub_ids:
                raise SystemExit(f"subtema nos dois lados: {sub['id']}")
            subs.append({**sub, "kpis": kpis})
        subs += series_by_theme.get(theme["id"], [])
        if not subs:
            continue
        tid = theme["id"]
        if tid in cur_theme_ids:
            report["temas_renomeados"][tid] = "sidra_" + tid
            tid = "sidra_" + tid
        themes.append({**theme, "id": tid, "subthemes": subs})
    order = list(cur.get("dimension_order", [])) + [
        d for d in ond.get("dimension_order", []) if d not in cur.get("dimension_order", [])
    ]
    order += [s["classificacao_id"] for s in series if s["classificacao_id"] not in order]
    merged = {
        **cur,
        "config_version": f"{cur['config_version']}+{ond['config_version']}",
        "dimension_order": order,
        "themes": cur["themes"] + themes,
    }
    config = PortalConfig.model_validate(merged)
    Path(args.saida).write_text(json.dumps(config.model_dump(mode="json"), ensure_ascii=False))
    # Panorama combinado: o curado inteiro e um item por KPI nativo, na mesma árvore do
    # portal (a navegação com panorama segue a taxonomia dele, ADR-0010).
    research = {
        i["id"]: (i["path"][1] if len(i["path"]) > 1 else i["path"][0])
        for i in semantic["indicators"]
    }
    pan = pan_cur
    for theme in themes:
        pan["temas"].append(
            {
                "id": theme["id"],
                "label": theme["label"],
                "subtemas": [
                    {
                        "id": sub["id"],
                        "label": sub["label"],
                        "kpis": [
                            {"id": k["id"], "label": k["label"], **series_items[k["id"]]}
                            if k["id"] in series_items
                            else {
                                "id": k["id"],
                                "label": k["label"],
                                "tabela": re.match(r"^sidra_t(\d+)_v", k["id"]).group(1),
                                "variavel": re.search(r"_v(\d+)(?:_m\d+)?$", k["id"]).group(1),
                                "pesquisa": research[k["id"]],
                            }
                            for k in sub["kpis"]
                        ],
                    }
                    for sub in theme["subthemes"]
                ],
            }
        )
    pan["config_version"] = f"{pan['config_version']}+sidra-onda"
    panorama = Panorama.model_validate(pan)
    Path(args.panorama_saida).write_text(
        json.dumps(panorama.model_dump(mode="json", exclude_defaults=True), ensure_ascii=False)
    )
    report["panorama_itens"] = sum(len(s.kpis) for t in panorama.temas for s in t.subtemas)
    kpis = [k for t in config.themes for s in t.subthemes for k in s.kpis]
    report.update(
        temas=len(config.themes),
        subtemas=sum(len(t.subthemes) for t in config.themes),
        kpis=len(kpis),
        kpis_curados=len(cur_kpis),
        kpis_nativos=len(kpis) - len(cur_kpis),
        aliases={n: c for n, c in alias.items()},
    )
    report["duplicados_removidos"] = sorted(report["duplicados_removidos"])
    Path(args.relatorio).write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(
        json.dumps(
            {k: v for k, v in report.items() if k not in ("aliases", "duplicados_removidos")},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
