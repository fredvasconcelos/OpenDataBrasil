"""Confere o gerador do catálogo em camadas (ADR-0046, E1)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[3] / "infrastructure/scripts/gerar_catalogo_camadas.py"
SPEC = importlib.util.spec_from_file_location("gerar_catalogo_camadas", SCRIPT)
assert SPEC is not None
assert SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

RELEASE = "062868ba-5742-4dc9-b21f-0450489de24e"
WHEN = datetime(2026, 12, 5, tzinfo=UTC)


def kpi(kpi_id: str, label: str, table: str, **extra: object) -> dict[str, object]:
    return {
        "kpi_id": kpi_id,
        "label": label,
        "name": extra.pop("name", label),
        "description": extra.pop("description", label),
        "unit": "Pessoas",
        "periods": ["2010", "2022"],
        "map_levels": ["uf"],
        "dimensions": [{"label": "Sexo", "categories": [{"name": "Homens"}] * 50}],
        "caveats": extra.pop("caveats", ["Nota comum"]),
        "source": {
            "source_table_id": table,
            "reference_url": f"https://x/{table}",
            "license_id": "l",
        },
        **extra,
    }


NAV = {
    "release_id": RELEASE,
    "scope": "demografia",
    "dimension_order": ["c2", "c86"],
    "themes": [
        {
            "theme_id": "populacao",
            "label": "População",
            "filters": [],
            "subthemes": [
                {
                    "subtheme_id": "t1",
                    "label": "Tabela 1",
                    "kpis": [
                        kpi("k1", "População", "1"),
                        kpi("k2", "Homens", "1", description="Pessoas do sexo masculino"),
                    ],
                    "planned": [
                        {"kpi_id": "p1", "label": "Futuro", "source_table_id": "9", "survey": "S"}
                    ],
                }
            ],
        },
        {
            "theme_id": "saude",
            "label": "Saúde",
            "filters": [],
            "subthemes": [
                {
                    "subtheme_id": "t2",
                    "label": "Tabela 2",
                    "kpis": [kpi("k3", "Óbitos", "2")],
                    "planned": [],
                }
            ],
        },
    ],
}


def test_camadas_tem_contagens_busca_e_detalhe_sem_categorias() -> None:
    layers = MODULE.build_layers(NAV, {"linhas_processadas": 7}, WHEN)
    shell = layers["shell.json"]
    assert shell["counts"] == {"kpis": 3, "planned": 1, "themes": 2, "subthemes": 2, "tables": 2}
    assert shell["contador"] == {"linhas_processadas": 7}
    rows = layers["search.json"]["kpis"]["rows"]
    assert rows[0] == ["k1", "População", 0, "1", None, None]
    assert rows[1][5] == "Pessoas do sexo masculino"
    assert layers["search.json"]["dimension_order"] == ["c2", "c86"]
    detail = layers["themes/populacao.json"]
    assert detail["caveats"] == ["Nota comum"]
    assert detail["kpis"]["k1"]["caveats"] == [0]
    assert detail["kpis"]["k1"]["dimensions"] == ["Sexo"]
    assert "categories" not in json.dumps(layers)


def test_gravacao_com_manifesto_confere_hash(tmp_path: Path) -> None:
    root = MODULE.write_layers(MODULE.build_layers(NAV, None, WHEN), tmp_path)
    assert root == tmp_path / RELEASE
    manifest = json.loads((root / "manifest.json").read_text())
    assert set(manifest["files"]) == {
        "shell.json",
        "search.json",
        "themes/populacao.json",
        "themes/saude.json",
    }
    for relative, info in manifest["files"].items():
        raw = (root / relative).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == info["sha256"]
    assert not list(root.rglob("*.tmp"))


def test_mesma_entrada_gera_os_mesmos_bytes(tmp_path: Path) -> None:
    a = MODULE.write_layers(MODULE.build_layers(NAV, None, WHEN), tmp_path / "a")
    b = MODULE.write_layers(MODULE.build_layers(NAV, None, WHEN), tmp_path / "b")
    assert (a / "manifest.json").read_bytes() == (b / "manifest.json").read_bytes()


@pytest.mark.parametrize(("campo", "valor"), [("release_id", "../x"), ("theme_id", "../../etc")])
def test_recusa_identificadores_que_virariam_caminho(campo: str, valor: str) -> None:
    nav = json.loads(json.dumps(NAV))
    if campo == "release_id":
        nav["release_id"] = valor
    else:
        nav["themes"][0]["theme_id"] = valor
    with pytest.raises(ValueError, match="inválido"):
        MODULE.build_layers(nav, None, WHEN)


MACROS = {
    "macrotemas": [
        {"id": "populacao", "label": "População e demografia", "assuntos": ["População "]},
        {"id": "saude", "label": "Saúde", "assuntos": ["Saúde"]},
        {"id": "gestao", "label": "Gestão pública municipal", "assuntos": []},
    ],
    "divisoes": [
        {
            "assunto": "Geral",
            "macrotema_por_pesquisa": {
                "Pesquisa de Informações Básicas Municipais": "gestao",
                "Censo Demográfico": "populacao",
            },
        }
    ],
}


def nav_com_geral() -> dict[str, Any]:
    nav: dict[str, Any] = json.loads(json.dumps(NAV))
    nav["themes"].append(
        {
            "theme_id": "geral",
            "label": "Geral",
            "filters": [],
            "subthemes": [
                {
                    "subtheme_id": "t10",
                    "label": "Municípios",
                    "kpis": [kpi("k10", "Municípios", "10")],
                    "planned": [],
                },
                {
                    "subtheme_id": "t11",
                    "label": "Pessoas",
                    "kpis": [kpi("k11", "Pessoas", "11")],
                    "planned": [],
                },
            ],
        }
    )
    return nav


SURVEYS = {"10": "Pesquisa de Informações Básicas Municipais", "11": "Censo Demográfico "}.get


def test_macrotemas_agrupam_assuntos_e_dividem_geral_por_pesquisa() -> None:
    nav, macros = MODULE.apply_macrothemes(nav_com_geral(), MACROS, SURVEYS)
    ids = [t["theme_id"] for t in nav["themes"]]
    assert ids == [
        "populacao",
        "saude",
        "geral_pesquisa_de_informacoes_basicas_municipais",
        "geral_censo_demografico",
    ]
    assert nav["themes"][3]["label"] == "Censo Demográfico"
    assert macros == [
        {
            "id": "populacao",
            "label": "População e demografia",
            "themes": ["populacao", "geral_censo_demografico"],
        },
        {"id": "saude", "label": "Saúde", "themes": ["saude"]},
        {
            "id": "gestao",
            "label": "Gestão pública municipal",
            "themes": ["geral_pesquisa_de_informacoes_basicas_municipais"],
        },
    ]
    layers = MODULE.build_layers(nav, None, WHEN, macros)
    assert layers["search.json"]["macrothemes"][0]["themes"] == [0, 3]
    shell_macro = layers["shell.json"]["macrothemes"][0]
    assert (shell_macro["kpis"], shell_macro["planned"]) == (3, 1)
    assert "themes/geral_censo_demografico.json" in layers


def test_assunto_sem_macrotema_falha() -> None:
    config = json.loads(json.dumps(MACROS))
    config["macrotemas"][1]["assuntos"] = []
    with pytest.raises(ValueError, match="sem macrotema: Saúde"):
        MODULE.apply_macrothemes(nav_com_geral(), config, SURVEYS)


def test_pesquisa_sem_entrada_na_divisao_falha() -> None:
    with pytest.raises(ValueError, match="tabela 11"):
        MODULE.apply_macrothemes(
            nav_com_geral(), MACROS, {"10": "Pesquisa de Informações Básicas Municipais"}.get
        )


def test_unidade_sem_entrada_faz_a_geracao_falhar() -> None:
    """ADR-0047, D2: unidade do release fora de unidades.toml interrompe a geração."""
    nav = {
        "themes": [
            {
                "tables": [
                    {
                        "kpis": [
                            {"kpi_id": "a", "unit": "Mil pessoas"},
                            {"kpi_id": "b", "unit": "Furlongs"},
                        ]
                    }
                ]
            }
        ]
    }
    config = {"unidades": [{"publicada": "Mil pessoas"}]}
    with pytest.raises(SystemExit, match="Furlongs"):
        MODULE.check_units(nav, config)
    MODULE.check_units({"themes": [{"kpis": [{"kpi_id": "a", "unit": "Mil pessoas"}]}]}, config)


def test_display_da_unidade_no_l2() -> None:
    """ADR-0047, D8.2: o L2 leva o mesmo bloco ``display`` da API."""
    units = {
        "unidades": [
            {
                "publicada": "Mil pessoas",
                "tipo": "quantidade",
                "fator": 1000,
                "plural": "pessoas",
                "abreviar": True,
            }
        ]
    }
    block = MODULE.display_of("Mil pessoas", {u["publicada"]: u for u in units["unidades"]})
    assert block == {
        "unit_published": "Mil pessoas",
        "unit_base": "pessoas",
        "factor": 1000,
        "kind": "quantidade",
        "abbreviate": True,
        "rule_version": "exibicao-valores/1",
    }
    assert MODULE.display_of("Furlongs", {}) is None
