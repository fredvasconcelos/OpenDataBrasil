"""Famílias de tabelas irmãs (ADR-0046, E3): regras D1, D3, D4 e D5."""

from __future__ import annotations

import runpy
from decimal import Decimal
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "infrastructure/scripts/gerar_familias_sidra.py"
MOD = runpy.run_path(str(SCRIPT))
D = Decimal


def pts(*vals: tuple[str, str, int]) -> dict:
    return {("brasil", "brasil:1", p): (D(v), d) for p, v, d in vals}


def test_total_igual_ate_a_precisao_publicada() -> None:
    """D3: 12,35 (2 casas) e 12,346 (3 casas) coincidem em 2 casas."""
    assert MOD["compare"](pts(("2020", "12.35", 2)), pts(("2020", "12.346", 3)))[0] == (
        "igual_arredondado"
    )
    assert MOD["compare"](pts(("2020", "10", 0)), pts(("2020", "10", 0)))[0] == "igual_exato"
    status, n, detalhe = MOD["compare"](pts(("2020", "12.4", 1)), pts(("2020", "12.6", 1)))
    assert (status, n) == ("diferente", 1)
    assert "2020" in detalhe
    assert MOD["compare"](pts(("2019", "1", 0)), pts(("2020", "1", 0)))[0] == "sem_ponto_comum"


def test_familia_e_transitiva() -> None:
    """D1: A = B e B = C formam uma família."""
    u = MOD["Union"](["1", "2", "3", "4"])
    u.join("1", "2")
    u.join("2", "3")
    assert sorted(u.groups()) == [["1", "2", "3"], ["4"]]


def test_tabela_base() -> None:
    """D5: menos classificações; depois cobertura; depois o menor código."""
    info = {
        "10": {"classes": ["Sexo", "Idade"], "levels": {"brasil"}, "periods": {"2020"}},
        "20": {"classes": ["Sexo"], "levels": {"brasil"}, "periods": {"2020"}},
        "30": {"classes": ["Cor"], "levels": {"brasil", "uf"}, "periods": {"2020"}},
    }
    assert MOD["base_table"](["10", "20", "30"], info) == "30"
    assert MOD["base_table"](["10", "20"], info) == "20"


def test_titulo_sem_anos_para_series_de_edicoes() -> None:
    """D4: PNS 2013 e 2019 com o mesmo título sem os anos."""
    a = "Mulheres atendidas por médico no último parto, por cor ou raça (2013)"
    b = "Mulheres atendidas por médico no último parto, por cor ou raça (2019)"
    assert MOD["title_key"](a) == MOD["title_key"](b)


def dim(cid: str, label: str, cats: list[tuple[str, str]]) -> dict:
    return {
        "classification_id": cid,
        "label": label,
        "categories": [{"category_id": i, "name": n} for i, n in cats],
    }


SITUACAO = [("1", "Urbana"), ("2", "Rural")]


def test_registro_junta_opcoes_iguais_e_separa_homonimas() -> None:
    """D6: Situação nas duas tabelas é uma opção; idade com faixas diferentes, duas."""
    kpis = {
        "sidra_t4311_v4319": {
            "dimensions": [
                dim("t4311c58", "Grupo de idade", [("1", "18 a 29"), ("2", "30 ou mais")]),
                dim("t4311c1", "Situação do domicílio", SITUACAO),
            ]
        },
        "sidra_t4314_v4319": {
            "dimensions": [
                dim("t4314c58", "Grupo de idade", [("9", "18 a 59"), ("8", "60 ou mais")]),
                dim("t4314c1", "Situação do domicílio", SITUACAO),
            ]
        },
    }
    fam = {
        "familia": "Fabc",
        "tabela_base": "4311",
        "kpis": "sidra_t4311_v4319;sidra_t4314_v4319",
        "rotulo": "Percentual",
        "pesquisa": "PNS",
        "assunto": "Alimentação",
        "unidade": "%",
        "variavel": "v4319",
    }
    (reg,) = MOD["build_registry"]([fam], kpis)
    assert reg["kpi_id"] == "fam_abc"
    assert [o["id"] for o in reg["options"]] == ["t4311c58", "t4311c1", "t4314c58"]
    situacao = next(o for o in reg["options"] if o["id"] == "t4311c1")
    assert situacao["members"] == {"4311": "t4311c1", "4314": "t4314c1"}
    assert MOD["member_for"](reg, ["t4314c58", "t4311c1"])["table"] == "4314"
    assert MOD["member_for"](reg, ["t4311c58", "t4314c58"]) is None  # não publicadas juntas
    assert MOD["member_for"](reg, [])["table"] == "4311"
    rotulos = [o["label"] for o in reg["options"]]
    assert rotulos == [
        "Grupo de idade (2 categorias)",
        "Situação do domicílio",
        "Grupo de idade (2 categorias)",
    ]
