"""Executa ondas SIDRA pequenas no worker, com Bronze, Delta e checkpoints isolados.

Não altera configurações servidas, não ativa releases e não homologa contratos
que dependem de precisão, geografia, notas ou calibração ainda pendentes.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
import time
import tomllib
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import polars as pl
from polars.testing import assert_frame_equal

from odb_cli.panorama_gen import Detail, _detail_of, _tree, official_notes
from odb_common.storage import LakehouseLayout, Layer
from odb_ingestion.config import HttpPolicy
from odb_ingestion.corpo import CorpoDivergenteError, abrir_corpo, caminho_corpo
from odb_ingestion.http import HttpClient, HttpError
from odb_ingestion.sidra_batch import (
    SidraPartition,
    apply_classification_availability,
    availability_covers,
    bound_partitions,
    capture_partition,
    category_unit_contracts,
    fingerprint,
    group_compatible_periods,
    integer_annual_plan,
    native_variables,
    plan_coordinates,
    save_json,
)
from odb_lakehouse.locking import InProcessLock
from odb_lakehouse.tables import DeltaReader, DeltaWriter
from odb_modeling import contracts, model
from odb_processing.categorical import (
    ENCODING_CAVEAT_PREFIX,
    ORIGIN_CAVEAT_PREFIX,
    SIGNIFICANCE_MEANINGS,
    SIGNIFICANCE_POLICY,
    SIGNIFICANCE_SOURCE_POLICY,
    encode_values,
    validate_labels,
)
from odb_processing.contracts import SIDRA_OBSERVATION, Contract
from odb_processing.parsers import Lineage, parse_sidra
from odb_processing.quality import CheckStatus, check_contract, check_required, check_unique
from odb_semantics import SemanticCatalog


class StorageBudgetExceededError(RuntimeError):
    """Interrompe a onda inteira antes de comprometer a reserva de disco."""


NATIVE_LEVEL_NAMES = {"1": "brasil", "2": "regiao", "3": "uf", "6": "municipio"}
MUNICIPAL_SIDRA_LEVEL = 6
# Único ano com unidade literal por período contratada (recorte DTB 2025).
SCOPE_YEAR = 2025


def select_basic_variables(
    descriptor: dict[str, Any],
    selection: list[str] | None,
    *,
    official_percentages: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Seleciona IDs básicos explícitos; dados e descritor originais ficam intactos."""
    native_variables(descriptor, official_percentages)
    if selection is None:
        return descriptor
    available = {str(v["Id"]) for v in descriptor["Variaveis"] if v["Tipo"] == "Básica"}
    if not selection or len(selection) != len(set(selection)) or not set(selection) <= available:
        raise ValueError("Seleção deve conter somente IDs básicos publicados e não repetidos")
    return {
        **descriptor,
        "Variaveis": [
            v
            for v in descriptor["Variaveis"]
            if str(v["Id"]) in {*selection, *official_percentages}
        ],
    }


def select_categories(
    descriptor: dict[str, Any], selection: dict[str, list[str]] | None
) -> dict[str, Any]:
    """Restringe classificações a categorias publicadas (ADR-0053, D-R4: descontinuadas).

    Para tabelas antigas cuja sucessora já publica o resto: só entram as categorias que
    existem apenas na antiga. Ids não publicados ou repetidos recusam; nada é renomeado.
    """
    if not selection:
        return descriptor
    by_id = {str(cl["Id"]): cl for cl in descriptor["Classificacoes"]}
    out = []
    for cid, cl in by_id.items():
        chosen = selection.get(cid)
        if chosen is None:
            out.append(cl)
            continue
        published = {str(c["Id"]) for c in cl["Categorias"]}
        if not chosen or len(chosen) != len(set(chosen)) or not set(chosen) <= published:
            raise ValueError(f"c{cid}: seleção de categorias vazia, repetida ou não publicada")
        out.append({**cl, "Categorias": [c for c in cl["Categorias"] if str(c["Id"]) in chosen]})
    if set(selection) - set(by_id):
        raise ValueError("Seleção de categorias em classificação não publicada")
    return {**descriptor, "Classificacoes": out}


UNIT_BY_CATEGORY = re.compile(r"Vide categorias da classificação '(.+)'")


def resolve_category_units(
    descriptor: dict[str, Any], measures: list[str] | None, *, varying: bool = False
) -> dict[str, Any]:
    """Unidade da variável que remete à classificação de medida (ADR-0053, D-R2 caso 2).

    Em "Tipos de índice", a unidade está em cada categoria ("Vide categorias da
    classificação ..."). Com as categorias contratadas todas na mesma unidade, ela vale
    para a variável; unidades diferentes recusam (restringir as categorias). Nada é
    convertido. Com ``varying``, o contrato explícito separa um indicador por produto
    e conserva as unidades distintas; a validação confere cada célula da resposta.
    """
    if not measures:
        return descriptor
    if varying:
        category_unit_contracts(descriptor, tuple(measures))
        return descriptor
    by_name = {
        str(cl["Nome"]): cl for cl in descriptor["Classificacoes"] if str(cl["Id"]) in measures
    }
    variables = []
    for v in descriptor["Variaveis"]:
        match = UNIT_BY_CATEGORY.fullmatch(str(v.get("UnidadeMedida", "")))
        if v["Tipo"] != "Básica" or match is None or match[1] not in by_name:
            variables.append(v)
            continue
        units = {str(c.get("UnidadeMedida") or "") for c in by_name[match[1]]["Categorias"]}
        if len(units) != 1 or "" in units:
            raise ValueError(
                f"Variável {v['Id']}: categorias de medida com unidades diferentes {sorted(units)}"
            )
        variables.append({**v, "UnidadeMedida": units.pop()})
    return {**descriptor, "Variaveis": variables}


def resolve_native_period_units(
    descriptor: dict[str, Any], scope: dict[str, Any], units: dict[str, str] | None
) -> dict[str, Any]:
    """Escolhe a unidade literal do intervalo oficial; nenhum valor é convertido."""
    if not units:
        return descriptor
    if scope.get("year") != "2025" or scope.get("geography_reference") != "dtb-2025":
        raise ValueError("Unidade por período exige recorte explícito de 2025/DTB 2025")
    variables = {str(v["Id"]): v for v in descriptor["Variaveis"] if v["Tipo"] == "Básica"}
    if not set(units) <= variables.keys():
        raise ValueError("Unidade por período exige variável básica selecionada")
    for ident, unit in units.items():
        if unit != "Mil Reais":
            raise ValueError("Somente Mil Reais literais em 2025 estão contratados")
        intervals: list[tuple[int, int, str]] = []
        text = variables[ident]["UnidadeMedida"]
        cursor = 0
        for match in re.finditer(r"\s*([^\[\],]+?)\s*\[([^\[\]]+)\]\s*(?:,|$)", text):
            if match.start() != cursor:
                raise ValueError("Intervalo monetário oficial desconhecido")
            cursor = match.end()
            label, ranges = match.groups()
            for segment in ranges.split(","):
                period = re.fullmatch(r"\s*(\d{4})(?: a (\d{4}))?\s*", segment)
                if not period:
                    raise ValueError("Intervalo monetário oficial desconhecido")
                begin, end = period.groups()
                first, last = int(begin), int(end or begin)
                if first > last or any(first <= b and last >= a for a, b, _ in intervals):
                    raise ValueError("Intervalos monetários invertidos ou sobrepostos")
                intervals.append((first, last, label.strip()))
        if cursor != len(text) or not intervals:
            raise ValueError("Intervalo monetário oficial desconhecido")
        if [label for first, last, label in intervals if first <= SCOPE_YEAR <= last] != [unit]:
            raise ValueError("Unidade literal não cobre 2025 no descritor oficial")
    return {
        **descriptor,
        "Variaveis": [
            {**v, "UnidadeMedida": units[str(v["Id"])]} if str(v["Id"]) in units else dict(v)
            for v in descriptor["Variaveis"]
        ],
    }


