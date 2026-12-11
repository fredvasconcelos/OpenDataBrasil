"""Gera as famílias de tabelas irmãs do SIDRA sobre um release (ADR-0046, E3).

Só lê a Gold do release e os descritores oficiais, e grava o registro proposto e o
relatório de revisão; nada é ativado nem copiado. Regras:

- **D1, chave:** mesma pesquisa, mesma variável (com a medida, no caso 2 da ADR-0053),
  mesma unidade, mesmo tipo de período e mesmo assunto (D2);
- **D3, Total igual até a precisão publicada:** em cada ponto comum (nível, território
  e período) do Total, os valores arredondados às casas da tabela menos precisa do par
  coincidem. Um ponto divergente separa o par; a relação é transitiva (união);
- **D4:** pares sem ponto comum não se juntam. Os que têm as mesmas classificações e o
  mesmo título sem anos são listados como candidatos a série de edições, para
  conferência dos conceitos;
- **D5, base:** a tabela de menos classificações; no empate, a de mais níveis e
  períodos, e depois o menor código.

Uso (no contêiner, com a Gold em ``/lakehouse/gold``):

    python -I gerar_familias_sidra.py --manifesto manifesto.json \
        --descritores indice-entradas-dimensionamento.json --raiz <raiz do ops> --saida <pasta>
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import itertools
import json
import re
import time
from collections import Counter, defaultdict
from collections.abc import Iterable
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any

import polars as pl

from odb_processing.categorical import ENCODING_CAVEAT_PREFIX

LEVELS = ("brasil", "regiao", "uf", "municipio")
NATIVE = re.compile(r"^sidra_t(\d+)_(v\d+(?:_m\d+)?)$")
YEARS = re.compile(r"\(?\b(?:19|20)\d{2}\b(?:\s*[-\u2013a]\s*(?:19|20)?\d{2,4})?\)?")


def same_at_precision(a: Decimal, b: Decimal, decimals: int) -> bool:
    """D3: iguais quando coincidem arredondados às casas da tabela menos precisa."""
    q = Decimal(1).scaleb(-max(decimals, 0))
    return a.quantize(q, ROUND_HALF_EVEN) == b.quantize(q, ROUND_HALF_EVEN)


def compare(
    a: dict[tuple[str, str, str], tuple[Decimal, int]],
    b: dict[tuple[str, str, str], tuple[Decimal, int]],
) -> tuple[str, int, str]:
    """Situação do par: igual_exato, igual_arredondado, diferente ou sem_ponto_comum."""
    common = sorted(set(a) & set(b))
    if not common:
        return "sem_ponto_comum", 0, ""
    rounded = False
    for k in common:
        (va, da), (vb, db) = a[k], b[k]
        if va == vb:
            continue
        if not same_at_precision(va, vb, min(da, db)):
            return "diferente", len(common), f"{'/'.join(k)}: {va} e {vb}"
        rounded = True
    return ("igual_arredondado" if rounded else "igual_exato"), len(common), ""


class Union:
    """União de conjuntos para a transitividade da D1."""

    def __init__(self, items: Iterable[str]) -> None:
        self.parent = {i: i for i in items}

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def join(self, a: str, b: str) -> None:
        self.parent[self.find(a)] = self.find(b)

    def groups(self) -> list[list[str]]:
        out: dict[str, list[str]] = defaultdict(list)
        for i in self.parent:
            out[self.find(i)].append(i)
        return [sorted(g, key=int) for g in out.values()]


def base_table(tables: list[str], info: dict[str, dict[str, Any]]) -> str:
    """D5: menos classificações; depois mais níveis e períodos; depois o menor código."""
    return min(
        tables,
        key=lambda t: (
            len(info[t]["classes"]),
            -len(info[t]["levels"]),
            -len(info[t]["periods"]),
            int(t),
        ),
    )


def title_key(title: str) -> str:
    """Título sem anos, para reconhecer séries de edições (D4)."""
    return " ".join(YEARS.sub("", title).casefold().split()).strip(" ,;-")


def family_id(key: tuple[str, ...], base: str) -> str:
    raw = "|".join([*key, base]).encode()
    return "F" + hashlib.sha256(raw).hexdigest()[:10]


def grouping_key(
    table: str, variable: str, source_variable: str, unit: str, descriptor: dict[str, Any]
) -> tuple[str, ...]:
    """D1 exige o mesmo universo; Total percentual 100 não prova essa equivalência.

    As derivadas da D-5 ficam independentes até haver vínculo documentado à básica
    e prova do universo dela. Básicas preservam a regra aprovada e a identidade anterior.
    """
    key = (
        descriptor["pesquisa"],
        variable,
        unit,
        descriptor["tipo_periodo"],
        descriptor["assunto"],
    )
    return (*key, table) if descriptor.get("tipos", {}).get(source_variable) == "Derivada" else key


def option_key(dim: dict[str, Any]) -> tuple[str, tuple[tuple[str, str], ...]]:
    """Opção do "Detalhar por": rótulo e categorias (código e nome) da classificação (D6.5)."""
    cats = tuple(sorted((str(c["category_id"]), str(c["name"])) for c in dim.get("categories", [])))
    return " ".join(str(dim["label"]).split()).casefold(), cats


def build_registry(
    families: list[dict[str, Any]], kpis: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Registro das famílias com mais de um membro no portal (D5 e D6).

    Cada opção junta as classificações de mesmo rótulo e mesmas categorias; o id dela é
    o da classificação no primeiro membro (base primeiro), e ``members`` dá o id em cada
    tabela. Cada membro publica o cruzamento das próprias classificações.
    """
    out = []
    for fam in families:
        ids = [k for k in fam["kpis"].split(";") if k in kpis]
        if len(ids) < 2:  # noqa: PLR2004 - família de uma tabela continua KPI comum
            continue
        base_kpi = next(
            (k for k in ids if k.split("_")[1] == "t" + fam["tabela_base"]),
            # A base pode não estar no portal (alias de curado, substituída): vale o
            # membro do portal de menos classificações, depois o menor código (D5).
            min(
                ids, key=lambda k: (len(kpis[k].get("dimensions") or []), int(k.split("_")[1][1:]))
            ),
        )
        ordered = [base_kpi] + [k for k in ids if k != base_kpi]
        options: dict[tuple[str, tuple[tuple[str, str], ...]], dict[str, Any]] = {}
        members = []
        for kid in ordered:
            table = kid.split("_")[1][1:]
            mine = []
            for dim in kpis[kid].get("dimensions") or []:
                key = option_key(dim)
                opt = options.setdefault(
                    key,
                    {"id": dim["classification_id"], "label": dim["label"], "members": {}},
                )
                opt["members"][table] = dim["classification_id"]
                mine.append(opt["id"])
            members.append({"table": table, "kpi_id": kid, "options": mine})
        labels = Counter(" ".join(str(o["label"]).split()).casefold() for o in options.values())
        for key, opt in options.items():
            if labels[key[0]] > 1:  # homônimas com categorias diferentes (D6.5)
                opt["label"] = f"{opt['label']} ({len(key[1])} categorias)"
        out.append(
            {
                "family": fam["familia"],
                "kpi_id": "fam_" + fam["familia"][1:].lower(),
                "label": fam["rotulo"],
                "pesquisa": fam["pesquisa"],
                "assunto": fam["assunto"],
                "unidade": fam["unidade"],
                "variavel": fam["variavel"],
                "base": {"table": base_kpi.split("_")[1][1:], "kpi_id": base_kpi},
                "members": members,
                "options": list(options.values()),
                "aliases": ordered,
                "regra": "ADR-0046 D1-D5: mesma chave e Total igual até a precisão publicada",
            }
        )
    return out


