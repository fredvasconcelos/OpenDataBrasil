"""Fila, bloqueios e lotes do SIDRA (E1 a E3), sem rede.

Lê os descritores congelados, a cobertura do release base e as notas já revistas, e
aplica as regras do ``configs/orchestration/sidra.toml``, na ordem do planejador que
gerou as tranches até a 23 (13/12/2026). Uma tabela entra na fila só se não tiver
observações na base e passar por todas as guardas. A que não passa vai para os
bloqueios, com o motivo. O orquestrador não decide regra: as exceções são as do
arquivo.

As funções do capturador (escopo territorial, catálogo nativo e substituídas) vêm do
``carga_sidra_contratos.py`` da árvore de código do release, como nas demais etapas.
"""

from __future__ import annotations

import gzip
import hashlib
import html
import json
import runpy
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PERIODOS_COM_CONTRATO = frozenset({"Ano", "Mês", "Trimestre"})
NIVEIS_NATIVOS = frozenset({1, 2, 3})


@dataclass(frozen=True)
class Regras:
    """Regras do ``sidra.toml``."""

    max_tabelas: int
    max_celulas: int
    max_celulas_tabela: int
    ano_inicial: int
    max_periodos: int
    revisao_padrao: str
    notas_seguras: frozenset[str]
    presentes_extras: frozenset[str]
    retidas: dict[str, str]
    n5: frozenset[str]
    motivo_n5: str
    niveis: dict[str, frozenset[str]] = field(default_factory=dict)

    @classmethod
    def carregar(cls, caminho: Path) -> Regras:
        """Lê o arquivo; tabela repetida em duas regras do mesmo tipo é erro."""
        d = tomllib.loads(caminho.read_text(encoding="utf-8"))
        retidas: dict[str, str] = {}
        for r in d.get("retidas", []):
            for t in r["tabelas"]:
                if t in retidas:
                    msg = f"tabela {t} em duas regras de retenção"
                    raise ValueError(msg)
                retidas[t] = r["motivo"]
        niveis: dict[str, frozenset[str]] = {}
        for r in d.get("niveis", []):
            for t in r["tabelas"]:
                if t in niveis:
                    msg = f"tabela {t} em duas regras de níveis"
                    raise ValueError(msg)
                niveis[t] = frozenset(r["permitidos"])
        lotes = d["lotes"]
        return cls(
            max_tabelas=int(lotes["max_tabelas"]),
            max_celulas=int(lotes["max_celulas"]),
            max_celulas_tabela=int(lotes["max_celulas_tabela"]),
            ano_inicial=int(lotes["ano_inicial"]),
            max_periodos=int(lotes["max_periodos"]),
            revisao_padrao=d["notas"]["revisao_padrao"],
            notas_seguras=frozenset(_nota(n) for n in d["notas"]["seguras"]),
            presentes_extras=frozenset(d.get("presentes", {}).get("extras", [])),
            retidas=retidas,
            n5=frozenset(d["n5"]["tabelas"]),
            motivo_n5=d["n5"]["motivo"],
            niveis=niveis,
        )


def _nota(texto: str | None) -> str:
    return html.unescape(texto or "").strip()


def notas_revisadas(arquivos: list[Path], regras: Regras) -> dict[str, str]:
    """Nota (texto normalizado) → revisão, das revisões fixadas e das notas seguras."""
    revisoes: dict[str, str] = {}
    for arquivo in arquivos:
        for r in json.loads(arquivo.read_text(encoding="utf-8")):
            revisoes[_nota(r["note"])] = r["review"]
    for nota in regras.notas_seguras:
        revisoes.setdefault(nota, regras.revisao_padrao)
    return revisoes


def tabelas_observadas(indice_metadados: Path) -> set[str]:
    """Tabelas com observações no release base, pela cobertura do índice de metadados."""
    cobertura = json.loads(gzip.decompress(indice_metadados.read_bytes()))["coverage"]
    return {tid for linhas in cobertura.values() for tid in linhas}


def descritores(raiz: Path, indice: Path) -> dict[str, tuple[dict[str, Any], str]]:
    """Descritores congelados, conferidos pelo SHA-256 do índice."""
    saida: dict[str, tuple[dict[str, Any], str]] = {}
    for caminho, ref in json.loads(indice.read_text(encoding="utf-8")).items():
        bruto = (raiz / caminho).read_bytes()
        sha = hashlib.sha256(bruto).hexdigest()
        if sha != ref["sha256"]:
            msg = f"descritor alterado no snapshot: {caminho}"
            raise ValueError(msg)
        d = json.loads(bruto)
        saida[str(d["Id"])] = (d, sha)
    return saida


