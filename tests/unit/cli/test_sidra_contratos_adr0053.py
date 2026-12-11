"""Contratos da ADR-0053: Total declarado pelo id (D-R2, caso 1) e calendário por variável.

Os dois ficam desligados por padrão; ligados, não descartam, não somam e não preenchem.
"""

from __future__ import annotations

import runpy
from pathlib import Path
from typing import Any

import pytest

from odb_ingestion.sidra_batch import integer_annual_plan

SCRIPT = Path(__file__).resolve().parents[3] / "infrastructure/scripts/carga_sidra_contratos.py"
CAPTURA = runpy.run_path(str(SCRIPT))


def pmc(variacao: str = "fevereiro 2000 a setembro 2026") -> dict[str, Any]:
    """Descritor mínimo no formato da 8880: índice desde janeiro, variação desde fevereiro."""
    return {
        "Id": 8880,
        "Nome": "Índice e variação do volume de vendas",
        "Pesquisa": "Pesquisa Mensal de Comércio",
        "TipoPeriodo": "Mês",
        "Periodos": [{"Codigo": 200001}, {"Codigo": 200002}, {"Codigo": 200003}],
        "Variaveis": [
            {
                "Id": 7169,
                "Nome": "Número-índice",
                "Tipo": "Básica",
                "UnidadeMedida": "Número-índice",
            },
            {
                "Id": 11708,
                "Nome": "Variação mês/mês",
                "Tipo": "Básica",
                "UnidadeMedida": "%",
                "CasasDecimaisArmazenamento": 1,
                "PeriodoDisponibilidadeExcecao": variacao,
            },
        ],
        "NiveisTerritoriais": [{"Id": 1, "QuantidadeUnidadesAtivas": 1}],
        "Classificacoes": [],
    }


def variaveis_por_mes(plano: list[Any]) -> dict[str, tuple[str, ...]]:
    return {p.period: tuple(v for v, _ in p.variables) for p in plano}


def plano(desc: dict[str, Any], **kw: Any) -> list[Any]:
    return integer_annual_plan(
        desc, "abc", native_calendars=True, allow_decimals=True, max_periods=400, **kw
    )


def test_sem_contrato_o_calendario_de_variavel_continua_bloqueando() -> None:
    with pytest.raises(ValueError, match="disponibilidade exige contrato"):
        plano(pmc())


def test_calendario_pede_cada_variavel_so_nos_meses_publicados() -> None:
    meses = variaveis_por_mes(plano(pmc(), variable_calendar=True))
    assert meses["200001"] == ("7169",)
    assert meses["200002"] == ("7169", "11708")
    assert meses["200003"] == ("7169", "11708")
    # Cada coordenada pedida é uma célula esperada: nenhuma variável some do contrato.
    assert sum(p.expected_rows for p in plano(pmc(), variable_calendar=True)) == 1 + 2 + 2


def test_tabela_sem_calendario_de_variavel_nao_muda_com_o_contrato_ligado() -> None:
    desc = pmc()
    desc["Variaveis"][1]["PeriodoDisponibilidadeExcecao"] = ""
    assert plano(desc) == plano(desc, variable_calendar=True)


@pytest.mark.parametrize("excecao", ["janeiro 2030 a março 2030", "a partir de 2001", "2000"])
def test_calendario_de_variavel_ilegivel_ou_fora_do_recorte_recusa(excecao: str) -> None:
    with pytest.raises(ValueError, match="Variável 11708 sem período publicado"):
        plano(pmc(excecao), variable_calendar=True)


def test_recorte_nacional_guarda_o_calendario_da_variavel() -> None:
    escopo = {
        "scope_kind": "brazil_native",
        "period_type": "Mês",
        "levels": ["1"],
        "periods": ["200001", "200002", "200003"],
        "geography_reference": "native-descriptor",
    }
    with pytest.raises(ValueError, match="Disponibilidade não cobre"):
        CAPTURA["current_geography_scope"](pmc(), escopo)
    recorte, niveis = CAPTURA["current_geography_scope"](pmc(), escopo, variable_calendar=True)
    assert niveis == (1,)
    assert (
        recorte["Variaveis"][1]["PeriodoDisponibilidadeExcecao"] == "fevereiro 2000 a setembro 2026"
    )
    assert variaveis_por_mes(plano(recorte, variable_calendar=True))["200001"] == ("7169",)