def preserve_registry_ids(  # noqa: PLR0912 - guardas D5 por etapa
    registry: list[dict[str, Any]], previous: dict[str, Any], *, allow_merges: bool = False
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """D5: acrescentar membros conserva IDs de famílias e opções já publicadas.

    A tabela base continua seguindo a cobertura atual. A identidade vem do registro
    anterior, e as opções são reconhecidas pela classificação dos membros conservados.
    Divisão/perda sempre interrompe. Fusão exige a opção explícita allow_merges: os
    demais IDs viram visões de compatibilidade com membros e opções anteriores,
    sem outra entrada na navegação nem troca silenciosa de significado.
    """
    result = copy.deepcopy(registry)
    by_member = {m["kpi_id"]: index for index, f in enumerate(result) for m in f["members"]}
    claimed: set[int] = set()
    renamed: dict[str, str] = {}
    for old in previous["familias"]:
        indices = {by_member.get(m["kpi_id"]) for m in old["members"]}
        if None in indices or len(indices) != 1:
            raise ValueError(f"{old['kpi_id']}: família anterior perdeu membros ou foi dividida")
        index = indices.pop()
        if index is None:
            raise ValueError("Família anterior sem membro no novo registro")
        family = result[index]
        if index in claimed:
            if not allow_merges:
                raise ValueError(
                    f"{old['kpi_id']}: fusão de famílias anteriores exige aliases próprios"
                )
            legacy = copy.deepcopy(old)
            inherited = legacy.pop("legacy_families", [])
            family.setdefault("legacy_families", []).extend([legacy, *inherited])
            continue
        claimed.add(index)
        if old.get("legacy_families"):
            family["legacy_families"] = copy.deepcopy(old["legacy_families"])
        renamed[family["family"]] = old["family"]
        family["family"], family["kpi_id"] = old["family"], old["kpi_id"]
        option_ids = {}
        for option in old["options"]:
            matches = [
                o
                for o in family["options"]
                if any(o["members"].get(t) == cid for t, cid in option["members"].items())
            ]
            if len(matches) != 1:
                raise ValueError(f"{old['kpi_id']}: opção anterior perdeu correspondência única")
            option_ids[matches[0]["id"]] = option["id"]
        for option in family["options"]:
            option["id"] = option_ids.get(option["id"], option["id"])
        for member in family["members"]:
            member["options"] = [option_ids.get(o, o) for o in member["options"]]
        if len({o["id"] for o in family["options"]}) != len(family["options"]):
            raise ValueError(f"{old['kpi_id']}: opções com identidade duplicada")
    identities = [f["kpi_id"] for f in result]
    for family in result:
        for legacy in family.get("legacy_families", []):
            legacy["canonical_kpi_id"] = family["kpi_id"]
            identities.append(legacy["kpi_id"])
    if len(set(identities)) != len(identities):
        raise ValueError("Famílias ou aliases com identidade duplicada após preservar os IDs")
    return result, renamed


# ADR-0054: qualificadores de universo aprovados (território antes do grupo: "Terras
# Indígenas" não é o grupo "indígenas").
_TERRITORY = re.compile(
    r",?\s*\b(?:localizad[oa]s?\s+|residentes?\s+)?(?:em|nas?)\s+(Unidades de Conservação|"
    r"Terras Indígenas|Territórios Quilombolas|favelas e comunidades urbanas)\b",
    re.I,
)
_GROUP = re.compile(r"\b(ind[ií]genas?|quilombolas?)\b", re.I)
_AGE = re.compile(r"\b(?:de|com)\s+(\d+)\s+anos\s+ou\s+mais(?:\s+de\s+idade)?\b", re.I)


def universe_of(label: str) -> tuple[str, dict[str, Any]]:
    """Rótulo sem os qualificadores de universo e os qualificadores achados (ADR-0054, V2)."""
    sig: dict[str, Any] = {"territory": None, "group": None, "age": None}
    text = label
    if m := _TERRITORY.search(text):
        sig["territory"] = m.group(1)
        text = text[: m.start()] + text[m.end() :]
    if m := _GROUP.search(text):
        sig["group"] = "quilombolas" if m.group(1).casefold().startswith("q") else "indígenas"
        text = text[: m.start()] + text[m.end() :]
    if m := _AGE.search(text):
        sig["age"] = int(m.group(1))
        text = text[: m.start()] + text[m.end() :]
    text = " ".join(text.replace(" ,", ",").split()).strip(" ,")
    return text[:1].upper() + text[1:], sig


_EN_DASH = chr(0x2013)


def _years(periods: Iterable[str]) -> str:
    ys = sorted({p[:4] for p in periods if p[:4].isdigit()})
    if not ys:
        return ""
    return ys[0] if ys[0] == ys[-1] else f"{ys[0]}{_EN_DASH}{ys[-1]}"


def _option_label(sig: dict[str, Any], periods: Iterable[str]) -> str:
    parts = [sig["group"].capitalize() if sig["group"] else "Total"]
    if sig["age"]:
        parts.append(f"{sig['age']} anos ou mais")
    if sig["territory"]:
        parts.append(f"em {sig['territory']}")
    years = _years(periods)
    return " · ".join(parts) + (f" ({years})" if years else "")


def _methodology(members: list[tuple[dict[str, Any], dict[str, Any]]]) -> str | None:
    """Nota quando a idade mínima muda entre edições (anos sem nenhum em comum).

    No mesmo ano, como no Censo 2022 com 10 e 14 anos ou mais, é só outro universo.
    """
    years: dict[int, set[str]] = defaultdict(set)
    for u, sig in members:
        if sig["age"]:
            years[sig["age"]].update(p[:4] for p in u["periods"] if p[:4].isdigit())
    ages = sorted(years)
    changes = any(years[a].isdisjoint(years[b]) for a, b in itertools.combinations(ages, 2))
    if not changes:
        return None
    where = "; ".join(f"{a} anos ou mais em {_years(years[a])}" for a in ages)
    return (
        f"Mudança de metodologia: a idade mínima muda entre as edições ({where}). "
        "Cada universo vem da própria tabela do IBGE, sem conversão; os valores não formam "
        "uma série contínua."
    )


def _universe_key(unit: dict[str, Any]) -> tuple[str, ...]:
    """Chave V2 da ADR-0054, sem ampliar a lista aprovada de qualificadores."""
    return (
        unit["pesquisa"],
        unit["assunto"],
        unit["unidade"],
        unit["tipo_periodo"],
        universe_of(unit["label"])[0].casefold(),
    )


def _concept_id(key: tuple[str, ...]) -> str:
    return "uni_" + hashlib.sha256("|".join(key).encode()).hexdigest()[:10]


def _previous_universes(
    units: list[dict[str, Any]],
    previous: dict[str, Any],
    raw_units: list[dict[str, Any]],
    targets: dict[str, str],
) -> dict[str, dict[str, Any]]:
    """Confere os universos anteriores antes de aceitar novas opções.

    A entrada numa família conserva a identidade da escolha e registra seu destino.
    O KPI original continua respondendo pelo próprio membro; nenhum valor é convertido.
    """
    available = {u["kpi_id"]: u for u in [*raw_units, *units]}
    result = copy.deepcopy({c["concept_id"]: c for c in previous.get("universos", [])})
    for cid, concept in result.items():
        for option in concept["options"]:
            kid = option["kpi_id"]
            target = targets.get(kid, targets.get(option.get("target_kpi_id"), kid))
            original, current = available.get(kid), available.get(target)
            if original is None or current is None:
                raise ValueError(f"{cid}: universo anterior ausente: {kid}")
            if (
                _concept_id(_universe_key(original)) != cid
                or _universe_key(current) != _universe_key(original)
                or original["label"] != option["full_label"]
                or universe_of(current["label"])[1] != universe_of(original["label"])[1]
                or not set(option["table_ids"]) <= set(current["tables"])
            ):
                raise ValueError(f"{cid}: universo anterior mudou de significado: {kid}")
            option.update(
                label=_option_label(universe_of(current["label"])[1], current["periods"]),
                table_ids=current["tables"],
            )
            if target != kid:
                option["target_kpi_id"] = target
    return result


def build_universes(
    units: list[dict[str, Any]],
    *,
    previous: dict[str, Any] | None = None,
    raw_units: list[dict[str, Any]] | None = None,
    targets: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Agrupa universos V2 e conserva escolhas anteriores quando há novos homônimos.

    Qualificadores repetidos novos ficam independentes. Não apagam um conceito já
    conferido, nem substituem seu membro por outro denominador de percentual oficial.
    """
    groups: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    for unit in units:
        groups[_universe_key(unit)].append(unit)
    old = _previous_universes(units, previous or {}, raw_units or [], targets or {})
    out, skipped = [], []
    for key, candidates in groups.items():
        cid = _concept_id(key)
        prior = old.pop(cid, None)
        name = prior["label"] if prior else universe_of(candidates[0]["label"])[0]
        approved = copy.deepcopy(prior["options"]) if prior else []
        used = {o.get("target_kpi_id", o["kpi_id"]) for o in approved}
        known = {tuple(sorted(universe_of(o["full_label"])[1].items())) for o in approved}
        fresh = [u for u in candidates if u["kpi_id"] not in used]
        sigs = [tuple(sorted(universe_of(u["label"])[1].items())) for u in fresh]
        counts = Counter(sigs)
        ambiguous = any(n > 1 or sig in known for sig, n in counts.items())
        if ambiguous:
            skipped.append(name)
            if not prior:
                continue
        for unit, sig in zip(fresh, sigs, strict=True):
            if counts[sig] > 1 or sig in known:
                continue
            approved.append(
                {
                    "kpi_id": unit["kpi_id"],
                    "label": _option_label(dict(sig), unit["periods"]),
                    "full_label": unit["label"],
                    "table_ids": unit["tables"],
                }
            )
        if len(approved) < 2 or not any(  # noqa: PLR2004
            any(universe_of(o["full_label"])[1].values()) for o in approved
        ):
            continue
        approved.sort(
            key=lambda o: (
                (sig := universe_of(o["full_label"])[1])["territory"] is not None,
                sig["group"] is not None,
                sig["age"] or 0,
                o["kpi_id"],
            )
        )
        by_id = {u["kpi_id"]: u for u in [*(raw_units or []), *units]}
        members = [
            (by_id[o.get("target_kpi_id", o["kpi_id"])], universe_of(o["full_label"])[1])
            for o in approved
        ]
        out.append(
            {
                "concept_id": cid,
                "label": name,
                "note": (prior or {}).get("note") or _methodology(members),
                "options": approved,
            }
        )
    if old:
        raise ValueError(f"Conceitos anteriores ausentes: {sorted(old)}")
    return out, skipped


def _units(
    registry: list[dict[str, Any]],
    kpis: dict[str, dict[str, Any]],
    desc: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Famílias e KPIs avulsos do portal, com o que a ADR-0054 compara."""
    out = []
    in_family = {m["kpi_id"] for f in registry for m in f["members"]}
    for f in registry:
        d = desc.get(f["base"]["table"], {})
        out.append(
            {
                "kpi_id": f["kpi_id"],
                "label": f["label"],
                "unidade": f["unidade"],
                "pesquisa": f["pesquisa"],
                "assunto": f["assunto"],
                "tipo_periodo": d.get("tipo_periodo", ""),
                "tables": [m["table"] for m in f["members"]],
                "periods": sorted({p for m in f["members"] for p in kpis[m["kpi_id"]]["periods"]}),
            }
        )
    for kid, k in kpis.items():
        table = kid.split("_")[1][1:]
        if kid in in_family or table not in desc:
            continue
        d = desc[table]
        out.append(
            {
                "kpi_id": kid,
                "label": k["label"],
                "unidade": k.get("unit") or "",
                "pesquisa": d["pesquisa"],
                "assunto": d["assunto"],
                "tipo_periodo": d["tipo_periodo"],
                "tables": [table],
                "periods": list(k.get("periods") or []),
            }
        )
    return out


def member_for(family: dict[str, Any], requested: list[str]) -> dict[str, Any] | None:
    """Membro que publica juntas as opções pedidas (D6.2); o de menos classificações."""
    able = [m for m in family["members"] if set(requested) <= set(m["options"])]
    return min(able, key=lambda m: (len(m["options"]), int(m["table"]))) if able else None


def load_descriptors(index: Path, root: Path, tables: set[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for relative in json.loads(index.read_text(encoding="utf-8")):
        found = re.search(r"/t(\d+)/", relative)
        if not found or found.group(1) not in tables:
            continue
        d = json.loads((root / relative).read_text(encoding="utf-8"))
        out[found.group(1)] = {
            "pesquisa": d.get("Pesquisa") or "",
            "assunto": d.get("Assunto") or "",
            "tipo_periodo": d.get("TipoPeriodo") or "",
            "titulo": d.get("Nome") or "",
            "classes": [c.get("Nome", "") for c in d.get("Classificacoes") or []],
            "decimais": {
                str(v["Id"]): int(v.get("CasasDecimaisApresentacao") or 0)
                for v in d.get("Variaveis") or []
            },
            "tipos": {str(v["Id"]): v.get("Tipo") for v in d.get("Variaveis") or []},
        }
    return out


def read_totals(manifest: dict[str, dict[str, Any]]) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Indicadores nativos e o Total deles no nível mais alto publicado (D11)."""

    def scan(name: str) -> pl.LazyFrame:
        t = manifest[name]
        return pl.scan_delta(t["uri"].removeprefix("file://"), version=t["version"])

    ind = (
        scan("dim_indicator")
        .filter(pl.col("dataset_id").str.starts_with("ibge-onda-"))
        .select("indicator_id", "source_table_id", "source_variable_id", "unit", "name")
        .collect()
    )
    totals = (
        scan("indicator_observation")
        .filter(pl.col("indicator_id").is_in(ind["indicator_id"].implode()))
        .filter(pl.col("value").is_not_null())
        .join(
            scan("dim_breakdown").filter(pl.col("non_total_count") == 0).select("breakdown_key"),
            on="breakdown_key",
            how="semi",
        )
        .select("indicator_id", "level_id", "geography_key", "period", "value", "value_decimals")
        .collect(engine="streaming")
    )
    return ind, totals


def main() -> None:  # noqa: PLR0912, PLR0915 - etapas sequenciais com relatório
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--manifesto", type=Path, required=True, help="tabelas do release (JSON)")
    p.add_argument("--descritores", type=Path, required=True)
    p.add_argument("--raiz", type=Path, required=True)
    p.add_argument("--saida", type=Path, required=True)
    p.add_argument("--navegacao", type=Path, help="/portal/navigation do release: grava o registro")
    p.add_argument(
        "--registro-anterior", type=Path, help="preserva IDs no acréscimo de membros (D5)"
    )
    p.add_argument(
        "--aliases-de-fusao",
        action="store_true",
        help="preserva IDs/opções anteriores como visões de compatibilidade nas fusões",
    )
    a = p.parse_args()
    if a.aliases_de_fusao and not a.registro_anterior:
        p.error("--aliases-de-fusao exige --registro-anterior")
    if a.registro_anterior and not a.navegacao:
        p.error("--registro-anterior exige --navegacao para conferir membros e opções")
    t0 = time.time()
    manifest = {t["table_id"]: t for t in json.loads(a.manifesto.read_text())}
    ind, totals = read_totals(manifest)
    ref = manifest["dim_indicator"]
    nominal = set(
        pl.scan_delta(ref["uri"].removeprefix("file://"), version=ref["version"])
        .filter(
            pl.col("caveats")
            .list.eval(pl.element().str.starts_with(ENCODING_CAVEAT_PREFIX))
            .list.any()
        )
        .select("indicator_id")
        .collect()["indicator_id"]
    )
    tables = set(ind["source_table_id"])
    desc = load_descriptors(a.descritores, a.raiz, tables)

    # Total por indicador, no nível mais alto que ele publica.
    best: dict[str, str] = {}
    for iid, level in totals.select("indicator_id", "level_id").unique().iter_rows():
        if iid not in best or LEVELS.index(level) < LEVELS.index(best[iid]):
            best[iid] = level
    points: dict[str, dict[tuple[str, str, str], tuple[Decimal, int]]] = defaultdict(dict)
    for iid, level, geo, period, value, dec in totals.iter_rows():
        if best.get(iid) == level:
            points[iid][(level, geo, period)] = (value, int(dec if dec is not None else 0))

    names = dict(zip(ind["indicator_id"], ind["name"], strict=True))
    info: dict[str, dict[str, Any]] = {}
    members: dict[tuple[str, ...], list[tuple[str, str]]] = defaultdict(list)  # D1
    independent_derived: list[str] = []
    for iid, table, source_var, unit, _name in ind.iter_rows():
        m = NATIVE.match(iid)
        if not m or table not in desc:
            continue
        d = desc[table]
        info.setdefault(table, {**d, "levels": set(), "periods": set()})
        info[table]["levels"].update(k[0] for k in points.get(iid, {}))
        info[table]["periods"].update(k[2] for k in points.get(iid, {}))
        key = grouping_key(table, m.group(2), source_var, unit or "", d)
        if iid in nominal:
            # Igualdade de códigos não comprova igualdade de universo ou de categorias.
            key = (*key, "nominal", iid)
        if d.get("tipos", {}).get(source_var) == "Derivada":
            independent_derived.append(iid)
        members[key].append((table, iid))

    pairs: list[dict[str, Any]] = []
    families: list[dict[str, Any]] = []
    editions: list[dict[str, Any]] = []
    for key, mem in members.items():
        by_table = {t: iid for t, iid in mem}
        union = Union(by_table)
        for x, y in itertools.combinations(sorted(by_table, key=int), 2):
            status, n, detail = compare(points.get(by_table[x], {}), points.get(by_table[y], {}))
            if status.startswith("igual"):
                union.join(x, y)
            pairs.append(
                {
                    "pesquisa": key[0],
                    "variavel": key[1],
                    "unidade": key[2],
                    "tabela_a": x,
                    "tabela_b": y,
                    "situacao": status,
                    "pontos_comuns": n,
                    "divergencia": detail,
                }
            )
            same_classes = sorted(info[x]["classes"]) == sorted(info[y]["classes"])
            if (
                status == "sem_ponto_comum"
                and same_classes
                and (title_key(info[x]["titulo"]) == title_key(info[y]["titulo"]))
            ):
                editions.append(
                    {
                        "pesquisa": key[0],
                        "variavel": key[1],
                        "tabela_a": x,
                        "tabela_b": y,
                        "titulo": info[y]["titulo"],
                    }
                )
        for group in union.groups():
            base = base_table(group, info)
            classes = Counter(c for t in group for c in info[t]["classes"])
            families.append(
                {
                    "familia": family_id(key, base),
                    "pesquisa": key[0],
                    "assunto": key[4],
                    "variavel": key[1],
                    "unidade": key[2],
                    "tipo_periodo": key[3],
                    "rotulo": names[by_table[base]],
                    "n_tabelas": len(group),
                    "tabela_base": base,
                    "tabelas": ";".join(group),
                    "classificacoes_uniao": ";".join(sorted(classes)),
                    "sem_total": ";".join(t for t in group if not points.get(by_table[t])),
                    "kpis": ";".join(by_table[t] for t in group),
                }
            )

    a.saida.mkdir(parents=True, exist_ok=True)
    preserved: dict[str, str] = {}
    if a.navegacao:
        nav = json.loads(a.navegacao.read_text(encoding="utf-8"))
        kpis = {
            k["kpi_id"]: k
            for t in nav["themes"]
            for s in t["subthemes"]
            for k in s["kpis"]
            if k["kpi_id"].startswith("sidra_t")
        }
        registry = build_registry(families, kpis)
        previous = (
            json.loads(a.registro_anterior.read_text(encoding="utf-8"))
            if a.registro_anterior
            else {}
        )
        if a.registro_anterior:
            registry, preserved = preserve_registry_ids(
                registry,
                previous,
                allow_merges=a.aliases_de_fusao,
            )
            for family in families:
                family["familia"] = preserved.get(family["familia"], family["familia"])
        targets = {m["kpi_id"]: f["kpi_id"] for f in registry for m in f["members"]}
        targets.update(
            {old["kpi_id"]: f["kpi_id"] for f in registry for old in f.get("legacy_families", [])}
        )
        universes, skipped = build_universes(
            _units(registry, kpis, desc),
            previous=previous,
            raw_units=_units([], kpis, desc),
            targets=targets,
        )
        (a.saida / "universos-relatorio.json").write_text(
            json.dumps(
                {"conceitos": len(universes), "fora_por_qualificador_repetido": skipped},
                ensure_ascii=False,
                indent=1,
            )
        )
        (a.saida / "registro.json").write_text(
            json.dumps(
                {
                    "schema": "odb-familias/2",
                    "release": nav.get("release_id"),
                    "familias": registry,
                    "universos": universes,
                },
                ensure_ascii=False,
                indent=1,
            )
        )
    for name, rows in (("familias", families), ("pares", pairs), ("edicoes-candidatas", editions)):
        if not rows:
            continue
        with (a.saida / f"{name}.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    multi = [f for f in families if f["n_tabelas"] > 1]
    report = {
        "release_manifesto": str(a.manifesto),
        "indicadores_nativos": ind.height,
        "kpis_considerados": sum(len(v) for v in members.values()),
        "familias": len(families),
        "familias_com_mais_de_uma_tabela": len(multi),
        "kpis_absorvidos": sum(f["n_tabelas"] for f in multi),
        "pares": dict(Counter(p["situacao"] for p in pairs)),
        "edicoes_candidatas": len(editions),
        "tabelas_sem_total": len({t for f in families for t in f["sem_total"].split(";") if t}),
        "segundos": round(time.time() - t0, 1),
        "familias_com_id_preservado": len(preserved),
        "aliases_de_fusao": sum(len(f.get("legacy_families", [])) for f in registry)
        if a.navegacao
        else 0,
        "derivadas_independentes_sem_prova_do_universo_basico": independent_derived,
        "registro_anterior_sha256": (
            hashlib.sha256(a.registro_anterior.read_bytes()).hexdigest()
            if a.registro_anterior
            else None
        ),
    }
    (a.saida / "relatorio.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
