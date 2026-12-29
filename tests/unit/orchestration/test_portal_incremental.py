"""Portal combinado por acréscimo (ADR-0063)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from odb_orchestration.portal_incremental import AcrescimoInvalidoError, acrescentar

REGRAS = """
import re
SUPPORT = re.compile(r"coeficiente de variação", re.I)
def native_table(kpi_id):
    m = re.match(r"^sidra_t(\\d+)_", kpi_id)
    return m.group(1) if m else None
def native_measure_label(kpi, indicador):
    return kpi["label"]
def load_superseded(caminho):
    return {"99": "substituída pela 100"}
"""


def _k(t: int, v: int, rotulo: str = "") -> dict[str, Any]:
    kid = f"sidra_t{t}_v{v}"
    return {"id": kid, "indicator": kid, "label": rotulo or kid}


def _portal(temas: list[tuple[str, list[tuple[str, list[dict[str, Any]]]]]]) -> dict[str, Any]:
    return {
        "themes": [
            {
                "id": tid,
                "label": tid,
                "subthemes": [{"id": sid, "label": sid, "kpis": ks} for sid, ks in subs],
            }
            for tid, subs in temas
        ],
        "dimension_order": ["t1c1"],
    }


def _panorama(portal: dict[str, Any]) -> dict[str, Any]:
    return {
        "temas": [
            {
                "id": t["id"],
                "label": t["label"],
                "subtemas": [
                    {
                        "id": s["id"],
                        "label": s["label"],
                        "kpis": [{"id": k["id"]} for k in s["kpis"]],
                    }
                    for s in t["subthemes"]
                ],
            }
            for t in portal["themes"]
        ]
    }


@pytest.fixture
def arquivos(tmp_path: Path) -> dict[str, Path]:
    script = tmp_path / "regras.py"
    script.write_text(REGRAS, encoding="utf-8")
    pares = tmp_path / "pares.csv"
    pares.write_text("curado,nativo\npop_total,sidra_t1_v9\n", encoding="utf-8")
    sub = tmp_path / "substituidas.json"
    sub.write_text(json.dumps({}), encoding="utf-8")
    return {"script": script, "pares": pares, "substituidas": sub}


def _rodar(
    arquivos: dict[str, Path],
    base: dict[str, Any],
    nativo_base: dict[str, Any],
    novo: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    indicadores = [
        {"id": k["id"], "path": ["IBGE", "Pesquisa X"]}
        for t in novo["themes"]
        for s in t["subthemes"]
        for k in s["kpis"]
    ]
    return acrescentar(
        script=arquivos["script"],
        portal_base=base,
        panorama_base=_panorama(base),
        nativo_base=nativo_base,
        nativo_novo=novo,
        semantica_nova={"indicators": indicadores},
        pares=arquivos["pares"],
        substituidas=arquivos["substituidas"],
    )


def test_kpi_novo_entra_na_posicao_do_nativo_e_filtros_valem(arquivos: dict[str, Path]) -> None:
    nativo_base = _portal([("pop", [("s1", [_k(1, 1), _k(1, 3)])])])
    base = _portal(
        [
            ("curado", [("c1", [{"id": "pop_total", "indicator": "x", "label": "x"}])]),
            *[
                (t["id"], [(s["id"], s["kpis"]) for s in t["subthemes"]])
                for t in nativo_base["themes"]
            ],
        ]
    )
    novo = _portal(
        [
            (
                "pop",
                [
                    (
                        "s1",
                        [
                            _k(1, 1),
                            _k(1, 2),
                            _k(1, 3),
                            _k(1, 4, "Coeficiente de variação"),
                            _k(1, 9),
                        ],
                    ),
                    ("s2", [_k(99, 1), _k(5, 1)]),
                ],
            )
        ]
    )
    novo["dimension_order"] = ["t1c1", "t5c2"]
    portal, panorama, rel = _rodar(arquivos, base, nativo_base, novo)

    tema = next(t for t in portal["themes"] if t["id"] == "pop")
    assert [k["id"] for k in tema["subthemes"][0]["kpis"]] == [
        "sidra_t1_v1",
        "sidra_t1_v2",
        "sidra_t1_v3",
    ]
    assert [s["id"] for s in tema["subthemes"]] == ["s1", "s2"]
    assert [k["id"] for k in tema["subthemes"][1]["kpis"]] == ["sidra_t5_v1"]
    assert rel["kpis_novos"] == ["sidra_t1_v2", "sidra_t5_v1"]
    assert rel["suporte_removido"] == 1
    assert rel["duplicados_removidos"] == ["sidra_t1_v9"]
    assert rel["substituidas_removidas"] == {"sidra_t99_v1": "substituída pela 100"}
    assert portal["dimension_order"] == ["t1c1", "t5c2"]
    pan = next(t for t in panorama["temas"] if t["id"] == "pop")
    assert pan["subtemas"][1]["kpis"][0] == {
        "id": "sidra_t5_v1",
        "label": "sidra_t5_v1",
        "tabela": "5",
        "variavel": "1",
        "pesquisa": "Pesquisa X",
    }
    # A base fica intacta.
    assert [k["id"] for k in base["themes"][1]["subthemes"][0]["kpis"]] == [
        "sidra_t1_v1",
        "sidra_t1_v3",
    ]


def test_tema_novo_com_id_de_curado_e_renomeado(arquivos: dict[str, Path]) -> None:
    nativo_base = _portal([("pop", [("s1", [_k(1, 1)])])])
    base = _portal(
        [
            ("pop", [("s1", [_k(1, 1)])]),
            ("agro", [("c9", [{"id": "c", "indicator": "c", "label": "c"}])]),
        ]
    )
    novo = _portal([("pop", [("s1", [_k(1, 1)])]), ("agro", [("a1", [_k(7, 1)])])])
    portal, _, rel = _rodar(arquivos, base, nativo_base, novo)
    assert rel["temas_novos"] == ["sidra_agro"]
    assert [t["id"] for t in portal["themes"]] == ["pop", "sidra_agro", "agro"]


def test_kpi_novo_ja_no_combinado_interrompe(arquivos: dict[str, Path]) -> None:
    nativo_base = _portal([("pop", [("s1", [_k(1, 1)])])])
    base = _portal([("pop", [("s1", [_k(1, 1)])]), ("cur", [("c", [_k(1, 2)])])])
    novo = _portal([("pop", [("s1", [_k(1, 1), _k(1, 2)])])])
    with pytest.raises(AcrescimoInvalidoError, match="sidra_t1_v2"):
        _rodar(arquivos, base, nativo_base, novo)