def lotes(elegiveis: list[dict[str, Any]], regras: Regras) -> list[list[dict[str, Any]]]:
    """Lotes comuns no orçamento; a tabela de lote próprio fica sozinha."""
    saida: list[list[dict[str, Any]]] = []
    for e in sorted(elegiveis, key=lambda e: (e["cells"], int(e["table"]))):
        atual = saida[-1] if saida else None
        cabe = (
            atual is not None
            and not e.get("own_batch")
            and not any(x.get("own_batch") for x in atual)
            and len(atual) < regras.max_tabelas
            and sum(x["cells"] for x in atual) + e["cells"] <= regras.max_celulas
        )
        if cabe and atual is not None:
            atual.append(e)
        else:
            saida.append([e])
    return saida


def planejar(  # noqa: PLR0915 - mesma ordem de blocos do planejador da tranche 23
    *,
    raiz: Path,
    codigo: Path,
    indice_descritores: Path,
    indice_base: Path,
    arquivos_notas: list[Path],
    regras: Regras,
    autorizacao: str,
    teto_tabela_propria: int = 0,
) -> dict[str, Any]:
    """Fila de elegíveis com contrato, bloqueios com motivo e resumo."""
    from odb_cli.panorama_gen import official_notes  # noqa: PLC0415 - pesado, sob demanda
    from odb_ingestion.sidra_batch import fingerprint, integer_annual_plan  # noqa: PLC0415

    captura = runpy.run_path(str(codigo / "infrastructure/scripts/carga_sidra_contratos.py"))
    unidades = {
        u["publicada"]
        for u in tomllib.loads((codigo / "configs/catalog/unidades.toml").read_text())["unidades"]
    }
    substituidas = captura["load_superseded"](codigo / "configs/catalog/tabelas-substituidas.toml")
    revisoes = notas_revisadas(arquivos_notas, regras)
    observadas = tabelas_observadas(indice_base)
    presentes = observadas | regras.presentes_extras
    todos = descritores(raiz, indice_descritores)
    elegiveis: list[dict[str, Any]] = []
    bloqueios: dict[str, str] = {}
    for tid, (d, sha) in todos.items():
        if tid in presentes:
            continue
        try:
            if tid in regras.retidas:
                raise ValueError(regras.retidas[tid])
            if tid in substituidas:
                raise ValueError("substituída pela " + substituidas[tid])
            if tid in regras.n5:
                raise ValueError(regras.motivo_n5)
            nota = _nota(d.get("Nota"))
            if nota not in revisoes:
                raise ValueError("nota ainda exige revisão integral própria")
            if d["TipoPeriodo"] not in PERIODOS_COM_CONTRATO:
                raise ValueError("calendário ainda sem contrato")
            niveis = [str(n["Id"]) for n in d["NiveisTerritoriais"] if n["Id"] in NIVEIS_NATIVOS]
            if tid in regras.niveis:
                niveis = [n for n in niveis if n in regras.niveis[tid]]
            periodos = [
                str(p["Codigo"])
                for p in d["Periodos"]
                if str(p["Codigo"])[:4].isdigit()
                and int(str(p["Codigo"])[:4]) >= regras.ano_inicial
            ]
            if not periodos:
                msg = f"Nenhum período publicado desde {regras.ano_inicial} no escopo atual"
                raise ValueError(msg)
            percentuais = tuple(
                str(v["Id"])
                for v in d["Variaveis"]
                if v["Tipo"] == "Derivada" and v["UnidadeMedida"] == "%"
            )
            contrato = {
                "descriptor_sha256": sha,
                "notes_sha256": fingerprint(official_notes(d)),
                "notes_review": revisoes[nota],
                "official_percentages": list(percentuais),
                "category_calendar": True,
                "variable_calendar": True,
                "native_scope": {
                    "scope_kind": "core_native",
                    "period_type": d["TipoPeriodo"],
                    "levels": niveis,
                    "periods": periodos,
                    "geography_reference": "native-descriptor",
                },
                "authorization": autorizacao,
            }
            escopo, admitidos = captura["current_geography_scope"](
                d, contrato["native_scope"], category_calendar=True, variable_calendar=True
            )
            plano = integer_annual_plan(
                escopo,
                sha,
                allow_decimals=True,
                native_calendars=True,
                reviewed_notes=True,
                max_periods=regras.max_periodos,
                defer_value_budget=True,
                allowed_levels=admitidos,
                category_calendar=True,
                variable_calendar=True,
                official_percentages=percentuais,
            )
            catalogo = captura["native_catalog"](d, official_percentages=percentuais)
            faltantes = {i.unit for i in catalogo.indicators} - unidades
            if faltantes:
                raise ValueError("Unidades exigem cadastro próprio: " + repr(sorted(faltantes)))
            celulas = sum(p.expected_rows for p in plano)
            propria = celulas > regras.max_celulas_tabela
            if propria and celulas > teto_tabela_propria:
                raise ValueError(f"volume de {celulas} células exige lote próprio")
            elegiveis.append(
                {
                    "table": tid,
                    "cells": celulas,
                    "levels": niveis,
                    "periods": len(periodos),
                    "percentages": len(percentuais),
                    "own_batch": propria,
                    "contract": contrato,
                }
            )
        except ValueError as exc:
            bloqueios[tid] = str(exc)
    sequencia = lotes(elegiveis, regras)
    conhecidas = set(todos)
    resumo = {
        "descriptor_tables": len(conhecidas),
        "tables_in_observations": len(conhecidas & observadas),
        "tables_in_observations_or_previously_planned": len(conhecidas & presentes),
        "missing_tables": len(conhecidas - observadas),
        "not_in_previous_selection": len(conhecidas - presentes),
        "eligible_new_tables": len(elegiveis),
        "own_batch_tables": sum(1 for e in elegiveis if e["own_batch"]),
        "planned_cells": sum(e["cells"] for e in elegiveis),
        "batches": len(sequencia),
        "block_reasons": dict(Counter(bloqueios.values())),
        "limitations": "Só novas tabelas sem coordenadas na base; demais notas e recortes "
        "presentes continuam pendentes. Teto cartesiano não prova disponibilidade.",
    }
    return {"resumo": resumo, "lotes": sequencia, "bloqueios": bloqueios}


