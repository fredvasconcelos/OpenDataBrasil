"""Cadastro de séries unificadas (ADR-0052): regras U2, U3 e U7 e o cadastro aprovado."""

from __future__ import annotations

import copy
import runpy
import tomllib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
G = runpy.run_path(str(ROOT / "infrastructure/scripts/gerar_series_unificadas.py"))
CadastroInvalido = G["CadastroInvalidoError"]


def descritor(
    tabela: str, periodos: list[int], cats: list[str], var: str = "215"
) -> dict[str, Any]:
    return {
        "Id": int(tabela),
        "Periodos": [{"Codigo": p} for p in periodos],
        "Variaveis": [{"Id": int(var), "Tipo": "Básica", "UnidadeMedida": "Mil Reais"}],
        "Classificacoes": [
            {"Id": 1, "Categorias": [{"Id": 100 + n, "Nome": c} for n, c in enumerate(cats)]}
        ],
    }


DESC = {
    "1": descritor(
        "1",
        [2005, 2013],
        ["0000 Brasil", "0500 Carvão", "0500.2010 Carvão mineral", "0500.9020 Extração de carvão"],
    ),
    "2": descritor(
        "2",
        [2014, 2023],
        [
            "0000",
            "0500 Carvão",
            "0500.2010 Carvão mineral",
            "0500.9020 Extração de carvão e hulhas",
            "0500.2050 Novo",
        ],
    ),
}
SERIE: dict[str, Any] = {
    "id": "teste",
    "classificacao_id": "teste",
    "fases": [
        {
            "tabela": "1",
            "periodos": ["2005", "2013"],
            "regime": "Lista 2013",
            "classificacao": "1",
            "total": "100",
        },
        {
            "tabela": "2",
            "periodos": ["2014", "2023"],
            "regime": "Lista 2016",
            "classificacao": "1",
            "total": "100",
        },
    ],
    "medidas": [{"id": "valor", "unidade": "Mil Reais", "variaveis": {"1": "215", "2": "215"}}],
}


def test_identicas_se_unem_e_descricao_diferente_fica_separada_para_revisao() -> None:
    G["validar_serie"](SERIE, DESC, set())
    cats, revisao = G["unir_categorias"](SERIE, DESC)
    por_chave = {c["key"]: c for c in cats}
    assert len(por_chave["teste:0000"]["members"]) == 2  # "0000 Brasil" e "0000" são o Total
    assert len(por_chave["teste:0500_2010"]["members"]) == 2
    separados = [c for c in cats if c["code"] == "0500.9020"]
    assert len(separados) == 2
    assert {c["label"] for c in separados} == {
        "0500.9020 Extração de carvão · Lista 2013",
        "0500.9020 Extração de carvão e hulhas · Lista 2016",
    }
    assert [r["codigo"] for r in revisao] == ["0500.9020"]
    assert {c["key"] for c in separados} == {"teste:0500_9020_t1", "teste:0500_9020_t2"}
    assert por_chave["teste:0500_2010"]["parent_code"] == "0500"


def test_agrupamento_com_prova_une_as_equivalentes_sem_somar() -> None:
    serie = copy.deepcopy(SERIE)
    serie["agrupamentos"] = [
        {
            "id": "g1",
            "membros": ["0500.9020 Extração de carvão", "0500.9020 Extração de carvão e hulhas"],
            "prova": "correspondência oficial (teste)",
            "nota": "Descrição ampliada sem mudar o conteúdo.",
        }
    ]
    cats, revisao = G["unir_categorias"](serie, DESC)
    (unica,) = [c for c in cats if c["code"] == "0500.9020"]
    assert unica["grouping"] == "g1"
    assert [m["tabela"] for m in unica["members"]] == ["1", "2"]
    assert {m["nome"] for m in unica["members"]} == {
        "0500.9020 Extração de carvão",
        "0500.9020 Extração de carvão e hulhas",
    }
    assert revisao[0]["agrupado"] == "sim"


def test_classes_por_codigo_unem_a_cnae_e_rotulam_pela_fase_vigente() -> None:
    desc = copy.deepcopy(DESC)
    desc["2"]["Classificacoes"][0]["Categorias"][1]["Nome"] = "0500 Carvão (grafia nova)"
    sem = G["unir_categorias"](SERIE, desc)[0]
    assert len([c for c in sem if c["code"] == "0500"]) == 2
    serie = {**copy.deepcopy(SERIE), "classes_por_codigo": "CNAE 2.0 nas duas fases"}
    cats, revisao = G["unir_categorias"](serie, desc)
    (classe,) = [c for c in cats if c["code"] == "0500"]
    assert classe["key"] == "teste:0500"
    assert classe["label"] == "0500 Carvão (grafia nova)"
    assert {m["nome"] for m in classe["members"]} == {"0500 Carvão", "0500 Carvão (grafia nova)"}
    # Produtos continuam pela regra código + descrição.
    assert len([c for c in cats if c["code"] == "0500.9020"]) == 2
    assert {r["codigo"]: r["agrupado"] for r in revisao}["0500"] == "sim"