def brazil_native_scope(
    descriptor: dict[str, Any],
    scope: dict[str, Any],
    *,
    category_calendar: bool = False,
    variable_calendar: bool = False,
) -> tuple[dict[str, Any], tuple[int, ...]]:
    """Recorte nativo Brasil/GR/UF em períodos declarados, sem projetar territórios.

    Com ``category_calendar``, a categoria que não cobre todos os períodos guarda o seu
    calendário oficial; o planejador a pede só nos períodos publicados (ADR-0052).
    """
    kind = descriptor["TipoPeriodo"]
    core = scope.get("scope_kind") == "core_native"
    requested = scope.get("levels", [])
    if (
        set(scope) != {"scope_kind", "period_type", "levels", "periods", "geography_reference"}
        or scope["scope_kind"] not in {"brazil_native", "core_native"}
        or scope["geography_reference"] != "native-descriptor"
        or not isinstance(requested, list)
        or not requested
        or any(n not in {"1", "2", "3"} for n in requested)
        or len(requested) != len(set(requested))
        or (not core and requested != ["1"])
        or scope["period_type"] != kind
        or kind not in {"Ano", "Mês", "Trimestre"}
    ):
        raise ValueError("Recorte nacional exige Brasil ou GR/UF e calendário nativo explícitos")
    codes = scope["periods"]
    pattern = {"Ano": r"\d{4}", "Mês": r"\d{4}(?:0[1-9]|1[0-2])", "Trimestre": r"\d{4}0[1-4]"}[kind]
    if (
        not isinstance(codes, list)
        or not codes
        or any(not isinstance(p, str) or not re.fullmatch(pattern, p) for p in codes)
        or len(codes) != len(set(codes))
    ):
        raise ValueError("Lista de períodos nativos inválida")
    available = {str(p["Codigo"]) for p in descriptor["Periodos"]}
    if not set(codes) <= available:
        raise ValueError("Período não publicado no descritor")
    levels = [n for n in descriptor["NiveisTerritoriais"] if str(n["Id"]) in requested]
    if len(levels) != len(requested) or any(
        n.get("QuantidadeUnidadesAtivas", 0) <= 0
        or n.get("QuantidadeUnidadesExtintas", 0)
        or (n["Id"] == 1 and n.get("QuantidadeUnidadesAtivas") != 1)
        for n in levels
    ):
        raise ValueError("Brasil/GR/UF nativo não publicado ou referência ambígua/extinta")

    def admitted(item: dict[str, Any]) -> dict[str, Any]:
        if not availability_covers(item.get("PeriodoDisponibilidadeExcecao"), kind, codes):
            raise ValueError("Disponibilidade não cobre os períodos nacionais declarados")
        return {**item, "PeriodoDisponibilidadeExcecao": ""}

    return {
        **descriptor,
        "NiveisTerritoriais": [admitted(n) for n in levels],
        "Periodos": [p for p in descriptor["Periodos"] if str(p["Codigo"]) in codes],
        "Variaveis": [
            dict(v)
            if v["Tipo"] != "Básica"
            or (
                variable_calendar
                and not availability_covers(v.get("PeriodoDisponibilidadeExcecao"), kind, codes)
            )
            else admitted(v)
            for v in descriptor["Variaveis"]
        ],
        "Classificacoes": [
            {
                **admitted(cl),
                "Categorias": [
                    dict(cat)
                    if category_calendar
                    and not availability_covers(
                        cat.get("PeriodoDisponibilidadeExcecao"), kind, codes
                    )
                    else admitted(cat)
                    for cat in cl["Categorias"]
                ],
            }
            for cl in descriptor["Classificacoes"]
        ],
    }, tuple(int(n) for n in requested)


def current_geography_scope(
    descriptor: dict[str, Any],
    scope: dict[str, Any],
    *,
    category_calendar: bool = False,
    variable_calendar: bool = False,
) -> tuple[dict[str, Any], tuple[int, ...]]:
    """Recorte explícito de 2025, sem transformar geografia ou inventar período."""
    if not scope:
        return descriptor, (1, 2, 3)
    if scope.get("scope_kind") in {"brazil_native", "core_native"}:
        return brazil_native_scope(
            descriptor,
            scope,
            category_calendar=category_calendar,
            variable_calendar=variable_calendar,
        )
    required = {"year", "levels", "geography_reference"}
    period_type = scope.get("period_type", "Ano")
    scope_kind = scope.get("scope_kind", "municipal")
    if (
        not required.issubset(scope)
        or set(scope) - required - {"period_type", "scope_kind"}
        or scope["year"] != "2025"
        or scope["geography_reference"] != "dtb-2025"
        or period_type not in {"Ano", "Mês", "Trimestre"}
        or descriptor["TipoPeriodo"] != period_type
        or scope_kind not in {"municipal", "core"}
    ):
        raise ValueError("Recorte municipal exige ano 2025 e referência DTB 2025 explícitos")
    levels = tuple(int(level) for level in scope["levels"])
    if (
        not levels
        or len(levels) != len(set(levels))
        or (scope_kind == "municipal" and MUNICIPAL_SIDRA_LEVEL not in levels)
        or not set(levels) <= ({1, 2, 3, 6} if scope_kind == "municipal" else {1, 2, 3})
    ):
        raise ValueError("Níveis fora do contrato municipal atual")
    available = {n["Id"]: n for n in descriptor["NiveisTerritoriais"]}
    if not set(levels) <= available.keys() or any(
        available[level].get("QuantidadeUnidadesExtintas", 0) for level in levels
    ):
        raise ValueError("Referência municipal ausente ou com unidades extintas: revisar contrato")
    pattern = {
        "Ano": r"2025",
        "Mês": r"2025(?:0[1-9]|1[0-2])",
        "Trimestre": r"20250[1-4]",
    }[period_type]
    periods = [p for p in descriptor["Periodos"] if str(p["Codigo"]).startswith(scope["year"])]
    codes = [str(p["Codigo"]) for p in periods]
    if (
        not codes
        or len(codes) != len(set(codes))
        or any(not re.fullmatch(pattern, p) for p in codes)
    ):
        raise ValueError("Períodos de 2025 ausentes, repetidos ou fora do calendário nativo")

    def admitted(item: dict[str, Any]) -> dict[str, Any]:
        availability = item.get("PeriodoDisponibilidadeExcecao")
        if not availability_covers(availability, period_type, codes):
            raise ValueError(
                "Disponibilidade oficial não cobre todos os períodos de 2025 solicitados"
            )
        # A evidência original fica no descritor por hash; só o plano é normalizado.
        return {**item, "PeriodoDisponibilidadeExcecao": ""} if availability else dict(item)

    result = {
        **descriptor,
        "NiveisTerritoriais": [
            admitted(n) for n in descriptor["NiveisTerritoriais"] if n["Id"] in levels
        ],
        "Periodos": periods,
    }
    if "Variaveis" in descriptor:
        result["Variaveis"] = [
            admitted(v) if v["Tipo"] == "Básica" else dict(v) for v in descriptor["Variaveis"]
        ]
    if "Classificacoes" in descriptor:
        result["Classificacoes"] = [
            {**admitted(cl), "Categorias": [admitted(cat) for cat in cl["Categorias"]]}
            for cl in descriptor["Classificacoes"]
        ]
    return result, levels


CODE_TOTAL = re.compile(r"0000(?: .*)?")
CODE_CATEGORY = re.compile(r"(\d{4})(\.\d{4})? \S.*")


def code_hierarchy(cl: dict[str, Any], total: str) -> dict[str, list[str]]:
    """Árvore pelo código oficial (``0000`` → classe ``NNNN`` → produto ``NNNN.NNNN``).

    Contrato revisado para listas como a Prodlist (PIA-Produto), em que a indentação do
    descritor não traz a hierarquia. Toda categoria entra uma vez; nada é somado.
    """
    by_id = {str(c["Id"]): str(c["Nome"]).strip() for c in cl["Categorias"]}
    if total not in by_id or not CODE_TOTAL.fullmatch(by_id[total]):
        raise ValueError(f"c{cl['Id']}: Total por código deve ser a categoria 0000")
    classes: dict[str, str] = {}
    products: dict[str, list[str]] = {}
    for cid, name in by_id.items():
        if cid == total:
            continue
        match = CODE_CATEGORY.fullmatch(name)
        if match is None or match[1] == "0000":
            raise ValueError(f"c{cl['Id']}: categoria sem código de classe ou produto: {name}")
        if match[2] is None:
            if match[1] in classes:
                raise ValueError(f"c{cl['Id']}: classe {match[1]} repetida")
            classes[match[1]] = cid
        else:
            products.setdefault(match[1], []).append(cid)
    if missing := sorted(set(products) - set(classes)):
        raise ValueError(f"c{cl['Id']}: produtos sem classe publicada: {missing[:5]}")
    edges = {total: list(classes.values())}
    edges.update({classes[code]: kids for code, kids in products.items()})
    return edges


