"""Famílias de tabelas irmãs (ADR-0046, E3): regras D1, D3, D4 e D5."""

from __future__ import annotations

import copy
import runpy
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "infrastructure/scripts/gerar_familias_sidra.py"
MOD = runpy.run_path(str(SCRIPT))
D = Decimal


def pts(*vals: tuple[str, str, int]) -> dict[tuple[str, str, str], tuple[Decimal, int]]:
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


def dim(cid: str, label: str, cats: list[tuple[str, str]]) -> dict[str, Any]:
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


def unidade(kid: str, label: str, periods: list[str]) -> dict[str, Any]:
    return {
        "kpi_id": kid,
        "label": label,
        "pesquisa": "Censo Demográfico",
        "assunto": "Geral",
        "unidade": "Pessoas",
        "tipo_periodo": "Ano",
        "tables": [kid[1:]],
        "periods": periods,
    }


def test_universos_do_mais_amplo_ao_especifico_com_nota_de_metodologia() -> None:
    """ADR-0054: 10/14 anos e indígenas viram um conceito; a idade mínima ganha a nota."""
    ocupadas = "ocupadas na semana"
    units = [
        unidade("t10276", f"Pessoas indígenas de 14 anos ou mais de idade {ocupadas}", ["2022"]),
        unidade("t10263", f"Pessoas de 14 anos ou mais de idade {ocupadas}", ["2022"]),
        unidade("t10268", f"Pessoas de 10 anos ou mais de idade {ocupadas}", ["2010"]),
        unidade("t10278", f"Pessoas indígenas de 10 anos ou mais de idade {ocupadas}", ["2010"]),
        unidade("t99999", "Domicílios em Terras Indígenas", ["2022"]),
    ]
    (conceito,), fora = MOD["build_universes"](units)
    assert fora == []
    assert conceito["label"] == "Pessoas ocupadas na semana"
    assert [o["label"] for o in conceito["options"]] == [
        "Total · 10 anos ou mais (2010)",
        "Total · 14 anos ou mais (2022)",
        "Indígenas · 10 anos ou mais (2010)",
        "Indígenas · 14 anos ou mais (2022)",
    ]
    assert "Mudança de metodologia" in conceito["note"]
    assert MOD["universe_of"]("Domicílios em Terras Indígenas")[1]["group"] is None


def test_qualificadores_repetidos_nao_sao_universo() -> None:
    units = [
        unidade("t00001", "Pessoas de 10 anos ou mais de idade ocupadas", ["2010"]),
        unidade("t00002", "Pessoas de 10 anos ou mais de idade ocupadas", ["2022"]),
    ]
    conceitos, fora = MOD["build_universes"](units)
    assert conceitos == []
    assert fora == ["Pessoas ocupadas"]


def test_mesma_edicao_com_duas_idades_nao_e_mudanca_de_metodologia() -> None:
    units = [
        unidade("t10263", "Pessoas de 14 anos ou mais de idade ocupadas", ["2022"]),
        unidade("t10268", "Pessoas de 10 anos ou mais de idade ocupadas", ["2022"]),
    ]
    (conceito,), _ = MOD["build_universes"](units)
    assert conceito["note"] is None


def registro_minimo(fid: str, tabelas: list[str]) -> dict[str, Any]:
    base = tabelas[0]
    return {
        "family": fid,
        "kpi_id": "fam_" + fid[1:],
        "base": {"table": base, "kpi_id": f"sidra_t{base}_v93"},
        "members": [
            {"table": t, "kpi_id": f"sidra_t{t}_v93", "options": [f"t{base}c2"]} for t in tabelas
        ],
        "options": [
            {"id": f"t{base}c2", "label": "Sexo", "members": {t: f"t{t}c2" for t in tabelas}}
        ],
    }


def test_irma_nova_e_troca_de_base_preservam_id_e_opcoes_anteriores() -> None:
    anterior = {"familias": [registro_minimo("Fold", ["20", "30"])]}
    novo = [registro_minimo("Fnew", ["10", "20", "30"])]
    original = copy.deepcopy(novo)
    (familia,), renomeados = MOD["preserve_registry_ids"](novo, anterior)
    assert (familia["family"], familia["kpi_id"]) == ("Fold", "fam_old")
    assert familia["base"]["table"] == "10"
    assert familia["options"][0]["id"] == "t20c2"
    assert familia["options"][0]["members"]["10"] == "t10c2"
    assert all(m["options"] == ["t20c2"] for m in familia["members"])
    assert renomeados == {"Fnew": "Fold"}
    assert novo == original


def test_divisao_ou_perda_de_membro_exige_revisao_explicita() -> None:
    anterior = {"familias": [registro_minimo("Fold", ["20", "30"])]}
    for novo in [
        [registro_minimo("Fa", ["20"])],
        [registro_minimo("Fa", ["20"]), registro_minimo("Fb", ["30"])],
    ]:
        with pytest.raises(ValueError, match="perdeu membros ou foi dividida"):
            MOD["preserve_registry_ids"](novo, anterior)


