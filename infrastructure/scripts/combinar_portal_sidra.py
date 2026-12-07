"""Combina a configuração do portal curada com a da carga nativa (M1 do merge).

- os temas, subtemas e KPIs curados ficam como estão;
- os KPIs nativos de suporte estatístico (coeficiente de variação, limites, intervalos)
  não viram KPI autônomo, como na revisão da onda;
- os KPIs nativos que duplicam um curado (mesma tabela e variável, D-3) saem da
  navegação; ficam registrados como alias do curado em ``aliases``;
- um tema nativo cujo id colide com um curado recebe o prefixo ``sidra_`` (D-11);
- nenhum valor, unidade ou regra de detalhamento é alterado.

Uso: python -I combinar_portal_sidra.py --curado <dir portal-beta> --onda portal.json \
        --pares pares-d3.csv --saida portal-combinado.json --relatorio portal-relatorio.json
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path

from odb_semantics.panorama import Panorama, load_panorama
from odb_semantics.portal import PortalConfig, load_portal

SUPPORT = re.compile(r"coeficiente de varia|limite (?:inferior|superior)|intervalo de confian", re.I)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--curado", required=True)
    p.add_argument("--onda", required=True)
    p.add_argument("--pares", required=True)
    p.add_argument("--saida", required=True)
    p.add_argument("--relatorio", required=True)
    p.add_argument("--panorama", required=True, help="panorama curado (TOML)")
    p.add_argument("--semantica", required=True, help="semantic.json da carga nativa")
    p.add_argument("--panorama-saida", required=True)
    args = p.parse_args()
    cur = load_portal(args.curado, "demografia").model_dump(mode="json")
    ond = json.loads(Path(args.onda).read_text())
    with open(args.pares, newline="") as f:
        pairs = list(csv.DictReader(f))
    alias = {}
    for row in pairs:
        alias.setdefault(row["nativo"], row["curado"])
    cur_theme_ids = {t["id"] for t in cur["themes"]}
    cur_sub_ids = {s["id"] for t in cur["themes"] for s in t["subthemes"]}
    cur_kpis = {k["id"] for t in cur["themes"] for s in t["subthemes"] for k in s["kpis"]}
    report = {"suporte_removido": 0, "duplicados_removidos": [], "temas_renomeados": {}, "subtemas_sem_kpi": 0}
    themes = []
    for theme in ond["themes"]:
        subs = []
        for sub in theme["subthemes"]:
            kpis = []
            for k in sub["kpis"]:
                if SUPPORT.search(k["label"]):
                    report["suporte_removido"] += 1
                    continue
                if k["id"] in alias:
                    report["duplicados_removidos"].append(k["id"])
                    continue
                if k["id"] in cur_kpis:
                    raise SystemExit(f"KPI nos dois lados sem par registrado: {k['id']}")
                kpis.append({**k, "category_shares": False})
            if not kpis:
                report["subtemas_sem_kpi"] += 1
                continue
            if sub["id"] in cur_sub_ids:
                raise SystemExit(f"subtema nos dois lados: {sub['id']}")
            subs.append({**sub, "kpis": kpis})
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
        for i in json.loads(Path(args.semantica).read_text())["indicators"]
    }
    pan = load_panorama(args.panorama).model_dump(mode="json", exclude_defaults=True)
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
                            {
                                "id": k["id"],
                                "label": k["label"],
                                "tabela": re.match(r"^sidra_t(\d+)_v", k["id"]).group(1),
                                "variavel": re.search(r"_v(\d+)$", k["id"]).group(1),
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
    Path(args.panorama_saida).write_text(json.dumps(panorama.model_dump(mode="json", exclude_defaults=True), ensure_ascii=False))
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
    print(json.dumps({k: v for k, v in report.items() if k not in ("aliases", "duplicados_removidos")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