def industria(nomes: list[tuple[int, str, int]] | None = None) -> dict[str, Any]:
    """Descritor mínimo no formato da c7: "Indústria geral" no mesmo nível das partes."""
    nomes = nomes or [
        (1, "Indústria geral", 0),
        (2, "Indústrias extrativas", 0),
        (3, "Indústrias de transformação", 0),
        (4, "Fabricação de produtos alimentícios", 1),
    ]
    return {
        "Id": 8888,
        "Nome": "Produção Física Industrial",
        "Pesquisa": "Pesquisa Industrial Mensal - Produção Física",
        "TipoPeriodo": "Mês",
        "Variaveis": [
            {
                "Id": 12606,
                "Nome": "Número-índice",
                "Tipo": "Básica",
                "UnidadeMedida": "Número-índice",
            }
        ],
        "Classificacoes": [
            {
                "Id": 544,
                "Nome": "Seções e atividades industriais",
                "Categorias": [
                    {"Id": i, "Nome": nome, "NivelIdentacao": nivel} for i, nome, nivel in nomes
                ],
            }
        ],
    }


def test_sem_contrato_o_agregado_com_outro_nome_continua_bloqueando() -> None:
    with pytest.raises(ValueError, match="sem categoria Total"):
        CAPTURA["native_catalog"](industria())


def test_total_declarado_pelo_id_segue_a_indentacao_sem_somar() -> None:
    catalogo = CAPTURA["native_catalog"](industria(), None, {"544": "1"})
    (classificacao,) = catalogo.classifications
    assert classificacao.total == "1"
    arestas = {p.parent: list(p.categories) for p in classificacao.partitions}
    assert arestas == {"1": ["2", "3"], "3": ["4"]}
    assert all(not p.summable and not p.exhaustive for p in classificacao.partitions)


def test_total_declarado_em_lista_plana_liga_as_irmas() -> None:
    plana = [(1, "1. Total", 0), (2, "2. Comércio de veículos", 0), (3, "3. Atacado", 0)]
    catalogo = CAPTURA["native_catalog"](industria(plana), None, {"544": "1"})
    (classificacao,) = catalogo.classifications
    assert {p.parent: list(p.categories) for p in classificacao.partitions} == {"1": ["2", "3"]}


@pytest.mark.parametrize(
    ("nomes", "total", "motivo"),
    [
        (None, "9", "não publicado"),
        (None, "4", "fora do nível superior"),
        ([(1, "Total", 0), (2, "Indústria geral", 0)], "2", "já há categoria Total"),
    ],
)
def test_total_declarado_recusa_contrato_inconsistente(
    nomes: list[tuple[int, str, int]] | None, total: str, motivo: str
) -> None:
    with pytest.raises(ValueError, match=motivo):
        CAPTURA["native_catalog"](industria(nomes), None, {"544": total})


def test_total_por_codigo_e_por_id_ao_mesmo_tempo_recusa() -> None:
    with pytest.raises(ValueError, match="mais de um contrato"):
        CAPTURA["native_catalog"](industria(), {"544": {"total": "1"}}, {"544": "1"})


def com_tipos_de_indice(desc: dict[str, Any]) -> dict[str, Any]:
    """Acrescenta a c11046 "Tipos de índice" (volume e receita), como nas sucessoras da PMC."""
    desc["Classificacoes"] = [
        {
            "Id": 11046,
            "Nome": "Tipos de índice",
            "Categorias": [
                {"Id": 56725, "Nome": "Índice de receita nominal", "NivelIdentacao": 0},
                {"Id": 56726, "Nome": "Índice de volume", "NivelIdentacao": 0},
            ],
        }
    ]
    return desc


