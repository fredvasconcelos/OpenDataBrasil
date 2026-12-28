"""Contratos revisados da PIA-Produto (ADR-0052): calendário por produto e hierarquia por código.

Os dois contratos ficam desligados por padrão; ligados, não descartam nem somam categorias.
"""

from __future__ import annotations

import runpy
from pathlib import Path
from typing import Any

import pytest

from odb_ingestion.sidra_batch import SidraPartition, bound_partitions, integer_annual_plan

SCRIPT = Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py"
CAPTURA = runpy.run_path(str(SCRIPT))


def prodlist(**excecoes: str) -> dict[str, Any]:
    """Descritor mínimo no formato da 7752: 0000, classes e produtos com código no nome."""
    nomes = [
        (1, "0000", 0),
        (2, "0500 Extração de carvão mineral", 0),
        (3, "0500.2010 Carvão mineral", 1),
        (4, "0500.2030 Hulhas", 1),
        (5, "0600 Extração de petróleo e gás natural", 0),
        (6, "0600.2010 Óleos brutos de petróleo", 1),
    ]
    return {
        "Id": 7752,
        "Nome": "Produção e vendas dos produtos industriais",
        "Pesquisa": "Pesquisa Industrial Anual - Produto",
        "TipoPeriodo": "Ano",
        "Periodos": [{"Codigo": 2016}, {"Codigo": 2017}, {"Codigo": 2020}],
        "Variaveis": [
            {"Id": 215, "Nome": "Valor da produção", "Tipo": "Básica", "UnidadeMedida": "Mil Reais"}
        ],
        "NiveisTerritoriais": [{"Id": 1, "QuantidadeUnidadesAtivas": 1}],
        "Classificacoes": [
            {
                "Id": 1264,
                "Nome": "Classes e produtos",
                "Categorias": [
                    {
                        "Id": i,
                        "Nome": nome,
                        "NivelIdentacao": nivel,
                        "PeriodoDisponibilidadeExcecao": excecoes.get(str(i), ""),
                    }
                    for i, nome, nivel in nomes
                ],
            }
        ],
    }


def categorias_por_ano(plano: list[Any]) -> dict[str, tuple[str, ...]]:
    return {p.period: p.classifications[0][2] for p in plano}


def test_sem_contrato_o_calendario_de_produto_continua_bloqueando() -> None:
    with pytest.raises(ValueError, match="Calendário de categoria"):
        integer_annual_plan(prodlist(**{"4": "2017 a 2023"}), "abc")


def test_calendario_pede_cada_produto_so_nos_anos_publicados() -> None:
    plano = integer_annual_plan(
        prodlist(**{"4": "2017 a 2023", "6": "2020 a 2023"}), "abc", category_calendar=True
    )
    anos = categorias_por_ano(plano)
    assert anos["2016"] == ("1", "2", "3", "5")
    assert anos["2017"] == ("1", "2", "3", "4", "5")
    assert anos["2020"] == ("1", "2", "3", "4", "5", "6")
    # Cada coordenada pedida é uma célula esperada: nenhuma categoria some do contrato.
    assert sum(p.expected_rows for p in plano) == 4 + 5 + 6


def test_tabela_sem_calendario_nao_muda_com_o_contrato_ligado() -> None:
    sem = integer_annual_plan(prodlist(), "abc")
    com = integer_annual_plan(prodlist(), "abc", category_calendar=True)
    assert sem == com


@pytest.mark.parametrize("excecao", ["2030 a 2031", "a partir de 2017", "2019"])
def test_calendario_ilegivel_ou_fora_do_recorte_recusa(excecao: str) -> None:
    with pytest.raises(ValueError, match="sem período publicado"):
        integer_annual_plan(prodlist(**{"4": excecao}), "abc", category_calendar=True)


def test_hierarquia_por_codigo_liga_classe_e_produto_sem_somar() -> None:
    desc = prodlist()
    arestas = CAPTURA["code_hierarchy"](desc["Classificacoes"][0], "1")
    assert arestas == {"1": ["2", "5"], "2": ["3", "4"], "5": ["6"]}
    catalogo = CAPTURA["native_catalog"](desc, {"1264": {"total": "1"}})
    (classificacao,) = catalogo.classifications
    assert classificacao.total == "1"
    assert all(not p.summable and not p.exhaustive for p in classificacao.partitions)


def test_sem_contrato_a_lista_sem_total_nomeado_continua_bloqueando() -> None:
    with pytest.raises(ValueError, match="Hierarquia exige contrato próprio"):
        CAPTURA["native_catalog"](prodlist())


@pytest.mark.parametrize(
    ("indice", "nome", "motivo"),
    [
        (5, "0500 Classe repetida", "repetida"),
        (6, "Produto sem código", "sem código"),
        (6, "0700.2010 Produto de classe ausente", "sem classe"),
        (6, "0000.2010 Produto com código do Total", "sem código"),
    ],
)
def test_hierarquia_por_codigo_recusa_lista_inconsistente(
    indice: int, nome: str, motivo: str
) -> None:
    desc = prodlist()
    desc["Classificacoes"][0]["Categorias"][indice - 1]["Nome"] = nome
    with pytest.raises(ValueError, match=motivo):
        CAPTURA["code_hierarchy"](desc["Classificacoes"][0], "1")


def test_total_por_codigo_precisa_ser_a_categoria_0000() -> None:
    with pytest.raises(ValueError, match="0000"):
        CAPTURA["code_hierarchy"](prodlist()["Classificacoes"][0], "2")


def test_limite_de_url_divide_so_o_transporte() -> None:
    """3.700 produtos explícitos não cabem numa URL; os blocos cobrem as mesmas células."""
    produtos = tuple(str(50000 + n) for n in range(3700))
    parte = SidraPartition(
        "7752",
        "2016",
        (("1", 1),),
        (("215", "Mil Reais"), ("362", "Unidades")),
        (("1264", "Classes e produtos", produtos),),
        "abc",
    )
    assert len(parte.url) > 20_000
    assert bound_partitions([parte], max_table_values=10_000) == [parte]
    blocos = bound_partitions([parte], max_table_values=10_000, max_url_chars=4_000)
    assert all(len(b.url) <= 4_000 for b in blocos)
    pedidas = [c for b in blocos for c in b.classifications[0][2]]
    assert sorted(pedidas) == sorted(produtos)
    assert len(pedidas) == len(set(pedidas))
    assert {b.variables for b in blocos} == {parte.variables}
    assert sum(b.expected_rows for b in blocos) == parte.expected_rows
