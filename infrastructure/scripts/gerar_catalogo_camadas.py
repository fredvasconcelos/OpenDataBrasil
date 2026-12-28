"""Gera o catálogo em camadas de um release (ADR-0046, D8, etapa E1).

Lê a navegação completa do release (``/api/v1/portal/navigation``, por arquivo ou URL) e
grava, na Fábrica, os arquivos imutáveis que a Vitrine só serve:

- ``shell.json`` (L0): temas, contagens e o contador público (ADR-0048);
- ``search.json`` (L1): um registro por indicador, em colunas, para a busca e a barra
  lateral do painel (mesmo conteúdo do ``/portal/index``, sem repetir chaves);
- ``themes/<theme_id>.json`` (L2): o que a prévia e o Sobre mostram de cada indicador;
- ``manifest.json``: SHA-256 e tamanho de cada arquivo.

Com ``--macrotemas`` (configs/catalog/assunto-macrotema.toml, ADR-0050), cada tema da carga
(assunto SIDRA) entra num macrotema, o tema principal do portal; os assuntos marcados em
``[[divisoes]]`` ("Geral") viram um subtema por pesquisa, lida dos descritores oficiais
(``--descritores``). Assunto ou pesquisa sem entrada faz a geração falhar.

O detalhe completo de um indicador (L3) continua em ``/api/v1/kpis/{id}``, sob demanda.
Leitura e escrita só no destino indicado; não altera release, Gold nem catálogo.

Uso:
    python gerar_catalogo_camadas.py --navegacao nav.json --destino /catalogo \
        [--contador contador-publico.json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tomllib
import unicodedata
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = "odb-catalogo/1"
SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
RELEASE_ID = re.compile(r"^[0-9a-f-]{36}$")
KPI_COLS = ["kpi_id", "label", "subtheme", "table", "name", "description"]
PLANNED_COLS = ["kpi_id", "label", "subtheme", "table", "survey", "filters", "note"]


def dumps(data: Any) -> bytes:
    """JSON compacto e estável (mesma entrada → mesmos bytes)."""
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def only_if_different(value: str | None, label: str) -> str | None:
    """Nome e descrição só entram quando diferem do rótulo."""
    return None if not value or value == label else value


def norm(text: str) -> str:
    """Compara rótulos sem espaços extras nem maiúsculas."""
    return " ".join(text.split()).casefold()


def slug(text: str) -> str:
    """Identificador ASCII do subtema criado na divisão: "Censo Demográfico" → censo_demografico."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", plain.lower()).strip("_")[:50]


def subtheme_table(sub: dict[str, Any]) -> str:
    """Tabela SIDRA de um subtema (da carga integral: um subtema por tabela)."""
    for kpi in sub.get("kpis", []):
        table = (kpi.get("source") or {}).get("source_table_id") or kpi.get("source_table_id")
        if table:
            return str(table)
    return str(sub.get("subtheme_id", "")).removeprefix("t")


