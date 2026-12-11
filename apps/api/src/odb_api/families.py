"""Famílias de tabelas irmãs na API (ADR-0046, D5 e D6).

Uma família junta tabelas SIDRA com a mesma variável e o mesmo Total. Os KPIs membros
continuam como estão na configuração (os ids antigos seguem respondendo: são os aliases
da D5). Esta camada, na frente do ``KpiService``:

- na navegação e no índice, troca os membros pelo KPI da família, na posição da base;
- na ficha, junta as dimensões dos membros como opções do "Detalhar por", cada uma com
  as tabelas que a publicam, e acrescenta o bloco ``family`` (membros e opções de cada um);
- nas consultas, escolhe o membro que publica juntas as opções pedidas, traduz os ids das
  classificações, delega e traduz a resposta de volta. Uma combinação que nenhum membro
  publica é recusada com ``semantic_rule`` (422): nada é cruzado nem recalculado.

O registro (``familias.json``) é gerado na Fábrica por ``gerar_familias_sidra.py`` e
fica na pasta do release no catálogo em camadas; um registro de outro release é recusado.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from odb_semantics import SemanticError

QUERIES = (
    "map",
    "detail",
    "details",
    "series",
    "seasonal",
    "table",
    "pivot",
    "history",
    "export_rows",
    "published_grain",
)


class Families:
    """Registro das famílias de um release."""

    def __init__(self, registry: dict[str, Any]) -> None:
        self.release_id = str(registry.get("release") or "")
        self.by_id: dict[str, dict[str, Any]] = {}
        for family in registry["familias"]:
            for view in [family, *family.get("legacy_families", [])]:
                if view["kpi_id"] in self.by_id:
                    raise ValueError(f"Família/alias repetido no registro: {view['kpi_id']}")
                self.by_id[view["kpi_id"]] = view
        # As visões antigas respondem à URL, mas só a família canônica entra no catálogo.
        self.of_member: dict[str, str] = {
            m["kpi_id"]: f["kpi_id"] for f in registry["familias"] for m in f["members"]
        }
        # ADR-0054: conceito de cada universo (o KPI avulso ou a família que o publica).
        self.universes: list[dict[str, Any]] = registry.get("universos", [])

    @classmethod
    def load(cls, path: Path, release_id: str) -> Families:
        registry = json.loads(path.read_text(encoding="utf-8"))
        found = cls(registry)
        if found.release_id != release_id:
            msg = f"registro de famílias de outro release: {found.release_id} != {release_id}"
            raise ValueError(msg)
        return found

    def member_for(
        self,
        family_id: str,
        options: Iterable[str],
        covers: Callable[[str], bool] | None = None,
    ) -> dict[str, Any]:
        """Membro que publica juntas as opções pedidas (D6.2).

        Entre os que publicam: os que cobrem o período pedido (``covers``, D6.4), depois a
        tabela base (o Total da família vem dela, D5), depois o de menos classificações.
        """
        family = self.by_id[family_id]
        # Só as opções da família contam ("territorio" e "periodo" do pivô não).
        wanted = set(options) & {o["id"] for o in family["options"]}
        able = [m for m in family["members"] if wanted <= set(m["options"])]
        if not able:
            names = {o["id"]: o["label"] for o in family["options"]}
            asked = ", ".join(names.get(o, o) for o in sorted(wanted))
            msg = (
                f"{family_id}: o IBGE não publica juntos os recortes {asked}; "
                "escolha recortes da mesma tabela"
            )
            raise SemanticError(msg)
        base = family["base"]["table"]
        return min(
            able,
            key=lambda m: (
                covers is not None and not covers(m["kpi_id"]),
                m["table"] != base,
                len(m["options"]),
                int(m["table"]),
            ),
        )

    def mappings(self, family_id: str, table: str) -> tuple[dict[str, str], dict[str, str]]:
        """Opção → classificação no membro e o inverso."""
        to_member = {
            o["id"]: o["members"][table]
            for o in self.by_id[family_id]["options"]
            if table in o["members"]
        }
        return to_member, {v: k for k, v in to_member.items()}


def _translate_text(value: str, mapping: dict[str, str]) -> str:
    if value in mapping:
        return mapping[value]
    head, sep, tail = value.partition(":")
    return f"{mapping[head]}:{tail}" if sep and head in mapping else value


def translate(value: Any, mapping: dict[str, str]) -> Any:
    """Troca ids de classificação (e o prefixo das chaves de categoria) em qualquer valor."""
    if isinstance(value, str):
        return _translate_text(value, mapping)
    if isinstance(value, list):
        return [translate(v, mapping) for v in value]
    if isinstance(value, tuple):
        return tuple(translate(v, mapping) for v in value)
    if isinstance(value, dict):
        return {translate(k, mapping): translate(v, mapping) for k, v in value.items()}
    return value


def _back[T: BaseModel](result: T, mapping: dict[str, str], family_id: str) -> T:
    """Ids do membro de volta às opções; só o ``kpi_id`` vira o da família.

    O ``indicator_id`` continua o da Gold: é ele que aponta a tabela que publica o valor.
    """
    data = translate(result.model_dump(mode="python"), mapping)
    if isinstance(data, dict) and "kpi_id" in data:
        data["kpi_id"] = family_id
    return type(result).model_validate(data)


def _options(kwargs: dict[str, Any]) -> list[str]:
    """Opções pedidas: as dimensões (e linhas e colunas do pivô) e as das categorias."""
    dims = [*kwargs.get("dimensions", ()), *kwargs.get("rows", ()), *kwargs.get("cols", ())]
    cats = [c.partition(":")[0] for c in kwargs.get("categories", ()) if ":" in c]
    return list(dict.fromkeys([*dims, *cats]))


class FamilyKpiService:
    """``KpiService`` com as famílias; o resto é delegado sem mudança."""

    def __init__(self, inner: Any, families: Families) -> None:
        self._inner = inner
        self._families = families
        self._cache: dict[str, tuple[bytes, dict[str, bytes], bytes]] = {}

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._inner, name)
        if name in QUERIES:
            return self._routed(name, attr)
        return attr

    def kpi(self, ctx: Any, kpi_id: str) -> Any:
        """Configuração do KPI; para a família, a da tabela base."""
        family = self._families.by_id.get(kpi_id)
        return self._inner.kpi(ctx, family["base"]["kpi_id"] if family else kpi_id)

    def _routed(self, name: str, method: Callable[..., Any]) -> Callable[..., Any]:
        def call(ctx: Any, kpi_id: str, *args: Any, **kwargs: Any) -> Any:
            if kpi_id not in self._families.by_id:
                return method(ctx, kpi_id, *args, **kwargs)
            member = self._families.member_for(kpi_id, _options(kwargs), self._covers(ctx, kwargs))
            to_member, to_option = self._families.mappings(kpi_id, member["table"])
            routed = {
                k: translate(v, to_member)
                if k in ("dimensions", "rows", "cols", "categories")
                else v
                for k, v in kwargs.items()
            }
            result = method(ctx, member["kpi_id"], *args, **routed)
            if isinstance(result, BaseModel):
                return _back(result, to_option, kpi_id)
            if isinstance(result, list) and all(isinstance(r, BaseModel) for r in result):
                return [_back(r, to_option, kpi_id) for r in result]
            return result  # exportação: fica no membro, coerente com a tabela de origem

        return call

    def _covers(self, ctx: Any, kwargs: dict[str, Any]) -> Callable[[str], bool] | None:
        """O membro publica os períodos pedidos (no nível pedido, quando há)?"""
        asked = [p for p in [kwargs.get("period"), *kwargs.get("periods", ())] if p]
        if not asked:
            return None
        bodies = self._serialize(ctx)[1]
        level = kwargs.get("level")

        def covers(member_kpi: str) -> bool:
            body = json.loads(bodies[member_kpi]) if member_kpi in bodies else {}
            by_level = body.get("periods_by_level") or {}
            have = set(by_level.get(level) or body.get("periods") or [])
            return set(asked) <= have

        return covers

    # Navegação, índice e fichas -------------------------------------------------------

    def serialized(self, ctx: Any) -> tuple[bytes, dict[str, bytes]]:
        nav, kpis, _ = self._serialize(ctx)
        return nav, kpis

    def serialized_index(self, ctx: Any) -> bytes:
        return self._serialize(ctx)[2]

    def navigation(self, ctx: Any) -> Any:
        from odb_api.schemas import NavigationOut  # noqa: PLC0415 - evita ciclo

        return NavigationOut.model_validate_json(self._serialize(ctx)[0])

    def _serialize(self, ctx: Any) -> tuple[bytes, dict[str, bytes], bytes]:
        found = self._cache.get(ctx.release_id)
        if found is not None:
            return found
        nav_raw, kpis_raw = self._inner.serialized(ctx)
        index_raw = self._inner.serialized_index(ctx)
        nav = json.loads(nav_raw)
        bodies = {k: json.loads(v) for k, v in kpis_raw.items()}
        fichas = {
            fid: ficha
            for fid in self._families.by_id
            if (ficha := self.family_ficha(fid, bodies)) is not None
        }
        nav = self._replace(nav, fichas)
        index = self._replace(
            json.loads(index_raw), {k: _index_entry(v) for k, v in fichas.items()}
        )
        bodies.update(fichas)
        concepts = self._universes(bodies)
        nav = self._concepts(nav, concepts, bodies)
        index = self._concepts(index, concepts, {k: _index_entry(v) for k, v in bodies.items()})
        kpis_out = dict(kpis_raw)
        touched = {o["kpi_id"] for c in concepts.values() for o in c["options"]}
        for kid in {*fichas, *touched}:
            kpis_out[kid] = json.dumps(bodies[kid], ensure_ascii=False).encode()
        found = (
            json.dumps(nav, ensure_ascii=False).encode(),
            kpis_out,
            json.dumps(index, ensure_ascii=False).encode(),
        )
        self._cache = {ctx.release_id: found}
        return found

    def _universes(self, bodies: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Bloco ``universes`` e a nota de metodologia nas fichas (ADR-0054).

        Devolve o conceito de cada KPI que é universo; conceitos com menos de dois
        universos publicados no release ficam como KPIs comuns.
        """
        out: dict[str, dict[str, Any]] = {}
        for concept in self._families.universes:
            options = [
                o
                for o in concept["options"]
                if o["kpi_id"] in bodies and o.get("target_kpi_id", o["kpi_id"]) in bodies
            ]
            if len(options) < 2:  # noqa: PLR2004
                continue
            resolved = [
                {
                    **{k: v for k, v in o.items() if k != "target_kpi_id"},
                    "kpi_id": o.get("target_kpi_id", o["kpi_id"]),
                }
                for o in options
            ]
            for index, option in enumerate(options):
                for kid in {option["kpi_id"], option.get("target_kpi_id", option["kpi_id"])}:
                    # No link antigo, o próprio membro segue selecionado; no catálogo,
                    # a família oferece os recortes novos. As consultas não mudam.
                    choices = [dict(o) for o in resolved]
                    choices[index]["kpi_id"] = kid
                    block = {**concept, "options": choices}
                    body = bodies[kid]
                    body["universes"] = block
                    note = concept.get("note")
                    if note and note not in body.get("caveats", []):
                        body["caveats"] = [note, *body.get("caveats", [])]
                    out[kid] = block
        return out

    @staticmethod
    def _concepts(
        nav: dict[str, Any],
        concepts: dict[str, dict[str, Any]],
        entries: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Um item por conceito: o universo mais amplo, com o rótulo do conceito."""
        placed: set[str] = set()
        for theme in nav["themes"]:
            for sub in theme["subthemes"]:
                out = []
                for item in sub["kpis"]:
                    concept = concepts.get(item["kpi_id"])
                    if concept is None:
                        out.append(item)
                        continue
                    if concept["concept_id"] in placed:
                        continue
                    placed.add(concept["concept_id"])
                    first = concept["options"][0]["kpi_id"]
                    entry = {**entries.get(first, item), "label": concept["label"]}
                    if "theme_id" in item:
                        entry["theme_id"] = theme["theme_id"]
                        entry["subtheme_id"] = sub["subtheme_id"]
                    out.append(entry)
                sub["kpis"] = out
        return nav

    def _replace(self, nav: dict[str, Any], entries: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """Troca os membros pela família, na posição do primeiro membro encontrado."""
        placed: set[str] = set()
        for theme in nav["themes"]:
            for sub in theme["subthemes"]:
                out = []
                for item in sub["kpis"]:
                    fid = self._families.of_member.get(item["kpi_id"])
                    if fid is None or fid not in entries:
                        out.append(item)
                    elif fid not in placed:
                        placed.add(fid)
                        out.append(
                            {
                                **entries[fid],
                                "theme_id": theme["theme_id"],
                                "subtheme_id": sub["subtheme_id"],
                            }
                            if "theme_id" in item
                            else entries[fid]
                        )
                sub["kpis"] = out
        return nav

    def family_ficha(self, fid: str, bodies: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
        """Ficha da família: a da base, com as opções de todos os membros e o bloco ``family``."""
        family = self._families.by_id[fid]
        members = [m for m in family["members"] if m["kpi_id"] in bodies]
        if not members:
            return None
        base = bodies.get(family["base"]["kpi_id"]) or bodies[members[0]["kpi_id"]]
        dims: dict[str, dict[str, Any]] = {}
        for m in members:
            _, to_option = self._families.mappings(fid, m["table"])
            for dim in bodies[m["kpi_id"]]["dimensions"]:
                opt = to_option.get(dim["classification_id"])
                if opt is None:
                    continue
                if opt not in dims:
                    dims[opt] = translate(dim, to_option)
                    dims[opt]["source_table_ids"] = []
                    dims[opt]["label"] = next(
                        o["label"] for o in family["options"] if o["id"] == opt
                    )
                dims[opt]["source_table_ids"].append(m["table"])

        def union(field: str) -> list[str]:
            found = {x for m in members for x in bodies[m["kpi_id"]].get(field) or []}
            return sorted(found, key=lambda x: (_LEVELS.index(x) if x in _LEVELS else 9, x))

        by_level: dict[str, set[str]] = {}
        for m in members:
            for lvl, ps in (bodies[m["kpi_id"]].get("periods_by_level") or {}).items():
                by_level.setdefault(lvl, set()).update(ps)
        return {
            **base,
            "kpi_id": fid,
            "label": family["label"],
            "name": f"{family['label']} — {len(members)} tabelas irmãs",
            "dimensions": list(dims.values()),
            "levels": union("levels"),
            "map_levels": union("map_levels"),
            "periods": sorted({p for m in members for p in bodies[m["kpi_id"]]["periods"]}),
            "periods_by_level": {k: sorted(v) for k, v in by_level.items()},
            "source": {
                **base["source"],
                "tables": [t for m in members for t in bodies[m["kpi_id"]]["source"]["tables"]],
            },
            "family": {
                "family_id": family["family"],
                "base_table_id": family["base"]["table"],
                "members": [
                    {"table_id": m["table"], "kpi_id": m["kpi_id"], "options": m["options"]}
                    for m in members
                ],
            },
        }


_LEVELS = ["brasil", "regiao", "uf", "municipio"]


def _index_entry(ficha: dict[str, Any]) -> dict[str, Any]:
    return {
        "kpi_id": ficha["kpi_id"],
        "label": ficha["label"],
        "name": ficha["name"],
        "description": ficha["description"],
        "source_table_id": ficha["source"]["source_table_id"],
    }


def wrap(inner: Any, path: Path | None, release_id: str) -> Any:
    """O serviço com as famílias quando há registro do release; senão, o original."""
    if path is None or not path.exists():
        return inner
    return FamilyKpiService(inner, Families.load(path, release_id))


__all__: Sequence[str] = ("Families", "FamilyKpiService", "translate", "wrap")