def test_sem_contrato_a_classificacao_de_medida_continua_bloqueando() -> None:
    with pytest.raises(ValueError, match="sem categoria Total"):
        CAPTURA["native_catalog"](com_tipos_de_indice(pmc()))


def test_cada_variavel_e_categoria_de_medida_vira_um_indicador() -> None:
    catalogo = CAPTURA["native_catalog"](com_tipos_de_indice(pmc()), None, None, ["11046"])
    assert catalogo.classifications == ()
    ids = {i.id: (i.variable, i.column) for i in catalogo.indicators}
    assert ids == {
        "sidra_t8880_v7169_m56725": ("7169_m56725", "v7169_m56725"),
        "sidra_t8880_v7169_m56726": ("7169_m56726", "v7169_m56726"),
        "sidra_t8880_v11708_m56725": ("11708_m56725", "v11708_m56725"),
        "sidra_t8880_v11708_m56726": ("11708_m56726", "v11708_m56726"),
    }
    volume = next(i for i in catalogo.indicators if i.id == "sidra_t8880_v7169_m56726")
    assert volume.name == "Número-índice - Índice de volume"
    assert any("tipo de medida" in c and "variável de origem 7169" in c for c in volume.caveats)
    (fato,) = catalogo.facts
    assert fato.classifications == {}


def test_rotulo_literal_da_medida_distingue_municipios_cooperativas_e_catadores() -> None:
    desc = pmc()
    desc.update(Id=1236, Nome="Existência e número de cooperativas ou associações de catadores")
    desc["Variaveis"] = [
        {
            "Id": 2594,
            "Nome": "Municípios com manejo de residuos sólidos",
            "Tipo": "Básica",
            "UnidadeMedida": "Unidades",
        }
    ]
    nomes = {
        121020: "Total geral de municípios",
        121021: "Total de municípios com manejo de resíduos sólidos",
        121022: "Total de municípios onde existem cooperativas ou associações de catadores",
        121023: "Total de municípios onde não existem cooperativas ou associações de catadores",
        121024: "Número de cooperativas ou associações de catadores",
        121025: "Número de catadores ligados à cooperativas ou associações",
    }
    desc["Classificacoes"] = [
        {
            "Id": 12978,
            "Nome": "Existência e número de cooperativas ou associações de catadores",
            "Categorias": [{"Id": k, "Nome": v, "NivelIdentacao": 0} for k, v in nomes.items()],
        }
    ]
    catalogo = CAPTURA["native_catalog"](
        desc, measure_classifications=["12978"], measure_category_labels=True
    )
    assert len(catalogo.indicators) == 6
    assert not catalogo.classifications
    for indicador in catalogo.indicators:
        categoria = int(indicador.id.rsplit("_m", 1)[1])
        assert indicador.name == nomes[categoria]
        assert (
            indicador.description
            == f"Municípios com manejo de residuos sólidos - {nomes[categoria]}"
        )
        assert indicador.variable == f"2594_m{categoria}"
        assert indicador.unit == "Unidades"
        assert indicador.additivity == "non_additive"
        assert any("variável de origem 2594" in c for c in indicador.caveats)


def test_rotulo_por_categoria_sem_contrato_de_medida_recusa() -> None:
    with pytest.raises(ValueError, match="classificação de medida contratada"):
        CAPTURA["native_catalog"](pmc(), measure_category_labels=True)


@pytest.mark.parametrize("medidas", [["11046", "2"], ["999"]])
def test_classificacao_de_medida_exige_exatamente_uma_publicada(medidas: list[str]) -> None:
    with pytest.raises(ValueError, match="exatamente uma"):
        CAPTURA["native_catalog"](com_tipos_de_indice(pmc()), None, None, medidas)


