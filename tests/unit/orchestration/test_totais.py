"""ADR-0064: Total sem valor na fonte e KPI vazio, no pacote."""

from __future__ import annotations

from typing import Any

import polars as pl
import pytest

from odb_orchestration import totais

ORDEM = {"i": ["faixa", "cnae"]}


def _celulas(linhas: list[tuple[str, list[str], str]]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "indicator_id": [x[0] for x in linhas],
            "detalhadas": [x[1] for x in linhas],
            "value_status": [x[2] for x in linhas],
        },
        schema={
            "indicator_id": pl.String,
            "detalhadas": pl.List(pl.String),
            "value_status": pl.String,
        },
    )


def test_abertura_com_valor_nao_muda_nada() -> None:
    c = _celulas([("i", [], "valid"), ("i", ["cnae"], "not_applicable")])
    assert totais.avaliar(c, ORDEM) == {}


def test_escolhe_a_classificacao_com_mais_valores() -> None:
    c = _celulas(
        [
            ("i", [], "not_applicable"),
            ("i", ["faixa"], "valid"),
            ("i", ["cnae"], "valid"),
            ("i", ["cnae"], "true_zero"),
            ("i", ["cnae", "faixa"], "valid"),
        ]
    )
    d = totais.avaliar(c, ORDEM)["i"]
    assert d["acao"] == "detalhar"
    assert d["classificacoes"] == ["cnae"]


def test_empate_segue_a_ordem_do_kpi() -> None:
    c = _celulas([("i", [], "not_applicable"), ("i", ["cnae"], "valid"), ("i", ["faixa"], "valid")])
    assert totais.avaliar(c, ORDEM)["i"]["classificacoes"] == ["faixa"]


def test_precisa_de_duas_classificacoes() -> None:
    c = _celulas(
        [
            ("i", [], "not_applicable"),
            ("i", ["faixa"], "not_applicable"),
            ("i", ["cnae", "faixa"], "valid"),
        ]
    )
    assert totais.avaliar(c, ORDEM)["i"]["classificacoes"] == ["faixa", "cnae"]


def test_sem_valor_algum_sai_do_portal() -> None:
    c = _celulas([("i", [], "not_applicable"), ("i", ["cnae"], "suppressed")])
    assert totais.avaliar(c, ORDEM)["i"]["acao"] == "retirar"


def _portal() -> dict[str, Any]:
    def dim(c: str) -> dict[str, Any]:
        return {
            "classification": c,
            "share_basis": None,
            "share_base_category": None,
            "sum_categories": True,
            "total_published": True,
        }

    kpis = [
        {"id": "k1", "indicator": "i", "dimensions": [dim("faixa"), dim("cnae")]},
        {"id": "k2", "indicator": "vazio", "dimensions": [dim("m")]},
        {"id": "k3", "indicator": "outro", "dimensions": []},
    ]
    kpis[0]["category_shares"] = True
    return {"themes": [{"subthemes": [{"kpis": kpis}]}]}


def test_aplicar_detalha_e_retira() -> None:
    panorama = {"temas": [{"subtemas": [{"kpis": [{"kpi": "k2"}, {"kpi": "k3"}]}]}]}
    decisoes = {
        "i": {"acao": "detalhar", "classificacoes": ["cnae"]},
        "vazio": {"acao": "retirar"},
    }
    portal, pan, rel = totais.aplicar(_portal(), panorama, decisoes)
    kpis = portal["themes"][0]["subthemes"][0]["kpis"]
    assert [k["id"] for k in kpis] == ["k1", "k3"]
    cnae = kpis[0]["dimensions"][1]
    assert cnae["total_published"] is False
    assert cnae["sum_categories"] is False
    assert cnae["share_basis"] == "none"
    assert kpis[0]["dimensions"][0]["total_published"] is True
    assert kpis[0]["category_shares"] is True  # a faixa continua com participação
    assert pan["temas"][0]["subtemas"][0]["kpis"] == [{"kpi": "k3"}]
    assert rel == {
        "detalhados": [{"kpi": "k1", "classificacoes": ["cnae"]}],
        "retirados": ["k2"],
        "retirados_do_panorama": 1,
    }


def test_sem_participacao_restante_desliga_category_shares() -> None:
    decisoes = {"i": {"acao": "detalhar", "classificacoes": ["faixa", "cnae"]}}
    portal, _, _ = totais.aplicar(_portal(), {}, decisoes)
    assert portal["themes"][0]["subthemes"][0]["kpis"][0]["category_shares"] is False


def test_decisao_fora_do_kpi_e_recusada() -> None:
    with pytest.raises(ValueError, match="fora do KPI"):
        totais.aplicar(_portal(), {}, {"i": {"acao": "detalhar", "classificacoes": ["x"]}})
