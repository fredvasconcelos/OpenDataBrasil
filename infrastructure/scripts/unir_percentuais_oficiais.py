"""Une o % oficial do SIDRA ao KPI da variável básica (ADR-0056).

O SIDRA publica, para cada variável básica com ``AdmitePercentual``, uma variável
derivada "percentual do total geral" com Id = Id da básica + 1.000.000. A prova de
13/12/2026 mostrou que esse % é a célula da básica dividida pela célula com todas as
classificações na **primeira categoria do descritor**, na mesma unidade territorial e
no mesmo período. Onde essa igualdade foi provada em todas as células, o % calculado
pelo portal reproduz o oficial; o KPI separado do % sai da navegação e a básica passa
a oferecer o % em cada detalhe.

Entrada: as configurações geradas (``portal-combinado.json`` e
``panorama-combinado.json``) e o arquivo de decisões com a prova. Nada é inferido
aqui: um par sem decisão, uma decisão incoerente com a configuração ou um KPI de %
sem decisão interrompem a execução. A Gold não é lida nem alterada.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

SCHEMA = "percentuais-oficiais/1"
DESLOCAMENTO = 1_000_000
_PERCENTUAL = re.compile(r"^sidra_t(\d+)_v(\d+)$")
BASES = {"published_total", "published_group"}


class DecisaoInvalidaError(ValueError):
    """Decisão ausente, repetida ou incoerente com a configuração gerada."""


def par_oficial(percentual: str) -> str | None:
    """Id do KPI da básica para um KPI de % oficial nativo, ou ``None``."""
    m = _PERCENTUAL.match(percentual)
    if m is None or int(m.group(2)) < DESLOCAMENTO:
        return None
    return f"sidra_t{m.group(1)}_v{int(m.group(2)) - DESLOCAMENTO}"


def _kpis(portal: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {k["id"]: k for t in portal["themes"] for s in t["subthemes"] for k in s["kpis"]}


def carregar_decisoes(dados: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Decisões por KPI de %, conferidas quanto à forma."""
    if dados.get("schema") != SCHEMA:
        raise DecisaoInvalidaError(f"schema esperado {SCHEMA}")
    decisoes: dict[str, dict[str, Any]] = {}
    for d in dados["pares"]:
        pct = d["percentual"]
        if pct in decisoes:
            raise DecisaoInvalidaError(f"decisão repetida: {pct}")
        if par_oficial(pct) != d["basica"]:
            raise DecisaoInvalidaError(f"{pct}: básica deve ser Id - {DESLOCAMENTO}")
        if d["decisao"] not in ("unir", "manter_separado") or not d.get("motivo"):
            raise DecisaoInvalidaError(f"{pct}: decisão ou motivo inválido")
        if d["decisao"] == "unir":
            for dim in d["dimensoes"]:
                base = dim.get("share_base_category")
                if dim["share_basis"] not in BASES:
                    raise DecisaoInvalidaError(f"{pct}: base {dim['share_basis']} não aceita")
                if (dim["share_basis"] == "published_group") != (base is not None):
                    raise DecisaoInvalidaError(f"{pct}: published_group exige a categoria-base")
                if base is not None and not base.startswith(f"{dim['classification']}:"):
                    raise DecisaoInvalidaError(f"{pct}: categoria-base fora da classificação")
        decisoes[pct] = d
    return decisoes


