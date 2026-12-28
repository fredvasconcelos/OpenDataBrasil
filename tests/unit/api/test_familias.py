"""Famílias de tabelas irmãs na API (ADR-0046, D5 e D6)."""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel

from odb_api.families import Families, FamilyKpiService, translate
from odb_semantics import SemanticError

REGISTRO = {
    "schema": "odb-familias/1",
    "release": "r1",
    "familias": [
        {
            "family": "Fabc",
            "kpi_id": "fam_abc",
            "label": "Percentual com consumo recomendado",
            "base": {"table": "4311", "kpi_id": "sidra_t4311_v4319"},
            "members": [
                {
                    "table": "4311",
                    "kpi_id": "sidra_t4311_v4319",
                    "options": ["t4311c58", "t4311c1"],
                },
                {
                    "table": "4314",
                    "kpi_id": "sidra_t4314_v4319",
                    "options": ["t4314c1568", "t4311c1"],
                },
            ],
            "options": [
                {"id": "t4311c58", "label": "Grupo de idade", "members": {"4311": "t4311c58"}},
                {
                    "id": "t4311c1",
                    "label": "Situação do domicílio",
                    "members": {"4311": "t4311c1", "4314": "t4314c1"},
                },
                {
                    "id": "t4314c1568",
                    "label": "Nível de instrução",
                    "members": {"4314": "t4314c1568"},
                },
            ],
        }
    ],
}
CTX = SimpleNamespace(release_id="r1")


class Out(BaseModel):
    kpi_id: str
    indicator_id: str = ""
    dimensions: list[str]
    values: dict[str, float]


