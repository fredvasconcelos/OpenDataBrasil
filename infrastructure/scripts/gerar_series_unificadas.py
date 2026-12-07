"""Valida o cadastro de séries unificadas e calcula a união de categorias (ADR-0052, I3).

Só lê arquivos locais: o cadastro, a lista de substituídas e os descritores oficiais do
snapshot (conferidos por SHA-256). Não toca a Gold nem a fonte.

Saídas, na pasta ``--saida``:
- ``series-unificadas.json``: fases, medidas e categorias unificadas de cada série, com os
  membros originais (tabela, categoria, nome) de cada categoria;
- ``revisao-<serie>.csv``: pares com o mesmo código e descrição diferente entre fases,
  que só se agrupam com prova (correspondência oficial ou aprovação, U3).

Uso (a partir da raiz do ops):
    python -I gerar_series_unificadas.py --cadastro configs/catalog/series-unificadas.toml \
        --substituidas configs/catalog/tabelas-substituidas.toml \
        --descritores <indice-entradas-dimensionamento.json do snapshot> \
        --raiz . --saida data/logs/pia-produto-20261207/series
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import tomllib
from itertools import pairwise
from pathlib import Path
from typing import Any

from odb_cli.panorama_gen import official_notes

CODE = re.compile(r"(\d{4}(?:\.\d{4})?)(?:\s+(\S.*))?")


class CadastroInvalidoError(ValueError):
    """O cadastro contradiz o descritor oficial ou as regras da ADR-0052."""


def carregar_descritores(indice: Path, raiz: Path) -> dict[str, dict[str, Any]]:
    """Descritores do snapshot, recusando arquivo alterado."""
    out: dict[str, dict[str, Any]] = {}
    for caminho, ref in json.loads(indice.read_text()).items():
        bruto = (raiz / caminho).read_bytes()
        if hashlib.sha256(bruto).hexdigest() != ref["sha256"]:
            raise CadastroInvalidoError(f"descritor alterado no snapshot: {caminho}")
        d = json.loads(bruto)
        out[str(d["Id"])] = d
    return out


def codigo(nome: str) -> tuple[str, str]:
    """(código, descrição) de uma categoria Prodlist; o Total ``0000`` tem descrição vazia."""
    m = CODE.fullmatch(nome.strip())
    if m is None:
        raise CadastroInvalidoError(f"categoria sem código: {nome}")
    return m[1], (m[2] or "").strip()


def validar_serie(  # noqa: PLR0912 - uma recusa por regra da ADR-0052
    serie: dict[str, Any], desc: dict[str, dict[str, Any]], substituidas: set[str]
) -> None:
    """Regras da ADR-0052 que dependem só do cadastro e dos descritores."""
    if not re.fullmatch(r"[a-z][a-z0-9]{0,15}", str(serie.get("classificacao_id", ""))):
        raise CadastroInvalidoError(
            f"{serie['id']}: classificacao_id fora do padrão do portal (^[a-z][a-z0-9]{{0,15}}$)"
        )
    fases = serie["fases"]
    tabelas = [f["tabela"] for f in fases]
    if len(set(tabelas)) != len(tabelas):
        raise CadastroInvalidoError(f"{serie['id']}: fase repetida")
    anteriores = {t for a in serie.get("anteriores", []) for t in a["tabelas"]}
    if conflito := (set(tabelas) & (substituidas | anteriores)):
        raise CadastroInvalidoError(
            f"{serie['id']}: fase substituída ou anterior: {sorted(conflito)}"
        )
    intervalos = sorted((f["periodos"][0], f["periodos"][1], f["tabela"]) for f in fases)
    for (_, fim, a), (ini, _, b) in pairwise(intervalos):
        if ini <= fim:
            raise CadastroInvalidoError(f"{serie['id']}: fases {a} e {b} se sobrepõem (U2)")
    for f in fases:
        d = desc.get(f["tabela"])
        if d is None:
            raise CadastroInvalidoError(f"{serie['id']}: tabela {f['tabela']} sem descritor")
        publicados = {str(p["Codigo"]) for p in d["Periodos"]}
        ini, fim = f["periodos"]
        da_fase = {p for p in publicados if ini <= p <= fim}
        if ini not in publicados or fim not in publicados or not da_fase:
            raise CadastroInvalidoError(
                f"{serie['id']}: períodos de {f['tabela']} fora do descritor"
            )
        cls = {str(c["Id"]): c for c in d["Classificacoes"]}
        if f["classificacao"] not in cls:
            raise CadastroInvalidoError(f"{serie['id']}: classificação ausente em {f['tabela']}")
        total = {str(c["Id"]): c["Nome"] for c in cls[f["classificacao"]]["Categorias"]}
        if not total.get(f["total"], "").startswith("0000"):
            raise CadastroInvalidoError(
                f"{serie['id']}: Total de {f['tabela']} não é a categoria 0000"
            )
    for m in serie["medidas"]:
        for tabela, var in m["variaveis"].items():
            if tabela not in tabelas:
                raise CadastroInvalidoError(
                    f"{serie['id']}: medida {m['id']} cita tabela fora das fases"
                )
            vs = {str(v["Id"]): v for v in desc[tabela]["Variaveis"]}
            v = vs.get(var)
            if v is None or v["Tipo"] != "Básica" or v["UnidadeMedida"] != m["unidade"]:
                raise CadastroInvalidoError(
                    f"{serie['id']}: variável {var} de {tabela} ausente, derivada "
                    "ou com outra unidade"
                )


def chave_categoria(serie: str, cod: str, fases: list[str] | None) -> str:
    """Chave sem ponto: ``pia_produto:0500_2010``; com fases quando o código é ambíguo."""
    chave = f"{serie}:{cod.replace('.', '_')}"
    return chave + "".join(f"_t{t}" for t in fases) if fases else chave


def unir_categorias(  # noqa: PLR0912 - união, agrupamentos e fila de revisão
    serie: dict[str, Any],
    desc: dict[str, dict[str, Any]],
    equivalencias: dict[str, dict[str, str]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Categorias unificadas pela regra código + descrição, mais os agrupamentos provados.

    Mesmo código com descrição diferente vira categorias separadas, rotuladas com o regime,
    e entra na fila de revisão. Nada é somado: cada membro guarda a categoria original.
    """
    regimes = {f["tabela"]: f["regime"] for f in serie["fases"]}
    ordem = {f["tabela"]: n for n, f in enumerate(serie["fases"])}
    grupos: dict[tuple[str, str], list[dict[str, str]]] = {}
    for f in serie["fases"]:
        cls = next(
            c for c in desc[f["tabela"]]["Classificacoes"] if str(c["Id"]) == f["classificacao"]
        )
        for c in cls["Categorias"]:
            cod, texto = codigo(c["Nome"])
            chave = (cod, "" if cod == "0000" else texto)
            grupos.setdefault(chave, []).append(
                {"tabela": f["tabela"], "categoria": str(c["Id"]), "nome": c["Nome"].strip()}
            )
    agrupados: dict[tuple[str, str], str] = {}
    if serie.get("classes_por_codigo"):
        # Classes (código NNNN) unidas pelo código: prova declarada no cadastro.
        for cod, texto in grupos:
            if "." not in cod and cod != "0000":
                agrupados[(cod, texto)] = f"classe_{cod}"
    if equivalencias:
        # Produtos com o mesmo código e descrição diferente: só os equivalentes pela
        # correspondência oficial (cadeia 1:1, apenas AD ou AM) se agrupam.
        quantidade = any("Vide categorias" in m["unidade"] for m in serie["medidas"])
        for cod, texto in grupos:
            linha = equivalencias.get(cod)
            if linha is None or linha["estado"] != "equivalente":
                continue
            if quantidade and linha["com_mudanca_de_unidade"] == "True":
                raise CadastroInvalidoError(
                    f"{serie['id']}: {cod} mudou de unidade (AM); não agrupar com quantidades"
                )
            agrupados[(cod, texto)] = f"correspondencia_{cod}"
    for g in serie.get("agrupamentos", []):
        if not g.get("prova") or not g.get("nota"):
            raise CadastroInvalidoError(
                f"{serie['id']}: agrupamento {g.get('id')} sem prova ou nota"
            )
        for membro in g["membros"]:
            agrupados[tuple(codigo(membro))] = g["id"]  # type: ignore[index]
    por_codigo: dict[str, list[tuple[str, str]]] = {}
    for cod, texto in grupos:
        por_codigo.setdefault(cod, []).append((cod, texto))
    categorias, revisao = [], []
    usados: set[tuple[str, str]] = set()
    for cod, variantes in sorted(por_codigo.items()):
        for chave in sorted(variantes):
            if chave in usados:
                continue
            gid = agrupados.get(chave)
            juntos = [k for k in variantes if gid and agrupados.get(k) == gid] or [chave]
            usados.update(juntos)
            membros = [m for k in juntos for m in grupos[k]]
            fases_membro = [m["tabela"] for m in membros]
            if len(fases_membro) != len(set(fases_membro)):
                raise CadastroInvalidoError(
                    f"{serie['id']}: {cod} com duas categorias na mesma fase"
                )
            ambiguo = len(variantes) > 1 and not gid
            # Agrupada: o rótulo é o da fase mais recente (a vigente, U2).
            recente = max(membros, key=lambda m: ordem[m["tabela"]])
            rotulo = (codigo(recente["nome"])[1] if gid else chave[1]) or "Total"
            if ambiguo:
                rotulo += " · " + ", ".join(sorted({regimes[t] for t in fases_membro}))
            categorias.append(
                {
                    "key": chave_categoria(
                        serie["classificacao_id"], cod, fases_membro if ambiguo else None
                    ),
                    "code": cod,
                    "label": f"{cod} {rotulo}" if cod != "0000" else "Total",
                    "parent_code": None
                    if cod == "0000"
                    else (cod.split(".")[0] if "." in cod else "0000"),
                    "grouping": gid,
                    "members": membros,
                }
            )
        if len(variantes) > 1:
            textos = {
                t: [m for k in variantes for m in grupos[k] if m["tabela"] == t] for t in regimes
            }
            linha = {"codigo": cod}
            for t in regimes:
                linha[f"nome_{t}"] = textos[t][0]["nome"] if textos[t] else ""
            linha["agrupado"] = "sim" if all(agrupados.get(k) for k in variantes) else "não"
            revisao.append(linha)
    return categorias, revisao


