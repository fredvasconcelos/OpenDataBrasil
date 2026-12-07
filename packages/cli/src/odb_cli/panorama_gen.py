"""Geração das configurações dos KPIs de Total do panorama (ADR-0010, onda de Totais).

A partir do panorama (``configs/catalog/panorama.toml``), da verificação na
fonte (``panorama_verificacao.json``) e do snapshot do acervo, gera três
fragmentos, sem tocar nos arquivos curados à mão:

* fontes: um dataset SIDRA por tabela (``configs/sources/<arquivo>``);
* catálogo semântico: um fato e um indicador por KPI
  (``configs/indicators/<escopo>/<arquivo>``);
* portal: um KPI por item, com o ``id`` do item (``configs/portal/<escopo>/<arquivo>``).

Só entram KPIs cujo valor publicado é o próprio Total da tabela: período
anual, toda classificação numa categoria única com nome (o Total ou a
categoria-padrão da tabela), nível Brasil, Região, UF ou Município, e uma
variável com unidade única. As classificações viram ``fixed_categories``: a
Gold confere a categoria e retira a dimensão. Nenhum código é inventado: tudo
vem da verificação na fonte.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from odb_semantics import Panorama, PanoramaKpi, PanoramaSubtheme, PanoramaTheme

GENERATED_HEADER = (
    "# Gerado por `odb panorama gerar` a partir de configs/catalog/panorama.toml e\n"
    "# configs/catalog/panorama_verificacao.json (ADR-0010). Não editar à mão:\n"
    "# ajuste o panorama e gere de novo.\n"
)
SUPPORTED_LEVELS = ("n1", "n2", "n3", "n6")
LEVEL_LABELS = {"n1": "Brasil", "n2": "Grande Região", "n3": "UF", "n6": "Município"}
# Linhas por nível numa requisição (a API devolve a lista de territórios do nível).
MAX_ROWS_PER_LEVEL = {"n1": 1, "n2": 5, "n3": 27, "n6": 5600}
# Variáveis que não são o KPI: precisão da estimativa e distribuições (100% no Total).
NOT_KPI = re.compile(
    r"^Coeficiente de variação|intervalo de confiança|percentual do total geral|"
    r"^Distribuição percentual|^Distribuição d",
    re.IGNORECASE,
)
OLD_SERIES_YEAR = 2015
# Tipo de período (rótulo da dimensão na API) → tipo do conector e períodos por ano.
PERIOD_TYPES = {"Ano": ("ano", 1), "Mês": ("mes", 12), "Trimestre": ("trimestre", 4)}
# Acima disso, o nível municipal da tabela é o país inteiro (a API devolve todos os
# municípios); abaixo, é um recorte (por exemplo, só as capitais) e vale a contagem.
FULL_MUNICIPAL = 1000
SIDRA_VALUE_LIMIT = 50_000
# Notas oficiais copiadas para o indicador; o restante fica na tabela oficial.
MAX_NOTES = 8
_TAG = re.compile(r"<[^>]+>")
# Quebras do HTML dos descritores: <br> e fim de bloco (</div>, </p>, </li>).
_BREAK = re.compile(r"<br\s*/?>|</(?:div|p|li)\s*>", re.IGNORECASE)
SOURCE_ID = "ibge-sidra"
LICENSE_ID = "ibge-reuso-com-citacao"


@dataclass
class Generated:
    """Fragmentos gerados e os KPIs deixados de fora, com o motivo."""

    datasets: list[dict[str, Any]] = field(default_factory=list)
    facts: list[dict[str, Any]] = field(default_factory=list)
    indicators: list[dict[str, Any]] = field(default_factory=list)
    portal: list[tuple[PanoramaTheme, PanoramaSubtheme, PanoramaKpi]] = field(default_factory=list)
    skipped: list[tuple[str, str, str]] = field(default_factory=list)  # (kpi, tabela, motivo)
    # Onda Total + %: classificações declaradas, dimensão de cada KPI e KPIs só com o Total.
    classifications: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Partições novas em classificações curadas: cid → {pid: partição}.
    extensions: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    dimensions: dict[str, dict[str, Any]] = field(default_factory=dict)
    map_share: dict[str, str] = field(default_factory=dict)  # KPI → categoria do mapa (%)
    crossed: dict[str, list[list[str]]] = field(default_factory=dict)  # KPI → grupos (C1)
    crossed_levels: dict[str, list[str]] = field(default_factory=dict)  # KPI → níveis SIDRA
    total_only: list[tuple[str, str, str]] = field(default_factory=list)
    # Detalhes marginais (ADR-0016): KPI → dimensões além da principal, e as
    # classificações que ficaram no Total, com o motivo (para o relatório).
    extra_dimensions: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    extra_skipped: list[tuple[str, str, str]] = field(default_factory=list)
    # Ordem de aninhamento das configurações curadas do portal (vem antes da gerada).
    curated_order: list[str] = field(default_factory=list)
    # Tabelas-irmãs (ADR-0018): KPI → tabelas que entraram; e as recusadas, com o motivo.
    complements: dict[str, list[str]] = field(default_factory=dict)
    complement_skipped: list[tuple[str, str, str]] = field(default_factory=list)


def pick_variable(kpi: PanoramaKpi, info: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Variável do KPI: a fixada em ``variavel`` ou a primeira que é o próprio KPI."""
    variables: list[dict[str, Any]] = info.get("variables") or []
    if kpi.variavel is not None:
        chosen = next((v for v in variables if v["id"] == kpi.variavel), None)
        if chosen is None:
            return None, f"variável {kpi.variavel} não existe na tabela verificada"
    else:
        chosen = next((v for v in variables if not NOT_KPI.search(v["name"])), None)
        if chosen is None:
            return None, "nenhuma variável além de coeficientes e distribuições"
    units = chosen.get("units") or []
    if kpi.unidade:
        # Unidade escolhida no panorama (a da categoria de referência).
        # Sem unidade única no Total ("vide categorias", tabela 74): vale a do panorama, e a
        # Gold confere a unidade publicada de cada linha.
        if units and kpi.unidade not in units:
            return None, f"variável {chosen['id']}: unidade {kpi.unidade} não publicada ({units})"
        chosen = {**chosen, "units": [kpi.unidade]}
        units = [kpi.unidade]
    if len(units) != 1:
        found = ", ".join(units) or "sem unidade no Total"
        return None, f"variável {chosen['id']}: unidade não é única ({found})"
    return chosen, ""


def _reason(kpi: PanoramaKpi, info: Mapping[str, Any] | None, *, has_detail: bool = False) -> str:
    """Motivo para deixar o KPI de fora ('' se entra; com categorias, decidido depois)."""
    del has_detail  # o KPI que depende de categoria é decidido após o plano de detalhe
    if info is None or info.get("status") != "ok":
        return f"tabela não verificada na fonte ({(info or {}).get('error', 'sem verificação')})"
    if info.get("period_label") not in PERIOD_TYPES:
        return f"períodos por {info.get('period_label')}: tipo ainda não suportado na Gold"
    if info.get("base_level") not in SUPPORTED_LEVELS:
        return f"dados no nível {info.get('base_level')}: a Gold ainda não tem esse nível"
    return ""


def _level_counts(
    info: Mapping[str, Any], descriptor: Mapping[str, Any] | None, *, from_descriptor: bool = False
) -> dict[str, int]:
    """Territórios por nível: os da verificação; sem eles (Total ".."), os do descritor.

    ``from_descriptor``: sempre os do descritor (variável com unidade por categoria, como a
    74: a verificação pelo Total não responde fora do Brasil).
    """
    counts = {lv: int(n) for lv, n in (info.get("levels") or {}).items() if n}
    # Verificação só com o Brasil (o Total da primeira variável muda de unidade, como na
    # 74 e na 3940): valem os níveis do descritor.
    only_brazil = set(counts) == {"n1"}
    if counts and not from_descriptor and not only_brazil:
        return counts
    return {
        f"n{lvl['Id']}": int(lvl.get("QuantidadeUnidadesAtivas") or 0)
        for lvl in (descriptor or {}).get("NiveisTerritoriais") or []
        if lvl.get("QuantidadeUnidadesAtivas")
    }


def _levels(info: Mapping[str, Any]) -> list[str]:
    levels = info.get("levels") or {}
    return [lv for lv in SUPPORTED_LEVELS if levels.get(lv)]