def test_correspondencia_oficial_agrupa_so_os_equivalentes() -> None:
    eq = {
        "0500.9020": {
            "codigo": "0500.9020",
            "estado": "equivalente",
            "com_mudanca_de_unidade": "False",
        }
    }
    cats, revisao = G["unir_categorias"](SERIE, DESC, eq)
    (unica,) = [c for c in cats if c["code"] == "0500.9020"]
    assert unica["grouping"] == "correspondencia_0500.9020"
    assert unica["label"] == "0500.9020 Extração de carvão e hulhas"  # fase vigente
    assert revisao[0]["agrupado"] == "sim"
    nao = {"0500.9020": {**eq["0500.9020"], "estado": "nao_equivalente"}}
    assert (
        len([c for c in G["unir_categorias"](SERIE, DESC, nao)[0] if c["code"] == "0500.9020"]) == 2
    )


def test_mudanca_de_unidade_nao_agrupa_quantidades() -> None:
    serie = copy.deepcopy(SERIE)
    serie["medidas"].append(
        {"id": "qtd", "unidade": "Vide categorias da classificação", "variaveis": {"1": "214"}}
    )
    eq = {
        "0500.9020": {
            "codigo": "0500.9020",
            "estado": "equivalente",
            "com_mudanca_de_unidade": "True",
        }
    }
    with pytest.raises(CadastroInvalido, match="unidade"):
        G["unir_categorias"](serie, DESC, eq)


def test_agrupamento_sem_prova_e_recusado() -> None:
    serie = copy.deepcopy(SERIE)
    serie["agrupamentos"] = [{"id": "g1", "membros": ["0500.9020 Extração de carvão"], "nota": "x"}]
    with pytest.raises(CadastroInvalido, match="sem prova"):
        G["unir_categorias"](serie, DESC)


@pytest.mark.parametrize(
    ("mudanca", "motivo"),
    [
        (lambda s: s["fases"][1].update(periodos=["2014", "2024"]), "períodos"),
        (lambda s: s["fases"][1].update(periodos=["2015", "2023"]), "períodos"),
        (lambda s: s["medidas"][0].update(unidade="Unidades"), "outra unidade"),
        (lambda s: s["fases"][0].update(total="101"), "0000"),
        (lambda s: s.update(anteriores=[{"tabelas": ["2"], "motivo": "x"}]), "anterior"),
        (lambda s: s.update(classificacao_id="com_sublinhado"), "padrão do portal"),
    ],
)
def test_cadastro_invalido_e_recusado(mudanca: Any, motivo: str) -> None:
    serie = copy.deepcopy(SERIE)
    mudanca(serie)
    with pytest.raises(CadastroInvalido, match=motivo):
        G["validar_serie"](serie, DESC, set())


def test_fases_sobrepostas_violam_um_valor_por_periodo() -> None:
    desc = {**DESC, "2": descritor("2", [2013, 2023], ["0000", "0500 Carvão"])}
    serie = copy.deepcopy(SERIE)
    serie["fases"][1]["periodos"] = ["2013", "2023"]
    with pytest.raises(CadastroInvalido, match="sobrepõem"):
        G["validar_serie"](serie, desc, set())


def test_fase_substituida_e_recusada() -> None:
    with pytest.raises(CadastroInvalido, match="substituída"):
        G["validar_serie"](SERIE, DESC, {"1"})


def test_cadastro_aprovado_da_pia_produto() -> None:
    cadastro = tomllib.loads((ROOT / "configs/catalog/series-unificadas.toml").read_text("utf-8"))
    (pia,) = cadastro["series"]
    assert [f["tabela"] for f in pia["fases"]] == ["5806", "7752", "10476"]
    assert {m["id"] for m in pia["medidas"]} >= {"valor_producao", "numero_informacoes"}
    # Variáveis diferentes não se juntam (U3): vendas até 2013 e receita líquida desde 2014.
    medidas = {m["id"]: m["variaveis"] for m in pia["medidas"]}
    assert medidas["valor_vendas"] == {"5806": "1983"}
    assert set(medidas["receita_liquida_vendas"]) == {"7752", "10476"}
    assert not pia.get("agrupamentos")
    assert pia["classificacao_id"] == "piaprodlist"