def sexo(nomes: list[tuple[int, str, int]] | None = None) -> dict[str, Any]:
    """Descritor mínimo com Sexo só em Homens e Mulheres, como na 9651 (ODS)."""
    desc = pmc()
    desc["Variaveis"] = desc["Variaveis"][:1]
    desc["Classificacoes"] = [
        {
            "Id": 2,
            "Nome": "Sexo",
            "Categorias": [
                {"Id": i, "Nome": nome, "NivelIdentacao": nivel}
                for i, nome, nivel in (nomes or [(4, "Homens", 0), (5, "Mulheres", 0)])
            ],
        }
    ]
    return desc


def test_sem_contrato_a_particao_sem_total_continua_bloqueando() -> None:
    with pytest.raises(ValueError, match="sem categoria Total"):
        CAPTURA["native_catalog"](sexo())


def test_particao_sem_total_fica_sob_um_total_virtual_sem_soma() -> None:
    catalogo = CAPTURA["native_catalog"](sexo(), None, None, None, ["2"])
    (classificacao,) = catalogo.classifications
    assert classificacao.total == "semtotal"
    assert classificacao.total_published is False
    assert classificacao.roots == ()
    assert {p.parent: list(p.categories) for p in classificacao.partitions} == {
        "semtotal": ["4", "5"]
    }
    assert all(not p.summable and not p.exhaustive for p in classificacao.partitions)
    assert [i.id for i in catalogo.indicators] == ["sidra_t8880_v7169"]


def test_particao_sem_total_preserva_a_arvore_abaixo_das_raizes() -> None:
    nomes = [(1, "Agropecuária - total", 0), (2, "Indústria - total", 0), (3, "Construção", 1)]
    catalogo = CAPTURA["native_catalog"](sexo(nomes), None, None, None, ["2"])
    (classificacao,) = catalogo.classifications
    assert {p.parent: list(p.categories) for p in classificacao.partitions} == {
        "semtotal": ["1", "2"],
        "2": ["3"],
    }
    assert all(not p.summable for p in classificacao.partitions)
    assert classificacao.depth("3") == 2


@pytest.mark.parametrize(
    ("nomes", "motivo"),
    [
        ([(1, "Total", 0), (2, "Homens", 1)], "a fonte publica Total"),
        ([(1, "Indústria geral", 0), (2, "Extrativa", 1)], "uma categoria no topo"),
    ],
)
def test_particao_sem_total_recusa_contrato_desnecessario(
    nomes: list[tuple[int, str, int]], motivo: str
) -> None:
    with pytest.raises(ValueError, match=motivo):
        CAPTURA["native_catalog"](sexo(nomes), None, None, None, ["2"])


def test_subconjunto_de_categorias_so_restringe_a_classificacao_escolhida() -> None:
    desc = com_tipos_de_indice(pmc())
    restrito = CAPTURA["select_categories"](desc, {"11046": ["56726"]})
    assert [c["Id"] for c in restrito["Classificacoes"][0]["Categorias"]] == [56726]
    assert desc["Classificacoes"][0]["Categorias"][0]["Id"] == 56725  # origem intacta
    assert CAPTURA["select_categories"](desc, None) is desc


@pytest.mark.parametrize(
    "selecao",
    [{"11046": []}, {"11046": ["1"]}, {"11046": ["56726", "56726"]}, {"999": ["1"]}],
)
def test_subconjunto_de_categorias_recusa_selecao_invalida(selecao: dict[str, list[str]]) -> None:
    with pytest.raises(ValueError, match="categorias"):
        CAPTURA["select_categories"](com_tipos_de_indice(pmc()), selecao)


def test_periodo_sem_nenhuma_variavel_publicada_nao_vira_particao() -> None:
    desc = pmc()
    desc["Variaveis"] = desc["Variaveis"][1:]  # só a variação, publicada desde fevereiro
    meses = variaveis_por_mes(plano(desc, variable_calendar=True))
    assert list(meses) == ["200002", "200003"]


def unidade_por_categoria(unidades: tuple[str, str]) -> dict[str, Any]:
    desc = com_tipos_de_indice(pmc())
    desc["Variaveis"] = [
        {
            "Id": 8676,
            "Nome": "Índice de receita nominal de serviços",
            "Tipo": "Básica",
            "UnidadeMedida": "Vide categorias da classificação 'Tipos de índice'",
        }
    ]
    for cat, unidade in zip(desc["Classificacoes"][0]["Categorias"], unidades, strict=True):
        cat["UnidadeMedida"] = unidade
    return desc