def gravar(saida: Path, plano: dict[str, Any]) -> list[Path]:
    """``lote-NNN/{contrato,selecao}.json``, ``dimensionamento.json`` e bloqueios."""
    if saida.exists() and any(saida.iterdir()):
        msg = f"{saida} já existe; o planejamento não sobrescreve"
        raise ValueError(msg)
    saida.mkdir(parents=True, exist_ok=True)
    pastas = []
    for i, lote in enumerate(plano["lotes"], 1):
        pasta = saida / f"lote-{i:03d}"
        pasta.mkdir()
        contratos = {e["table"]: e["contract"] for e in lote}
        selecao = [{k: v for k, v in e.items() if k != "contract"} for e in lote]
        (pasta / "contrato.json").write_text(
            json.dumps(contratos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (pasta / "selecao.json").write_text(
            json.dumps(selecao, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        pastas.append(pasta)
    for nome, dados in (
        ("dimensionamento.json", plano["resumo"]),
        ("bloqueios-novas-tabelas.json", plano["bloqueios"]),
    ):
        (saida / nome).write_text(
            json.dumps(dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return pastas


def main() -> None:
    """Linha de comando (worker Docker, sem rede)."""
    import argparse  # noqa: PLC0415 - só na linha de comando

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--raiz", required=True, type=Path, help="raiz dos caminhos do índice")
    p.add_argument("--codigo", default=Path("/app"), type=Path, help="árvore do produto")
    p.add_argument("--indice-descritores", required=True, type=Path)
    p.add_argument("--indice-base", required=True, type=Path, help="indice-metadados.json.gz")
    p.add_argument("--notas", action="append", default=[], type=Path)
    p.add_argument("--regras", required=True, type=Path, help="configs/orchestration/sidra.toml")
    p.add_argument("--autorizacao", required=True)
    p.add_argument("--teto-tabela-propria", type=int, default=0)
    p.add_argument("--saida", required=True, type=Path)
    a = p.parse_args()
    plano = planejar(
        raiz=a.raiz,
        codigo=a.codigo,
        indice_descritores=a.indice_descritores,
        indice_base=a.indice_base,
        arquivos_notas=a.notas,
        regras=Regras.carregar(a.regras),
        autorizacao=a.autorizacao,
        teto_tabela_propria=a.teto_tabela_propria,
    )
    gravar(a.saida, plano)
    print(json.dumps({k: v for k, v in plano["resumo"].items() if k != "block_reasons"}))


if __name__ == "__main__":
    main()
