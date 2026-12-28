"""Atualiza fichas de medidas nativas de uma tabela, preservando o snapshot anterior."""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from odb_ingestion import load_sources
from odb_semantics import load_scope
from odb_semantics.portal import load_portal


def load(path: Path) -> Any:
    """Lê somente os artefatos documentais conhecidos."""
    return json.loads(path.read_text(encoding="utf-8"))


def dump(path: Path, content: Any) -> None:
    """Mantém a saída legível e determinística."""
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def clean(text: str) -> str:
    """Remove a marcação HTML, sem acrescentar definições ao texto oficial."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", html.unescape(text))).strip()


def update_gap_matrix(directory: Path, indicators: dict[str, str], cards: dict[str, Any]) -> None:
    """Atualiza a matriz resumida sem preencher definições metodológicas ausentes."""
    with (directory / "lacunas.csv").open(newline="") as handle:
        gaps = list(csv.DictReader(handle))
    template = next(row for row in gaps if row["ficha"] in indicators)
    other_gaps = [row for row in gaps if row["ficha"] not in indicators]
    for ident, unit in indicators.items():
        card = cards[ident]
        row = dict(next((r for r in gaps if r["ficha"] == ident), template))
        row.update(
            ficha=ident,
            kpi=card["kpi_id"] or "",
            indicador=ident,
            disponibilidade=card["status"],
            unidade=unit,
            campos_categorias="códigos oficiais preservados; definição integral parcial",
            geografia="níveis nativos do descritor; sem derivação territorial",
            calculo_formula="célula oficial; sem novas fórmulas ou percentuais homologados",
            agregabilidade="restrições do contrato; sem novas somas",
            lacunas=" | ".join(card["lacunas"]),
        )
        other_gaps.append(row)
    with (directory / "lacunas.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(template), lineterminator="\n")
        writer.writeheader()
        writer.writerows(other_gaps)


def update(root: Path, descriptor_path: Path, retrieved_at: str) -> dict[str, Any]:
    """Documenta medidas configuradas; existência da ficha não atesta publicação."""
    directory = root / "docs/data_catalog/dicionarios-2026-11-26"
    descriptor = load(descriptor_path)
    table = str(descriptor["Id"])
    semantic = load_scope(root / "configs/indicators", "demografia")
    sources = load_sources(root / "configs/sources")
    portal = load_portal(root / "configs/portal", "demografia")
    variables = {str(v["Id"]): v for v in descriptor["Variaveis"]}
    selected = [
        i
        for i in semantic.indicators
        if i.dataset in sources.datasets
        and str(sources.datasets[i.dataset].params.get("table")) == table
    ]
    if not selected or any(i.variable not in variables for i in selected):
        raise ValueError(f"Tabela {table}: nenhuma seleção nativa válida para documentar")
    cards = load(directory / "fichas.json")
    links = load(directory / "ligacoes.json")
    summary = load(directory / "cobertura.json")
    methods = {link["metodo_pesquisa"] for link in links if str(link["tabela"]) == table}
    if len(methods) != 1:
        raise ValueError(f"Tabela {table}: método documental não é unívoco; revisar antes de gerar")
    method = next(iter(methods))
    by_id = {card["ficha"]: card for card in cards}
    targets = {i.id for i in selected}
    old_links = [link for link in links if link["ficha"] not in targets]
    contexts = load(directory / "contextos-complementares.json")
    for indicator in selected:
        variable = variables[indicator.variable]
        dataset = sources.datasets[indicator.dataset]
        kpi = portal.kpi(indicator.id)
        fact = semantic.fact(indicator.fact)
        previous = by_id.get(indicator.id)
        prior = (previous or {}).get("historico_documental_base")
        if prior is None and previous and previous["status"] != "candidata_sidra_em_validacao":
            prior = previous
        card = dict(previous or {})
        card.update(
            {
                "ficha": indicator.id,
                "kpi_id": indicator.id if kpi else None,
                "indicator_id": indicator.id,
                "status": previous["status"] if previous else "candidata_sidra_em_validacao",
                "nome_portal": kpi.label if kpi else indicator.name,
                "definicao_catalogo": indicator.description,
                "nome_indicador": indicator.name,
                "sigla": "não localizada em campo próprio",
                "unidade_portal": indicator.unit,
                "aditividade_territorial_configurada": indicator.additivity,
                "regra_temporal_configurada": indicator.time_aggregation,
                "granularidade": fact.grain,
                "semantica_atual": indicator.model_dump(mode="json"),
                "fato_configurado": fact.model_dump(mode="json"),
                "ligacoes": [
                    {
                        "dataset": dataset.id,
                        "tabela": table,
                        "variavel": indicator.variable,
                        "metodo": method,
                    }
                ],
                "metodos": [method],
                "lacunas": [
                    "PUBLICACAO: ficha e configuração não promovem a candidata ao portal servido.",
                    "CONCEITO: Descricao vazia permanece ausente; manual da edição parcial.",
                    "COBERTURA: manter recortes nativos, sem extrapolar território ou calendário.",
                    "METODO: referência de pesquisa não homologa fórmulas, pesos ou percentuais.",
                ],
                "datas": {
                    "consulta_documental": "2026-12-02",
                    "consulta_descritor": retrieved_at,
                    "referencia": descriptor["PeriodoDisponibilidade"],
                    "obtencao_dados": "ver linhagem da candidata; distinto da consulta documental",
                    "publicacao_portal": "não promovida por esta atualização",
                },
                "qualidade": "descritor/configuração por IDs; candidata requer aceite próprio",
                "texto": "nome e nota oficiais não equivalem a definição metodológica integral",
            }
        )
        if prior is not None:
            card["historico_documental_base"] = prior
        by_id[indicator.id] = card
        binding = {
            "ficha": indicator.id,
            "indicador": indicator.id,
            "kpi": card["kpi_id"],
            "dataset": dataset.id,
            "tabela": table,
            "variavel": indicator.variable,
            "variavel_oficial": variable,
            "pesquisa": descriptor["Pesquisa"],
            "titulo_tabela": descriptor["Nome"],
            "fonte_produtora": descriptor["Fonte"],
            "periodicidade_fonte": dataset.periodicity,
            "calendario_fonte": descriptor["TipoPeriodo"],
            "disponibilidade_fonte": descriptor["PeriodoDisponibilidade"],
            "notas_fonte": clean(descriptor["Nota"]),
            "atualizacao_descritor": descriptor["DataAtualizacao"],
            "parametros_captura": dict(dataset.params),
            "parametros_silver": dict(dataset.silver),
            "regras_gold": fact.model_dump(mode="json"),
            "linhagem_snapshot": (
                next(
                    (b.get("linhagem_snapshot", []) for b in links if b["ficha"] == indicator.id),
                    [],
                )
            ),
            "referencia_url": dataset.reference_url,
            "descritor_url": f"https://apisidra.ibge.gov.br/DescritoresTabela/t/{table}",
            "evidencia_descritor": {
                "sha256": hashlib.sha256(descriptor_path.read_bytes()).hexdigest(),
                "consulta_em": retrieved_at,
                "tipo": "resposta oficial preservada",
            },
            "metodo_pesquisa": method,
            "licenca": dataset.license,
            "referencia_calendario_territorio": f"tabelas.json#{table}",
        }
        old_links.append(binding)
        contexts["fichas"][indicator.id] = {
            "natureza": "atualizacao_documental_sem_ativacao",
            "tabela": table,
            "categorias": sum(len(c["Categorias"]) for c in descriptor["Classificacoes"]),
            "restricoes": card["lacunas"],
            "metodo_base": method,
            "descricao_oficial": variable.get("Descricao") or "não localizada no campo Descricao",
        }
        body = [
            f"# {card['nome_portal']}",
            "",
            "Atualização documental em 02/12/2026; candidata sem promoção.",
            "",
            f"Tabela/variável: [{table}/{indicator.variable}]({dataset.reference_url}).",
            f"Nome oficial: {variable['Nome']}. Unidade: **{variable['UnidadeMedida']}**.",
            f"Calendário: {descriptor['PeriodoDisponibilidade']}; "
            f"níveis nativos: {descriptor['SiglasNiveisTerritoriais']}.",
            "",
            "Definição no campo Descricao: " + (variable.get("Descricao") or "não localizada"),
            "",
            "## Categorias e operações",
            "",
            "As classificações e seus códigos constam de [códigos](../codigos.csv). "
            "O Total é a célula oficial; pai e filhos não são somados. "
            "A configuração não autoriza somar territórios nem períodos.",
            "",
            clean(descriptor["Nota"]),
            "",
            "## Evidências e limites",
            "",
            f"Descritor consultado em {retrieved_at}; "
            f"SHA-256 `{binding['evidencia_descritor']['sha256']}`.",
            "[Registro estruturado](../fichas.json): configuração atual e histórico anterior.",
            "A referência de pesquisa é "
            + method
            + "; o manual integral da edição permanece parcial.",
            "",
            *["- " + gap for gap in card["lacunas"]],
            "",
        ]
        (directory / "fichas" / f"{indicator.id}.md").write_text("\n".join(body), encoding="utf-8")
    ordered = [by_id[card["ficha"]] for card in cards]
    ordered += [by_id[key] for key in sorted(targets - {c["ficha"] for c in cards})]
    summary.setdefault("snapshot_documental_base", dict(summary))
    summary.update(
        fichas=len(ordered),
        estados=dict(Counter(c["status"] for c in ordered)),
        kpis_configurados=len(portal.kpis()),
        indicadores_semanticos=len(semantic.indicators),
        ligacoes=len(old_links),
        atualizacao_tabelas=[table],
    )
    update_gap_matrix(directory, {i.id: i.unit for i in selected}, by_id)
    summary["fichas_com_contexto_complementar"] = sorted(contexts["fichas"])
    tables = load(directory / "tabelas.json")
    tables[table] = descriptor
    for name, value in [
        ("fichas.json", ordered),
        ("ligacoes.json", old_links),
        ("cobertura.json", summary),
        ("contextos-complementares.json", contexts),
        ("tabelas.json", tables),
    ]:
        dump(directory / name, value)
    return {
        "tabela": table,
        "fichas_atualizadas": len(selected),
        "fichas_totais": len(ordered),
        "estado": "documentacao_parcial_sem_ativacao",
    }


def main() -> None:
    """Exige descritor e instante da evidência, sem consultar ou alterar serviços."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--descriptor", type=Path, required=True)
    parser.add_argument("--retrieved-at", required=True)
    args = parser.parse_args()
    print(json.dumps(update(args.root, args.descriptor, args.retrieved_at), ensure_ascii=False))


if __name__ == "__main__":
    main()
