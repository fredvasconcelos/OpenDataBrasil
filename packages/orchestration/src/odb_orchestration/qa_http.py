"""Checagens HTTP da E9 contra a API da revisão (só biblioteca padrão).

Roda num contêiner ligado à rede da revisão, para falar com a API candidata e com a
API de referência sem publicar outra porta no host. Cada comando grava uma prova JSON
na pasta da execução; o perfil ``qa`` lê a prova e registra as checagens.

Substitui ``baixar.py``, ``regressao024d.py`` e ``conferir_familias016b.py`` da pasta
de validação da 024d, com a mesma lógica. As contagens que a remessa tinha digitadas
(nominais, células mensais, recusas de acúmulo) são derivadas das entradas.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

FORMATOS = ("json", "csv", "parquet", "xlsx")
ESPERA_S = 0.1
HTTP_REGRA = 422  # recusa por regra semântica


class FalhaQAError(RuntimeError):
    """Uma exigência da QA não se cumpriu (sai com código diferente de zero)."""


def _exigir(condicao: object, contexto: object) -> None:
    """Como ``assert``, mas não some com ``python -O``."""
    if not condicao:
        raise FalhaQAError(str(contexto))


def _get(api: str, rota: str, *, decimal: bool = False) -> Any:
    time.sleep(ESPERA_S)
    with urllib.request.urlopen(f"{api}/{rota}", timeout=180) as r:  # noqa: S310 - URL do perfil
        corpo = r.read()
    return json.loads(corpo, parse_float=Decimal) if decimal else json.loads(corpo)


def _post(api: str, rota: str, corpo: dict[str, Any]) -> bytes:
    pedido = urllib.request.Request(  # noqa: S310 - URL do perfil
        f"{api}/{rota}",
        data=json.dumps(corpo).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(pedido, timeout=180) as r:  # noqa: S310
        dados: bytes = r.read()
    return dados


def _gravar(caminho: Path, dados: Any) -> None:
    caminho.write_text(
        json.dumps(dados, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8"
    )


def baixar(api: str, pasta: Path, release: str) -> dict[str, Any]:
    """Fichas e exportações reais, em sequência, nos quatro formatos."""
    casos = json.loads((pasta / "cases.json").read_text(encoding="utf-8"))
    relatorio: dict[str, Any] = {"release_id": release, "cases": {}, "fichas": {}}
    _exigir(
        _get(api, "health")["release_id"] == release, '_get(api, "health")["release_id"] == release'
    )
    for caso in casos:
        nome, iid = caso["name"], caso["kpi_id"]
        if iid not in relatorio["fichas"]:
            ficha = _get(api, "api/v1/kpis/" + iid)
            _exigir(ficha["indicator_id"] == iid and ficha["unit"] == caso["unit"], nome)
            partes = bool(caso.get("category_shares", False))
            _exigir(ficha["value_encoding"] is None, nome)
            _exigir(ficha["category_shares"] is partes, nome)
            # O esperado das partes (Total = a escolhida) vale só sem soma de categorias.
            somaveis = [d["classification_id"] for d in ficha["dimensions"] if d["sum_categories"]]
            _exigir(not (partes and somaveis), (nome, "partes com soma de categorias", somaveis))
            _exigir(ficha["source"]["source_table_id"] == caso["table"], nome)
            _exigir(set(caso["periods"]) <= set(ficha["periods"]), nome)
            _exigir(caso["level"] in ficha["levels"], nome)
            relatorio["fichas"][iid] = ficha
        destino = pasta / "exportacoes" / nome
        destino.mkdir(parents=True, exist_ok=False)
        registro: dict[str, Any] = {**caso, "formats": {}}
        for fmt in FORMATOS:
            corpo = {k: caso[k] for k in ("kpi_id", "level", "periods", "dimensions", "categories")}
            corpo["format"] = fmt
            if caso.get("levels"):
                corpo["levels"] = caso["levels"]
            bruto = _post(api, "api/v1/exports", corpo)
            # O pacote inteiro (ADR-0068), um por formato; o perfil ``qa`` o reabre depois.
            (destino / f"{fmt}.zip").write_bytes(bruto)
            registro["formats"][fmt] = {
                "bytes": len(bruto),
                "sha256": hashlib.sha256(bruto).hexdigest(),
            }
            with zipfile.ZipFile(io.BytesIO(bruto)) as z:
                dados = z.read(f"dados.{fmt}")
                meta = json.loads(z.read("metadados.json"))
            # Só a biblioteca padrão aqui: Parquet e XLSX são lidos na reconciliação.
            if fmt == "json":
                _exigir(len(json.loads(dados)) == caso["rows"], (nome, fmt))
            elif fmt == "csv":
                linhas = list(csv.DictReader(io.StringIO(dados.decode("utf-8-sig"))))
                _exigir(len(linhas) == caso["rows"], (nome, fmt))
            _exigir(meta["linhas"] == caso["rows"], (nome, fmt, meta["linhas"]))
            _exigir(meta["release"]["release_id"] == release, (nome, fmt))
            _exigir(meta["indicador"]["unit"] == caso["unit"], (nome, fmt))
            _exigir(meta.get("codificacao") is None, (nome, fmt))
            _exigir(meta["indicador"]["source_table_id"] == caso["table"], (nome, fmt))
        relatorio["cases"][nome] = registro
        print(nome, caso["rows"], flush=True)
    _exigir(
        _get(api, "health")["release_id"] == release, '_get(api, "health")["release_id"] == release'
    )
    relatorio["state"] = "downloads_conferidos"
    return relatorio


def regressao(  # noqa: PLR0917, PLR0912, PLR0915 - três blocos da 024d
    api: str,
    referencia: str,
    release: str,
    familias: Path,
    semantica_nominais: Path,
    series_mensais: Path,
    pasta: Path,
) -> dict[str, Any]:
    """Universos, nominais e séries mensais retidas na API da candidata."""
    prova: dict[str, Any] = {
        "release_id": release,
        "universe_links": [],
        "nominal_indicators": [],
        "monthly_cells": 0,
        "accumulation_rejected": 0,
    }
    _exigir(
        _get(api, "health")["release_id"] == release, '_get(api, "health")["release_id"] == release'
    )
    registro = json.loads(familias.read_text(encoding="utf-8"))
    vistos = set()
    for conceito in registro["universos"]:
        for opcao in conceito["options"]:
            for aberto in dict.fromkeys(
                [opcao["kpi_id"], opcao.get("target_kpi_id", opcao["kpi_id"])]
            ):
                chave = conceito["concept_id"], aberto
                if chave in vistos:
                    continue
                vistos.add(chave)
                corpo = _get(api, "api/v1/kpis/" + aberto, decimal=True)
                _exigir(corpo["kpi_id"] == aberto, 'corpo["kpi_id"] == aberto')
                bloco = corpo["universes"]
                _exigir(bloco["concept_id"] == conceito["concept_id"], aberto)
                _exigir(any(o["kpi_id"] == aberto for o in bloco["options"]), aberto)
                _exigir(all("target_kpi_id" not in o for o in bloco["options"]), aberto)
                if conceito["note"]:
                    _exigir(conceito["note"] in corpo["caveats"], aberto)
                prova["universe_links"].append(
                    {"concept_id": conceito["concept_id"], "opened": aberto}
                )
    prova["universe_concepts"] = len(registro["universos"])
    prova["universe_options"] = sum(len(c["options"]) for c in registro["universos"])
    semantica = json.loads(semantica_nominais.read_text(encoding="utf-8"))
    nominais = [
        i["id"]
        for i in semantica["indicators"]
        if any(n.startswith("Codificação nominal (ADR-0055): ") for n in i["caveats"])
    ]
    _exigir(nominais, "nenhum indicador nominal na semântica de referência")
    campos: tuple[str, ...] = ("kpi_id", "indicator_id", "value_encoding", "unit", "additivity")
    campos += ("category_shares", "name", "dimensions", "levels", "periods", "source")
    for iid in nominais:
        antigo = _get(referencia, "api/v1/kpis/" + iid, decimal=True)
        novo = _get(api, "api/v1/kpis/" + iid, decimal=True)
        _exigir(antigo["value_encoding"] is not None, iid)
        for campo in campos:
            _exigir(antigo[campo] == novo[campo], (iid, campo))
        _exigir(novo["additivity"] == "non_additive" and novo["category_shares"] is False, iid)
        prova["nominal_indicators"].append(iid)
    esperado = json.loads(series_mensais.read_text(encoding="utf-8"))
    celulas = sum(len(t["rows"]) for t in esperado["tables"])
    for tabela in esperado["tables"]:
        grupos: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for linha in tabela["rows"]:
            grupos[linha["geography"]].append(linha)
        for geografia, linhas in sorted(grupos.items()):
            consulta = urllib.parse.urlencode(
                {"geography": geografia, "dimensions": ",".join(tabela["dimensions"])}
            )
            rota = "api/v1/kpis/" + tabela["kpi_id"] + "/series?" + consulta
            corpo = _get(api, rota, decimal=True)
            _exigir(
                corpo["indicator_id"] == tabela["kpi_id"],
                'corpo["indicator_id"] == tabela["kpi_id"]',
            )
            _exigir(
                corpo["geography"]["geography_key"] == geografia,
                'corpo["geography"]["geography_key"] == geografia',
            )
            _exigir(corpo["unit"] == tabela["unit"], 'corpo["unit"] == tabela["unit"]')
            _exigir(corpo["accumulated"] is None, 'corpo["accumulated"] is None')
            proveniencia = corpo["provenance"]
            _exigir(proveniencia["release_id"] == release, 'proveniencia["release_id"] == release')
            _exigir(proveniencia["truncated"] is False, 'proveniencia["truncated"] is False')
            _exigir(proveniencia["derived"] is False, 'proveniencia["derived"] is False')
            obtido = {}
            for serie in corpo["series"]:
                cats = tuple(sorted(serie["categories"].values()))
                for ponto in serie["points"]:
                    _exigir(
                        ponto["source_table_id"] == tabela["table"],
                        'ponto["source_table_id"] == tabela["table"]',
                    )
                    _exigir(ponto["share_pct"] is None, 'ponto["share_pct"] is None')
                    _exigir(ponto["share_base_value"] is None, 'ponto["share_base_value"] is None')
                    chave = ponto["period"], cats
                    _exigir(chave not in obtido, "chave not in obtido")
                    obtido[chave] = ponto["value"], ponto["status"]
            gold = {
                (r["period"], tuple(r["categories"])): (
                    Decimal(r["value"]) if r["value"] is not None else None,
                    r["status"],
                )
                for r in linhas
            }
            _exigir(len(gold) == len(linhas) and obtido == gold, (tabela["table"], geografia))
            prova["monthly_cells"] += len(linhas)
            if geografia == sorted(grupos)[0]:
                try:
                    _get(api, rota + "&accumulate=running")
                except urllib.error.HTTPError as erro:
                    codigo = json.loads(erro.read())["error"]["code"]
                    _exigir(erro.code == HTTP_REGRA, erro.code)
                    _exigir(codigo == "semantic_rule", 'codigo == "semantic_rule"')
                    prova["accumulation_rejected"] += 1
                else:
                    msg = "Taxa mensal aceitou soma temporal"
                    raise FalhaQAError(msg)
        _gravar(pasta / "prova-regressao-api.json", prova)
    _exigir(prova["monthly_cells"] == celulas, 'prova["monthly_cells"] == celulas')
    _exigir(
        prova["accumulation_rejected"] == len(esperado["tables"]),
        'prova["accumulation_rejected"] == len(esperado["tables"])',
    )
    _exigir(
        _get(api, "health")["release_id"] == release, '_get(api, "health")["release_id"] == release'
    )
    prova["passed"] = True
    return prova


def _norm(obj: Any, mapa: dict[str, str]) -> Any:
    texto = json.dumps(obj, sort_keys=True)
    for a, b in mapa.items():
        texto = texto.replace(f'"{a}"', f'"{b}"').replace(f'"{a}:', f'"{b}:')
    return json.loads(texto)


def _ordem_membro(fam: dict[str, Any]) -> Any:
    """Mesma ordem da API: a tabela base primeiro, depois a de menos classificações."""

    def chave(t: str) -> tuple[bool, int, int]:
        membro = next(m for m in fam["members"] if m["table"] == t)
        return (t != fam["base"]["table"], len(membro["options"]), int(t))

    return chave


def familias(api: str, registro: Path, anterior: Path, semente: int) -> dict[str, Any]:
    """Família x membro (ADR-0046): a série pela família é a do membro que a publica."""
    reg = json.loads(registro.read_text(encoding="utf-8"))["familias"]
    antigo = json.loads(anterior.read_text(encoding="utf-8"))["familias"]
    previo = {f["kpi_id"]: f for r in antigo for f in [r, *r.get("legacy_families", [])]}
    todas = [f for r in reg for f in [r, *r.get("legacy_families", [])]]
    afetadas = [f for f in todas if previo.get(f["kpi_id"]) != f]
    iguais = [f for f in todas if previo.get(f["kpi_id"]) == f]
    sorteio = random.Random(semente)  # noqa: S311 - amostra reprodutível, sem segurança
    escolhidas = afetadas + sorteio.sample(iguais, min(5, len(iguais)))
    out: dict[str, Any] = {"familias": 0, "consultas": 0, "iguais": 0, "diferentes": []}
    base = f"{api}/api/v1/kpis"

    def get(rota: str) -> Any:
        return _get(base, rota)

    for fam in escolhidas:
        fid = fam["kpi_id"]
        ficha = get(fid)
        nivel = ficha["levels"][0]
        m_f, m_b = (
            get(f"{fid}/map?level={nivel}"),
            get(f"{fam['base']['kpi_id']}/map?level={nivel}"),
        )
        pares: list[tuple[Any, Any, dict[str, str]]] = [(m_f, m_b, {})]
        geo = m_b["values"][0]["geography_key"] if m_b.get("values") else "brasil:1"
        for opcao in fam["options"][:3]:
            tabela = min(opcao["members"], key=_ordem_membro(fam))
            membro = next(m for m in fam["members"] if m["table"] == tabela)
            s_f = get(f"{fid}/series?geography={geo}&dimensions={opcao['id']}")
            s_m = get(
                f"{membro['kpi_id']}/series?geography={geo}&dimensions={opcao['members'][tabela]}"
            )
            pares.append((s_f, s_m, {opcao["members"][tabela]: opcao["id"]}))
        out["familias"] += 1
        for a, bruto, mapa in pares:
            out["consultas"] += 1
            a.pop("kpi_id", None)
            b = _norm(bruto, mapa)
            b.pop("kpi_id", None)
            for x in (a, b):
                x.pop("release_id", None)
                x.pop("provenance", None)
            if a == b:
                out["iguais"] += 1
            else:
                out["diferentes"].append(fid)
    return out


def main() -> None:
    """``baixar``, ``regressao`` ou ``familias``; a prova vai para ``--saida``."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("comando", choices=("baixar", "regressao", "familias"))
    p.add_argument("--api", required=True)
    p.add_argument("--release", required=True)
    p.add_argument("--pasta", type=Path, required=True)
    p.add_argument("--saida", type=Path, required=True)
    p.add_argument("--referencia")
    p.add_argument("--familias", type=Path)
    p.add_argument("--familias-anteriores", type=Path)
    p.add_argument("--semantica-nominais", type=Path)
    p.add_argument("--series-mensais", type=Path)
    p.add_argument("--semente", type=int, default=20261208)
    a = p.parse_args()
    if a.comando == "baixar":
        prova = baixar(a.api, a.pasta, a.release)
    elif a.comando == "regressao":
        prova = regressao(
            a.api,
            a.referencia,
            a.release,
            a.familias,
            a.semantica_nominais,
            a.series_mensais,
            a.pasta,
        )
    else:
        prova = familias(a.api, a.familias, a.familias_anteriores, a.semente)
    _gravar(a.saida, prova)
    print(json.dumps({k: v for k, v in prova.items() if not isinstance(v, (dict, list))}))


if __name__ == "__main__":
    main()