def declared_total(cl: dict[str, Any], total: str) -> Detail:
    """Total com outro nome (ADR-0053, D-R2 caso 1): a categoria agregada oficial, pelo id.

    Contrato revisado para classificações cujo agregado não se chama "Total" ("Indústria
    geral", "1. Total"). A categoria precisa estar publicada no nível superior, e a árvore
    segue a indentação do descritor, como no Total nomeado. Nada é somado.
    """
    cats = cl["Categorias"]
    if any(str(c.get("Nome")) == "Total" for c in cats):
        raise ValueError(f"c{cl['Id']}: já há categoria Total; não declarar outra")
    chosen = [c for c in cats if str(c["Id"]) == total]
    if not chosen:
        raise ValueError(f"c{cl['Id']}: Total declarado {total} não publicado")
    level0 = min(int(c.get("NivelIdentacao") or 0) for c in cats)
    if int(chosen[0].get("NivelIdentacao") or 0) != level0:
        raise ValueError(f"c{cl['Id']}: Total declarado {total} fora do nível superior")
    probe = {
        **cl,
        "Categorias": [{**c, "Nome": "Total"} if str(c["Id"]) == total else c for c in cats],
    }
    detail, reason = _detail_of(probe, {})
    if detail is None:
        raise ValueError("Hierarquia exige contrato próprio: " + reason)
    return detail


MEASURE_SUFFIX = "_m"
# Código do Total virtual de uma classificação sem Total publicado (D-R2, caso 3).
VIRTUAL_TOTAL = "semtotal"
VIRTUAL_TOTAL_NAME = "Total não publicado pela fonte"


def detail_only(cl: dict[str, Any], *, restricted: bool = False) -> Detail:
    """Classificação sem Total publicado (ADR-0053, D-R2 caso 3): sempre detalhada.

    Contrato revisado para partições como Sexo só com Masculino e Feminino, Evitou e Não
    evitou ou meses do ano. O Total é um código virtual, sem observação; as categorias do
    topo formam a partição dele, e a árvore abaixo segue a indentação. Nada é somado.
    """
    cats = cl["Categorias"]
    if any(str(c.get("Nome")) == "Total" for c in cats):
        raise ValueError(f"c{cl['Id']}: a fonte publica Total; usar a árvore oficial")
    if any(str(c["Id"]) == VIRTUAL_TOTAL for c in cats):
        raise ValueError(f"c{cl['Id']}: código {VIRTUAL_TOTAL} já usado pela fonte")
    level0 = min(int(c.get("NivelIdentacao") or 0) for c in cats)
    roots = [str(c["Id"]) for c in cats if int(c.get("NivelIdentacao") or 0) == level0]
    # Uma raiz só já é o agregado da tabela, salvo quando o contrato restringiu as
    # categorias (descontinuadas, D-R4): aí a única categoria é a escolhida.
    if len(roots) < 2 and not restricted:  # noqa: PLR2004
        raise ValueError(f"c{cl['Id']}: uma categoria no topo já é o agregado; não usar")
    return Detail(
        cid=f"c{cl['Id']}",
        name=str(cl["Nome"]),
        total=VIRTUAL_TOTAL,
        categories=[str(c["Id"]) for c in cats],
        edges={VIRTUAL_TOTAL: roots, **_tree(cats)},
        summable=False,
    )


def measure_split(descriptor: dict[str, Any], measures: list[str] | None) -> dict[str, Any] | None:
    """Classificação que é tipo de medida (ADR-0053, D-R2 caso 2), ou ``None``.

    Contrato revisado para "Tipo de índice" e "Tipos de índice": cada categoria é uma
    medida diferente (índice de volume e de receita, base fixa e variação), e não uma parte
    de um Total. Uma por tabela; a categoria precisa ter id curto e só de dígitos.
    """
    if not measures:
        return None
    found: list[dict[str, Any]] = [
        cl for cl in descriptor["Classificacoes"] if str(cl["Id"]) in measures
    ]
    if len(measures) != 1 or len(found) != 1:
        raise ValueError("Classificação de medida: exatamente uma, publicada na tabela")
    cl = found[0]
    if any(not re.fullmatch(r"\d{1,12}", str(c["Id"])) for c in cl["Categorias"]):
        raise ValueError(f"c{cl['Id']}: categoria de medida sem id numérico")
    return cl


def published_independent_roots(
    classification: dict[str, Any], declaration: list[str] | None, total: str
) -> list[str]:
    """Valida raízes declaradas que coexistem com o Total no topo oficial.

    A 187 publica Total geral de municípios e Total do universo com manejo. O
    acréscimo territorial conserva as raízes já contratadas, sem colocá-las sob
    outro agregado, somá-las ou inferir uma correspondência entre universos.
    """
    if declaration is None:
        return []
    if (
        not isinstance(declaration, list)
        or any(not isinstance(key, str) for key in declaration)
        or len(set(declaration)) != len(declaration)
    ):
        raise ValueError(f"c{classification['Id']}: raízes exigem lista de IDs distintos")
    categories = classification["Categorias"]
    depth = min(int(category.get("NivelIdentacao") or 0) for category in categories)
    top = {
        str(category["Id"])
        for category in categories
        if int(category.get("NivelIdentacao") or 0) == depth
    }
    if total not in top or not set(declaration) <= top - {total}:
        raise ValueError(
            f"c{classification['Id']}: raízes devem ser categorias publicadas no topo "
            "ao lado do Total, sem repetir o Total ou declarar seus descendentes"
        )
    return list(declaration)


def independent_root_contract(
    descriptor: dict[str, Any],
    measure: dict[str, Any] | None,
    declarations: dict[str, list[str]] | None,
) -> dict[str, list[str]]:
    """Restringe as declarações às classificações que permanecem no fato."""
    native_classes = {
        str(cl["Id"])
        for cl in descriptor["Classificacoes"]
        if measure is None or cl["Id"] != measure["Id"]
    }
    if declarations is not None and (
        not isinstance(declarations, dict) or not set(declarations) <= native_classes
    ):
        raise ValueError("Raízes independentes exigem classificação nativa publicada no fato")
    return declarations or {}