def main() -> None:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--cadastro", type=Path, required=True)
    p.add_argument("--substituidas", type=Path, required=True)
    p.add_argument("--descritores", type=Path, required=True)
    p.add_argument("--raiz", type=Path, default=Path("."))
    p.add_argument("--saida", type=Path, required=True)
    a = p.parse_args()
    cadastro = tomllib.loads(a.cadastro.read_text(encoding="utf-8"))
    substituidas = {
        str(r["tabela"])
        for r in tomllib.loads(a.substituidas.read_text(encoding="utf-8"))["tabelas"]
    }
    desc = carregar_descritores(a.descritores, a.raiz)
    a.saida.mkdir(parents=True, exist_ok=True)
    saida: dict[str, Any] = {
        "schema": "odb-series-unificadas/1",
        "cadastro_sha256": hashlib.sha256(a.cadastro.read_bytes()).hexdigest(),
        "series": [],
    }
    for serie in cadastro["series"]:
        validar_serie(serie, desc, substituidas)
        equivalencias = None
        if serie.get("correspondencia"):
            with (a.raiz / serie["correspondencia"]).open(encoding="utf-8") as fh:
                equivalencias = {r["codigo"]: r for r in csv.DictReader(fh)}
        categorias, revisao = unir_categorias(serie, desc, equivalencias)
        for fase in serie["fases"]:
            fase["notas_oficiais"] = official_notes(desc[fase["tabela"]])
        resumo = {
            "categorias": len(categorias),
            "em_todas_as_fases": sum(len(c["members"]) == len(serie["fases"]) for c in categorias),
            "codigos_com_descricao_diferente": len(revisao),
            "agrupamentos": len(serie.get("agrupamentos", [])),
        }
        saida["series"].append({**serie, "categorias": categorias, "resumo": resumo})
        if revisao:
            with (a.saida / f"revisao-{serie['id']}.csv").open(
                "w", newline="", encoding="utf-8"
            ) as fh:
                w = csv.DictWriter(fh, fieldnames=list(revisao[0]))
                w.writeheader()
                w.writerows(revisao)
        print(json.dumps({"serie": serie["id"], **resumo}, ensure_ascii=False))
    (a.saida / "series-unificadas.json").write_text(
        json.dumps(saida, ensure_ascii=False, default=str, indent=1), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