def test_unidade_da_variavel_vem_das_categorias_de_medida() -> None:
    desc = CAPTURA["resolve_category_units"](unidade_por_categoria(("%", "%")), ["11046"])
    assert desc["Variaveis"][0]["UnidadeMedida"] == "%"
    catalogo = CAPTURA["native_catalog"](desc, None, None, ["11046"])
    assert {i.unit for i in catalogo.indicators} == {"%"}
    # Sem contrato de medida, a variável fica como a fonte escreve (e o planejador recusa).
    intacta = CAPTURA["resolve_category_units"](unidade_por_categoria(("%", "%")), None)
    assert intacta["Variaveis"][0]["UnidadeMedida"].startswith("Vide categorias")


def test_categorias_de_medida_com_unidades_diferentes_recusam() -> None:
    with pytest.raises(ValueError, match="unidades diferentes"):
        CAPTURA["resolve_category_units"](unidade_por_categoria(("Número-índice", "%")), ["11046"])
    # Restringir às categorias de mesma unidade resolve.
    restrito = CAPTURA["select_categories"](
        unidade_por_categoria(("Número-índice", "%")), {"11046": ["56726"]}
    )
    assert (
        CAPTURA["resolve_category_units"](restrito, ["11046"])["Variaveis"][0]["UnidadeMedida"]
        == "%"
    )


def municipios_e_manejo() -> dict[str, Any]:
    """Raízes distintas e categorias filhas oficiais da classificação 12961 (187)."""
    desc = pmc()
    desc["Id"] = 187
    desc["Classificacoes"] = [
        {
            "Id": 12961,
            "Nome": "Existência de catadores nas unidades de disposição de resíduos no solo",
            "CategoriasPermitemObterTotal": True,
            "CategoriasPodemSerSomadas": True,
            "Categorias": [
                {"Id": 120911, "Nome": "Total geral de municípios", "NivelIdentacao": 0},
                {"Id": 120912, "Nome": "Total", "NivelIdentacao": 0},
                {"Id": 120913, "Nome": "Existem", "NivelIdentacao": 1},
                {"Id": 120914, "Nome": "Não existem", "NivelIdentacao": 1},
            ],
        }
    ]
    return desc


def test_raiz_de_outro_universo_exige_declaracao_e_preserva_particao() -> None:
    desc = municipios_e_manejo()
    old = CAPTURA["native_catalog"](desc)
    new = CAPTURA["native_catalog"](desc, independent_roots={"12961": ["120911"]})
    before = old.classifications[0].model_dump(mode="json")
    after = new.classifications[0].model_dump(mode="json")
    assert before["roots"] == []
    assert after.pop("roots") == ["120911"]
    before.pop("roots")
    assert after == before
    assert new.indicators == old.indicators
    assert new.facts == old.facts
    assert all(not part.summable for part in new.classifications[0].partitions)


@pytest.mark.parametrize(
    "roots",
    [["999"], ["120912"], ["120913"], ["120911", "120911"], "120911", [120911]],
)
def test_raizes_recusam_id_inexistente_total_filho_duplicacao_ou_tipo(roots: Any) -> None:
    with pytest.raises(ValueError, match="raízes"):
        CAPTURA["native_catalog"](municipios_e_manejo(), independent_roots={"12961": roots})


def test_raizes_recusam_classificacao_ausente_ou_convertida_em_medidas() -> None:
    with pytest.raises(ValueError, match="classificação nativa publicada"):
        CAPTURA["native_catalog"](municipios_e_manejo(), independent_roots={"999": ["120911"]})
    with pytest.raises(ValueError, match="classificação nativa publicada"):
        CAPTURA["native_catalog"](
            municipios_e_manejo(),
            measure_classifications=["12961"],
            independent_roots={"12961": ["120911"]},
        )