def test_fusao_de_duas_familias_antigas_nao_descarta_um_id_silenciosamente() -> None:
    anterior = {"familias": [registro_minimo("Fa", ["20"]), registro_minimo("Fb", ["30"])]}
    with pytest.raises(ValueError, match="fusão de famílias anteriores"):
        MOD["preserve_registry_ids"]([registro_minimo("Fnew", ["10", "20", "30"])], anterior)


def test_total_percentual_100_nao_identifica_o_universo_da_medida_basica() -> None:
    descriptor = {
        "pesquisa": "Censo",
        "assunto": "Trabalho",
        "tipo_periodo": "Ano",
        "tipos": {"696": "Básica", "1000696": "Derivada"},
    }
    key = MOD["grouping_key"]
    assert key("10", "v696", "696", "Pessoas", descriptor) == key(
        "20", "v696", "696", "Pessoas", descriptor
    )
    assert key("10", "v1000696", "1000696", "%", descriptor) != key(
        "20", "v1000696", "1000696", "%", descriptor
    )


def test_fusao_com_alias_preserva_membros_opcoes_e_expansao_seguinte() -> None:
    old_a = registro_minimo("Fa", ["20"])
    old_b = registro_minimo("Fb", ["30"])
    old_b["label"] = "Rótulo anterior"
    previous = {"familias": [old_a, old_b]}
    (merged,), renamed = MOD["preserve_registry_ids"](
        [registro_minimo("Fnew", ["10", "20", "30"])], previous, allow_merges=True
    )
    assert merged["kpi_id"] == "fam_a"
    assert renamed == {"Fnew": "Fa"}
    legacy = merged["legacy_families"][0]
    assert legacy == {**old_b, "canonical_kpi_id": "fam_a"}
    assert legacy["options"][0]["id"] == "t30c2"
    (expanded,), _ = MOD["preserve_registry_ids"](
        [registro_minimo("Fnext", ["5", "10", "20", "30"])], {"familias": [merged]}
    )
    assert expanded["legacy_families"] == [legacy]
    assert expanded["options"][0]["id"] == "t20c2"


def universos_anteriores() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Dois universos já conferidos, com idades e nota metodológica distintas."""
    units = [
        unidade("t1", "Pessoas de 10 anos ou mais de idade", ["2010"]),
        unidade("t2", "Pessoas de 14 anos ou mais de idade", ["2022"]),
    ]
    concepts, _ = MOD["build_universes"](units)
    return units, {"universos": concepts}


def test_novo_homonimo_nao_apaga_universo_aprovado() -> None:
    units, previous = universos_anteriores()
    homonym = unidade("t3", units[0]["label"], ["2022"])
    concepts, skipped = MOD["build_universes"]([*units, homonym], previous=previous)
    assert concepts == previous["universos"]
    assert skipped == ["Pessoas"]


def test_kpi_que_entra_em_familia_conserva_escolha_e_registra_destino() -> None:
    units, previous = universos_anteriores()
    family = {**units[0], "kpi_id": "fam_1", "tables": ["1", "3"]}
    concepts, _ = MOD["build_universes"](
        [family, units[1]], previous=previous, raw_units=units, targets={"t1": "fam_1"}
    )
    option = concepts[0]["options"][0]
    assert option["kpi_id"] == "t1"
    assert option["target_kpi_id"] == "fam_1"
    assert option["table_ids"] == ["1", "3"]
    assert concepts[0]["note"] == previous["universos"][0]["note"]
    again, _ = MOD["build_universes"](
        [family, units[1]],
        previous={"universos": concepts},
        raw_units=units,
        targets={"t1": "fam_1"},
    )
    assert again == concepts


@pytest.mark.parametrize("drift", ["ausente", "rotulo", "unidade", "qualificador"])
def test_universo_anterior_ausente_ou_alterado_interrompe(drift: str) -> None:
    units, previous = universos_anteriores()
    changed = copy.deepcopy(units)
    if drift == "ausente":
        changed.pop(0)
    elif drift == "rotulo":
        changed[0]["label"] = "Pessoas de 10 anos ou mais de idade ocupadas"
    elif drift == "unidade":
        changed[0]["unidade"] = "%"
    else:
        changed[0]["label"] = "Pessoas de 15 anos ou mais de idade"
    with pytest.raises(ValueError, match="universo anterior"):
        MOD["build_universes"](changed, previous=previous)


def test_novo_qualificador_ambiguo_fica_fora_sem_descartar_os_antigos() -> None:
    units, previous = universos_anteriores()
    extra = [
        unidade(f"t{i}", "Pessoas indígenas de 10 anos ou mais de idade", ["2022"]) for i in [3, 4]
    ]
    concepts, _ = MOD["build_universes"]([*units, *extra], previous=previous)
    assert concepts == previous["universos"]
