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


def apply_macrothemes(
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
    themes: list[dict[str, Any]] = []
    macro_of: dict[str, str] = {}
    missing: list[str] = []
    for theme in nav.get("themes", []):
        key = norm(theme["label"])
        if key in divisions:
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
) -> dict[str, Any]:
    """Monta as camadas a partir da navegação. Chave: caminho relativo; valor: objeto JSON.

    Com ``units`` (``configs/catalog/unidades.toml``), cada KPI do L2 leva o bloco ``display``
    da ADR-0047, D8.2, igual ao da API.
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
        surveys = (
            load_surveys(args.descritores, args.raiz) if args.descritores else (lambda _t: None)
        )
        nav, macros = apply_macrothemes(nav, config, surveys)
    layers = build_layers(nav, contador, macros=macros, units=units)
    root = write_layers(layers, args.destino)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    total = sum(f["bytes"] for f in manifest["files"].values())
    print(json.dumps({"destino": str(root), "arquivos": len(manifest["files"]), "bytes": total}))


if __name__ == "__main__":
    main()