def _rows_per_period(info: Mapping[str, Any], levels: list[str]) -> int:
    counts = info.get("levels") or {}
    rows = 0
    for lv in levels:
        found = int(counts.get(lv) or 0)
        if lv == "n6" and found < FULL_MUNICIPAL:
            rows += found + max(5, found // 5)  # recorte municipal, com folga
        else:
            rows += MAX_ROWS_PER_LEVEL[lv]
    return rows


def _periodicity(periods: list[str]) -> str:
    years = [int(p) for p in periods if p.isdigit()]
    if len(years) > 1 and all(b - a == 1 for a, b in pairwise(years)):
        return "anual"
    return "anos de referência da pesquisa" if len(years) > 1 else "período único"


def html_lines(raw: str | None) -> list[str]:
    """Texto HTML do descritor do SIDRA (``Nota``, ``Fonte``) em linhas de texto puro.

    Quebra em ``<br>`` e no fim de bloco, tira as marcas de linha (``<b>``, ``<sub>``, ``<a>``)
    sem pôr espaço e decodifica as entidades
    (``&ccedil;`` → ``ç``), para nada de HTML chegar ao catálogo, à API ou ao portal.
    """
    lines = [
        html.unescape(_TAG.sub("", part)).replace("\xa0", " ") for part in _BREAK.split(raw or "")
    ]
    return [" ".join(line.split()) for line in lines if line.strip()]


def official_notes(descriptor: Mapping[str, Any] | None) -> list[str]:
    """Notas do descritor (HTML) em linhas de texto."""
    return html_lines((descriptor or {}).get("Nota"))


def multi_source_note(
    base: str,
    descriptor: Mapping[str, Any] | None,
    members: Mapping[str, Mapping[str, Any]],
) -> str:
    """Nota de fontes distintas (ADR-0022), quando a série junta pesquisas diferentes."""
    surveys: dict[str, list[str]] = {}
    for table, desc in {base: descriptor or {}, **members}.items():
        name = str(desc.get("Pesquisa") or "").strip()
        if name:
            surveys.setdefault(name, []).append(table)
    if len(surveys) < 2:  # noqa: PLR2004 - uma pesquisa só: nada a avisar
        return ""
    parts = "; ".join(f"{name} (tabela {', '.join(t)})" for name, t in surveys.items())
    return (
        f"Fontes distintas (ADR-0022): esta série combina {parts}. Ela foi construída para "
        "permitir uma leitura contínua, com a mesma variável e as categorias harmonizadas; "
        "os métodos das pesquisas diferem, e a passagem de uma fonte para outra pode "
        "mudar o nível da série sem mudança real."
    )


def official_source(descriptor: Mapping[str, Any] | None) -> str:
    """Campo ``Fonte`` do descritor em texto puro, sem ponto final (a descrição põe o seu)."""
    return " ".join(html_lines((descriptor or {}).get("Fonte"))).rstrip(" .")


def _caveats(
    kpi: PanoramaKpi,
    info: Mapping[str, Any],
    levels: list[str],
    descriptor: Mapping[str, Any] | None,
) -> list[str]:
    out = []
    if "n1" not in levels:
        shown = ", ".join(LEVEL_LABELS[lv] for lv in levels)
        out.append(
            f"A fonte não publica esta tabela para o Brasil: os dados vêm por {shown}, "
            "como publicados (tabela SIDRA "
            f"{kpi.tabela})."
        )
    last = (info.get("periods") or [""])[-1][:4]
    if last.isdigit() and int(last) < OLD_SERIES_YEAR:
        out.append(f"Série encerrada na fonte em {last}: é a série publicada, sem atualização.")
    if kpi.nota:
        out.append(kpi.nota)
    notes = official_notes(descriptor)
    out += [f"Nota da tabela {kpi.tabela}: {n}" for n in notes[:MAX_NOTES]]
    if len(notes) > MAX_NOTES:
        out.append(f"Mais {len(notes) - MAX_NOTES} notas na tabela oficial (SIDRA {kpi.tabela}).")
    return out


def _additivity(descriptor: Mapping[str, Any] | None, variable: str) -> str:
    """Aditiva só quando o descritor oficial permite somar entre territórios."""
    for var in (descriptor or {}).get("Variaveis") or []:
        if str(var.get("Id")) == variable:
            return "additive" if var.get("PermiteSomaUnidadesTerritoriais") else "non_additive"
    return "non_additive"


DETAIL_LEVELS = ("n1", "n2", "n3")
DETAIL_LIMIT = 45_000  # margem sob o limite de 50.000 valores por requisição
# Categorias no nível municipal só em tabelas com poucos períodos (os Censos):
# cada consulta municipal com categorias leva de 60 a 120 s na fonte.
MAX_MUNICIPAL_DETAIL_UNITS = 3
# Município liberado em todas as séries (ponto 7 do relatório de 2026-11-12): acima do
# limite, as categorias vão em lotes de requisição (``category_chunk``). Só fica até UF
# quando uma categoria sozinha passa do limite (séries mensais no município).
ALL_MUNICIPAL = True


@dataclass
class CuratedClassification:
    """Classificação já declarada no catálogo curado."""

    total: str
    declared: frozenset[str]
    partitions: dict[str, tuple[str, frozenset[str]]]  # id → (pai, categorias)


@dataclass
class Detail:
    """Plano de detalhe de um KPI: a classificação principal com as categorias."""

    cid: str  # "c782"
    name: str
    total: str
    categories: list[str]  # todas, com o Total primeiro
    edges: dict[str, list[str]]  # pai → filhos, na ordem do descritor
    summable: bool
    partition: str = ""  # partição mostrada no portal (filhos do Total)
    levels: tuple[str, ...] = ()  # níveis com detalhe (vazio: todos)
    # Classificação própria da tabela (ADR-0014), quando os códigos conflitam com os de
    # outra tabela: ``cid`` vira ``c2t2609`` e ``source_cid`` continua ``c2`` na fonte.
    source_cid: str = ""
    # Total derivado (``total_somado``): soma das categorias, sem Total na fonte.
    derived_total: bool = False

    def __post_init__(self) -> None:
        """Na fonte, o código é o da classificação SIDRA."""
        self.source_cid = self.source_cid or self.cid


def _tree(categories: list[Mapping[str, Any]]) -> dict[str, list[str]]:
    """Pai → filhos pela indentação oficial (``NivelIdentacao``)."""
    edges: dict[str, list[str]] = {}
    stack: list[tuple[int, str]] = []
    for cat in categories:
        level, cat_id = int(cat.get("NivelIdentacao") or 0), str(cat["Id"])
        while stack and stack[-1][0] >= level:
            stack.pop()
        if stack:
            edges.setdefault(stack[-1][1], []).append(cat_id)
        stack.append((level, cat_id))
    return edges


def plan_detail(
    kpi: PanoramaKpi,
    info: Mapping[str, Any],
    descriptor: Mapping[str, Any] | None,
) -> tuple[Detail | None, str]:
    """Classificação principal com Total, ou o motivo para ficar só com o Total."""
    classes: list[Mapping[str, Any]] = (descriptor or {}).get("Classificacoes") or []
    if not classes:
        return None, "tabela sem classificações"
    if kpi.dimensao:
        main = next((c for c in classes if f"c{c['Id']}" == kpi.dimensao), None)
        if main is None:
            return None, f"dimensão {kpi.dimensao} não existe na tabela"
    else:
        subject = [c for c in classes if c.get("Nome") not in COMMON_FILTERS]
        main = (subject or classes)[0]
    reference = kpi.referencia.get(f"c{main['Id']}")
    if kpi.total_somado:
        return _derived_detail(main, kpi.categorias)
    return _detail_of(main, info, reference)


DERIVED_TOTAL = "soma"
DERIVED_TOTAL_NAME = "Total (soma das categorias)"


def _derived_detail(main: Mapping[str, Any], wanted: list[str]) -> tuple[Detail | None, str]:
    """Detalhe com Total derivado: a soma das categorias pedidas (ou das de 1º nível)."""
    cats: list[Mapping[str, Any]] = main.get("Categorias") or []
    ids = [str(c["Id"]) for c in cats]
    level0 = min((int(c.get("NivelIdentacao") or 0) for c in cats), default=0)
    top = [str(c["Id"]) for c in cats if int(c.get("NivelIdentacao") or 0) == level0]
    chosen = list(wanted) or [c for c in top if c != "0"]
    unknown = [c for c in chosen if c not in ids]
    if unknown or len(chosen) < 2:  # noqa: PLR2004 - uma soma precisa de duas partes
        return None, f"c{main['Id']}: categorias do Total derivado inválidas {unknown or chosen}"
    return (
        Detail(
            cid=f"c{main['Id']}",
            name=str(main["Nome"]),
            total=DERIVED_TOTAL,
            categories=[DERIVED_TOTAL, *chosen],
            edges={DERIVED_TOTAL: chosen},
            summable=True,
            derived_total=True,
        ),
        "",
    )


def _detail_of(
    main: Mapping[str, Any], info: Mapping[str, Any], reference: str | None = None
) -> tuple[Detail | None, str]:
    """Plano de detalhe de uma classificação do descritor, ou o motivo para não detalhar."""
    cats: list[Mapping[str, Any]] = main.get("Categorias") or []
    level0 = min((int(c.get("NivelIdentacao") or 0) for c in cats), default=0)
    top = [c for c in cats if int(c.get("NivelIdentacao") or 0) == level0]
    named_total = [c for c in top if c.get("Nome") == "Total"]
    edges = _tree(cats)
    if named_total:
        total = str(named_total[0]["Id"])
        siblings = [str(c["Id"]) for c in top if str(c["Id"]) != total]
        if siblings and not edges.get(total):
            edges[total] = siblings  # Total no mesmo nível das categorias (lista plana)
    elif len(top) == 1:
        total = str(top[0]["Id"])  # agregado único da tabela (ex.: "15 anos ou mais")
    else:
        cname = f"c{main['Id']} {main['Nome']}"
        if reference is not None:
            return None, f"{cname} sem Total: valor de referência {reference}"
        return None, f"{cname} sem categoria Total (requer categoria de referência)"
    observed = {c["label"]: c["categories"][0]["id"] for c in info.get("classifications") or []}
    if observed.get(str(main["Nome"])) not in (total, None, "0"):
        return None, f"c{main['Id']}: Total do descritor ({total}) difere do observado"
    if not edges.get(total):
        return None, f"c{main['Id']} sem categorias abaixo do Total"
    return (
        Detail(
            cid=f"c{main['Id']}",
            name=str(main["Nome"]),
            total=total,
            categories=[str(c["Id"]) for c in cats],
            edges=edges,
            summable=bool(main.get("CategoriasPodemSerSomadas")),
        ),
        "",
    )


MUNICIPAL_SIZE = "Classe de tamanho da população"
# Agregação no tempo declarada no panorama (ADR-0017) → catálogo semântico e nota.
TIME_AGGREGATION = {"soma": "sum", "media": "mean", "ultimo": "last", "composicao": "compound"}
RATE_MEAN_NOTE = (
    "Taxa: a média das taxas dos períodos é uma aproximação, não a taxa oficial do período "
    "maior. A oficial divide os totais do período inteiro (por exemplo, desocupados ÷ força "
    "de trabalho no ano) e usa os pesos da pesquisa; as duas podem diferir em décimos."
)
ROUNDING_NOTE = (
    "Valores como a fonte publica, já arredondados: a soma das categorias pode diferir do "
    "Total em poucas unidades. A plataforma não ajusta os valores."
)


# Notas da tabela que restringem uma classificação a alguns níveis (ponto 11 do
# relatório de 2026-11-12): 'A classificação "Situação do domicílio" está disponível
# apenas para os níveis territoriais Brasil e Grande Região.'
_ONLY_AT = re.compile(
    r"classifica[çc][ãa]o\s+\"?(?P<name>[^\".]+?)\"?\s+est[áa]\s+dispon[ií]ve(?:l|is)\s+"
    r"apenas\s+para\s+(?:o|os)\s+n[íi]ve(?:l|is)\s+territoria(?:l|is)\s+(?P<levels>[^.]+)\.",
    re.IGNORECASE,
)
_LEVEL_NAMES = {
    "brasil": "n1",
    "grande região": "n2",
    "grandes regiões": "n2",
    "unidade da federação": "n3",
    "unidades da federação": "n3",
    "município": "n6",
    "municípios": "n6",
}


def level_limits(descriptor: Mapping[str, Any] | None) -> dict[str, tuple[str, ...]]:
    """Classificação → níveis em que a fonte a publica, segundo as notas da tabela."""
    text = " ".join(html_lines((descriptor or {}).get("Nota")))
    out: dict[str, tuple[str, ...]] = {}
    for m in _ONLY_AT.finditer(text):
        parts = re.split(r",\s*|\s+e\s+", m["levels"].strip())
        codes = [_LEVEL_NAMES.get(p.strip().lower()) for p in parts]
        if codes and all(codes):
            out[m["name"].strip()] = tuple(c for c in codes if c)
    return out


@dataclass
class Extras:
    """Detalhes marginais de um KPI: as classificações além da principal (ADR-0016)."""

    details: list[Detail] = field(default_factory=list)
    levels: tuple[str, ...] = ()  # níveis das requisições extras (vazio: todos)
    rows: int = 0  # maior número de valores numa requisição extra
    chunk: int | None = None  # categorias por requisição municipal (None: sem divisão)
    # Níveis próprios de cada detalhe, quando a nota da tabela restringe a
    # classificação (vazio: vale ``levels``).
    per_set: list[tuple[str, ...]] = field(default_factory=list)


def plan_extras(  # noqa: PLR0912, PLR0917 - regras de volume e de nota da tabela, por KPI
    gen: Generated,
    kpi: PanoramaKpi,
    info: Mapping[str, Any],
    descriptor: Mapping[str, Any] | None,
    fixed: Mapping[str, str],
    levels: list[str],
    per_year: int,
    curated: Mapping[str, CuratedClassification],
) -> Extras:
    """Classificações fixas no Total que podem vir como detalhe marginal.

    Cada uma vem numa requisição própria, com as demais no Total, sem os cruzamentos
    (que multiplicariam as consultas). Entram as que têm Total no descritor, cabem no
    limite de valores por requisição e não conflitam com a hierarquia declarada. Os
    municípios só entram com poucos períodos, como na dimensão principal.
    """
    by_name = {str(c["Nome"]): c for c in (descriptor or {}).get("Classificacoes") or []}
    units = len(
        {p[:4] for p in info.get("periods") or []} if per_year > 1 else info.get("periods") or []
    )
    municipal = "n6" in levels and (ALL_MUNICIPAL or units <= MAX_MUNICIPAL_DETAIL_UNITS)
    out = Extras()
    planned: list[tuple[Detail, int]] = []
    for label, category in fixed.items():
        cls = by_name.get(label)
        if cls is None or f"c{cls['Id']}" in kpi.referencia:
            continue
        detail, why = _detail_of(cls, info)
        if detail is None:
            gen.extra_skipped.append((kpi.id, f"c{cls['Id']}", why))
            continue
        if detail.total != category:
            gen.extra_skipped.append(
                (kpi.id, detail.cid, f"categoria fixa {category} não é o Total {detail.total}")
            )
            continue
        planned.append((detail, len(detail.categories) - 1))
    if not planned:
        return out
    widest = max(n for _, n in planned)
    # Cada município está numa só classe de tamanho: o detalhe municipal não informa nada.
    by_size = all(d.name.startswith(MUNICIPAL_SIZE) for d, _ in planned)
    lvls = levels if municipal and not by_size else [lv for lv in levels if lv in DETAIL_LEVELS]
    per_category = _rows_per_period(info, lvls) * per_year if lvls else 0
    if lvls and per_category * widest > DETAIL_LIMIT:
        if "n6" in lvls and 0 < per_category <= DETAIL_LIMIT:
            out.chunk = DETAIL_LIMIT // per_category  # município em lotes de categorias
        else:
            lvls = [lv for lv in lvls if lv in DETAIL_LEVELS]
    if not lvls:
        gen.extra_skipped += [(kpi.id, d.cid, "sem nível Brasil, Região ou UF") for d, _ in planned]
        return out
    limits = level_limits(descriptor)
    for detail, n in planned:
        # Na 8530, o porte e o plano de contingência são detalhes independentes:
        # restringir o porte não pode retirar os municípios do outro recorte.
        own_levels = [
            lv
            for lv in lvls
            if (not detail.name.startswith(MUNICIPAL_SIZE) or lv in DETAIL_LEVELS)
            and lv in limits.get(detail.name, lvls)
        ]
        if not own_levels:
            gen.extra_skipped.append((kpi.id, detail.cid, "níveis disponíveis do detalhe"))
            continue
        own = () if own_levels == lvls else tuple(own_levels)
        size = min(n, out.chunk) if out.chunk and not own else n
        rows = _rows_per_period(info, list(own or lvls)) * size * per_year
        if rows > DETAIL_LIMIT:
            gen.extra_skipped.append((kpi.id, detail.cid, f"{rows} valores por requisição"))
            continue
        conflict = register_detail(gen, detail, kpi.tabela, curated)
        if conflict:
            gen.extra_skipped.append((kpi.id, detail.cid, conflict))
            continue
        out.details.append(detail)
        out.per_set.append(own)
        out.rows = max(out.rows, rows)
    out.levels = () if lvls == levels else tuple(lvls)
    return out


@dataclass
class Complement:
    """Tabela-irmã de um KPI: a mesma variável com uma classificação a mais (ADR-0018)."""

    table: str
    detail: Detail
    levels: list[str]
    params: dict[str, Any]
    common: dict[str, str]  # classificações em comum com a base → Total pedido
    rows: int
    names: dict[str, str] = field(default_factory=dict)  # cNNN → nome, das comuns
    chunk: int | None = None  # categorias por requisição municipal


def _total_of(cls: Mapping[str, Any]) -> str | None:
    """Total da classificação no descritor: "Total" no topo ou o agregado único."""
    cats: list[Mapping[str, Any]] = cls.get("Categorias") or []
    level0 = min((int(c.get("NivelIdentacao") or 0) for c in cats), default=0)
    top = [c for c in cats if int(c.get("NivelIdentacao") or 0) == level0]
    named = [c for c in top if c.get("Nome") == "Total"]
    if named:
        return str(named[0]["Id"])
    return str(top[0]["Id"]) if len(top) == 1 else None


def _complement(  # noqa: PLR0911, PLR0917 - um retorno por motivo de recusa
    table: str,
    sd: Mapping[str, Any],
    base_names: set[str],
    base_periods: set[str],
    variable: Mapping[str, Any],
    info: Mapping[str, Any],
    per_year: int,
) -> tuple[Complement | None, str]:
    """Plano de uma tabela-irmã, ou o motivo da recusa."""
    unit = variable["units"][0]
    var = next((v for v in sd.get("Variaveis") or [] if str(v["Id"]) == variable["id"]), None)
    # A unidade publicada tem de ser a mesma (a Gold confere): "%" e "Proporção (%)"
    # são grafias diferentes e ficam separadas.
    if var is None or var.get("UnidadeMedida") != unit:
        why = "variável ausente" if var is None else f"unidade {var.get('UnidadeMedida')}"
        return None, f"{why} (base: {unit})"
    periods = base_periods & {str(p["Codigo"]) for p in sd.get("Periodos") or []}
    if not periods:
        return None, "nenhum período em comum com a base"
    classes: list[Mapping[str, Any]] = sd.get("Classificacoes") or []
    new = [c for c in classes if str(c["Nome"]) not in base_names]
    if len(new) != 1:
        return None, f"classificações novas: {[str(c['Nome']) for c in new]}"
    common = {f"c{c['Id']}": _total_of(c) for c in classes if c is not new[0]}
    if any(total is None for total in common.values()):
        return None, "classificação comum sem Total"
    detail, why = _detail_of(new[0], {})
    if detail is None:
        return None, why
    available = {f"n{n['Id']}" for n in sd.get("NiveisTerritoriais") or []}
    lvls = [lv for lv in _levels(info) if lv in available]
    per_category = _rows_per_period(info, lvls) * per_year
    if "n6" in lvls and (per_category > DETAIL_LIMIT or not ALL_MUNICIPAL):
        lvls = [lv for lv in lvls if lv in DETAIL_LEVELS]
        per_category = _rows_per_period(info, lvls) * per_year
    n = len(detail.categories) - 1
    chunk = (
        DETAIL_LIMIT // per_category if per_category and per_category * n > DETAIL_LIMIT else None
    )
    rows = per_category * (min(n, chunk) if chunk else n)
    if not lvls or rows > DETAIL_LIMIT or (chunk is not None and chunk < 1):
        return None, f"{rows} valores por requisição"
    cats = ",".join(c for c in detail.categories if c != detail.total)
    totals = {cid: str(total) for cid, total in common.items()}
    return (
        Complement(
            table=table,
            detail=detail,
            levels=lvls,
            params={**totals, detail.source_cid: cats},
            chunk=chunk,
            common=totals,
            rows=rows,
            names={f"c{c['Id']}": str(c["Nome"]) for c in classes},
        ),
        "",
    )


def plan_complements(  # noqa: PLR0917 - contexto da geração de um KPI
    gen: Generated,
    kpi: PanoramaKpi,
    descriptor: Mapping[str, Any] | None,
    descriptors: Mapping[str, Mapping[str, Any]],
    variable: Mapping[str, Any],
    info: Mapping[str, Any],
    per_year: int,
    curated: Mapping[str, CuratedClassification],
) -> list[Complement]:
    """Tabelas-irmãs que trazem uma classificação a mais para o mesmo KPI.

    O acervo publica a mesma variável em tabelas irmãs, uma por recorte (cor ou raça,
    idade, instrução, rendimento). Cada irmã entra como membro da série do KPI e pede só
    as categorias da classificação nova, com as comuns no Total (que já vem da base).
    Entra a irmã com a mesma variável e unidade, períodos em comum com a base e
    exatamente uma classificação nova com Total.
    """
    base_names = {str(c["Nome"]) for c in (descriptor or {}).get("Classificacoes") or []}
    base_periods = {str(p["Codigo"]) for p in (descriptor or {}).get("Periodos") or []}
    out: list[Complement] = []
    for table in kpi.complementos:
        sd = descriptors.get(table)
        if sd is None:
            gen.complement_skipped.append((kpi.id, table, "sem descritor gravado"))
            continue
        comp, why = _complement(table, sd, base_names, base_periods, variable, info, per_year)
        if comp is None:
            gen.complement_skipped.append((kpi.id, table, why))
            continue
        conflict = register_detail(gen, comp.detail, table, curated, own_first=True)
        if conflict:
            gen.complement_skipped.append((kpi.id, table, conflict))
            continue
        out.append(comp)
    return out


# Nível SIDRA → nível do portal (os do panorama).
PORTAL_LEVEL_IDS = {"n1": "brasil", "n2": "regiao", "n3": "uf", "n6": "municipio"}
CROSS_LEVELS = ("n1", "n2", "n3")
CROSS_LEVEL_IDS = {"n1": "brasil", "n2": "regiao", "n3": "uf"}


def plan_crosses(  # noqa: PLR0917 - contexto da geração de um KPI
    kpi: PanoramaKpi,
    info: Mapping[str, Any],
    detail: Detail,
    extras: Sequence[Detail],
    per_year: int,
    available: Mapping[str, Sequence[str]] | None = None,
) -> tuple[list[dict[str, str]], list[str], str]:
    """Conjuntos de cruzamento completo até UF (C1), os níveis e o motivo da recusa.

    Cada grupo pede o produto das categorias (sem os Totais, que já vêm na requisição
    principal e nos marginais). A classificação principal fora do grupo fica no Total.
    Níveis: Brasil, Grandes Regiões e UFs, só os que todos os detalhes do grupo têm
    (``available``: cNNN da fonte → níveis; ex.: situação do domicílio da PNS só no
    Brasil, pela nota da tabela).
    """
    by_cid = {d.source_cid or d.cid: d for d in (detail, *extras)}
    out: list[dict[str, str]] = []
    lvls = [lv for lv in CROSS_LEVELS if lv in _levels(info)]
    for group in kpi.cruzar:
        for cid in group:
            if available and cid in available:
                lvls = [lv for lv in lvls if lv in available[cid]]
        missing = [c for c in group if c not in by_cid]
        if missing:
            return [], [], f"cruzamento {list(group)}: {missing} não são detalhes do KPI"
        cross: dict[str, str] = {}
        main = detail.source_cid or detail.cid
        if main not in group:
            cross[main] = detail.total
        for cid in group:
            d = by_cid[cid]
            cross[cid] = ",".join(c for c in d.categories if c != d.total)
        out.append(cross)
    if out and not lvls:
        return [], [], f"cruzamento {list(kpi.cruzar)}: nenhum nível com todos os detalhes"
    crossed_cids = {c for g in kpi.cruzar for c in g}
    for item in out:
        size = 1
        for cid, listed in item.items():
            if cid in crossed_cids:
                size *= len(listed.split(","))
        rows = _rows_per_period(info, lvls) * size * per_year
        if rows > DETAIL_LIMIT:
            return [], [], f"cruzamento {list(kpi.cruzar)}: {rows} valores por requisição"
    return out, lvls, ""


# Edições ficam até UF por padrão (ADR-0021). O mantenedor aprovou a 9841 municipal
# em 2026-11-16; outras edições exigem seleção explícita e comprovação próprias.
EDITION_LEVELS = ("n1", "n2", "n3")


@dataclass
class Edition:
    """Outra edição da tabela-base: mesma variável, outros períodos (ADR-0021)."""

    table: str
    periods: list[str]
    levels: list[str]
    params: dict[str, str]  # cNNN da fonte → categorias pedidas (o Total primeiro)
    rows: int
    rule: dict[str, Any]  # regra da tabela no fato em série (table_rules)
    dropped: list[str] = field(default_factory=list)  # categorias só desta edição
    request_params: dict[str, Any] = field(default_factory=dict)


def plan_editions(  # noqa: PLR0912, PLR0915, PLR0917 - um caso por motivo de recusa
    gen: Generated,
    kpi: PanoramaKpi,
    descriptor: Mapping[str, Any] | None,
    descriptors: Mapping[str, Mapping[str, Any]],
    variable: Mapping[str, Any],
    info: Mapping[str, Any],
    levels: Sequence[str],
    details: Sequence[Detail],
) -> list[Edition]:
    """Tabelas de outras edições com a mesma variável, para os períodos que a base não tem.

    Cada edição pede só os anos que nem a base nem as edições anteriores da lista têm.
    As classificações em comum com o fato vêm com o Total e as categorias que o fato já
    tem (as próprias da edição ficam de fora e vão para a nota); as demais da edição
    ficam fixas no Total; as do fato que a edição não tem entram no Total delas.
    """
    taken = {str(p["Codigo"]) for p in (descriptor or {}).get("Periodos") or []}
    by_cid = {d.source_cid or d.cid: d for d in details}
    unit = variable["units"][0]
    out: list[Edition] = []
    for table in kpi.edicoes:
        sd = descriptors.get(table)
        if sd is None:
            gen.complement_skipped.append((kpi.id, table, "sem descritor gravado"))
            continue
        var = next((v for v in sd.get("Variaveis") or [] if str(v["Id"]) == variable["id"]), None)
        if var is None or var.get("UnidadeMedida") != unit:
            why = "variável ausente" if var is None else f"unidade {var.get('UnidadeMedida')}"
            gen.complement_skipped.append((kpi.id, table, f"{why} (base: {unit})"))
            continue
        periods = sorted({str(p["Codigo"]) for p in sd.get("Periodos") or []} - taken)
        if not periods:
            gen.complement_skipped.append((kpi.id, table, "nenhum período novo"))
            continue
        available = {f"n{n['Id']}" for n in sd.get("NiveisTerritoriais") or []}
        allowed = (*EDITION_LEVELS, "n6") if table in kpi.edicoes_municipais else EDITION_LEVELS
        lvls = [lv for lv in levels if lv in available and lv in allowed]
        if not lvls:
            gen.complement_skipped.append((kpi.id, table, "sem níveis em comum até UF"))
            continue
        params: dict[str, str] = {}
        fixed: dict[str, str] = {}
        rename: dict[str, str] = {}
        recode: dict[str, dict[str, str]] = {}
        dropped: list[str] = []
        present: set[str] = set()
        size = 1
        refused = ""
        for cls in sd.get("Classificacoes") or []:
            cid, name = f"c{cls['Id']}", str(cls["Nome"])
            total = _total_of(cls)
            if total is None:
                refused = f"{name}: sem Total"
                break
            detail = by_cid.get(cid)
            if detail is None:
                params[cid], fixed[name] = total, total
                continue
            names = {str(c["Id"]): str(c["Nome"]) for c in cls.get("Categorias") or []}
            cats = [c for c in detail.categories if c in names and c != detail.total]
            dropped += [n for c, n in names.items() if c != total and c not in detail.categories]
            params[cid] = ",".join([total, *cats])
            size *= len(cats) + 1
            present.add(detail.cid)
            if name != detail.name:
                rename[name] = detail.name
            if total != detail.total:
                recode[detail.name] = {total: detail.total}
        if refused:
            gen.complement_skipped.append((kpi.id, table, refused))
            continue
        rows = _rows_per_period(info, lvls) * size
        request_params: dict[str, Any] = {}
        if rows > DETAIL_LIMIT and "n6" in lvls:
            # Preserva as idades já ingeridas até UF; em 2010, o primeiro bloco
            # municipal aprovado é Total/sexo. Não agrega taxas para criar faixas.
            cid = max(params, key=lambda key: len(params[key].split(",")))
            count = len(params[cid].split(","))
            if count > 1:
                total = params[cid].split(",")[0]
                detail_levels = [lv for lv in lvls if lv != "n6"]
                rows = max(
                    _rows_per_period(info, lvls) * size // count,
                    _rows_per_period(info, detail_levels) * size // count * (count - 1),
                )
                request_params = {
                    "detail_classification": cid,
                    "detail_total": total,
                    "detail_levels": detail_levels,
                }
        if rows > DETAIL_LIMIT:
            gen.complement_skipped.append((kpi.id, table, f"{rows} valores por requisição"))
            continue
        rule: dict[str, Any] = {
            "fixed_categories": fixed,
            "missing_as_total": [d.cid for d in details if d.cid not in present],
        }
        if rename:
            rule["rename_dimensions"] = rename
        if recode:
            rule["recode_categories"] = recode
        taken |= set(periods)
        out.append(Edition(table, periods, lvls, params, rows, rule, dropped, request_params))
    return out


def _class_id(descriptor: Mapping[str, Any] | None, label: str) -> str:
    """Código da classificação (sem o "c") pelo nome, no descritor."""
    for c in (descriptor or {}).get("Classificacoes") or []:
        if c.get("Nome") == label:
            return str(c["Id"])
    return ""


def fixed_categories(
    info: Mapping[str, Any],
    descriptor: Mapping[str, Any] | None,
    exclude: str | None,
    references: Mapping[str, str] | None = None,
) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """Categoria fixa de cada classificação (exceto a dimensão principal).

    O Total que a API devolve por padrão; sem ele, o "Total" ou a única categoria
    do topo da hierarquia do descritor, pedida explicitamente. Devolve (fixas,
    parâmetros ``cNNN``, classificações sem categoria única).
    """
    by_name = {str(c["Nome"]): c for c in (descriptor or {}).get("Classificacoes") or []}
    fixed: dict[str, str] = {}
    params: dict[str, str] = {}
    missing: list[str] = []
    for cls in info.get("classifications") or []:
        label = cls["label"]
        if label == exclude:
            continue
        desc = by_name.get(label)
        cats: list[Mapping[str, Any]] = (desc or {}).get("Categorias") or []
        reference = (references or {}).get(f"c{desc['Id']}") if desc else None
        default = cls["categories"][0] if len(cls.get("categories") or []) == 1 else None
        if reference is None and default is not None and default.get("name"):
            fixed[label] = default["id"]
            continue
        if reference is not None:
            if reference not in {str(c["Id"]) for c in cats}:
                missing.append(f"{label} (referência {reference} inexistente)")
                continue
            fixed[label] = reference
            params[f"c{desc['Id']}"] = reference  # type: ignore[index]
            continue
        level0 = min((int(c.get("NivelIdentacao") or 0) for c in cats), default=0)
        top = [c for c in cats if int(c.get("NivelIdentacao") or 0) == level0]
        single = [c for c in top if c.get("Nome") == "Total"] or (top if len(top) == 1 else [])
        if desc is None or not single:
            missing.append(label)
            continue
        fixed[label] = str(single[0]["Id"])
        params[f"c{desc['Id']}"] = str(single[0]["Id"])
    return fixed, params, missing


def _register(
    gen: Generated,
    detail: Detail,
    table: str,
    curated: Mapping[str, CuratedClassification],
) -> str:
    """Declara a classificação (ou usa a curada) e escolhe a partição do portal.

    Devolve "" ou o motivo do conflito. Partições: uma por categoria-pai; tabelas
    com os mesmos filhos reaproveitam a partição, e filhos diferentes que se
    sobrepõem são conflito (uma categoria fica em uma só partição).
    """
    if detail.cid in curated:
        return _register_curated(gen, detail, table, curated[detail.cid])
    entry = gen.classifications.setdefault(
        detail.cid,
        {
            "name": detail.name,
            "total": detail.total,
            "partitions": {},
            "member": {},
            "datasets": [f"ibge-sidra-{table}"] if detail.cid != detail.source_cid else [],
        },
    )
    if entry["total"] != detail.total or entry["name"] != detail.name:
        return f"{detail.cid}: Total ou nome diferente entre tabelas"
    planned: dict[str, tuple[str, list[str]]] = {}
    for parent, children in detail.edges.items():
        found = {entry["member"].get(c) for c in children} - {None}
        if not found:
            pid = f"p{parent}" if f"p{parent}" not in entry["partitions"] else f"p{parent}_t{table}"
            planned[pid] = (parent, children)
        elif len(found) == 1:
            pid = found.pop()
            if set(entry["partitions"][pid]["categories"]) != set(children):
                return f"{detail.cid}: categorias de {parent} diferem de outra tabela"
        else:
            return f"{detail.cid}: categorias de {parent} em partições diferentes"
    for pid, (parent, children) in planned.items():
        entry["partitions"][pid] = {
            "parent": parent,
            "categories": children,
            "summable": detail.summable,
        }
        for c in children:
            entry["member"][c] = pid
    detail.partition = entry["member"][detail.edges[detail.total][0]]
    return ""


# Unidades em que somar produtos faz sentido (área e valor; a quantidade muda de unidade).
GROUPABLE_UNITS = frozenset({"Hectares", "Mil hectares", "Mil Reais", "Reais"})


def apply_groups(
    detail: Detail, spec: Mapping[str, Any] | None, variable: Mapping[str, Any]
) -> tuple[dict[str, Any] | None, Detail | None, str]:
    """Grupos de categorias (``configs/catalog/grupos``) como classificação própria.

    Os grupos viram a dimensão ``<cid>g`` (ex.: "Grupo de lavoura"), cruzável com a dos
    produtos: grupo, produto ou os dois (grupo → produtos no tooltip). Os produtos ficam
    numa lista só, na ordem dos grupos; os ``subprodutos`` ficam abaixo do produto, sem
    entrar na soma. Devolve a regra da Gold (``group_dimension``), a classificação dos
    grupos e o motivo, se os grupos não se aplicam.
    """
    if spec is None:
        return None, None, "grupos: arquivo não encontrado"
    if spec.get("classification") != (detail.source_cid or detail.cid):
        why = f"grupos: classificação {spec.get('classification')} ≠ {detail.source_cid}"
        return None, None, why
    if variable["units"][0] not in GROUPABLE_UNITS:
        return None, None, f"grupos: unidade {variable['units'][0]} não soma entre produtos"
    products = [c for c in detail.categories if c != detail.total]
    listed = [p for g in spec["grupos"] for p in g["produtos"]]
    subs = {c: list(v) for g in spec["grupos"] for c, v in (g.get("subprodutos") or {}).items()}
    covered = set(listed) | {c for v in subs.values() for c in v}
    if covered != set(products) or len(listed) != len(set(listed)):
        missing = sorted(set(products) - covered)
        extra = sorted(covered - set(products))
        return None, None, f"grupos: produtos fora dos grupos {missing} ou inexistentes {extra}"
    detail.edges = {detail.total: listed, **subs}
    ids = [g["id"] for g in spec["grupos"]]
    group = Detail(
        cid=f"{detail.cid}g",
        name=str(spec.get("dimensao", "Grupo")),
        total=detail.total,
        categories=[detail.total, *ids],
        edges={detail.total: ids},
        summable=True,
        levels=detail.levels,
        source_cid=detail.source_cid or detail.cid,
    )
    rule = {
        "dimension": detail.name,
        "name": group.name,
        "total": detail.total,
        "groups": [
            {
                "dimension": detail.name,
                "target": g["id"],
                "name": g["nome"],
                "sources": list(g["produtos"]),
                **({"ignore_unavailable": True} if spec.get("ignorar_indisponiveis") else {}),
            }
            for g in spec["grupos"]
        ],
    }
    return rule, group, ""


def register_detail(
    gen: Generated,
    detail: Detail,
    table: str,
    curated: Mapping[str, CuratedClassification],
    *,
    own_first: bool = False,
) -> str:
    """Declara a classificação; se os códigos conflitam, usa uma própria da tabela.

    Uma mesma classificação SIDRA pode ter Totais e categorias diferentes em cada
    tabela (o "Sexo" do Registro Civil tem Total 0; os grupos de idade mudam de
    tabela para tabela). Nesse caso, a tabela ganha uma classificação própria
    (``c2t2609``, ADR-0014) com o mesmo rótulo no portal. Devolve "" ou o conflito.
    """
    if own_first and detail.cid not in curated:
        # Tabelas-irmãs (ADR-0018) não registram classificações geradas compartilhadas:
        # a ordem de registro mudaria as classificações (e o schema) de outros KPIs.
        conflict = f"{detail.cid}: classificação própria da tabela-irmã"
    elif own_first:
        # Curada: só se uma partição existente já serve, sem extensão nova.
        before = {pid: dict(part) for pid, part in gen.extensions.get(detail.cid, {}).items()}
        conflict = _register(gen, detail, table, curated)
        if not conflict and gen.extensions.get(detail.cid, {}) != before:
            gen.extensions[detail.cid] = before
            conflict = f"{detail.cid}: a irmã estenderia a classificação curada"
    else:
        conflict = _register(gen, detail, table, curated)
    if not conflict:
        return ""
    own = f"{detail.source_cid}t{table}"
    if own in gen.classifications or own in curated:
        return conflict
    detail.cid = own
    return _register(gen, detail, table, curated)


def _register_curated(
    gen: Generated, detail: Detail, table: str, cur: CuratedClassification
) -> str:
    """Classificação curada: reaproveita partições que contêm as categorias e acrescenta as novas.

    Uma partição curada serve quando tem o mesmo pai e todas as categorias da tabela
    (pode ter outras, como as faixas de rendimento de outra edição da POF, que ficam
    sem valor nesta tabela e não aparecem no portal; ADR-0016). Uma partição nova só
    entra se nenhuma das suas categorias já tiver posição na hierarquia curada (ou
    numa extensão anterior) e se o pai já tiver posição.
    """
    if cur.total != detail.total:
        return f"{detail.cid}: Total {detail.total} difere do curado ({cur.total})"
    ext = gen.extensions.setdefault(detail.cid, {})
    existing: dict[str, tuple[str, frozenset[str]]] = {
        **cur.partitions,
        **{pid: (p["parent"], frozenset(p["categories"])) for pid, p in ext.items()},
    }
    known = set(cur.declared) | {c for _, cats in existing.values() for c in cats}
    planned: dict[str, dict[str, Any]] = {}
    chosen: dict[str, str] = {}
    for parent, children in detail.edges.items():
        wanted = set(children)
        same = next(
            (pid for pid, (par, cats) in existing.items() if par == parent and wanted <= cats),
            None,
        )
        if same is not None:
            chosen[parent] = same
            continue
        if any(c in known for c in children):
            return f"{detail.cid} curada: categorias de {parent} já têm outra posição"
        placed = {c for p in planned.values() for c in p["categories"]}
        if parent not in known and parent not in placed:
            return f"{detail.cid} curada: categoria-pai {parent} sem posição"
        pid = f"p{parent}_t{table}"
        planned[pid] = {"parent": parent, "categories": children, "summable": detail.summable}
        chosen[parent] = pid
    ext.update(planned)
    detail.partition = chosen[detail.total]
    return ""


def generate(  # noqa: PLR0912, PLR0915 - regras de elegibilidade em sequência, uma por KPI
    panorama: Panorama,
    verification: Mapping[str, Any],
    titles: Mapping[str, str],
    *,
    configured_tables: Mapping[str, str],
    existing_indicators: Iterable[str],
    existing_portal_kpis: Iterable[str],
    descriptors: Mapping[str, Mapping[str, Any]] | None = None,
    curated_classifications: Mapping[str, CuratedClassification] | None = None,
    curated_order: Iterable[str] = (),
    group_specs: Mapping[str, Mapping[str, Any]] | None = None,
) -> Generated:
    """Configurações dos KPIs de Total elegíveis.

    ``configured_tables`` (tabela → dataset) são as tabelas já configuradas em
    arquivos curados: os KPIs delas ficam de fora (a ligação é manual).
    ``descriptors`` (tabela → ``/DescritoresTabela``) dão a aditividade, a fonte
    e as notas oficiais; sem descritor, o indicador fica não aditivo.
    """
    descriptors = descriptors or {}
    curated = curated_classifications or {}
    tables = {t["table"]: t for t in verification.get("tables", [])}
    taken = set(existing_indicators) | set(existing_portal_kpis)
    out = Generated(curated_order=list(curated_order))
    seen_tables: set[str] = set()
    for theme, sub, kpi in panorama.items():
        if kpi.kpi is not None:
            continue  # publicado por configuração curada
        if kpi.tabela in configured_tables:
            out.skipped.append(
                (kpi.id, kpi.tabela, f"tabela já configurada ({configured_tables[kpi.tabela]})")
            )
            continue
        info = tables.get(kpi.tabela)
        descriptor = descriptors.get(kpi.tabela)
        detail: Detail | None = None
        why_total = ""
        if info is not None and info.get("status") == "ok":
            detail, why_total = plan_detail(kpi, info, descriptor)
            if detail is not None and (detail.source_cid or detail.cid) in kpi.referencia:
                # A referência fixa a categoria (ex.: um KPI por produto da 74, cada um com
                # a sua unidade): a classificação deixa de ser detalhe.
                why_total, detail = f"{detail.cid}: categoria de referência", None
        reason = _reason(kpi, info, has_detail=detail is not None)
        variable: dict[str, Any] | None = None
        if not reason and info is not None:
            variable, reason = pick_variable(kpi, info)
        if reason or info is None or variable is None:
            out.skipped.append((kpi.id, kpi.tabela, reason))
            continue
        if kpi.id in taken:
            msg = f"{kpi.id}: identificador já usado por um indicador ou KPI curado"
            raise ValueError(msg)
        table_key = f"{kpi.tabela}-{kpi.sufixo.replace('_', '-')}" if kpi.sufixo else kpi.tabela
        if table_key in seen_tables:
            msg = f"tabela {kpi.tabela} em mais de um KPI de Total: use sufixo (um por categoria)"
            raise ValueError(msg)
        seen_tables.add(table_key)
        info = {
            **info,
            "levels": _level_counts(info, descriptor, from_descriptor=bool(kpi.unidade)),
        }
        levels = _levels(info)
        if not levels:
            out.skipped.append((kpi.id, kpi.tabela, "nenhum nível Brasil, Região, UF ou Município"))
            continue
        dataset_id = f"ibge-sidra-{table_key}"
        fact_id = f"fact_sidra_{table_key.replace('-', '_')}"
        fixed, fixed_params, missing = fixed_categories(
            info, descriptor, detail.name if detail else None, kpi.referencia
        )
        if missing:
            where = ", ".join(missing)
            reason = f"sem categoria Total em: {where} (requer categoria de referência)"
            out.skipped.append((kpi.id, kpi.tabela, reason))
            continue
        period_type, per_year = PERIOD_TYPES[info["period_label"]]
        rows = _rows_per_period(info, levels) * per_year
        if rows > SIDRA_VALUE_LIMIT:
            out.skipped.append(
                (kpi.id, kpi.tabela, f"{rows} valores por requisição: exige divisão manual")
            )
            continue
        detail_params: dict[str, Any] = {}
        main_chunk: int | None = None
        if detail is not None:
            n_detail = len(detail.categories) - 1
            full = rows * (n_detail + 1)
            partial = _rows_per_period(info, [lv for lv in levels if lv in DETAIL_LEVELS])
            partial *= n_detail * per_year
            units = len(
                {p[:4] for p in info.get("periods") or []}
                if per_year > 1
                else info.get("periods") or []
            )
            municipal = "n6" in levels and units > MAX_MUNICIPAL_DETAIL_UNITS
            if full <= DETAIL_LIMIT and not municipal:
                detail.levels = ()
            elif ALL_MUNICIPAL and "n6" in levels and 0 < rows <= DETAIL_LIMIT:
                # Uma categoria por vez cabe no limite: todas, em lotes de requisição.
                detail.levels = ()
                if full > DETAIL_LIMIT:
                    main_chunk = DETAIL_LIMIT // rows
            elif partial <= DETAIL_LIMIT and any(lv in DETAIL_LEVELS for lv in levels):
                detail.levels = tuple(lv for lv in levels if lv in DETAIL_LEVELS)
            else:
                why_total = f"{detail.cid}: {partial} valores por requisição mesmo sem municípios"
                detail = None
        limits = level_limits(descriptor)
        if detail is not None and detail.name in limits:
            # A fonte só publica a classificação em alguns níveis (nota da tabela).
            current = detail.levels or tuple(levels)
            allowed = tuple(lv for lv in current if lv in limits[detail.name])
            if not allowed:
                why_total = f"{detail.cid}: a nota da tabela não cobre os níveis do KPI"
                detail = None
            elif allowed != tuple(levels):
                detail.levels = allowed
        group_plan: dict[str, Any] | None = None
        group_detail: Detail | None = None
        if detail is not None and kpi.grupos:
            group_plan, group_detail, group_why = apply_groups(
                detail, (group_specs or {}).get(kpi.grupos), variable
            )
            if group_why:
                out.complement_skipped.append((kpi.id, kpi.tabela, group_why))
        if group_detail is not None and register_detail(out, group_detail, kpi.tabela, curated):
            group_plan = group_detail = None
        if detail is not None:
            conflict = register_detail(out, detail, kpi.tabela, curated)
            if conflict:
                why_total, detail = conflict, None
                # Sem a dimensão, ela também fica fixa no Total.
                fixed, fixed_params, missing = fixed_categories(
                    info, descriptor, None, kpi.referencia
                )
                if missing:
                    where = ", ".join(missing)
                    reason = f"sem categoria Total em: {where} ({why_total})"
                    out.skipped.append((kpi.id, kpi.tabela, reason))
                    continue
        if detail is None and kpi.requer_categoria:
            out.skipped.append(
                (kpi.id, kpi.tabela, f"o Total é só o universo da tabela; {why_total}")
            )
            continue
        extras = Extras()
        if detail is not None:
            extras = plan_extras(out, kpi, info, descriptor, fixed, levels, per_year, curated)
            # Saem das fixas do fato; o Total pedido explicitamente segue na requisição
            # principal (quando não é o padrão da API, como "15 anos ou mais" na 7113).
            for extra in extras.details:
                fixed.pop(extra.name, None)
        if detail is not None:
            # Total derivado: só as categorias do recorte; a soma é feita na Gold.
            requested = (
                [c for c in detail.categories if c != detail.total]
                if detail.derived_total
                else detail.categories
            )
            if detail.levels:
                detail_params = {
                    "classifications": {
                        **fixed_params,
                        detail.source_cid: ",".join(requested),
                    },
                    "detail_classification": detail.source_cid,
                    "detail_total": detail.total,
                    "detail_levels": list(detail.levels),
                }
                rows = max(rows, partial)
            elif main_chunk:
                # Lista explícita, dividida em lotes pelo conector (``category_chunk``).
                detail_params = {
                    "classifications": {
                        **fixed_params,
                        detail.source_cid: ",".join(requested),
                    }
                }
                rows = rows * main_chunk
            else:
                cats = ",".join(requested) if detail.derived_total else "all"
                detail_params = {"classifications": {**fixed_params, detail.source_cid: cats}}
                rows = full
            if extras.details:
                detail_params["extra_sets"] = [
                    {
                        detail.source_cid: detail.total,
                        extra.source_cid: ",".join(c for c in extra.categories if c != extra.total),
                    }
                    for extra in extras.details
                ]
                if extras.levels:
                    detail_params["extra_levels"] = list(extras.levels)
                if any(extras.per_set):
                    detail_params["extra_set_levels"] = [list(x) for x in extras.per_set]
            available = {(detail.source_cid or detail.cid): detail.levels or tuple(levels)}
            for i, extra in enumerate(extras.details):
                own = extras.per_set[i] if i < len(extras.per_set) and extras.per_set[i] else ()
                available[extra.source_cid or extra.cid] = own or extras.levels or tuple(levels)
            crosses, cross_levels, cross_why = plan_crosses(
                kpi, info, detail, extras.details, per_year, available
            )
            if crosses:
                detail_params["cross_sets"] = crosses
                if tuple(cross_levels) != CROSS_LEVELS:
                    detail_params["cross_levels"] = cross_levels
                out.crossed_levels[kpi.id] = cross_levels
                out.crossed[kpi.id] = [
                    [d.cid for d in (detail, *extras.details) if d.source_cid in group]
                    for group in kpi.cruzar
                ]
            elif cross_why:
                out.complement_skipped.append((kpi.id, kpi.tabela, cross_why))
            chunks = [c for c in (main_chunk, extras.chunk) if c]
            if chunks:
                detail_params["category_chunk"] = min(chunks)
            if kpi.municipios_por_uf:
                # Na 4412, 38 categorias por par de UFs cabem no teto da API.
                # O bloco por UF evita os timeouts de cinco minutos em N6/all.
                detail_params.pop("category_chunk", None)
                detail_params["municipal_by_state"] = True
                detail_params["municipal_state_chunk"] = kpi.ufs_por_lote
                if chunks:
                    detail_params["legacy_category_chunk"] = min(chunks)
            # O teto vale por requisição: um conjunto extra pode ter mais categorias que a
            # principal (4277: 8 grupos de idade x 33 territórios = 264 > 99). Sem isso, a
            # partição extra ia para a quarentena (C2, 2026-11-14).
            rows = max(rows, extras.rows)
        else:
            if fixed_params:
                detail_params = {"classifications": fixed_params}
            if why_total:
                out.total_only.append((kpi.id, kpi.tabela, why_total))
        comps = (
            plan_complements(out, kpi, descriptor, descriptors, variable, info, per_year, curated)
            if kpi.complementos
            else []
        )
        eds = (
            plan_editions(
                out,
                kpi,
                descriptor,
                descriptors,
                variable,
                info,
                levels,
                [
                    *(d for d in (detail, *extras.details) if d is not None),
                    *(c.detail for c in comps),
                ],
            )
            if kpi.edicoes
            else []
        )
        series_id = f"ibge-serie-{kpi.tabela}" if comps or eds else None
        title = titles[kpi.tabela]
        fonte = official_source(descriptor)
        names = {
            str(c["Nome"]): {str(x["Id"]): str(x["Nome"]) for x in c.get("Categorias") or []}
            for c in (descriptor or {}).get("Classificacoes") or []
        }
        at = "; ".join(
            f"{label}: {names.get(label, {}).get(cat, cat)}" for label, cat in fixed.items()
        )
        has_total = {
            str(c["Nome"]): any(str(x.get("Nome")) == "Total" for x in c.get("Categorias") or [])
            for c in (descriptor or {}).get("Classificacoes") or []
        }
        reference_notes = [
            f"Valor de referência em {label}: {names.get(label, {}).get(cat, cat)} "
            + (
                f"(um KPI por categoria: cada uma tem a sua unidade, {kpi.unidade} nesta)."
                if kpi.unidade and has_total.get(label)
                else "(a classificação não tem Total; as categorias não se somam)."
            )
            for label, cat in fixed.items()
            if f"c{_class_id(descriptor, label)}" in kpi.referencia
        ]
        out.datasets.append(
            {
                "id": dataset_id,
                "source": SOURCE_ID,
                "official_id": kpi.tabela,
                "title": title,
                "description": (
                    f"Tabela SIDRA {kpi.tabela}, variável {variable['id']} "
                    f"({variable['name']}), no Total das classificações"
                    + (f" ({at})" if at else "")
                    + f". KPI de panorama '{kpi.label}' (ADR-0010)."
                ),
                "license": LICENSE_ID,
                "access_classification": "public_conditional",
                "periodicity": {"mes": "mensal", "trimestre": "trimestral"}.get(
                    period_type, _periodicity(info.get("periods") or [])
                ),
                "reference_url": f"https://sidra.ibge.gov.br/tabela/{kpi.tabela}",
                "params": {
                    "table": kpi.tabela,
                    "variables": [variable["id"]],
                    "territorial_levels": levels,
                    "period_discovery_level": levels[0],
                    "estimated_values_per_period": rows,
                    "min_rows": 1,
                    # Sem detalhe, o teto conta todos os municípios: o SIDRA pode devolver
                    # os 5.570 com "..." onde a verificação contou só os com valor (95).
                    "max_rows": rows
                    if detail is not None
                    else max(rows, sum(MAX_ROWS_PER_LEVEL[lv] for lv in levels) * per_year),
                    "refresh_recent_periods": 1,
                    **(
                        {"period_start": kpi.periodo_inicial_fonte}
                        if kpi.periodo_inicial_fonte
                        else {}
                    ),
                    **(
                        {"period_type": period_type, "group_periods_by_year": True}
                        if period_type != "ano"
                        else {}
                    ),
                    **detail_params,
                },
                "silver": {"transformer": "sidra_observation", "territorial_reference": "ibge-dtb"},
            }
        )
        if comps or eds:
            base = out.datasets[-1]
            base["silver"].update(series=series_id, series_order=len(comps) + len(eds) + 1)
            for order, comp in enumerate(comps, start=1):
                sd = descriptors[comp.table]
                out.datasets.append(
                    {
                        "id": f"ibge-sidra-{comp.table}",
                        "source": SOURCE_ID,
                        "official_id": comp.table,
                        "title": str(sd.get("Nome") or comp.table),
                        "description": (
                            f"Tabela-irmã da {kpi.tabela} (ADR-0018): variável {variable['id']} "
                            f"por {comp.detail.name.lower()}, só as categorias (o Total vem "
                            f"da {kpi.tabela}). KPI de panorama '{kpi.label}'."
                        ),
                        "license": LICENSE_ID,
                        "access_classification": "public_conditional",
                        "periodicity": base["periodicity"],
                        "reference_url": f"https://sidra.ibge.gov.br/tabela/{comp.table}",
                        "params": {
                            "table": comp.table,
                            "variables": [variable["id"]],
                            "territorial_levels": comp.levels,
                            "period_discovery_level": comp.levels[0],
                            "estimated_values_per_period": comp.rows,
                            "min_rows": 1,
                            "max_rows": comp.rows,
                            "refresh_recent_periods": 1,
                            **(
                                {"period_type": period_type, "group_periods_by_year": True}
                                if period_type != "ano"
                                else {}
                            ),
                            "classifications": comp.params,
                            **({"category_chunk": comp.chunk} if comp.chunk else {}),
                        },
                        "silver": {
                            "transformer": "sidra_observation",
                            "territorial_reference": "ibge-dtb",
                            "series": series_id,
                            "series_order": order,
                        },
                    }
                )
            for order, ed in enumerate(eds, start=len(comps) + 1):
                sd = descriptors[ed.table]
                out.datasets.append(
                    {
                        "id": f"ibge-sidra-{ed.table}",
                        "source": SOURCE_ID,
                        "official_id": ed.table,
                        "title": str(sd.get("Nome") or ed.table),
                        "description": (
                            f"Outra edição da {kpi.tabela} (ADR-0021): variável "
                            f"{variable['id']} em {', '.join(ed.periods)}, os anos que a "
                            f"{kpi.tabela} não tem. KPI de panorama '{kpi.label}'."
                        ),
                        "license": LICENSE_ID,
                        "access_classification": "public_conditional",
                        "periodicity": base["periodicity"],
                        "reference_url": f"https://sidra.ibge.gov.br/tabela/{ed.table}",
                        "params": {
                            "table": ed.table,
                            "variables": [variable["id"]],
                            "territorial_levels": ed.levels,
                            "period_discovery_level": ed.levels[0],
                            "estimated_values_per_period": ed.rows,
                            "min_rows": 1,
                            "max_rows": ed.rows,
                            "refresh_recent_periods": 0,
                            "periods": ed.periods,
                            **({"classifications": ed.params} if ed.params else {}),
                            **ed.request_params,
                        },
                        "silver": {
                            "transformer": "sidra_observation",
                            "territorial_reference": "ibge-dtb",
                            "series": series_id,
                            "series_order": order,
                        },
                    }
                )
            if comps:
                out.complements[kpi.id] = [c.table for c in comps]
        territories = ", ".join(LEVEL_LABELS[lv] for lv in levels)
        grain = f"território ({territories}) x {period_type}"
        if kpi.pausado:
            # Em espera: o dataset fica nas fontes (para repescar), fora do catálogo e do portal.
            out.skipped.append((kpi.id, kpi.tabela, f"em espera: {kpi.pausado}"))
            continue
        fact: dict[str, Any] = {
            "id": fact_id,
            "dataset": dataset_id,
            "grain": grain + (f" x {detail.name.lower()}" if detail else ""),
            "description": (
                f"{kpi.label}: tabela SIDRA {kpi.tabela} ({title}), "
                + (f"por {detail.name.lower()}." if detail else "no Total.")
            ),
        }
        if detail is not None:
            fact["classifications"] = {
                d.cid: f"{d.cid}_category_key" for d in (detail, *extras.details)
            }
            if extras.details:
                fact["grain"] += "".join(f" | {d.name.lower()}" for d in extras.details)
        fact["fixed_categories"] = fixed
        if series_id:
            details = [d for d in (detail, *extras.details) if d is not None]
            classes = fact.setdefault("classifications", {})
            for comp in comps:
                classes[comp.detail.cid] = f"{comp.detail.cid}_category_key"
            fact["dataset"] = series_id
            fact["grain"] += "".join(f" | {c.detail.name.lower()}" for c in comps)
            # As fixas da base valem só para ela; cada irmã tem as suas (ADR-0016).
            rules: dict[str, Any] = {
                kpi.tabela: {
                    "fixed_categories": fact.pop("fixed_categories"),
                    "missing_as_total": [c.detail.cid for c in comps],
                }
            }
            for ed in eds:
                rules[ed.table] = ed.rule
            for comp in comps:
                present = {d.cid for d in details if d.source_cid in comp.common}
                in_fact = {d.source_cid for d in details}
                rules[comp.table] = {
                    "fixed_categories": {
                        comp.names[cid]: total
                        for cid, total in comp.common.items()
                        if cid not in in_fact
                    },
                    "missing_as_total": [
                        cid for cid in classes if cid not in present and cid != comp.detail.cid
                    ],
                }
            fact["table_rules"] = rules
            # Classificações próprias da base ou das irmãs são da série (dataset da Gold).
            members = {
                f"ibge-sidra-{t}"
                for t in (kpi.tabela, *(c.table for c in comps), *(e.table for e in eds))
            }
            for entry in out.classifications.values():
                if entry.get("datasets"):
                    entry["datasets"] = list(
                        dict.fromkeys(series_id if d in members else d for d in entry["datasets"])
                    )
        if detail is not None and detail.derived_total:
            # Total derivado: soma das categorias, só com todas publicadas (ADR-0023).
            rules = fact.setdefault("table_rules", {}).setdefault(kpi.tabela, {})
            rules["aggregate"] = [
                {
                    "dimension": detail.name,
                    "target": detail.total,
                    "name": DERIVED_TOTAL_NAME,
                    "sources": [c for c in detail.categories if c != detail.total],
                }
            ]
        if group_plan and group_detail is not None and detail is not None:
            rules = fact.setdefault("table_rules", {}).setdefault(kpi.tabela, {})
            rules["group_dimension"] = group_plan
            fact["classifications"] = {
                group_detail.cid: f"{group_detail.cid}_category_key",
                **fact.get("classifications", {}),
            }
            fact["grain"] += f" | {group_detail.name.lower()}"
        # Categoria de referência: só as linhas dela (outros KPIs da mesma tabela, com
        # sufixo, leem a mesma Silver com outras categorias).
        refs = {
            label: [cat]
            for label, cat in fixed.items()
            if f"c{_class_id(descriptor, label)}" in kpi.referencia
        }
        if refs:
            rules = fact.setdefault("table_rules", {}).setdefault(kpi.tabela, {})
            rules.setdefault("keep_categories", {}).update(refs)
        out.facts.append(fact)
        caveats = [*reference_notes, *_caveats(kpi, info, levels, descriptor)]
        if kpi.regioes_derivadas:
            if _additivity(descriptor, variable["id"]) != "additive":
                msg = f"{kpi.id}: regiões derivadas exigem soma territorial permitida no descritor"
                raise ValueError(msg)
            caveats.append(
                "Grandes Regiões derivadas pela soma das UFs (ADR-0023). Se faltar alguma UF "
                "ou valor da mesma medida, período e categorias, a soma dos componentes "
                "disponíveis é exibida como parcial. Ausências e valores em sigilo não "
                "viram zero nem são estimados; o subtotal não representa a região completa. "
                "Sem nenhum componente numérico disponível, não há subtotal calculável. "
                "O Brasil oficial é preservado, sem substituição pela soma das regiões."
            )
        # A nota de método da regra vem da Gold (odb_semantics.periods); aqui, só a
        # ressalva própria das taxas.
        is_rate = variable["units"][0] in ("%", "Proporção (%)")
        if kpi.agregacao_tempo == "media" and period_type != "ano" and is_rate:
            caveats.append(RATE_MEAN_NOTE)
        if detail is not None and detail.levels:
            shown = ", ".join(LEVEL_LABELS[lv] for lv in detail.levels)
            caveats.insert(
                0,
                f"As categorias de {detail.name} vêm até {shown}; nos municípios, só o Total "
                "(a série municipal por categoria exigiria milhares de consultas à fonte).",
            )
        for d in [x for x in (detail, *extras.details) if x is not None and x.name in limits]:
            shown_levels = ", ".join(LEVEL_LABELS.get(lv, lv) for lv in limits[d.name])
            caveats.insert(
                0,
                f"{d.name}: só em {shown_levels}, como a fonte publica (nota da tabela "
                f"{kpi.tabela}); nos demais níveis, só o Total.",
            )
        for extra in reversed(extras.details):
            if not extra.summable:
                caveats.insert(
                    0,
                    f"As categorias de {extra.name} podem se sobrepor (a fonte não permite "
                    "somá-las): o percentual de cada uma é em relação ao Total.",
                )
        if extras.details:
            listed = ", ".join(d.name for d in (detail, *extras.details) if d is not None)
            where = (
                f" Os detalhes além de {detail.name} vêm até "
                + ", ".join(LEVEL_LABELS[lv] for lv in extras.levels)
                + "."
                if detail is not None and extras.levels
                else ""
            )
            caveats.insert(
                0,
                f"Detalhes por {listed}: um de cada vez, com os demais no Total (a fonte "
                "permite os cruzamentos, mas eles multiplicariam as consultas)." + where,
            )
        if any(d.summable for d in (detail, *extras.details) if d is not None) and (
            _additivity(descriptor, variable["id"]) == "additive"
        ):
            caveats.append(ROUNDING_NOTE)
        if detail is not None and not detail.summable:
            caveats.insert(
                0,
                f"As categorias de {detail.name} podem se sobrepor (a fonte não permite somá-las): "
                "o percentual de cada uma é em relação ao Total, e a soma pode passar de 100%.",
            )
        # Níveis de cada dimensão (nota da tabela, volume): o portal desabilita a opção
        # nos outros níveis em vez de mostrar uma tabela vazia (ex.: situação do
        # domicílio da PNS, só no Brasil).
        dim_levels: list[tuple[Detail, tuple[str, ...]]] = []
        if group_plan and group_detail is not None and detail is not None:
            # Grupo e produto cruzam em todos os níveis com detalhe (a soma é da Gold).
            dim_levels.append((group_detail, detail.levels or tuple(levels)))
            out.crossed[kpi.id] = [[group_detail.cid, detail.cid]]
            out.crossed_levels[kpi.id] = list(detail.levels or tuple(levels))
        if detail is not None:
            dim_levels.append((detail, detail.levels or tuple(levels)))
        for i, extra in enumerate(extras.details):
            own = extras.per_set[i] if i < len(extras.per_set) and extras.per_set[i] else ()
            dim_levels.append((extra, own or extras.levels or tuple(levels)))
        dim_levels += [(c.detail, tuple(c.levels)) for c in comps]
        dims_shown = [
            {
                "classification": d.cid,
                "partition": d.partition,
                "label": d.name,
                **(
                    {"levels": [PORTAL_LEVEL_IDS.get(lv, lv) for lv in lvs]}
                    if set(lvs) != set(levels)
                    else {}
                ),
            }
            for d, lvs in dim_levels
        ]
        if dims_shown:
            out.dimensions[kpi.id] = dims_shown[0]
            if dims_shown[1:]:
                out.extra_dimensions[kpi.id] = dims_shown[1:]
        if comps:
            siblings = ", ".join(f"{c.table} ({c.detail.name})" for c in comps)
            caveats.insert(
                0,
                f"Detalhes vindos das tabelas-irmãs da {kpi.tabela}, com a mesma variável: "
                f"{siblings}. Cada uma traz um recorte, com os demais no Total.",
            )
            for comp in comps:
                if comp.levels != levels:
                    shown_levels = ", ".join(LEVEL_LABELS.get(lv, lv) for lv in comp.levels)
                    caveats.append(f"{comp.detail.name}: só em {shown_levels}.")
        if kpi.id in out.crossed and not group_plan:
            dim_names = {d.cid: d.name for d in (detail, *extras.details) if d is not None}
            groups = "; ".join(" × ".join(dim_names[c] for c in g) for g in out.crossed[kpi.id])  # noqa: RUF001
            caveats.append(
                f"Cruzamentos completos ({groups}) em "
                + ", ".join(LEVEL_LABELS[lv] for lv in out.crossed_levels.get(kpi.id, CROSS_LEVELS))
                + ". Nos demais níveis, um detalhe por vez, com os demais no Total."
            )
        if detail is not None and detail.derived_total:
            caveats.append(
                f"Total derivado (portal, ADR-0023): a fonte não publica um Total de "
                f"{detail.name.lower()} nesta unidade; o Total é a soma das categorias "
                "mostradas, só quando todas têm valor no território e no período."
            )
        if group_plan:
            caveats.append(
                f"{group_detail.name if group_detail else 'Grupo'} (portal): cada grupo é a "
                f"soma dos seus produtos ({len(group_plan['groups'])} grupos); detalhe por "
                "grupo, por produto ou pelos dois (grupo e, dentro dele, os produtos). "
                'Grãos seguem o grupo "Cereais, leguminosas e oleaginosas" do LSPA/IBGE e a '
                "Safra de Grãos da Conab; os demais, as classes "
                "da CNAE 2.0 (IBGE/Concla). Definição em configs/catalog/grupos."
            )
        note = multi_source_note(
            kpi.tabela,
            descriptor,
            {t: descriptors[t] for t in (*(c.table for c in comps), *(e.table for e in eds))},
        )
        if note:
            caveats.insert(0, note)
        for ed in eds:
            where = ", ".join(LEVEL_LABELS.get(lv, lv) for lv in ed.levels)
            caveats.insert(
                0,
                f"Série com outra edição (ADR-0021): {', '.join(ed.periods)} vêm da tabela "
                f"{ed.table}, com a mesma variável ({variable['id']}), em {where}."
                + (
                    f" Categorias que só existem nessa edição ficam no Total: "
                    f"{', '.join(ed.dropped)}."
                    if ed.dropped
                    else ""
                )
                + (
                    " Nos municípios dessa edição, a idade fica no Total; os detalhes "
                    "etários preservados vêm até UF. Municípios sem informação na fonte "
                    "permanecem sem valor, inclusive os instalados depois do Censo."
                    if ed.request_params
                    else ""
                ),
            )
        if detail is not None and kpi.requer_categoria:
            # O Total é só o universo: o mapa mostra o % da categoria principal.
            out.map_share[kpi.id] = kpi.categoria_mapa or detail.edges[detail.total][0]
        out.indicators.append(
            {
                "id": kpi.id,
                "name": variable["name"],
                "description": (
                    f"{variable['name']} ({kpi.pesquisa}, tabela SIDRA {kpi.tabela}). "
                    + (f"Recorte: {at}." if at else "Tabela sem classificações.")
                    + (f" Fonte: {fonte}." if fonte else "")
                ),
                "dataset": series_id or dataset_id,
                "variable": variable["id"],
                "fact": fact_id,
                "column": "valor",
                "unit": variable["units"][0],
                # Total derivado: a soma das categorias é o próprio Total (ADR-0023).
                "additivity": "additive"
                if detail is not None and detail.derived_total
                else _additivity(descriptor, variable["id"]),
                "concept": kpi.id,
                "path": [theme.label, sub.label],
                "caveats": caveats,
                **({"derived_levels": ["regiao"]} if kpi.regioes_derivadas else {}),
                **({"first_period": kpi.periodo_inicial} if kpi.periodo_inicial else {}),
                **(
                    {"time_aggregation": TIME_AGGREGATION[kpi.agregacao_tempo]}
                    if kpi.agregacao_tempo and period_type != "ano"
                    else {}
                ),
            }
        )
        out.portal.append((theme, sub, kpi))
        if kpi.mes_como_periodo and detail is not None:
            add_monthly(out, theme, sub, kpi, fact, detail, extras.details)
    return out


# ------------------------------------------------------------------ TOML


def _value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(_value(v) for v in value) + "]"
    if isinstance(value, dict):
        items = ", ".join(
            f"{json.dumps(k, ensure_ascii=False)} = {_value(v)}" for k, v in value.items()
        )
        return "{ " + items + " }" if items else "{}"
    msg = f"valor sem representação TOML: {value!r}"
    raise TypeError(msg)


def _table(header: str, data: Mapping[str, Any], nested: Iterable[str] = ()) -> list[str]:
    lines = [f"[[{header}]]"]
    lines += [f"{k} = {_value(v)}" for k, v in data.items() if k not in nested]
    for key in nested:
        lines += ["", f"[{header}.{key}]"]
        lines += [f"{k} = {_value(v)}" for k, v in data[key].items()]
    return [*lines, ""]


def render_sources(gen: Generated) -> str:
    """Fragmento de fontes (só datasets; fonte e licença vêm de ``ibge.toml``)."""
    lines = [GENERATED_HEADER, 'config_version = "1.0.0"', ""]
    for ds in gen.datasets:
        lines += _table("datasets", ds, nested=("params", "silver"))
    return "\n".join(lines).rstrip() + "\n"


def render_indicators(gen: Generated, scope: str) -> str:
    """Fragmento do catálogo semântico (classificações, fatos e indicadores)."""
    lines = [GENERATED_HEADER, 'config_version = "1.0.0"', f"scope = {_value(scope)}", ""]
    for cid, entry in gen.classifications.items():
        lines += [
            "[[classifications]]",
            f"id = {_value(cid)}",
            f"name = {_value(entry['name'])}",
            f"silver_dimension = {_value(entry['name'])}",
            f"total = {_value(entry['total'])}",
            *([f"datasets = {_value(entry['datasets'])}"] if entry.get("datasets") else []),
            "",
        ]
        for pid, part in entry["partitions"].items():
            lines += [
                "[[classifications.partitions]]",
                f"id = {_value(pid)}",
                f"label = {_value(entry['name'])}",
            ]
            if part["parent"] != entry["total"]:
                lines.append(f"parent = {_value(part['parent'])}")
            lines += [
                f"categories = {_value(part['categories'])}",
                "exhaustive = false",
                *([] if part["summable"] else ["summable = false"]),
                "",
            ]
    for cid, parts in gen.extensions.items():
        for pid, part in parts.items():
            lines += [
                "[[classification_partitions]]",
                f"classification = {_value(cid)}",
                f"id = {_value(pid)}",
                f"label = {_value(pid)}",
                f"parent = {_value(part['parent'])}",
                f"categories = {_value(part['categories'])}",
                "exhaustive = false",
                *([] if part["summable"] else ["summable = false"]),
                "",
            ]
    for fact in gen.facts:
        lines += _table("facts", fact)
    for ind in gen.indicators:
        lines += _table("indicators", ind)
    return "\n".join(lines).rstrip() + "\n"


# Correções de valores em moeda (ADR-0020) que o panorama pode pedir por item.
CORRECTIONS: dict[str, dict[str, str]] = {
    "ipca": {
        "id": "ipca",
        "label": "IPCA geral",
        "indicator": "ipca_grupos_variacao_mensal",
        "reference": "period",
        "note": (
            "Método (ADR-0020): valor × I(base) ÷ I(período), com I o número-índice"  # noqa: RUF001
            " encadeado das variações mensais do IPCA geral (tabelas 655, 2938, 1419 e"
            " 7060). Num mês, I é o índice do mês; num trimestre, semestre ou ano, a média"
            " do índice nos meses do período, a prática usual para deflacionar fluxos e"
            " médias do período. A base é o período mais recente do KPI coberto pelo índice"
            " e avança sozinha com dados novos. O índice começa em agosto de 1999: antes"
            " disso, e em anos incompletos, o valor corrigido fica sem valor. O resultado"
            " mede o poder de compra em bens de consumo, não o volume produzido: para"
            " volume, a fonte publica as variações em volume (Contas Nacionais) ou os"
            " números-índice (pesquisas mensais)."
        ),
    }
}


def add_monthly(  # noqa: PLR0917 - contexto da geração de um KPI
    out: Generated,
    theme: PanoramaTheme,
    sub: PanoramaSubtheme,
    kpi: PanoramaKpi,
    fact: dict[str, Any],
    detail: Detail,
    extras: Sequence[Detail],
) -> None:
    """Mês como calendário (ponto 3 de 2026-11-13): o KPI mensal e o anual sem o mês.

    A carga continua pedindo o mês (marginal). No KPI anual, a dimensão sai (só o Total
    do mês). No KPI ``<id>_mensal``, cada mês vira o período "AAAAMmm", com os demais
    detalhes no Total, e o ano volta pela soma dos meses (trimestre, semestre, ano e
    "Isolar período" no portal).
    """
    month = next((d for d in extras if (d.source_cid or d.cid) == kpi.mes_como_periodo), None)
    if month is None:
        out.skipped.append(
            (kpi.id, kpi.tabela, f"mes_como_periodo: {kpi.mes_como_periodo} não é detalhe")
        )
        return
    others = [d for d in (detail, *extras) if d is not month]
    monthly_details = [d for d in others if d.source_cid in kpi.mes_detalhes]
    missing_details = set(kpi.mes_detalhes) - {d.source_cid for d in monthly_details}
    if missing_details:
        raise ValueError(f"{kpi.id}: detalhes mensais não declarados: {sorted(missing_details)}")
    required = {month.source_cid, *(d.source_cid for d in monthly_details)}
    if monthly_details and not any(required <= set(group) for group in kpi.cruzar):
        raise ValueError(f"{kpi.id}: projeção mensal exige captura conjunta de {sorted(required)}")
    source = next((d for d in out.datasets if d["id"] == fact["dataset"]), None)
    if monthly_details and not any(
        required <= set(group) for group in (source or {}).get("params", {}).get("cross_sets", [])
    ):
        raise ValueError(f"{kpi.id}: captura mensal conjunta foi recusada pelo planejador")
    fixed = [d for d in others if d not in monthly_details]
    fact["classifications"] = {
        k: v for k, v in (fact.get("classifications") or {}).items() if k != month.cid
    }
    rules = fact.setdefault("table_rules", {}).setdefault(kpi.tabela, {})
    rules.setdefault("keep_categories", {})[month.name] = [month.total]
    if "fixed_categories" in fact:
        fact["fixed_categories"][month.name] = month.total
    else:
        rules.setdefault("fixed_categories", {})[month.name] = month.total
    out.extra_dimensions[kpi.id] = [
        d for d in out.extra_dimensions.get(kpi.id, []) if d["classification"] != month.cid
    ]
    if kpi.id in out.crossed:
        out.crossed[kpi.id] = [group for group in out.crossed[kpi.id] if month.cid not in group]
    monthly_id = f"{kpi.id}_mensal"
    out.facts.append(
        {
            "id": f"{fact['id']}_mensal",
            "dataset": fact["dataset"],
            "grain": "território x mês" + "".join(f" x {d.name}" for d in monthly_details),
            "description": f"{kpi.label} por mês de ocorrência (tabela SIDRA {kpi.tabela}).",
            **(
                {"classifications": {d.cid: f"{d.cid}_category_key" for d in monthly_details}}
                if monthly_details
                else {}
            ),
            "table_rules": {
                kpi.tabela: {
                    "month_dimension": month.name,
                    "keep_categories": {d.name: [d.total] for d in fixed},
                    "fixed_categories": {d.name: d.total for d in fixed},
                }
            },
        }
    )
    if monthly_details:
        available_dims = [out.dimensions.get(kpi.id), *out.extra_dimensions.get(kpi.id, [])]
        monthly_dims = [
            d
            for d in available_dims
            if d and d["classification"] in {item.cid for item in monthly_details}
        ]
        if len(monthly_dims) != len(monthly_details):
            raise ValueError(f"{kpi.id}: dimensão mensal sem contrato de exposição")
        out.dimensions[monthly_id] = dict(monthly_dims[0])
        out.extra_dimensions[monthly_id] = [dict(d) for d in monthly_dims[1:]]
        if len(monthly_dims) > 1:
            out.crossed[monthly_id] = [[d.cid for d in monthly_details]]
            out.crossed_levels[monthly_id] = out.crossed_levels.get(kpi.id, list(CROSS_LEVELS))
    base = out.indicators[-1]
    out.indicators.append(
        {
            **base,
            "id": monthly_id,
            "name": f"{base['name']} (por mês)",
            "fact": f"{fact['id']}_mensal",
            "concept": monthly_id,
            "time_aggregation": "sum",
            "caveats": [
                f"Mês de ocorrência como calendário: cada mês da tabela {kpi.tabela} é um "
                "período; o trimestre, o semestre e o ano são a soma dos meses. O mês "
                '"Ignorado" fica fora (zero no Brasil e nas UFs nos anos conferidos: 2015, '
                "2021 e 2024).",
                *(
                    [
                        "Meses de anos anteriores ficam fora do calendário mensal: a fonte não "
                        "identifica seu mês e ano de ocorrência. Por isso, a soma dos 12 meses "
                        "pode ser menor que o Total anual de casamentos do lugar do registro."
                    ]
                    if kpi.tabela == "4412"
                    else []
                ),
                *base.get("caveats", []),
            ],
        }
    )
    out.portal.append(
        (
            theme,
            sub,
            kpi.model_copy(
                update={
                    "id": monthly_id,
                    "label": f"{kpi.label} por mês",
                    "mes_como_periodo": None,
                    "correcao": None,
                }
            ),
        )
    )


def render_portal(gen: Generated, scope: str) -> str:
    """Fragmento do portal: temas e subtemas do panorama, KPIs com o id do item."""
    order = list(
        dict.fromkeys(
            [
                *gen.curated_order,
                *(d["classification"] for d in gen.dimensions.values()),
                *(d["classification"] for ds in gen.extra_dimensions.values() for d in ds),
            ]
        )
    )
    lines = [GENERATED_HEADER, 'config_version = "1.0.0"', f"scope = {_value(scope)}"]
    if order:
        lines.append(f"dimension_order = {_value(order)}")
    lines.append("")
    current: tuple[str, str] | None = None
    current_theme: str | None = None
    for theme, sub, kpi in gen.portal:
        if theme.id != current_theme:
            lines += ["[[themes]]", f"id = {_value(theme.id)}"]
            lines += [f"label = {_value(theme.label)}", ""]
            current_theme = theme.id
        if (theme.id, sub.id) != current:
            lines += [
                "[[themes.subthemes]]",
                f"id = {_value(sub.id)}",
                f"label = {_value(sub.label)}",
                "",
            ]
            current = (theme.id, sub.id)
        lines += [
            "[[themes.subthemes.kpis]]",
            f"id = {_value(kpi.id)}",
            f"label = {_value(kpi.label)}",
            f"indicator = {_value(kpi.id)}",
        ]
        dim = gen.dimensions.get(kpi.id)
        if dim:
            dims = [dim, *gen.extra_dimensions.get(kpi.id, [])]
            dims.sort(key=lambda d: order.index(d["classification"]))
            if kpi.ordem_detalhes:
                # Ordem própria do KPI (cNNN da fonte); as demais seguem a geral.
                first = {c: i for i, c in enumerate(kpi.ordem_detalhes)}
                dims.sort(
                    key=lambda d: first.get(re.sub(r"t\d+$", "", d["classification"]), len(first))
                )
            dims = [
                {**d, "native_categories": True}
                if re.sub(r"t\d+$", "", d["classification"]) in kpi.categorias_nativas
                else d
                for d in dims
            ]
            if not kpi.soma_categorias:
                dims = [{**d, "sum_categories": False} for d in dims]
            lines.append(f"dimensions = [{', '.join(_value(d) for d in dims)}]")
            if len(dims) > 1:
                lines.append("exclusive_dimensions = true")
        if kpi.id in gen.map_share:
            lines.append(f"map_share = {_value(gen.map_share[kpi.id])}")
        if kpi.correcao:
            lines.append(f"corrections = [{_value(CORRECTIONS[kpi.correcao])}]")
        if kpi.id in gen.crossed:
            lines.append(f"crossed = {_value(gen.crossed[kpi.id])}")
            cross_lvls = gen.crossed_levels.get(kpi.id, list(CROSS_LEVELS))
            lines.append(f"crossed_levels = {_value([PORTAL_LEVEL_IDS[lv] for lv in cross_lvls])}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_report(gen: Generated) -> str:
    """Resumo em texto: gerados e deixados de fora, com o motivo."""
    lines = [
        f"{len(gen.indicators)} KPIs gerados ({len(gen.datasets)} tabelas), "
        f"{len(gen.dimensions)} com categorias (Total + %), "
        f"{len(gen.extra_dimensions)} com detalhes marginais "
        f"({sum(len(d) for d in gen.extra_dimensions.values())} classificações a mais), "
        f"{len(gen.complements)} com tabelas-irmãs "
        f"({sum(len(t) for t in gen.complements.values())} tabelas)."
    ]
    if gen.complement_skipped:
        lines.append(f"{len(gen.complement_skipped)} tabelas-irmãs recusadas:")
        lines += [f"  {kpi} ({table}): {why}" for kpi, table, why in gen.complement_skipped]
    if gen.total_only:
        lines.append(f"{len(gen.total_only)} KPIs só com o Total:")
        lines += [f"  {kpi} ({table}): {why}" for kpi, table, why in gen.total_only]
    if gen.skipped:
        lines.append(f"{len(gen.skipped)} KPIs planejados ficaram de fora:")
        lines += [f"  {kpi} ({table}): {why}" for kpi, table, why in gen.skipped]
    return "\n".join(lines)


# ------------------------------------------------------------------ proposta Total + %

# Classificações que são recortes comuns (filtros), e não o assunto do KPI.
COMMON_FILTERS = {
    "Sexo",
    "Situação do domicílio",
    "Grupo de idade",
    "Grupos de idade",
    "Idade",
    "Cor ou raça",
    "Classe de tamanho da população do município",
    "Localização do domicílio",
    "Referência temporal",
    # Recortes técnicos ou de calendário, que não são o assunto do KPI.
    "Forma de declaração da idade",
    "Mês de ocorrência",
    "Tipo de inspeção",
}
MAX_LISTED = 8


def _top_categories(classification: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Categorias do primeiro nível abaixo do Total (ou do nível mais alto, sem Total)."""
    cats: list[Mapping[str, Any]] = classification.get("Categorias") or []
    if not cats:
        return []
    top = min(int(c.get("NivelIdentacao") or 0) for c in cats)
    has_total = bool(classification.get("CategoriasPermitemObterTotal")) and any(
        int(c.get("NivelIdentacao") or 0) == top and c.get("Nome") == "Total" for c in cats
    )
    level = top + 1 if has_total else top
    return [c for c in cats if int(c.get("NivelIdentacao") or 0) == level]


def propose_dimensions(
    panorama: Panorama, descriptors: Mapping[str, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Dimensão principal proposta para cada KPI (onda Total + %), a partir dos descritores.

    A dimensão principal é a primeira classificação que não é um recorte comum
    (sexo, idade, cor ou raça, situação do domicílio...). Sem ela, o primeiro
    recorte comum. As categorias listadas são as do primeiro nível da hierarquia.
    """
    out = []
    for theme, _sub, kpi in panorama.items():
        desc = descriptors.get(kpi.tabela) or {}
        classes: list[Mapping[str, Any]] = desc.get("Classificacoes") or []
        subject = [c for c in classes if c.get("Nome") not in COMMON_FILTERS]
        candidates = subject or classes
        main: Mapping[str, Any] | None = candidates[0] if candidates else None
        others = [c for c in classes if c is not main]
        row: dict[str, Any] = {
            "theme": theme.label,
            "kpi": kpi.id,
            "label": kpi.label,
            "table": kpi.tabela,
            "classification": None,
            "categories": [],
            "sums": None,
            "has_total": None,
            "others": [f"c{c['Id']} {c['Nome']}" for c in others],
        }
        if main is not None:
            top = _top_categories(main)
            row |= {
                "classification": f"c{main['Id']} {main['Nome']}",
                "categories": [str(c.get("Nome")) for c in top],
                "sums": bool(main.get("CategoriasPodemSerSomadas")),
                "has_total": bool(main.get("CategoriasPermitemObterTotal")),
                "is_subject": bool(subject),
            }
        out.append(row)
    return out


def render_proposal(rows: list[dict[str, Any]], published: set[str]) -> str:
    """Proposta em Markdown, para aprovação do mantenedor."""
    lines = [
        "# Proposta: dimensão principal de cada KPI (onda Total + %)",
        "",
        "<!-- Gerado por `odb panorama propor`; não editar à mão. -->",
        "",
        "Regra do mantenedor (ADR-0010): o KPI é o Total; as categorias da dimensão "
        "principal aparecem como % do Total; as demais dimensões ficam no Total.",
        "",
        "A proposta vem dos descritores oficiais (`configs/catalog/descritores/`). A "
        "dimensão principal é a primeira classificação que não é um recorte comum "
        "(sexo, idade, cor ou raça, situação do domicílio, tamanho do município, "
        "localização, referência temporal). Os recortes comuns seguem como filtros. "
        "**Soma** diz se o IBGE permite somar as categorias (`CategoriasPodemSerSomadas`); "
        "sem soma, o % não é uma partição do Total e o portal mostra o valor de cada "
        "categoria. Para aprovar ou trocar uma linha, basta indicar a tabela e a "
        "classificação desejada.",
        "",
        "| Tema | KPI | Tabela | Estado | Dimensão principal | Categorias (1º nível) | Soma | "
        "Outras classificações |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        cats = r["categories"]
        listed = "; ".join(cats[:MAX_LISTED]) + (
            f"; … (+{len(cats) - MAX_LISTED})" if len(cats) > MAX_LISTED else ""
        )
        dim = r["classification"] or "— (só o Total)"
        if r["classification"] and not r.get("is_subject"):
            dim += " *(recorte comum)*"
        sums = "—" if r["sums"] is None else ("sim" if r["sums"] else "não")
        if r["has_total"] is False:
            sums += " (sem Total)"
        cells = [
            r["theme"],
            r["label"],
            f"[{r['table']}](https://sidra.ibge.gov.br/tabela/{r['table']})",
            "publicado (Total)" if r["kpi"] in published else "pendente",
            dim,
            listed or "—",
            sums,
            "; ".join(r["others"]) or "—",
        ]
        lines.append("| " + " | ".join(c.replace("|", "/") for c in cells) + " |")
    return "\n".join(lines) + "\n"