def native_catalog(
    descriptor: dict[str, Any],
    hierarchy_by_code: dict[str, dict[str, str]] | None = None,
    total_by_id: dict[str, str] | None = None,
    measure_classifications: list[str] | None = None,
    detail_only_classifications: list[str] | None = None,
    *,
    restricted: frozenset[str] = frozenset(),
    official_percentages: tuple[str, ...] = (),
    percentages_only: bool = False,
    nominal_only: bool = False,
    category_unit_classifications: tuple[str, ...] = (),
    measure_category_labels: bool = False,
    independent_roots: dict[str, list[str]] | None = None,
) -> SemanticCatalog:
    """Preserva classes/variáveis nativas; não inventa Total, soma ou método.

    Com ``measure_classifications`` (D-R2, caso 2), a classificação de medida sai do fato
    e cada par variável x categoria vira um indicador próprio, com a variável de origem.
    """
    table = str(descriptor["Id"])
    # D-5 suplementar: namespace físico próprio evita recapturar básicas ou trocar
    # seus fatos e sua linhagem. O indicador conserva tabela e variável originais.
    if percentages_only and nominal_only:
        raise ValueError("Suplementos percentuais e nominais têm contratos separados")
    variant = "percentuais" if percentages_only else "nominais" if nominal_only else ""
    dataset = "ibge-onda-t" + table + ("-" + variant if variant else "")
    measure = measure_split(descriptor, measure_classifications)
    if not isinstance(measure_category_labels, bool) or (
        measure_category_labels and measure is None
    ):
        raise ValueError(
            "Rótulo por categoria exige opção booleana e classificação de medida contratada"
        )
    if category_unit_classifications:
        if set(category_unit_classifications) != set(measure_classifications or []):
            raise ValueError("Unidade por produto exige um indicador por categoria de medida")
        category_unit_contracts(descriptor, category_unit_classifications)
    root_contract = independent_root_contract(descriptor, measure, independent_roots)
    classes = []
    for cl in descriptor["Classificacoes"]:
        if measure is not None and cl["Id"] == measure["Id"]:
            continue
        override = (hierarchy_by_code or {}).get(str(cl["Id"]))
        declared = (total_by_id or {}).get(str(cl["Id"]))
        only = str(cl["Id"]) in (detail_only_classifications or [])
        if sum([override is not None, declared is not None, only]) > 1:
            raise ValueError(f"c{cl['Id']}: mais de um contrato de Total ao mesmo tempo")
        detail: Detail | None
        if only:
            detail = detail_only(cl, restricted=str(cl["Id"]) in restricted)
        elif declared is not None:
            detail = declared_total(cl, str(declared))
        elif override is not None:
            edges = code_hierarchy(cl, str(override["total"]))
            detail = Detail(
                cid=f"c{cl['Id']}",
                name=str(cl["Nome"]),
                total=str(override["total"]),
                categories=[str(c["Id"]) for c in cl["Categorias"]],
                edges=edges,
                summable=False,
            )
        else:
            detail, reason = _detail_of(cl, {})
        if detail is None:
            raise ValueError("Hierarquia exige contrato próprio: " + reason)
        classes.append(
            {
                "id": f"t{table}c{cl['Id']}",
                "name": cl["Nome"],
                "silver_dimension": cl["Nome"],
                "total": detail.total,
                "total_published": not only,
                "roots": published_independent_roots(
                    cl, root_contract.get(str(cl["Id"])), detail.total
                ),
                "datasets": [dataset],
                "partitions": [
                    {
                        "id": "p" + parent,
                        "label": cl["Nome"],
                        "parent": parent,
                        "categories": children,
                        "exhaustive": False,
                        "summable": False,
                    }
                    for parent, children in detail.edges.items()
                    if children
                ],
            }
        )
    variables = native_variables(
        descriptor, official_percentages, include_basics=not percentages_only
    )
    fact = "fact_onda_t" + table + ("_" + variant if variant else "")
    pairs: list[tuple[dict[str, Any], dict[str, Any] | None]] = (
        [(v, None) for v in variables]
        if measure is None
        else [(v, c) for v in variables for c in measure["Categorias"]]
    )

    def suffix(cat: dict[str, Any] | None) -> str:
        return "" if cat is None else MEASURE_SUFFIX + str(cat["Id"])

    def measure_note(v: dict[str, Any], cat: dict[str, Any] | None) -> list[str]:
        if cat is None or measure is None:
            return []
        if category_unit_classifications:
            return [
                f'Produto "{cat["Nome"]}" (c{measure["Id"]}/{cat["Id"]}), '
                f"variável de origem {v['Id']}. Unidade literal da fonte por produto; "
                "sem conversão ou soma entre produtos. Total de quantidade sem unidade "
                "mantém o estado não aplicável."
            ]
        return [
            f'Indicador da categoria "{cat["Nome"]}" da classificação "{measure["Nome"]}" '
            f"(c{measure['Id']}), que é tipo de medida: variável de origem {v['Id']}, "
            "sem soma entre as categorias (ADR-0053)."
        ]

    def measure_unit(v: dict[str, Any], cat: dict[str, Any] | None) -> str:
        unit = str(v["UnidadeMedida"])
        match = UNIT_BY_CATEGORY.fullmatch(unit)
        if (
            category_unit_classifications
            and cat is not None
            and measure is not None
            and match is not None
            and match[1] == measure["Nome"]
        ):
            return str(cat.get("UnidadeMedida") or "Não se aplica")
        return unit

    return SemanticCatalog.model_validate(
        {
            "config_version": "sidra-onda-1",
            "scope": "demografia",
            "classifications": classes,
            "facts": [
                {
                    "id": fact,
                    "dataset": dataset,
                    "grain": "território x "
                    + {"Ano": "ano", "Mês": "mês", "Trimestre": "trimestre"}[
                        descriptor["TipoPeriodo"]
                    ]
                    + " x classificações nativas",
                    "description": descriptor["Nome"],
                    "classifications": {c["id"]: c["id"] + "_key" for c in classes},
                }
            ],
            "indicators": [
                {
                    "id": f"sidra_t{table}_v{v['Id']}{suffix(cat)}",
                    # A 1236 mistura municípios, cooperativas e catadores na mesma
                    # variável. O contrato D-R2 pode usar o nome literal da medida,
                    # conservando variável e contexto completos na descrição/origem.
                    "name": str(cat["Nome"])
                    if measure_category_labels and cat is not None
                    else v["Nome"]
                    if cat is None
                    else f"{v['Nome']} - {cat['Nome']}",
                    "description": v["Nome"] if cat is None else f"{v['Nome']} - {cat['Nome']}",
                    "dataset": dataset,
                    # Com classificação de medida, a variável da modelagem é a de origem
                    # com a categoria (``7169_m56726``); a Gold guarda a de origem.
                    "variable": str(v["Id"]) + suffix(cat),
                    "fact": fact,
                    "column": "v" + str(v["Id"]) + suffix(cat),
                    "unit": measure_unit(v, cat),
                    "additivity": "additive"
                    if v.get("PermiteSomaUnidadesTerritoriais")
                    else "non_additive",
                    "concept": f"sidra_t{table}_v{v['Id']}",
                    "path": [descriptor.get("Assunto") or "SIDRA", descriptor["Pesquisa"]],
                    "caveats": [
                        "Candidata nativa isolada em revisão. Células oficiais, "
                        "sem soma de categorias ou territórios.",
                        "Histórico no universo da tabela; sem harmonização à geografia atual.",
                        *(
                            [
                                "Percentual oficial publicado pelo SIDRA (D-5); "
                                "valor e denominador da fonte, sem cálculo pelo portal."
                            ]
                            if str(v["Id"]) in official_percentages
                            else [
                                "Percentuais derivados e suportes não básicos em revisão própria."
                            ]
                        ),
                        *measure_note(v, cat),
                        *official_notes(descriptor),
                    ],
                }
                for v, cat in pairs
            ],
        }
    )


def nominal_origin_contracts(
    descriptor: dict[str, Any],
    declarations: dict[str, dict[str, str]],
    descriptor_sha256: str,
    dictionaries: dict[str, dict[str, int]],
) -> dict[str, dict[str, Any]]:
    """Vincula A/Z à nota oficial, à variável e à comparação declaradas (ADR-0055).

    Não calcula teste, p-valor ou confiança. A reserva genérica de letras permanece;
    só este contrato explícito e íntegro permite os dois símbolos de significância.
    """
    if not set(declarations) <= dictionaries.keys():
        raise ValueError("Contrato nominal de origem sem dicionário correspondente")
    variables = {str(v["Id"]): v for v in descriptor["Variaveis"]}
    text = " ".join(" ".join(official_notes(descriptor)).split()).casefold()
    result = {}
    for variable, declaration in declarations.items():
        bound = declaration.get("policy") == SIGNIFICANCE_POLICY
        expected_keys = {"policy", *(["comparison_variable_id"] if bound else [])}
        if set(declaration) != expected_keys or declaration.get("policy") not in {
            SIGNIFICANCE_POLICY,
            SIGNIFICANCE_SOURCE_POLICY,
        }:
            raise ValueError("Contrato nominal de origem não reconhecido")
        if any(
            phrase not in text
            for phrase in [
                "'z' indica significância estatística considerando 95% de confiança",
                "'a' indica ausência de significância estatística considerando 95% de confiança",
            ]
        ):
            raise ValueError("Nota oficial não comprova o significado de A/Z a 95%")
        comparison_id = declaration["comparison_variable_id"] if bound else None
        current = variables.get(variable)
        comparison = variables.get(comparison_id) if comparison_id is not None else None
        if current is None or (
            current.get("Tipo") != "Básica"
            or current.get("UnidadeMedida") != "Nenhuma"
            or current.get("PermiteSomaPeriodos") is not False
            or current.get("PermiteSomaUnidadesTerritoriais") is not False
            or not current["Nome"].casefold().startswith("situação da ")
        ):
            raise ValueError("Variáveis de situação/comparação não comprovadas no descritor")
        if bound and (
            comparison is None
            or current["Nome"][len("Situação da ") :].casefold() != comparison["Nome"].casefold()
            or comparison.get("Tipo") != "Básica"
            or comparison.get("UnidadeMedida") == "Nenhuma"
        ):
            raise ValueError("Variáveis de situação/comparação não comprovadas no descritor")
        contract = {
            "policy": declaration["policy"],
            "table_id": str(descriptor["Id"]),
            "variable_id": variable,
            "variable_name": current["Nome"],
            "comparison_variable_id": comparison_id,
            "comparison_variable_name": comparison["Nome"] if comparison is not None else None,
            "comparison_unit": comparison["UnidadeMedida"] if comparison is not None else None,
            "descriptor_sha256": descriptor_sha256,
            "notes_sha256": fingerprint(official_notes(descriptor)),
            "confidence_level": "95%",
            "meanings": dict(SIGNIFICANCE_MEANINGS),
        }
        validate_labels(dictionaries[variable], origin_contract=contract)
        result[variable] = contract
    return result