def aplicar(
    portal: dict[str, Any], panorama: dict[str, Any], decisoes: dict[str, dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Devolve portal e panorama unidos, com o relatório; não altera as entradas."""
    portal = json.loads(json.dumps(portal))
    panorama = json.loads(json.dumps(panorama))
    kpis = _kpis(portal)
    oficiais = sorted(k for k in kpis if par_oficial(k) is not None)
    sem_decisao = [k for k in oficiais if k not in decisoes]
    if sem_decisao:
        raise DecisaoInvalidaError(f"KPIs de % sem decisão: {sem_decisao[:10]}")
    fora = sorted(set(decisoes) - set(oficiais))
    if fora:
        raise DecisaoInvalidaError(f"decisões para KPIs ausentes da configuração: {fora[:10]}")

    unir = {p: d for p, d in decisoes.items() if d["decisao"] == "unir"}
    for pct, d in unir.items():
        base = kpis.get(d["basica"])
        if base is None:
            raise DecisaoInvalidaError(f"{pct}: básica {d['basica']} ausente")
        if base["indicator"] != d["basica"]:
            raise DecisaoInvalidaError(f"{pct}: básica aponta outro indicador")
        esperado = [x["classification"] for x in base["dimensions"]]
        if [x["classification"] for x in d["dimensoes"]] != esperado:
            raise DecisaoInvalidaError(f"{pct}: dimensões da decisão diferem da básica")
        por_classe = {x["classification"]: x for x in d["dimensoes"]}
        for dim in base["dimensions"]:
            if not dim["total_published"]:
                raise DecisaoInvalidaError(f"{pct}: {dim['classification']} sem Total")
            dim["share_basis"] = por_classe[dim["classification"]]["share_basis"]
            dim["share_base_category"] = por_classe[dim["classification"]].get(
                "share_base_category"
            )
        base["category_shares"] = True

    removidos = set(unir)
    for tema in portal["themes"]:
        for sub in tema["subthemes"]:
            sub["kpis"] = [k for k in sub["kpis"] if k["id"] not in removidos]
        tema["subthemes"] = [s for s in tema["subthemes"] if s["kpis"]]
    portal["themes"] = [t for t in portal["themes"] if t["subthemes"]]

    no_panorama = _remover_do_panorama(panorama, removidos)
    relatorio = {
        "schema": SCHEMA,
        "kpis_percentuais": len(oficiais),
        "unidos": len(unir),
        "mantidos_separados": len(oficiais) - len(unir),
        "motivos": dict(Counter(d["motivo"].split(":")[0] for d in decisoes.values())),
        "bases": dict(Counter(x["share_basis"] for d in unir.values() for x in d["dimensoes"])),
        "removidos_do_panorama": no_panorama,
        "kpis_antes": len(kpis),
        "kpis_depois": len(_kpis(portal)),
    }
    return portal, panorama, relatorio


def _remover_do_panorama(panorama: dict[str, Any], removidos: set[str]) -> int:
    """Tira os KPIs unidos do panorama; subtemas e temas vazios também saem."""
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


def _validar(portal: dict[str, Any]) -> None:
    """Confere o resultado com o mesmo modelo que a API usa."""
    from odb_semantics.portal import PortalConfig  # noqa: PLC0415 - só no worker

    PortalConfig.model_validate(portal)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    """Linha de comando: entradas e saídas explícitas, sem sobrescrever."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--portal", required=True)
    p.add_argument("--panorama", required=True)
    p.add_argument("--decisoes", required=True)
    p.add_argument("--portal-saida", required=True)
    p.add_argument("--panorama-saida", required=True)
    p.add_argument("--relatorio", required=True)
    a = p.parse_args()
    entradas = {n: Path(getattr(a, n)) for n in ("portal", "panorama", "decisoes")}
    saidas = [Path(a.portal_saida), Path(a.panorama_saida), Path(a.relatorio)]
    existentes = [str(s) for s in saidas if s.exists()]
    if existentes:
        raise SystemExit(f"saída já existe, não sobrescrevo: {existentes}")
    portal, panorama, rel = aplicar(
        json.loads(entradas["portal"].read_text(encoding="utf-8")),
        json.loads(entradas["panorama"].read_text(encoding="utf-8")),
        carregar_decisoes(json.loads(entradas["decisoes"].read_text(encoding="utf-8"))),
    )
    _validar(portal)
    saidas[0].write_text(json.dumps(portal, ensure_ascii=False), encoding="utf-8")
    saidas[1].write_text(json.dumps(panorama, ensure_ascii=False), encoding="utf-8")
    rel["entradas_sha256"] = {n: _sha(c) for n, c in entradas.items()}
    rel["saidas_sha256"] = {s.name: _sha(s) for s in saidas[:2]}
    saidas[2].write_text(json.dumps(rel, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(rel, ensure_ascii=False))


if __name__ == "__main__":
    main()