def apply_macrothemes(  # noqa: PLR0912 - um ramo por origem do tema (curado, divisão, assunto)
    nav: dict[str, Any], config: dict[str, Any], survey_of: Callable[[str], str | None]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Divide os assuntos configurados por pesquisa e põe cada tema num macrotema."""
    ids = [m["id"] for m in config["macrotemas"]]
    by_subject: dict[str, str] = {}
    for macro in config["macrotemas"]:
        for subject in macro["assuntos"]:
            if norm(subject) in by_subject:
                raise ValueError(f"assunto em dois macrotemas: {subject!r}")
            by_subject[norm(subject)] = macro["id"]
    divisions = {
        norm(d["assunto"]): {norm(k): v for k, v in d["macrotema_por_pesquisa"].items()}
        for d in config.get("divisoes", [])
    }
    # Temas curados (panorama) num release combinado com a carga integral: o mapa é por
    # id e o rótulo curado fica (D-11 do plano-merge-sidra-integral.md, revista em 07/12:
    # "Principais indicadores" repetido em 21 temas não se distinguia na lista plana do
    # painel).
    curated = {t["tema"]: t["macrotema"] for t in config.get("temas_curados", [])}
    themes: list[dict[str, Any]] = []
    macro_of: dict[str, str] = {}
    missing: list[str] = []
    for theme in nav.get("themes", []):
        key = norm(theme["label"])
        if theme["theme_id"] in curated:
            themes.append(theme)
            macro_of[theme["theme_id"]] = curated[theme["theme_id"]]
        elif key in divisions:
            groups: dict[str, list[dict[str, Any]]] = {}
            for sub in theme.get("subthemes", []):
                table = subtheme_table(sub)
                survey = (survey_of(table) or "").strip()
                if norm(survey) not in divisions[key]:
                    missing.append(
                        f"{theme['label']} / tabela {table} ({survey or 'sem pesquisa'})"
                    )
                    continue
                groups.setdefault(survey, []).append(sub)
            for survey, subs in groups.items():
                new_id = f"{theme['theme_id']}_{slug(survey)}"
                themes.append({**theme, "theme_id": new_id, "label": survey, "subthemes": subs})
                macro_of[new_id] = divisions[key][norm(survey)]
        elif key in by_subject:
            themes.append(theme)
            macro_of[theme["theme_id"]] = by_subject[key]
        else:
            missing.append(theme["label"])
    if missing:
        raise ValueError("sem macrotema: " + "; ".join(missing))
    unknown = set(macro_of.values()) - set(ids)
    if unknown:
        raise ValueError(f"macrotema inexistente na configuração: {sorted(unknown)}")
    macros = [
        {
            "id": m["id"],
            "label": m["label"],
            "themes": [t["theme_id"] for t in themes if macro_of[t["theme_id"]] == m["id"]],
        }
        for m in config["macrotemas"]
    ]
    return {**nav, "themes": themes}, [m for m in macros if m["themes"]]


def merge_homonyms(
    nav: dict[str, Any], macros: list[dict[str, Any]], curated: set[str]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Funde no tema curado o assunto nativo de mesmo nome no mesmo macrotema.

    D-11 (plano-merge-sidra-integral.md, revista em 14/12): o nativo cujo id colidia com um
    curado ganhou o prefixo ``sidra_``, mas manteve o nome, e o painel listava dois
    "Meio ambiente". O tema curado fica com o id, o nome e os subtemas dele primeiro; os
    subtemas do nativo vêm depois. Nenhum KPI muda de lugar fora do macrotema.
    """
    by_id = {t["theme_id"]: t for t in nav.get("themes", [])}
    absorbed: dict[str, str] = {}
    for macro in macros:
        for cid in macro["themes"]:
            if cid not in curated:
                continue
            for nid in macro["themes"]:
                if (
                    nid != cid
                    and nid not in curated
                    and nid not in absorbed
                    and norm(by_id[nid]["label"]) == norm(by_id[cid]["label"])
                ):
                    absorbed[nid] = cid
    if not absorbed:
        return nav, macros
    extra: dict[str, list[dict[str, Any]]] = {}
    for nid, cid in absorbed.items():
        extra.setdefault(cid, []).extend(by_id[nid].get("subthemes", []))
    themes = []
    for theme in nav.get("themes", []):
        if theme["theme_id"] in absorbed:
            continue
        subs = [*theme.get("subthemes", []), *extra.get(theme["theme_id"], [])]
        ids = [s["subtheme_id"] for s in subs]
        if len(ids) != len(set(ids)):
            raise ValueError(f"subtema repetido ao fundir em {theme['theme_id']!r}")
        themes.append({**theme, "subthemes": subs})
    merged = [{**m, "themes": [t for t in m["themes"] if t not in absorbed]} for m in macros]
    return {**nav, "themes": themes}, merged


# ------------------------------------------------- rótulos (ADR-0051, D-9 do merge)

SURVEY_SHORT = {
    "Censo Demográfico": "Censo",
    "Contagem da População": "Contagem",
    "Censo Agropecuário": "Censo Agro",
    "Pesquisa Nacional de Saúde": "PNS",
    "Pesquisa Nacional de Saúde do Escolar": "PeNSE",
    "Pesquisa Nacional por Amostra de Domicílios": "PNAD",
    "Pesquisa Nacional por Amostra de Domicílios Contínua": "PNAD Contínua",
    "Pesquisa Nacional por Amostra de Domicílios Contínua anual": "PNAD Contínua anual",
    "Pesquisa Nacional por Amostra de Domicílios Contínua trimestral": "PNAD Contínua trimestral",
    "Pesquisa Nacional por Amostra de Domicílios Contínua mensal": "PNAD Contínua mensal",
    "Pesquisa Anual de Serviços": "PAS",
    "Pesquisa Anual de Comércio": "PAC",
    "Pesquisa Anual da Indústria da Construção": "PAIC",
    "Pesquisa Industrial Anual - Empresa": "PIA-Empresa",
    "Pesquisa Industrial Anual - Produto": "PIA-Produto",
    "Pesquisa Industrial Mensal - Dados Gerais": "PIM-DG",
    "Pesquisa Industrial Mensal - Produção Física": "PIM-PF",
    "Pesquisa Nacional de Saneamento Básico": "PNSB",
    "Pesquisa de Informações Básicas Municipais": "MUNIC",
    "Pesquisa de Orçamentos Familiares": "POF",
    "Pesquisa Estatísticas do Registro Civil": "Registro Civil",
    "Pesquisa Mensal de Emprego": "PME",
    "Pesquisa Mensal de Comércio": "PMC",
    "Pesquisa Mensal de Serviços": "PMS",
    "Pesquisa de Inovação": "PINTEC",
    "Cadastro Central de Empresas": "CEMPRE",
    "Objetivos de Desenvolvimento Sustentável": "ODS",
    "Indicadores de Desenvolvimento Sustentável": "IDS",
}
_CONNECTIVES = {"e", "de", "da", "do", "das", "dos", "a", "o", "as", "os", "em", "no", "na", "por"}
_MAX_QUALIFIER = 400  # sem corte no dado; a interface abrevia


_ODS_HEAD = re.compile(r"Indicador\s+(\d+(?:\.[0-9A-Za-z]+)+)")


_RATE = {
    "dia",
    "mês",
    "ano",
    "hora",
    "semana",
    "habitante",
    "habitantes",
    "mil",
    "cem",
    "100",
    "1000",
    "1.000",
    "100.000",
    "hectare",
    "km²",
    "pessoa",
    "domicílio",
    "trabalhador",
}
_CUT = re.compile(r"(,?)(?:\s+|(?<=,))(?:por|segundo)\s+")  # ",por" sem espaço (5001)


def _cut_at(head: str, label: str = "") -> int | None:
    """Onde começam os recortes: no primeiro "por"/"segundo" que não é da variável.

    Revisão de 08/12: em "Mulheres atendidas por médico no último parto, por cor ou
    raça" o "por médico" pertence ao rótulo (a variável oficial), e os recortes começam
    no ", por" seguinte.
    """
    low = " ".join(label.casefold().split())
    for m in _CUT.finditer(head):
        nxt = head[m.end() :].split(" ", 1)[0]
        if nxt.casefold().strip(",;") in _RATE:
            continue  # "volume de água tratada por dia": taxa, não recorte (7466)
        before = head[: m.start()].split()[-2:]
        piece = " ".join([*before, head[m.start() : m.end()].strip(", "), nxt]).casefold()
        if not low or piece not in low:
            return m.start()
    return None


def _title_parts(
    title: str, label: str = "", dims: list[str] | None = None
) -> tuple[str, str, str]:
    """Título SIDRA → (cabeça, recortes "por …", sufixo " - …").

    Nos indicadores ODS ("Indicador 2.3.1 - Volume de produção …") a cabeça é só o
    código e o nome vem depois do hífen: o nome vira a cabeça e o código, o sufixo.
    """
    head, _, suffix = title.partition(" - ")
    ods = _ODS_HEAD.fullmatch(head.strip())
    if ods and suffix.strip():
        name, cuts, _ = _title_parts(suffix.strip(), label, dims)
        return name, cuts, f"ODS {ods.group(1)}"
    at = _cut_by_dims(head, dims) if dims else None
    at = _cut_at(head, label) if at is None else at
    if at is None:
        return head.strip(), "", suffix.strip()
    rest = _CUT.sub("", head[at:], count=1)
    return head[:at].strip(), rest.strip(), suffix.strip()


def _middles(texts: list[str]) -> list[str]:
    """O trecho contíguo de cada texto que não é prefixo nem sufixo comum a todos."""
    words = [t.split() for t in texts]
    low = [[w.casefold().strip(",;") for w in ws] for ws in words]
    shortest = min((len(ws) for ws in low), default=0)
    pre = 0
    while pre < shortest and len({ws[pre] for ws in low}) == 1:
        pre += 1
    suf = 0
    while suf < shortest - pre and len({ws[-1 - suf] for ws in low}) == 1:
        suf += 1
    out = []
    for ws in words:
        mid = ws[pre : len(ws) - suf]
        while mid and mid[0].casefold().strip(",;") in _CONNECTIVES:
            mid = mid[1:]
        while mid and mid[-1].casefold().strip(",;") in _CONNECTIVES:
            mid = mid[:-1]
        text = " ".join(mid).strip(" ,;")
        if len(text) > _MAX_QUALIFIER:
            text = text[:_MAX_QUALIFIER].rsplit(" ", 1)[0] + "…"
        out.append(text)
    return out


def _years(periods: list[str]) -> str:
    years = sorted({p[:4] for p in periods if re.match(r"\d{4}", p)})
    if not years:
        return ""
    return years[0] if years[0] == years[-1] else f"{years[0]}\u2013{years[-1]}"


def _periodicity(periods: list[str]) -> str:
    sample = periods[-1] if periods else ""
    if re.fullmatch(r"\d{6}", sample):
        return "mensal"
    if "T" in sample:
        return "trimestral"
    if "S" in sample:
        return "semestral"
    return "anual" if re.fullmatch(r"\d{4}", sample) else ""


def _strip_label(head: str, label: str) -> str:
    """Tira do início do título a própria variável (já é o rótulo do grupo)."""
    words, lab = head.split(), label.split()
    n = 0
    while n < min(len(words), len(lab)) and words[n].casefold().strip(",;") == lab[n].casefold():
        n += 1
    return " ".join(words[n:]) if n == len(lab) else head


def _lists_the_label(head: str, label: str) -> bool:
    """A cabeça enumera variáveis e uma delas é a do rótulo (revisão de 08/12, 6817).

    "Número de empresas gazelas, pessoal ocupado total, …, salário médio mensal" com o
    rótulo "Salário médio mensal …": o trecho que difere entre irmãs é a lista do que a
    tabela mede, e não universo.
    """
    start = " ".join(label.casefold().split()[:3])
    items = [i.strip() for i in re.split(r",\s+|\s+e\s+", head.casefold())]
    return head.count(",") >= 2 and any(i.startswith(start) for i in items if i)  # noqa: PLR2004


def _variable_list(text: str, label: str) -> bool:
    """O trecho que difere entre irmãs é nome de variável, e não universo.

    Exemplos: "Número de estabelecimentos e Área dos …", "… e Escore Geral …",
    "e o Escore Geral …" (revisão do mantenedor de 08/12).
    """
    low = text.casefold().strip()
    lab = label.casefold()
    if lab and lab in low:
        return True
    if re.match(r"e\s", low):
        return True
    return bool(re.search(r"(?:,|\se)\s+(?:o\s+|a\s+)?[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõç]", text))


_MIN_ENUM_WORDS = 8
_YEAR_TAIL = re.compile(r"\s*\(\d{4}(?:\s*[-\u2013]\s*\d{4})?\)\s*$")


def _lower_first(text: str) -> str:
    """Minúscula inicial, menos em sigla ("CNAE", "UF")."""
    return text[:1].lower() + text[1:] if text[1:2].islower() else text


def _cuts_from_dims(dims: list[str]) -> str:
    """Recortes pelas classificações do descritor: "por cor ou raça e situação do domicílio"."""
    names = [_lower_first(d.strip()) for d in dims if d.strip()]
    if not names:
        return ""
    return "por " + (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " e " + names[-1])


_ARTICLE = re.compile(r"^(?:as|os|a|o)\s+", re.I)


def _cut_by_dims(head: str, dims: list[str]) -> int | None:
    """Posição do "por"/"segundo" que introduz a primeira classificação da tabela."""
    starts = [" ".join(_ARTICLE.sub("", d.casefold()).split()[:2]) for d in dims if d.strip()]
    for m in _CUT.finditer(head):
        after = " ".join(_ARTICLE.sub("", head[m.end() :].casefold()).split()[:2])
        if any(after.startswith(x) or x.startswith(after) for x in starts if x):
            return m.start()
    return None


def _cuts(text: str) -> str:
    """Recortes completos ("por X, Y e Z"), sem o ano entre parênteses no fim."""
    text = _YEAR_TAIL.sub("", text).strip(" ,;")
    if not text:
        return ""
    contracted = re.match(r"(as|os|a|o)\s+(.*)", text, re.S)
    if contracted:  # "por as divisões" → "pelas divisões"
        return f"pel{contracted.group(1)} {contracted.group(2)}"
    return "por " + text


def _universe(heads: list[str], raw_heads: list[str], label: str) -> list[str]:
    """Trecho do título que difere entre irmãs, quando é universo (e não variável)."""
    uni = _middles(heads)
    if any(_variable_list(v, label) for v in uni) or len(set(uni)) <= 1:
        return ["" for _ in heads]
    return [
        ""
        if _lists_the_label(raw, label)
        and v.count(",") >= 2  # noqa: PLR2004
        and len(v.split()) >= _MIN_ENUM_WORDS
        else v
        for raw, v in zip(raw_heads, uni, strict=True)
    ]


def qualifiers(
    members: list[dict[str, Any]], label: str = "", flags: list[str] | None = None
) -> list[str]:
    """Menor qualificador que distingue cada membro do grupo (ADR-0051, R4).

    Critérios, na ordem e só quando distinguem os que ainda colidem: pesquisa; universo
    (trecho contíguo do título que difere entre eles, sem a variável; não vale quando o
    trecho é nome de variável) junto com os recortes completos ("por …", com todas as
    classificações da tabela; revisão do mantenedor de 08/12), cada um só quando varia;
    edição (sufixo do título),
    periodicidade e, por último, "tabela N". Unidade não qualifica (08/12).
    O ano nunca é qualificador
    sozinho: se só os anos distinguem, o membro leva "tabela N" com os anos e entra em
    ``flags`` como candidato a série única (ADR-0052); sem nenhuma diferença, como irmãs
    idênticas (famílias da ADR-0046). Cada critério é calculado só entre os membros ainda
    iguais.
    """
    split = [_title_parts(m["title"], label, m.get("dims")) for m in members]

    def cuts_of(i: int) -> str:
        """Recortes da tabela: as classificações do descritor (revisão de 08/12).

        O "por …" do título vale no lugar delas quando menciona todas, porque é mais
        específico ("da pessoa responsável pelos cuidados de saúde da criança"); sem
        classificação, não há recorte. Sem ``dims`` (fixtures antigas), vale o título.
        """
        if "dims" not in members[i]:
            return _cuts(split[i][1])
        dims = [d for d in members[i]["dims"] if d.strip()]
        titled = _cuts(split[i][1])
        low = _ARTICLE.sub("", titled.removeprefix("por ").casefold())
        if (
            dims
            and titled
            and all(" ".join(_ARTICLE.sub("", d.casefold()).split()[:2]) in low for d in dims)
        ):
            return titled
        return _cuts_from_dims(dims)

    heads = [_strip_label(h, label) for h, _, _ in split]

    def survey(i: int) -> str:
        name = str(members[i]["survey"]).strip()
        return str(SURVEY_SHORT.get(name, name))

    def universe_and_cuts(ix: list[int]) -> list[str]:
        """Universo e recortes completos, cada um só quando varia entre os membros."""
        uni = _universe([heads[i] for i in ix], [split[i][0] for i in ix], label)
        cuts = [cuts_of(i) for i in ix]
        titled = [_cuts(split[i][1]) for i in ix]
        if len(set(titled)) > len(set(cuts)):
            cuts = titled  # mesma classificação, outro nível: o título distingue mais
        if len(set(cuts)) <= 1:
            cuts = ["" for _ in ix]
        elif len(set(cuts)) == len(ix):
            uni = ["" if len(v.split()) == 1 else v for v in uni]  # "idade" solto (3394)
        return [" · ".join(x for x in pair if x) for pair in zip(uni, cuts, strict=True)]

    criteria: list[Callable[[list[int]], list[str]]] = [
        lambda ix: [survey(i) for i in ix],
        universe_and_cuts,
        lambda ix: [split[i][2] for i in ix],
        lambda ix: [_periodicity(members[i]["periods"]) for i in ix],
    ]
    parts: list[list[str]] = [[] for _ in members]

    def pending() -> list[list[int]]:
        keys: dict[str, list[int]] = {}
        for i, p in enumerate(parts):
            keys.setdefault(" · ".join(p), []).append(i)
        return [ix for ix in keys.values() if len(ix) > 1]

    def title_level() -> None:
        """Mesma classificação, outro nível ("divisões" ou "divisões, grupos e classes").

        O trecho do título, mais específico, toma o lugar do nome da classificação.
        """
        for ix in pending():
            titled = [_cuts(split[i][1]) for i in ix]
            if len(set(titled)) > 1:
                for i, v in zip(ix, titled, strict=True):
                    parts[i] = [x for x in parts[i] if x != cuts_of(i)] + ([v] if v else [])

    for criterion in criteria:
        clusters = pending()
        if not clusters:
            break
        for ix in clusters:
            values = criterion(ix)
            if len(set(values)) > 1:
                for i, v in zip(ix, values, strict=True):
                    if v:
                        parts[i].append(v)
        if criterion is universe_and_cuts:
            title_level()
    for ix in pending():
        years = [_years(members[i]["periods"]) for i in ix]
        by_years = len(set(years)) > 1
        for i, y in zip(ix, years, strict=True):
            parts[i].append(f"tabela {members[i]['table']}" + (f", {y}" if by_years and y else ""))
            if flags is not None:
                flags[i] = "serie_candidata" if by_years else "irmas_sem_diferenca"
    for i, p in enumerate(parts):
        if not p:  # sem nada que o distinga dos outros: mostra o que a tabela divide
            p.append(cuts_of(i) or f"tabela {members[i]['table']}")
    return [" · ".join(p) for p in parts]


def _kpi_classes(
    kpi: dict[str, Any], table: str, classes_of: Callable[[str], list[str] | None] | None
) -> list[str]:
    """Classificações do KPI: as do descritor, menos a classificação de medida (ADR-0053).

    Num KPI de medida por categoria (``_m<categoria>``) a classificação de medida virou
    o próprio indicador; ficam só as que ele expõe.
    """
    exposed = [d.get("full_label") or d.get("label") or "" for d in kpi.get("dimensions") or []]
    official = classes_of(table) if classes_of else None
    if official is None:
        return exposed
    if re.search(r"_m\d+$", kpi.get("kpi_id", "")):
        seen = {e.casefold() for e in exposed}
        return [c for c in official if c.casefold() in seen]
    return official


def apply_labels(
    nav: dict[str, Any],
    curated: set[str],
    survey_of: Callable[[str], str | None],
    classes_of: Callable[[str], list[str] | None] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Tira o título da tabela da navegação dos temas nativos (ADR-0051, R1 a R5).

    Em cada tema nativo, os KPIs com o mesmo rótulo (a variável oficial) formam um
    subtema com esse rótulo, e cada KPI mostra só o qualificador mínimo; os KPIs sem
    colisão ficam no subtema "Indicadores". O nome oficial e o título da tabela seguem
    no campo ``name`` (busca e ⓘ). Os temas curados não mudam.
    """
    themes = []
    report: dict[str, Any] = {"grupos": 0, "kpis_em_grupos": 0, "sozinhos": 0, "tabela_n": []}
    samples: list[dict[str, str]] = []
    for theme in nav.get("themes", []):
        if theme["theme_id"] in curated:
            themes.append(theme)
            continue
        groups: dict[str, list[dict[str, Any]]] = {}
        for sub in theme.get("subthemes", []):
            for kpi in sub.get("kpis", []):
                table = subtheme_table({"kpis": [kpi], "subtheme_id": sub["subtheme_id"]})
                member = {
                    "kpi": kpi,
                    "title": sub["label"],
                    "table": table,
                    "survey": survey_of(table) or "",
                    "periods": kpi.get("periods", []),
                    "unit": kpi.get("unit"),
                    "dims": _kpi_classes(kpi, table, classes_of),
                }
                groups.setdefault(" ".join(kpi["label"].split()), []).append(member)
        singles, grouped = [], []
        for label, members in sorted(groups.items(), key=lambda kv: kv[0].casefold()):
            official = [
                {**m["kpi"], "name": f"{m['kpi']['label']} — {m['title']}"} for m in members
            ]
            if len(members) == 1:
                singles.append(official[0])
                report["sozinhos"] += 1
                continue
            flags = ["" for _ in members]
            quals = qualifiers(members, label, flags)
            digest = hashlib.sha256(f"{theme['theme_id']}|{label}".encode()).hexdigest()[:12]
            grouped.append(
                {
                    "subtheme_id": f"g{digest}",
                    "label": label,
                    "kpis": [{**k, "label": q} for k, q in zip(official, quals, strict=True)],
                    "planned": [],
                }
            )
            report["grupos"] += 1
            report["kpis_em_grupos"] += len(members)
            for m, q, f in zip(members, quals, flags, strict=True):
                if "tabela " in q:
                    report["tabela_n"].append([theme["label"], label, q, m["title"]])
                if f:
                    report.setdefault(f, []).append([theme["label"], label, m["table"], m["title"]])
                samples.append(
                    {
                        "assunto": theme["label"],
                        "rotulo": label,
                        "qualificador": q,
                        "titulo": m["title"],
                        "tabela": m["table"],
                        "pesquisa": m["survey"],
                        "marca": f,
                    }
                )
        subs = (
            [
                {
                    "subtheme_id": f"{theme['theme_id']}_ind",
                    "label": "Indicadores",
                    "kpis": singles,
                    "planned": [],
                }
            ]
            if singles
            else []
        ) + grouped
        planned = [s for s in theme.get("subthemes", []) if s.get("planned") and not s.get("kpis")]
        themes.append({**theme, "subthemes": subs + planned})
    report["amostra"] = samples
    return {**nav, "themes": themes}, report


def load_surveys(index_path: Path, root: Path) -> Callable[[str], str | None]:
    """Pesquisa de cada tabela, lida sob demanda dos descritores oficiais (índice da Fábrica)."""
    paths: dict[str, Path] = {}
    for relative in json.loads(index_path.read_text(encoding="utf-8")):
        found = re.search(r"/t(\d+)/", relative)
        if found:
            paths[found.group(1)] = root / relative
    cache: dict[str, str | None] = {}

    def survey_of(table: str) -> str | None:
        if table not in cache:
            path = paths.get(table)
            cache[table] = (
                json.loads(path.read_text(encoding="utf-8")).get("Pesquisa") if path else None
            )
        return cache[table]

    return survey_of


def survey_resolver(
    config: dict[str, Any], survey_of: Callable[[str], str | None]
) -> tuple[list[dict[str, Any]], Callable[[str], tuple[int | None, str]]]:
    """Entradas de ``configs/catalog/pesquisas.toml`` e a pesquisa de cada tabela (ADR-0058).

    A tabela de fora do SIDRA entra pela lista ``tabelas``; a do SIDRA, pelo nome da pesquisa
    no descritor oficial (``nomes_sidra``; vários nomes formam uma família).
    """
    entries: list[dict[str, Any]] = config.get("pesquisas", [])
    by_name: dict[str, int] = {}
    by_table: dict[str, int] = {}
    for i, entry in enumerate(entries):
        if not SAFE_ID.match(str(entry.get("id", ""))):
            raise ValueError(f"id de pesquisa inválido: {entry.get('id')!r}")
        for name in entry.get("nomes_sidra", []):
            if norm(name) in by_name:
                raise ValueError(f"nome do SIDRA em duas pesquisas: {name!r}")
            by_name[norm(name)] = i
        for table in entry.get("tabelas", []):
            if table in by_table:
                raise ValueError(f"tabela em duas pesquisas: {table!r}")
            by_table[table] = i

    def resolve(table: str) -> tuple[int | None, str]:
        if table in by_table:
            return by_table[table], table
        name = (survey_of(table) or "").strip()
        return (by_name.get(norm(name)) if name else None), name

    return entries, resolve


def add_surveys(
    search: dict[str, Any],
    entries: list[dict[str, Any]],
    resolve: Callable[[str], tuple[int | None, str]],
) -> dict[str, Any]:
    """Põe a pesquisa de origem em cada indicador da L1 (ADR-0058).

    Acrescenta a coluna ``survey`` (posição na lista ``surveys``) e a lista das pesquisas
    presentes, na ordem da configuração. Indicador sem pesquisa mapeada faz a geração falhar.
    """
    cols: list[str] = search["kpis"]["cols"]
    if "survey" in cols:
        raise ValueError("a L1 já tem a coluna survey")
    table_col = cols.index("table")
    found: list[int] = []
    missing: set[str] = set()
    for row in search["kpis"]["rows"]:
        table = str(row[table_col])
        index, name = resolve(table)
        if index is None:
            missing.add(f"tabela {table} ({name or 'sem descritor'})")
            found.append(-1)
        else:
            found.append(index)
    if missing:
        raise ValueError("sem pesquisa em pesquisas.toml: " + "; ".join(sorted(missing)))
    used = sorted(set(found))
    position = {index: pos for pos, index in enumerate(used)}
    surveys = [
        {
            "id": entries[i]["id"],
            "label": entries[i]["rotulo"],
            "short": entries[i].get("sigla", ""),
            "institution": entries[i].get("instituicao", ""),
            "compilation": bool(entries[i].get("compilacao", False)),
            "names": list(entries[i].get("nomes_sidra", [])),
        }
        for i in used
    ]
    rows = [[*row, position[i]] for row, i in zip(search["kpis"]["rows"], found, strict=True)]
    return {**search, "surveys": surveys, "kpis": {"cols": [*cols, "survey"], "rows": rows}}


def load_classifications(index_path: Path, root: Path) -> Callable[[str], list[str] | None]:
    """Nomes das classificações de cada tabela, pelo descritor oficial (revisão de 08/12).

    É o descritor que separa o objetivo da tabela (variáveis) das características pelas
    quais ele é dividido (classificações); tabela sem classificação não tem recorte.
    """
    paths: dict[str, Path] = {}
    for relative in json.loads(index_path.read_text(encoding="utf-8")):
        found = re.search(r"/t(\d+)/", relative)
        if found:
            paths[found.group(1)] = root / relative
    cache: dict[str, list[str] | None] = {}

    def classes_of(table: str) -> list[str] | None:
        if table not in cache:
            path = paths.get(table)
            data = json.loads(path.read_text(encoding="utf-8")) if path else None
            cache[table] = (
                [str(c.get("Nome", "")) for c in data.get("Classificacoes") or []]
                if isinstance(data, dict)
                else None
            )
        return cache[table]

    return classes_of


def iter_kpis(node: Any) -> Any:
    """Todos os KPIs da navegação (objetos com `kpi_id`), em qualquer profundidade."""
    if isinstance(node, dict):
        if "kpi_id" in node:
            yield node
        for value in node.values():
            yield from iter_kpis(value)
    elif isinstance(node, list):
        for value in node:
            yield from iter_kpis(value)


def display_of(unit: str | None, by_unit: dict[str, Any]) -> dict[str, Any] | None:
    """Bloco ``display`` da ADR-0047, D8.2 (o mesmo da API); ``None`` sem entrada."""
    entry = by_unit.get(unit or "")
    if entry is None:
        return None
    return {
        "unit_published": unit,
        "unit_base": entry.get("plural"),
        "factor": entry.get("fator"),
        "kind": entry["tipo"],
        "abbreviate": bool(entry["abreviar"]),
        "rule_version": "exibicao-valores/1",
    }


def check_units(nav: dict[str, Any], config: dict[str, Any]) -> None:
    """ADR-0047, D2: toda unidade do release precisa estar em configs/catalog/unidades.toml.

    Uma unidade nova exige revisão (tipo, fator, se abrevia) antes do release; sem ela, a
    geração falha e lista as unidades que faltam, com quantos KPIs e um exemplo de cada.
    """
    known = {unit["publicada"] for unit in config.get("unidades", [])}
    missing: dict[str, list[str]] = {}
    for kpi in iter_kpis(nav):
        unit = kpi.get("unit")
        if unit and unit not in known:
            missing.setdefault(unit, []).append(kpi["kpi_id"])
    if missing:
        lines = [
            f"{unit!r}: {len(ids)} KPIs (ex.: {ids[0]})" for unit, ids in sorted(missing.items())
        ]
        raise SystemExit(
            "unidades sem entrada em unidades.toml (ADR-0047, D2):\n" + "\n".join(lines)
        )


def build_layers(
    nav: dict[str, Any],
    contador: dict[str, Any] | None,
    now: datetime | None = None,
    macros: list[dict[str, Any]] | None = None,
    units: dict[str, Any] | None = None,
    *,
    surveys: tuple[list[dict[str, Any]], Callable[[str], tuple[int | None, str]]] | None = None,
) -> dict[str, Any]:
    """Monta as camadas a partir da navegação. Chave: caminho relativo; valor: objeto JSON.

    Com ``units`` (``configs/catalog/unidades.toml``), cada KPI do L2 leva o bloco ``display``
    da ADR-0047, D8.2, igual ao da API. Com ``surveys`` (``survey_resolver``), a L1 leva a
    pesquisa de origem de cada indicador (ADR-0058).
    """
    by_unit = {u["publicada"]: u for u in (units or {}).get("unidades", [])}
    release = nav.get("release_id") or ""
    if not RELEASE_ID.match(release):
        raise ValueError(f"release_id inválido: {release!r}")
    when = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    base = {"schema": SCHEMA, "release_id": release, "generated_at": when}
    themes_out: list[dict[str, Any]] = []
    subthemes: list[dict[str, Any]] = []
    kpi_rows: list[list[Any]] = []
    planned_rows: list[list[Any]] = []
    shell_themes: list[dict[str, Any]] = []
    theme_files: dict[str, Any] = {}
    tables: set[str] = set()
    for ti, theme in enumerate(nav.get("themes", [])):
        theme_id = theme["theme_id"]
        if not SAFE_ID.match(theme_id):
            raise ValueError(f"theme_id inválido para arquivo: {theme_id!r}")
        themes_out.append(
            {"theme_id": theme_id, "label": theme["label"], "filters": theme.get("filters", [])}
        )
        caveats: list[str] = []
        caveat_index: dict[str, int] = {}
        details: dict[str, Any] = {}
        n_kpis = n_planned = 0
        for sub in theme.get("subthemes", []):
            si = len(subthemes)
            subthemes.append(
                {"theme": ti, "subtheme_id": sub["subtheme_id"], "label": sub["label"]}
            )
            for kpi in sub.get("kpis", []):
                source = kpi.get("source") or {}
                table = source.get("source_table_id") or kpi.get("source_table_id") or ""
                tables.add(table)
                label = kpi["label"]
                kpi_rows.append(
                    [
                        kpi["kpi_id"],
                        label,
                        si,
                        table,
                        only_if_different(kpi.get("name"), label),
                        only_if_different(kpi.get("description"), label),
                    ]
                )
                n_kpis += 1
                refs = []
                for text in kpi.get("caveats", []):
                    if text not in caveat_index:
                        caveat_index[text] = len(caveats)
                        caveats.append(text)
                    refs.append(caveat_index[text])
                details[kpi["kpi_id"]] = {
                    "unit": kpi.get("unit"),
                    **({"display": display_of(kpi.get("unit"), by_unit)} if by_unit else {}),
                    "periods": kpi.get("periods", []),
                    "map_levels": kpi.get("map_levels", []),
                    "dimensions": [d.get("label") for d in kpi.get("dimensions", [])],
                    "reference_url": source.get("reference_url"),
                    "license_id": source.get("license_id"),
                    "caveats": refs,
                }
            for item in sub.get("planned", []):
                planned_rows.append(
                    [
                        item["kpi_id"],
                        item["label"],
                        si,
                        item.get("source_table_id"),
                        item.get("survey"),
                        item.get("filters", []),
                        item.get("note"),
                    ]
                )
                n_planned += 1
        shell_themes.append(
            {
                "theme_id": theme_id,
                "label": theme["label"],
                "kpis": n_kpis,
                "planned": n_planned,
                "subthemes": len(theme.get("subthemes", [])),
            }
        )
        theme_files[f"themes/{theme_id}.json"] = {
            **base,
            "theme_id": theme_id,
            "caveats": caveats,
            "kpis": details,
        }
    tables.discard("")
    position = {t["theme_id"]: i for i, t in enumerate(themes_out)}
    counts_by_theme = {t["theme_id"]: t for t in shell_themes}
    shell = {
        **base,
        "macrothemes": [
            {
                "id": m["id"],
                "label": m["label"],
                "themes": m["themes"],
                "kpis": sum(counts_by_theme[t]["kpis"] for t in m["themes"]),
                "planned": sum(counts_by_theme[t]["planned"] for t in m["themes"]),
            }
            for m in macros or []
        ],
        "scope": nav.get("scope"),
        "counts": {
            "kpis": len(kpi_rows),
            "planned": len(planned_rows),
            "themes": len(themes_out),
            "subthemes": len(subthemes),
            "tables": len(tables),
        },
        "themes": shell_themes,
        "contador": contador,
    }
    search = {
        **base,
        "scope": nav.get("scope"),
        "dimension_order": nav.get("dimension_order", []),
        "themes": themes_out,
        "macrothemes": [
            {"id": m["id"], "label": m["label"], "themes": [position[t] for t in m["themes"]]}
            for m in macros or []
        ],
        "subthemes": subthemes,
        "kpis": {"cols": KPI_COLS, "rows": kpi_rows},
        "planned": {"cols": PLANNED_COLS, "rows": planned_rows},
    }
    if surveys is not None:
        search = add_surveys(search, *surveys)
    return {"shell.json": shell, "search.json": search, **theme_files}


def write_layers(layers: dict[str, Any], destination: Path) -> Path:
    """Grava as camadas em <destino>/<release_id>/ e o manifesto com SHA-256."""
    release = str(layers["shell.json"]["release_id"])
    root: Path = destination / release
    files: dict[str, dict[str, Any]] = {}
    for relative, data in sorted(layers.items()):
        raw = dumps(data)
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(raw)
        tmp.replace(path)
        files[relative] = {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
    manifest = {
        "schema": SCHEMA,
        "release_id": release,
        "generated_at": layers["shell.json"]["generated_at"],
        "files": files,
    }
    (root / "manifest.json").write_bytes(dumps(manifest))
    return root


def read_navigation(source: str) -> dict[str, Any]:
    """Arquivo local ou URL http(s) da API (rede interna da Fábrica)."""
    if source.startswith(("http://", "https://")):
        with urllib.request.urlopen(source, timeout=300) as response:  # noqa: S310
            data: dict[str, Any] = json.loads(response.read())
            return data
    loaded: dict[str, Any] = json.loads(Path(source).read_text(encoding="utf-8"))
    return loaded


def main() -> None:
    """Gera as camadas e imprime o resumo."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--navegacao", required=True, help="arquivo ou URL de /portal/navigation")
    parser.add_argument("--destino", type=Path, required=True)
    parser.add_argument("--contador", type=Path, help="contador-publico.json (ADR-0048)")
    parser.add_argument("--macrotemas", type=Path, help="configs/catalog/assunto-macrotema.toml")
    parser.add_argument("--descritores", type=Path, help="índice dos descritores oficiais")
    parser.add_argument("--raiz", type=Path, default=Path("."), help="raiz dos caminhos do índice")
    parser.add_argument("--unidades", type=Path, help="configs/catalog/unidades.toml (ADR-0047)")
    parser.add_argument(
        "--pesquisas",
        type=Path,
        help="configs/catalog/pesquisas.toml (ADR-0058; exige --descritores)",
    )
    parser.add_argument(
        "--temas-curados", type=Path, help="mapa tema curado → macrotema (release combinado)"
    )
    parser.add_argument(
        "--rotulos",
        type=Path,
        help="aplica a ADR-0051 aos temas nativos e grava o relatório de rótulos neste arquivo",
    )
    args = parser.parse_args()
    contador = (
        json.loads(args.contador.read_text(encoding="utf-8"))
        if args.contador and args.contador.exists()
        else None
    )
    nav = read_navigation(args.navegacao)
    units = tomllib.loads(args.unidades.read_text(encoding="utf-8")) if args.unidades else None
    if units is not None:
        check_units(nav, units)
    macros = None
    if args.macrotemas:
        config = tomllib.loads(args.macrotemas.read_text(encoding="utf-8"))
        if args.temas_curados:
            extra = tomllib.loads(args.temas_curados.read_text(encoding="utf-8"))
            config["temas_curados"] = extra["temas"]
        surveys = (
            load_surveys(args.descritores, args.raiz) if args.descritores else (lambda _t: None)
        )
        nav, macros = apply_macrothemes(nav, config, surveys)
        if args.rotulos:
            curated = {t["tema"] for t in config.get("temas_curados", [])}
            classes = (
                load_classifications(args.descritores, args.raiz) if args.descritores else None
            )
            nav, report = apply_labels(nav, curated, surveys, classes)
            args.rotulos.write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
        if config.get("temas_curados"):
            nav, macros = merge_homonyms(nav, macros, {t["tema"] for t in config["temas_curados"]})
    survey_map = None
    if args.pesquisas:
        if not args.descritores:
            parser.error("--pesquisas exige --descritores")
        survey_map = survey_resolver(
            tomllib.loads(args.pesquisas.read_text(encoding="utf-8")),
            load_surveys(args.descritores, args.raiz),
        )
    layers = build_layers(nav, contador, macros=macros, units=units, surveys=survey_map)
    root = write_layers(layers, args.destino)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    total = sum(f["bytes"] for f in manifest["files"].values())
    print(json.dumps({"destino": str(root), "arquivos": len(manifest["files"]), "bytes": total}))


if __name__ == "__main__":
    main()