def categorical_catalog(
    catalog: SemanticCatalog,
    dictionaries: dict[str, dict[str, int]],
    *,
    origin_contracts: dict[str, dict[str, Any]] | None = None,
) -> SemanticCatalog:
    """Registra a codificação e impede agregação dos identificadores nominais (ADR-0055)."""
    origins = origin_contracts or {}
    if not set(origins) <= dictionaries.keys():
        raise ValueError("Contrato nominal sem dicionário na configuração")
    available = {i.variable for i in catalog.indicators}
    if not set(dictionaries) <= available:
        raise ValueError("Codificação cita variável ausente ou categoria de medida sem contrato")
    payload = catalog.model_dump(mode="json")
    code_note = (
        "Códigos identificam categorias sem ordem ou magnitude; texto original em value_raw."
    )
    for variable, labels in dictionaries.items():
        origin = origins.get(variable)
        validate_labels(labels, origin_contract=origin)
        if origin is not None and origin["variable_id"] != variable:
            raise ValueError("Contrato nominal pertence a outra variável")
        note = ENCODING_CAVEAT_PREFIX + json.dumps(labels, ensure_ascii=False, sort_keys=True)
        for indicator in payload["indicators"]:
            if indicator["variable"] == variable:
                indicator.update(
                    additivity="non_additive", time_aggregation=None, derived_levels=[]
                )
                indicator["caveats"] = (
                    [
                        c
                        for c in indicator["caveats"]
                        if not c.startswith((ENCODING_CAVEAT_PREFIX, ORIGIN_CAVEAT_PREFIX))
                        and c != code_note
                    ]
                    + [
                        note,
                        code_note,
                    ]
                    + (
                        [
                            ORIGIN_CAVEAT_PREFIX
                            + json.dumps(origin, ensure_ascii=False, sort_keys=True)
                        ]
                        if origin is not None
                        else []
                    )
                )
    return SemanticCatalog.model_validate(payload)


def check_pinned_catalog(pinned: SemanticCatalog, requested: SemanticCatalog) -> None:
    """Recusa troca de namespace, dicionário ou contrato na retomada do mesmo diretório."""
    if pinned.model_dump(mode="json") != requested.model_dump(mode="json"):
        raise ValueError("Contrato fixado diverge da seleção; iniciar nova rodada isolada")