class Inner:
    """KpiService falso: registra a chamada e ecoa os ids recebidos."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def series(self, _ctx: Any, kpi_id: str, **kw: Any) -> Out:
        self.calls.append((kpi_id, kw))
        dims = list(kw["dimensions"])
        return Out(
            kpi_id=kpi_id,
            indicator_id=kpi_id,
            dimensions=dims,
            values={f"{d}:1": 1.0 for d in dims},
        )

    def kpi(self, _ctx: Any, kpi_id: str) -> str:
        return kpi_id

    def serialized(self, _ctx: Any) -> tuple[bytes, dict[str, bytes]]:
        def ficha(kid: str, table: str, dims: list[str]) -> dict[str, Any]:
            return {
                "kpi_id": kid,
                "label": kid,
                "name": kid,
                "description": kid,
                "levels": ["brasil"],
                "map_levels": ["brasil"],
                "periods": ["2013"],
                "periods_by_level": {"brasil": ["2013"]},
                "dimensions": [
                    {"classification_id": d, "label": d, "source_table_ids": [table]} for d in dims
                ],
                "source": {"source_table_id": table, "tables": [{"table_id": table}]},
            }

        bodies = {
            "sidra_t4311_v4319": ficha("sidra_t4311_v4319", "4311", ["t4311c58", "t4311c1"]),
            "sidra_t4314_v4319": ficha("sidra_t4314_v4319", "4314", ["t4314c1568", "t4314c1"]),
            "outro": ficha("outro", "1", []),
        }
        nav = {
            "themes": [
                {
                    "theme_id": "t",
                    "subthemes": [
                        {
                            "subtheme_id": "s",
                            "kpis": [
                                {
                                    **bodies["sidra_t4311_v4319"],
                                    "theme_id": "t",
                                    "subtheme_id": "s",
                                },
                                {**bodies["outro"], "theme_id": "t", "subtheme_id": "s"},
                                {
                                    **bodies["sidra_t4314_v4319"],
                                    "theme_id": "t",
                                    "subtheme_id": "s",
                                },
                            ],
                        }
                    ],
                }
            ]
        }
        return json.dumps(nav).encode(), {k: json.dumps(v).encode() for k, v in bodies.items()}

    def serialized_index(self, _ctx: Any) -> bytes:
        return json.dumps(
            {
                "themes": [
                    {
                        "subthemes": [
                            {
                                "kpis": [
                                    {"kpi_id": "sidra_t4311_v4319"},
                                    {"kpi_id": "sidra_t4314_v4319"},
                                ]
                            }
                        ]
                    }
                ]
            }
        ).encode()


def service() -> tuple[FamilyKpiService, Inner]:
    inner = Inner()
    return FamilyKpiService(inner, Families(REGISTRO)), inner


def test_traducao_de_ids_e_chaves() -> None:
    m = {"t4311c1": "t4314c1"}
    assert translate(["t4311c1", "t4311c1:2", "t43110c1:2", {"t4311c1": 1}], m) == [
        "t4314c1",
        "t4314c1:2",
        "t43110c1:2",
        {"t4314c1": 1},
    ]


def test_consulta_vai_ao_membro_que_publica_o_cruzamento() -> None:
    svc, inner = service()
    out = svc.series(CTX, "fam_abc", dimensions=["t4314c1568", "t4311c1"], categories=[])
    kid, kw = inner.calls[-1]
    assert kid == "sidra_t4314_v4319"
    assert kw["dimensions"] == ["t4314c1568", "t4314c1"]  # ids do membro
    assert out.kpi_id == "fam_abc"
    assert out.indicator_id == "sidra_t4314_v4319"  # o indicador da Gold não muda
    assert out.dimensions == ["t4314c1568", "t4311c1"]  # de volta às opções
    assert set(out.values) == {"t4314c1568:1", "t4311c1:1"}


def test_sem_detalhe_vai_a_base_e_categoria_conta_como_opcao() -> None:
    svc, inner = service()
    svc.series(CTX, "fam_abc", dimensions=[], categories=[])
    assert inner.calls[-1][0] == "sidra_t4311_v4319"
    svc.series(CTX, "fam_abc", dimensions=[], categories=["t4314c1568:7"])
    assert inner.calls[-1][0] == "sidra_t4314_v4319"
    assert inner.calls[-1][1]["categories"] == ["t4314c1568:7"]


def test_combinacao_nao_publicada_e_recusada() -> None:
    svc, _ = service()
    with pytest.raises(SemanticError, match="não publica juntos"):
        svc.series(CTX, "fam_abc", dimensions=["t4311c58", "t4314c1568"], categories=[])


def test_kpi_comum_e_ids_antigos_seguem_iguais() -> None:
    svc, inner = service()
    svc.series(CTX, "sidra_t4314_v4319", dimensions=["t4314c1"], categories=[])
    assert inner.calls[-1] == ("sidra_t4314_v4319", {"dimensions": ["t4314c1"], "categories": []})
    assert svc.kpi(CTX, "fam_abc") == "sidra_t4311_v4319"


def test_navegacao_troca_membros_pela_familia() -> None:
    svc, _ = service()
    nav_raw, kpis = svc.serialized(CTX)
    nav = json.loads(nav_raw)
    ids = [k["kpi_id"] for k in nav["themes"][0]["subthemes"][0]["kpis"]]
    assert ids == ["fam_abc", "outro"]
    ficha = json.loads(kpis["fam_abc"])
    assert [d["classification_id"] for d in ficha["dimensions"]] == [
        "t4311c58",
        "t4311c1",
        "t4314c1568",
    ]
    situacao = ficha["dimensions"][1]
    assert situacao["source_table_ids"] == ["4311", "4314"]
    assert ficha["family"]["members"][1]["options"] == ["t4314c1568", "t4311c1"]
    assert "sidra_t4314_v4319" in kpis  # o id antigo continua respondendo (alias)
    index = json.loads(svc.serialized_index(CTX))
    assert [k["kpi_id"] for k in index["themes"][0]["subthemes"][0]["kpis"]] == ["fam_abc"]


def test_registro_de_outro_release_e_recusado(tmp_path: Any) -> None:
    path = tmp_path / "familias.json"
    path.write_text(json.dumps(REGISTRO))
    with pytest.raises(ValueError, match="outro release"):
        Families.load(path, "r2")


def test_eixos_do_pivo_nao_sao_opcoes() -> None:
    fam = Families(REGISTRO)
    assert fam.member_for("fam_abc", ["territorio", "periodo", "t4314c1568"])["table"] == "4314"
    assert fam.member_for("fam_abc", ["territorio", "periodo"])["table"] == "4311"


def test_base_primeiro_e_quem_cobre_o_periodo() -> None:
    """D5: sem recorte, o Total vem da base; D6.4: o membro precisa ter o período."""
    reg = json.loads(json.dumps(REGISTRO))
    reg["familias"][0]["base"] = {"table": "4314", "kpi_id": "sidra_t4314_v4319"}
    fam = Families(reg)
    assert fam.member_for("fam_abc", [])["table"] == "4314"
    so_4311 = fam.member_for("fam_abc", [], lambda kid: kid == "sidra_t4311_v4319")
    assert so_4311["table"] == "4311"
    assert fam.member_for("fam_abc", ["t4311c1"])["table"] == "4314"


def test_universos_um_item_por_conceito_e_nota_no_i() -> None:
    """ADR-0054: a navegação mostra o mais amplo; cada universo traz o bloco e a nota."""
    reg = json.loads(json.dumps(REGISTRO))
    reg["universos"] = [
        {
            "concept_id": "uni_x",
            "label": "Consumo recomendado",
            "note": "Mudança de metodologia: idade mínima.",
            "options": [
                {"kpi_id": "outro", "label": "Total", "full_label": "o", "table_ids": ["1"]},
                {
                    "kpi_id": "fam_abc",
                    "label": "Indígenas",
                    "full_label": "f",
                    "table_ids": ["4311"],
                },
            ],
        }
    ]
    svc = FamilyKpiService(Inner(), Families(reg))
    nav_raw, kpis = svc.serialized(CTX)
    items = json.loads(nav_raw)["themes"][0]["subthemes"][0]["kpis"]
    assert [(k["kpi_id"], k["label"]) for k in items] == [("outro", "Consumo recomendado")]
    for kid in ("outro", "fam_abc"):
        ficha = json.loads(kpis[kid])
        assert [o["kpi_id"] for o in ficha["universes"]["options"]] == ["outro", "fam_abc"]
        assert ficha["caveats"][0].startswith("Mudança de metodologia")
    index = json.loads(svc.serialized_index(CTX))
    assert [k["kpi_id"] for k in index["themes"][0]["subthemes"][0]["kpis"]] == ["outro"]


def test_alias_de_fusao_preserva_url_e_opcoes_sem_duplicar_navegacao() -> None:
    registry: dict[str, Any] = copy.deepcopy(REGISTRO)
    canonical = registry["familias"][0]
    legacy = copy.deepcopy(canonical)
    legacy.update(kpi_id="fam_antiga", family="Fantiga", canonical_kpi_id="fam_abc")
    legacy["options"][1]["id"] = "opcao_antiga"
    for member in legacy["members"]:
        member["options"] = ["opcao_antiga" if o == "t4311c1" else o for o in member["options"]]
    canonical["legacy_families"] = [legacy]
    inner = Inner()
    service = FamilyKpiService(inner, Families(registry))
    result = service.series(
        CTX, "fam_antiga", dimensions=["opcao_antiga"], categories=["opcao_antiga:2"]
    )
    assert result.kpi_id == "fam_antiga"
    assert result.indicator_id == "sidra_t4311_v4319"
    assert result.dimensions == ["opcao_antiga"]
    assert inner.calls[-1][1]["dimensions"] == ["t4311c1"]
    assert inner.calls[-1][1]["categories"] == ["t4311c1:2"]
    nav, fichas = service.serialized(CTX)
    ids = [
        k["kpi_id"] for t in json.loads(nav)["themes"] for s in t["subthemes"] for k in s["kpis"]
    ]
    assert ids == ["fam_abc", "outro"]
    assert "fam_antiga" in fichas
    ficha = json.loads(fichas["fam_antiga"])
    assert any(d["classification_id"] == "opcao_antiga" for d in ficha["dimensions"])


def test_alias_repetido_e_recusado_no_registro() -> None:
    registry: dict[str, Any] = copy.deepcopy(REGISTRO)
    registry["familias"][0]["legacy_families"] = [copy.deepcopy(REGISTRO["familias"][0])]
    with pytest.raises(ValueError, match="repetido"):
        Families(registry)


def test_universo_que_entra_em_familia_preserva_link_e_selecao_do_original() -> None:
    registry = copy.deepcopy(REGISTRO)
    registry["universos"] = [
        {
            "concept_id": "uni_x",
            "label": "Conceito",
            "note": "Nota preservada",
            "options": [
                {
                    "kpi_id": "sidra_t4311_v4319",
                    "target_kpi_id": "fam_abc",
                    "label": "Total",
                    "full_label": "Original",
                    "table_ids": ["4311", "4314"],
                },
                {
                    "kpi_id": "outro",
                    "label": "Indígenas",
                    "full_label": "Outro",
                    "table_ids": ["1"],
                },
            ],
        }
    ]
    inner = Inner()
    service = FamilyKpiService(inner, Families(registry))
    nav_raw, bodies = service.serialized(CTX)
    items = json.loads(nav_raw)["themes"][0]["subthemes"][0]["kpis"]
    assert [(k["kpi_id"], k["label"]) for k in items] == [("fam_abc", "Conceito")]
    for kid in ["fam_abc", "sidra_t4311_v4319"]:
        body = json.loads(bodies[kid])
        assert body["universes"]["options"][0]["kpi_id"] == kid
        assert body["caveats"][0] == "Nota preservada"
        assert "target_kpi_id" not in body["universes"]["options"][0]
    assert json.loads(bodies["outro"])["universes"]["options"][0]["kpi_id"] == "fam_abc"
    assert service.kpi(CTX, "sidra_t4311_v4319") == "sidra_t4311_v4319"
    assert inner.calls == []