def materialize(  # noqa: PLR0912, PLR0915 - etapas transacionais com conferência antes de cada escrita
    descriptor: dict[str, Any],
    catalog: SemanticCatalog,
    captures: list[dict[str, Any]],
    folder: Path,
    *,
    reference_geography: set[str] | None = None,
    measure: dict[str, Any] | None = None,
    categorical_values: dict[str, dict[str, int]] | None = None,
    origin_contracts: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Concilia todas as coordenadas e grava Silver, observações e fato temático.

    Com ``measure`` (D-R2, caso 2), a Silver fica intacta; só a modelagem lê a categoria
    de medida como parte da variável, e a Gold volta a guardar a variável de origem.
    """
    categorical_values = categorical_values or {}
    catalog = categorical_catalog(catalog, categorical_values, origin_contracts=origin_contracts)
    start = time.monotonic()
    layout = LakehouseLayout((folder / "lakehouse").as_uri())
    reader, writer = DeltaReader(), DeltaWriter(layout, InProcessLock())
    run = str(
        uuid5(
            NAMESPACE_URL,
            fingerprint([catalog.model_dump(mode="json"), [c["sha256"] for c in captures]]),
        )
    )
    context = folder / "context.json"
    if not context.exists():
        save_json(context, {"run": run, "processed_at": datetime.now(UTC).isoformat()})
    ctx = json.loads(context.read_text())
    if ctx["run"] != run:
        raise ValueError("Entradas alteradas: usar nova rodada isolada")
    frames = []
    for entry in captures:
        try:
            raw = abrir_corpo(Path(entry["raw_path"]).parent, sha256_esperado=entry["sha256"])
        except CorpoDivergenteError as exc:
            raise ValueError("Bronze alterada antes da transformação") from exc
        aid = str(uuid5(NAMESPACE_URL, entry["url"] + entry["sha256"]))
        lineage = Lineage(
            aid,
            entry["sha256"],
            entry["url"],
            datetime.fromisoformat(entry["retrieved_at"]),
            run,
            run,
            datetime.fromisoformat(ctx["processed_at"]),
        )
        frames.append(parse_sidra(raw, table_id=str(descriptor["Id"]), lineage=lineage))
    silver = encode_values(pl.concat(frames), categorical_values, origin_contracts=origin_contracts)
    for raw, value in silver.select("value_raw", "value").iter_rows():
        if re.fullmatch(r"-?\d+(\.\d+)?", raw) and Decimal(raw) != value:
            raise ValueError("Precisão numérica da fonte não cabe no contrato; preservar raw")
    if silver.filter(pl.col("value_status") == "conversion_error").height:
        raise ValueError(
            "Observação textual não numérica: preservar o original, sem conversão a zero"
        )
    if reference_geography is not None:
        observed = {
            NATIVE_LEVEL_NAMES[level] + ":" + territory
            for level, territory in silver.select("territorial_level", "territory_id")
            .unique()
            .iter_rows()
        }
        if missing := observed - reference_geography:
            raise ValueError(f"Referência DTB 2025 não cobre os códigos nativos: {sorted(missing)}")
    versions = {}

    def persist(layer: Layer, name: str, frame: pl.DataFrame, contract: Contract) -> int:
        """Reentrega idêntica não grava versão nova; divergência exige nova rodada."""
        for check in [
            check_contract(frame, contract),
            check_required(frame, contract),
            check_unique(frame, contract),
        ]:
            if check.status != CheckStatus.PASS:
                raise ValueError(str(check))
        uri = layout.table_uri(layer, name)
        path = folder / "lakehouse" / layer.value / name
        path.parent.mkdir(parents=True, exist_ok=True)
        keys = list(contract.key)
        if path.exists():
            version = reader.current_version(uri)
        else:
            version = writer.write(
                uri, frame, run_id=run, partition_by=contract.partition_by
            ).version
        assert_frame_equal(frame.sort(keys), reader.scan(uri, version).collect().sort(keys))
        versions[name] = {
            "uri": uri,
            "delta_version": version,
            "rows": frame.height,
            "layer": layer.value,
            "contract_version": contract.version,
        }
        return version

    sv = persist(Layer.SILVER, "sidra_observation", silver, SIDRA_OBSERVATION)
    datasets = {
        i.dataset: model.DatasetInfo(
            i.dataset,
            str(descriptor["Id"]),
            f"https://sidra.ibge.gov.br/tabela/{descriptor['Id']}",
            "ibge-reuso-com-citacao",
        )
        for i in catalog.indicators
    }
    modeling = silver
    if measure is not None:
        dimension = str(measure["Nome"])
        element = pl.element().struct.field("dimension")
        modeling = silver.with_columns(
            (
                pl.col("variable_id")
                + pl.lit(MEASURE_SUFFIX)
                + pl.col("classifications")
                .list.eval(pl.element().filter(element == dimension).struct.field("category_id"))
                .list.first()
            ).alias("variable_id"),
            pl.col("classifications").list.eval(pl.element().filter(element != dimension)),
        )
        if modeling["variable_id"].null_count():
            raise ValueError("Linha sem categoria da classificação de medida")
    selected = model.select_silver(modeling, model.indicator_map(catalog, datasets), catalog)
    obs = model.build_observations(
        selected,
        catalog,
        silver_version=sv,
        build_id=run,
        pending={},
        period_types={
            i.dataset: {"Ano": "ano", "Mês": "mes", "Trimestre": "trimestre"}[
                descriptor["TipoPeriodo"]
            ]
            for i in catalog.indicators
        },
    )
    # Mesmas chaves e valores exatos: não aceitar redução de escala/precisão.
    expected = silver.select(
        "variable_id",
        "territorial_level",
        "territory_id",
        "period",
        "classification_key",
        "value_raw",
        "value",
        "value_status",
        "unit_name",
    )
    if obs.height != silver.height or selected.height != silver.height:
        raise ValueError("Observações perdidas na modelagem")
    level_ids = NATIVE_LEVEL_NAMES
    expected_rows = {}
    for row in modeling.iter_rows(named=True):
        code = row["period"]
        if descriptor["TipoPeriodo"] == "Mês":
            row["period"] = code[:4] + "M" + code[4:]
        elif descriptor["TipoPeriodo"] == "Trimestre":
            row["period"] = code[:4] + "T" + str(int(code[4:]))
        cats = {c["dimension"]: c["category_id"] for c in row["classifications"]}
        breakdown = (
            "|".join(sorted(c.id + ":" + cats[c.silver_dimension] for c in catalog.classifications))
            or "none"
        )
        key = (
            row["variable_id"],
            level_ids[row["territorial_level"]] + ":" + row["territory_id"],
            row["period"],
            breakdown,
        )
        expected_rows[key] = (row["value_raw"], row["value"], row["value_status"], row["unit_name"])
    if len(expected_rows) != silver.height:
        raise ValueError("Chaves nativas não unívocas")
    for row in obs.iter_rows(named=True):
        key = (row["source_variable_id"], row["geography_key"], row["period"], row["breakdown_key"])
        if expected_rows.pop(key) != (
            row["value_raw"],
            row["value"],
            row["value_status"],
            row["unit"],
        ):
            raise ValueError("Valor, unidade ou estado diverge da Silver")
    if expected_rows:
        raise ValueError("Coordenadas ausentes na Gold")
    if measure is not None:
        # A Gold guarda a variável de origem; a categoria de medida está no indicador.
        obs = obs.with_columns(
            pl.col("source_variable_id").str.replace(MEASURE_SUFFIX + r"\d+$", "")
        )
    persist(Layer.GOLD, "indicator_observation", obs, contracts.INDICATOR_OBSERVATION)
    for fact in catalog.facts:
        ct = contracts.fact_contract(catalog, fact, flags=False)
        frame = model.build_fact(obs, catalog, fact, ct)
        for indicator in catalog.indicators_of(fact.id):
            ctcols = ["geography_key", "period", *fact.classifications.values()]
            target = obs.filter(pl.col("indicator_id") == indicator.id).select(
                "geography_key",
                "period",
                *[
                    model.category_column(cid).alias(col)
                    for cid, col in fact.classifications.items()
                ],
                pl.col("value").alias(indicator.column),
                pl.col("value_status").alias(indicator.column + "_status"),
            )
            # Fato largo: com calendário por variável, o período sem a variável fica com
            # estado "absent" nessa coluna; a conferência compara só o que foi publicado.
            published = frame.select(target.columns).filter(
                pl.col(indicator.column + "_status") != "absent"
            )
            assert_frame_equal(published.sort(ctcols), target.sort(ctcols))
        persist(Layer.GOLD, fact.id, frame, ct)
    cids = [c.id for c in catalog.classifications]
    names = model.category_names(selected, catalog) | {
        f"{c.id}:{c.total}": VIRTUAL_TOTAL_NAME
        for c in catalog.classifications
        if not c.total_published
    }
    categories = model.build_dim_category(catalog, cids, names)
    dimensions = {
        "dim_classification": model.build_dim_classification(catalog, cids),
        "dim_category": categories,
        "dim_breakdown": model.build_dim_breakdown(obs, categories, catalog),
        "dim_period": model.build_dim_period(obs),
        "bridge_period_ancestor": model.build_bridge_period_ancestor(obs),
        "dim_indicator_node": model.build_dim_indicator_node(catalog, obs, categories),
        "dim_indicator": model.build_dim_indicator(
            catalog,
            model.indicator_stats(obs),
            selected.select("indicator_id", "period", "variable_name"),
            datasets,
            model.indicator_node_keys(catalog),
        ),
    }
    for name, frame in dimensions.items():
        persist(Layer.GOLD, name, frame, getattr(contracts, name.upper()))
    save_json(folder / "semantic.json", catalog.model_dump(mode="json"))
    if categorical_values:
        save_json(
            folder / "categorical-values.json",
            {
                "version": "nominal/1",
                "table": str(descriptor["Id"]),
                "variables": categorical_values,
                **({"origin_contracts": origin_contracts} if origin_contracts else {}),
                "ordered": False,
                "aggregatable": False,
            },
        )
    result = {
        "state": "gold_isolada_reconciliada",
        "table": str(descriptor["Id"]),
        "build_id": run,
        "rows": expected.height,
        "indicators": len(catalog.indicators),
        "versions": versions,
        "transform_s": time.monotonic() - start,
        "exposed": False,
        "active": False,
        "remaining": "Catálogo PG, revisão API/portal, percentuais e método documental",
        **({"categorical_values": categorical_values} if categorical_values else {}),
    }
    save_json(folder / "candidate.json", result)
    return result


def load_superseded(path: Path) -> dict[str, str]:
    """Tabela antiga → sucessora, da lista aprovada pelo mantenedor (D-12a).

    O arquivo é obrigatório: sem ele, uma tabela substituída voltaria à fila de captura.
    """
    if not path.is_file():
        raise SystemExit(f"lista de tabelas substituídas ausente: {path}")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return {str(row["tabela"]): str(row["sucessora"]) for row in data.get("tabelas", [])}


def main() -> None:  # noqa: PLR0912, PLR0915 - coordenação explícita de planejamento, captura e processamento
    """Mantém fila global explícita; executa somente contratos que cabem no piloto."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--max-periods", type=int, default=10)
    parser.add_argument("--max-table-values", type=int, default=100000)
    parser.add_argument("--allow-decimals", action="store_true")
    parser.add_argument("--native-calendars", action="store_true")
    parser.add_argument("--reviewed-notes", type=Path)
    parser.add_argument("--tables", nargs="*")
    parser.add_argument(
        "--max-url-chars",
        type=int,
        help="limite da URL de cada pedido (transporte); a fonte recusa URLs de ~22 mil "
        "caracteres. Reserva 100 caracteres para o agrupamento de anos na execução.",
    )
    parser.add_argument(
        "--substituidas",
        type=Path,
        help="tabelas cobertas pela sucessora (D-12a); padrão: configs/catalog do --root",
    )
    args = parser.parse_args()
    superseded = load_superseded(
        args.substituidas or args.root / "configs/catalog/tabelas-substituidas.toml"
    )
    args.out.mkdir(parents=True, exist_ok=True)
    inputs = json.loads(
        (
            args.root
            / "data/logs/dimensionamento-sidra-20261202/indice-entradas-dimensionamento.json"
        ).read_text()
    )
    descriptors = {}
    for path, ref in inputs.items():
        raw = (args.root / path).read_bytes()
        checksum = hashlib.sha256(raw).hexdigest()
        if checksum != ref["sha256"] or len(raw) != ref["bytes"]:
            raise ValueError(f"Descritor alterado no snapshot: {path}")
        descriptor = json.loads(raw)
        descriptors[str(descriptor["Id"])] = (descriptor, checksum)
    reviewed = json.loads(args.reviewed_notes.read_text()) if args.reviewed_notes else {}
    queue, eligible = {}, []
    for tid, (descriptor, checksum) in sorted(descriptors.items(), key=lambda x: int(x[0])):
        try:
            if tid in {"1736", "2292", "1737", "2265", "3065", "1120", "6904", "1394"}:
                raise ValueError("Frente N5 com precisão/linhagem adiada: não reprocessar")
            if tid in superseded:
                raise ValueError(
                    f"Coberta pela sucessora {superseded[tid]} (D-12a, ADR-0052): não capturar"
                )
            notes_checked = tid in reviewed
            if notes_checked and (
                reviewed[tid]["notes_sha256"] != fingerprint(official_notes(descriptor))
                or reviewed[tid]["descriptor_sha256"] != checksum
            ):
                raise ValueError("Notas divergem da revisão fixada")
            native_scope = reviewed.get(tid, {}).get("native_scope", {})
            official_percentages = tuple(reviewed.get(tid, {}).get("official_percentages", ()))
            percentages_only = reviewed.get(tid, {}).get("official_percentages_only", False)
            if not isinstance(percentages_only, bool):
                raise ValueError("official_percentages_only exige booleano explícito")
            basic_variables = reviewed.get(tid, {}).get("basic_variables")
            nominal_only = reviewed.get(tid, {}).get("nominal_only", False)
            if not isinstance(nominal_only, bool) or (
                nominal_only
                and (
                    percentages_only
                    or official_percentages
                    or not basic_variables
                    or set(basic_variables) != set(reviewed[tid].get("categorical_values", {}))
                )
            ):
                raise ValueError(
                    "Suplemento nominal exige seleção explícita e dicionários de todas as variáveis"
                )
            origins = nominal_origin_contracts(
                descriptor,
                reviewed.get(tid, {}).get("categorical_origin_policies", {}),
                checksum,
                reviewed.get(tid, {}).get("categorical_values", {}),
            )
            if percentages_only and basic_variables is not None:
                raise ValueError("Captura exclusiva de percentuais não admite seleção de básicas")
            selected_descriptor = select_basic_variables(
                descriptor, basic_variables, official_percentages=official_percentages
            )
            if percentages_only:
                selected_descriptor = {
                    **selected_descriptor,
                    "Variaveis": native_variables(
                        selected_descriptor, official_percentages, include_basics=False
                    ),
                }
            selected_descriptor = select_categories(
                selected_descriptor, reviewed.get(tid, {}).get("categories_only")
            )
            category_unit_classifications = tuple(
                reviewed.get(tid, {}).get("category_unit_classifications", ())
            )
            selected_descriptor = resolve_category_units(
                selected_descriptor,
                reviewed.get(tid, {}).get("measure_classifications"),
                varying=bool(category_unit_classifications),
            )
            discontinued = reviewed.get(tid, {}).get("discontinued")
            period_units = reviewed.get(tid, {}).get("period_units")
            selected_descriptor = resolve_native_period_units(
                selected_descriptor, native_scope, period_units
            )
            category_calendar = bool(reviewed.get(tid, {}).get("category_calendar", False))
            variable_calendar = bool(reviewed.get(tid, {}).get("variable_calendar", False))
            planning, allowed_levels = current_geography_scope(
                selected_descriptor,
                native_scope,
                category_calendar=category_calendar,
                variable_calendar=variable_calendar,
            )
            plan = integer_annual_plan(
                planning,
                checksum,
                max_periods=args.max_periods,
                max_table_values=args.max_table_values,
                allow_decimals=args.allow_decimals,
                native_calendars=args.native_calendars,
                reviewed_notes=notes_checked,
                defer_value_budget=True,
                allowed_levels=allowed_levels,
                category_calendar=category_calendar,
                variable_calendar=variable_calendar,
                official_percentages=official_percentages,
                include_basics=not percentages_only,
                category_unit_classifications=category_unit_classifications,
            )
            catalog = native_catalog(
                selected_descriptor,
                reviewed.get(tid, {}).get("hierarchy_by_code"),
                reviewed.get(tid, {}).get("total_by_id"),
                reviewed.get(tid, {}).get("measure_classifications"),
                reviewed.get(tid, {}).get("detail_only"),
                restricted=frozenset(reviewed.get(tid, {}).get("categories_only") or {}),
                official_percentages=official_percentages,
                percentages_only=percentages_only,
                nominal_only=nominal_only,
                category_unit_classifications=category_unit_classifications,
                measure_category_labels=reviewed.get(tid, {}).get("measure_category_labels", False),
                independent_roots=reviewed.get(tid, {}).get("independent_roots"),
            )
            catalog = categorical_catalog(
                catalog,
                reviewed.get(tid, {}).get("categorical_values", {}),
                origin_contracts=origins,
            )
            if period_units:
                payload = catalog.model_dump(mode="json")
                for indicator in payload["indicators"]:
                    if indicator["variable"] in period_units:
                        original = next(
                            v["UnidadeMedida"]
                            for v in descriptor["Variaveis"]
                            if str(v["Id"]) == indicator["variable"]
                        )
                        indicator["caveats"].append(
                            "Unidade literal no recorte 2025: Mil Reais. Sem conversão "
                            "monetária ou deflator. Intervalos oficiais: " + original
                        )
                catalog = SemanticCatalog.model_validate(payload)
            if discontinued:
                payload = catalog.model_dump(mode="json")
                for indicator in payload["indicators"]:
                    indicator["caveats"].append(
                        "Série descontinuada (ADR-0053, D-R4): só as medidas e categorias que "
                        f"a sucessora {discontinued['successor']} não publica. "
                        + str(discontinued["reason"])
                    )
                catalog = SemanticCatalog.model_validate(payload)
            elif basic_variables is not None and not nominal_only:
                payload = catalog.model_dump(mode="json")
                for indicator in payload["indicators"]:
                    indicator["caveats"].append(
                        "Escopo desta revisão local: somente variáveis básicas numéricas "
                        + ", ".join(basic_variables)
                        + ". Demais variáveis pendentes; valores textuais não foram convertidos."
                    )
                catalog = SemanticCatalog.model_validate(payload)
            if native_scope:
                payload = catalog.model_dump(mode="json")
                coverage = "; ".join(
                    f"{n['Nome']}: {n['QuantidadeUnidadesAtivas']} unidades"
                    for n in planning["NiveisTerritoriais"]
                )
                for indicator in payload["indicators"]:
                    if native_scope.get("scope_kind") in {"brazil_native", "core_native"}:
                        codes = native_scope["periods"]
                        caveat = (
                            f"Escopo nativo: {coverage}; {codes[0]} a {codes[-1]}, "
                            f"{len(codes)} períodos publicados. Demais níveis pendentes; "
                            "sem harmonização territorial ou preenchimento de lacunas."
                        )
                    else:
                        caveat = (
                            "Escopo desta revisão local: somente 2025, referência DTB 2025; "
                            + coverage
                            + ". Demais períodos/níveis pendentes, sem harmonização histórica."
                        )
                    indicator["caveats"].append(caveat)
                catalog = SemanticCatalog.model_validate(payload)
            restriction = reviewed.get(tid, {}).get("classification_levels", {})
            if restriction:
                plan = apply_classification_availability(
                    plan,
                    restriction,
                    {cl.id.removeprefix(f"t{tid}c"): cl.total for cl in catalog.classifications},
                )
            plan = bound_partitions(
                plan,
                max_table_values=args.max_table_values,
                max_url_chars=args.max_url_chars - 100 if args.max_url_chars else None,
            )
            eligible.append((tid, descriptor, plan, catalog, origins))
            queue[tid] = {
                "state": "planejado_basicas",
                "partitions": len(plan),
                "cells": sum(p.expected_rows for p in plan),
                "descriptor_sha256": checksum,
                "dimensions": len(descriptor["Classificacoes"]),
                "selection_sha256": fingerprint(
                    [[p.__dict__ for p in plan], catalog.model_dump(mode="json")]
                ),
            }
        except ValueError as exc:
            queue[tid] = {
                "state": "impedido_contrato_ou_orcamento",
                "reason": str(exc),
                "descriptor_sha256": checksum,
            }
    with (
        args.root / "docs/data_catalog/execucao-integral-sidra-2026-12-02/registro-tabelas.csv"
    ).open() as source:
        snapshot = {r["tabela"]: r for r in csv.DictReader(source)}
    for tid, row in snapshot.items():
        if tid in descriptors and descriptors[tid][1] != row["sha256_descritor"]:
            raise ValueError(f"Descritor {tid} não corresponde ao snapshot E0")
        queue.setdefault(
            tid,
            {"state": "impedido_metadados", "reason": "Descritor do snapshot ainda não localizado"},
        )
    for tid in ("10658", "10659"):
        queue[tid] = {
            "state": "indisponivel_fonte",
            "reason": "Descritor recusado em 02/12; evidências preservadas",
        }
    previous_file = args.out / "queue.json"
    if previous_file.exists():
        previous = json.loads(previous_file.read_text())
        for tid, state in previous.items():
            if (
                tid in queue
                and state.get("descriptor_sha256") == queue[tid].get("descriptor_sha256")
                and (
                    not args.execute
                    or state.get("selection_sha256") == queue[tid].get("selection_sha256")
                )
                and (
                    not {
                        "basic_variables",
                        "native_scope",
                        "period_units",
                        "category_calendar",
                        "hierarchy_by_code",
                    }.intersection(reviewed.get(tid, {}))
                    or (
                        state.get("basic_variables") == reviewed.get(tid, {}).get("basic_variables")
                        and state.get("native_scope") == reviewed.get(tid, {}).get("native_scope")
                        and state.get("period_units") == reviewed.get(tid, {}).get("period_units")
                    )
                )
                and (
                    "rows" in state
                    or state.get("state") in {"impedido_qualitativo", "impedido_execucao"}
                )
            ):
                queue[tid] = state.copy()
    # A fila anterior não pode devolver à captura uma tabela substituída (D-12a).
    for tid, successor in superseded.items():
        if tid in queue:
            queue[tid] = {
                **{k: v for k, v in queue[tid].items() if k == "descriptor_sha256"},
                "state": "impedido_qualitativo",
                "reason": f"Coberta pela sucessora {successor} (D-12a, ADR-0052): não capturar",
            }
    eligible = [e for e in eligible if e[0] not in superseded]
    save_json(args.out / "queue.json", queue)
    print(
        json.dumps({"tables": len(queue), "eligible": len(eligible), "execute": args.execute}),
        flush=True,
    )
    if not args.execute:
        return
    policy = HttpPolicy(
        min_interval_s=2, max_attempts=1, timeout_s=120, halt_on_status=(403, 405, 429)
    )
    # Um único cliente síncrono em toda a onda: nenhuma concorrência contra a fonte.
    reference_geography: set[str] | None = None
    with HttpClient(policy) as http:
        for tid, descriptor, planned_parts, planned_catalog, origins in eligible:
            plan, catalog = planned_parts, planned_catalog
            if args.tables and tid not in args.tables:
                continue
            basic_variables = reviewed.get(tid, {}).get("basic_variables")
            nominal_only = reviewed.get(tid, {}).get("nominal_only", False)
            tag = "-vars-" + fingerprint(basic_variables)[:8] if basic_variables is not None else ""
            folder = args.out / ("t" + tid + tag)
            if (folder / "semantic.json").exists():
                pinned = SemanticCatalog.model_validate_json((folder / "semantic.json").read_text())
                check_pinned_catalog(pinned, catalog)
                catalog = pinned
            try:
                saved_plan = folder / "plan.json"
                if saved_plan.exists():
                    stored = [
                        SidraPartition(**p)
                        for p in json.loads(saved_plan.read_text())["partitions"]
                    ]
                    if plan_coordinates(stored) != plan_coordinates(plan):
                        raise ValueError("Plano persistido perdeu, repetiu ou alterou coordenadas")
                    plan = stored
                else:
                    plan = group_compatible_periods(plan)
                candidate_file = folder / "candidate.json"
                if (
                    queue[tid].get("state") == "gold_isolada_reconciliada"
                    and candidate_file.exists()
                ):
                    candidate = json.loads(candidate_file.read_text())
                    if (
                        candidate["build_id"] != queue[tid].get("build_id")
                        or candidate["rows"] != queue[tid].get("rows")
                        or candidate["rows"] != sum(p.expected_rows for p in plan)
                    ):
                        raise ValueError("Candidata completa diverge do checkpoint/plano fixado")
                    required = {
                        "sidra_observation",
                        "indicator_observation",
                        *(f.id for f in catalog.facts),
                    }
                    if not required.issubset(candidate["versions"]):
                        raise ValueError("Candidata completa perdeu referências Silver/Gold")
                    reader = DeltaReader()
                    for reference in candidate["versions"].values():
                        reader.scan(reference["uri"], reference["delta_version"]).collect_schema()
                    print(
                        json.dumps(
                            {"table": tid, "checkpoint_reused": True, "rows": candidate["rows"]}
                        ),
                        flush=True,
                    )
                    continue
                if shutil.disk_usage(args.out).free < 20 * 1024**3:
                    raise StorageBudgetExceededError("Reserva de 20 GiB atingida; interromper onda")
                save_json(
                    folder / "plan.json",
                    {
                        "partitions": [p.__dict__ for p in plan],
                        "scope": (
                            "Básicas nativas contratadas; categorias, períodos e níveis declarados."
                        ),
                    },
                )
                captures = []
                start = time.monotonic()
                for part in plan:
                    dest = folder / "bronze" / part.key
                    entry = capture_partition(
                        part, dest, http, period_type=descriptor["TipoPeriodo"]
                    )
                    captures.append({**entry, "raw_path": str(caminho_corpo(dest))})
                native_scope = reviewed.get(tid, {}).get("native_scope", {})
                if native_scope and reference_geography is None:
                    reference = args.root / "data/logs/operacional-10457-20261202/lakehouse/gold"
                    reference_geography = set(
                        pl.read_delta(reference / "dim_geography", version=0)["geography_key"]
                    )
                result = materialize(
                    descriptor,
                    catalog,
                    captures,
                    folder,
                    reference_geography=reference_geography if native_scope else None,
                    measure=measure_split(
                        descriptor, reviewed.get(tid, {}).get("measure_classifications")
                    ),
                    categorical_values=reviewed.get(tid, {}).get("categorical_values", {}),
                    origin_contracts=origins,
                )
                result["http_partitions"] = len(captures)
                result["downloaded_bytes"] = sum(c["downloaded_bytes"] for c in captures)
                result["reused_partitions"] = sum(c["reused"] for c in captures)
                result["capture_s"] = time.monotonic() - start - result["transform_s"]
                restriction = reviewed.get(tid, {}).get("classification_levels", {})
                if restriction:
                    names = NATIVE_LEVEL_NAMES
                    result.update(
                        table_complete=False,
                        scope="Disponibilidades de classificações conforme nota oficial revisada",
                        classification_levels={
                            f"t{tid}c{cid}": [names[level] for level in levels]
                            for cid, levels in restriction.items()
                        },
                    )
                    save_json(folder / "candidate.json", result)
                if native_scope:
                    result.update(
                        table_complete=False,
                        native_scope=native_scope,
                        scope=(
                            "Níveis nativos nos períodos declarados; "
                            if native_scope.get("scope_kind") in {"brazil_native", "core_native"}
                            else "Somente 2025 e níveis declarados, referência DTB 2025; "
                        )
                        + ("demais recortes pendentes"),
                    )
                    save_json(folder / "candidate.json", result)
                period_units = reviewed.get(tid, {}).get("period_units")
                if period_units:
                    result.update(table_complete=False, period_units=period_units)
                    save_json(folder / "candidate.json", result)
                if basic_variables is not None:
                    result.update(
                        table_complete=False,
                        basic_variables=basic_variables,
                        scope_priority=1,
                        scope=(
                            "Variáveis nominais selecionadas; demais variáveis pendentes"
                            if nominal_only
                            else "Básicas numéricas selecionadas; demais variáveis pendentes"
                        ),
                    )
                    save_json(folder / "candidate.json", result)
                queue[tid].update(result)
            except Exception as exc:
                queue[tid].update(state="impedido_execucao", reason=f"{type(exc).__name__}: {exc}")
                if isinstance(exc, StorageBudgetExceededError) or (
                    isinstance(exc, HttpError) and exc.status in policy.halt_on_status
                ):
                    save_json(args.out / "queue.json", queue)
                    raise
            save_json(args.out / "queue.json", queue)
            print(
                json.dumps(
                    {k: v for k, v in queue[tid].items() if k != "versions"}, ensure_ascii=False
                ),
                flush=True,
            )


if __name__ == "__main__":
    main()
