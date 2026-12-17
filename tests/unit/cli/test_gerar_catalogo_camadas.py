"""Confere o gerador do catálogo em camadas (ADR-0046, E1)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import tomllib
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


def test_temas_curados_entram_no_macrotema_pelo_id() -> None:
    """Release combinado (plano-merge-sidra-integral.md, D-11): tema curado por id."""
    nav = nav_com_geral()
    nav["themes"].insert(
        0,
        {
            "theme_id": "saude_curada",
            "label": "Saúde",
            "filters": [],
            "subthemes": [
                {
                    "subtheme_id": "c1",
                    "label": "Destaques",
                    "kpis": [kpi("kc", "Médicos", "99")],
                    "planned": [],
                }
            ],
        },
    )
    nav["themes"].insert(
        1,
        {
            "theme_id": "demografia",
            "label": "Demografia",
            "filters": [],
            "subthemes": [
                {
                    "subtheme_id": "c2",
                    "label": "Nascidos",
                    "kpis": [kpi("kd", "Nascidos", "98")],
                    "planned": [],
                }
            ],
        },
    )
    config = {
        **MACROS,
        "temas_curados": [
            {"tema": "saude_curada", "macrotema": "saude"},
            {"tema": "demografia", "macrotema": "populacao"},
        ],
    }
    nav2, macros = MODULE.apply_macrothemes(nav, config, SURVEYS)
    labels = {t["theme_id"]: t["label"] for t in nav2["themes"]}
    assert labels["saude_curada"] == "Saúde"
    assert labels["demografia"] == "Demografia"
    by_id = {m["id"]: m["themes"] for m in macros}
    assert by_id["saude"] == ["saude_curada", "saude"]
    assert by_id["populacao"][:2] == ["demografia", "populacao"]


def test_curado_absorve_o_assunto_nativo_de_mesmo_nome() -> None:
    """D-11 revista em 14/12: "Saúde" curado e "Saúde" nativo viram um assunto só."""
    nav = {
        "themes": [
            {
                "theme_id": "saude_curada",
                "label": "Saúde",
                "subthemes": [
                    {"subtheme_id": "c1", "label": "Destaques", "kpis": [], "planned": []}
                ],
            },
            {
                "theme_id": "sidra_saude",
                "label": " saúde",
                "subthemes": [
                    {"subtheme_id": "n1", "label": "Indicadores", "kpis": [], "planned": []}
                ],
            },
            {
                "theme_id": "deficiencia",
                "label": "Deficiência",
                "subthemes": [
                    {"subtheme_id": "n2", "label": "Indicadores", "kpis": [], "planned": []}
                ],
            },
        ]
    }
    macros = [
        {"id": "saude", "label": "Saúde", "themes": ["saude_curada", "sidra_saude", "deficiencia"]}
    ]
    out, merged = MODULE.merge_homonyms(nav, macros, {"saude_curada"})
    assert [t["theme_id"] for t in out["themes"]] == ["saude_curada", "deficiencia"]
    assert [s["subtheme_id"] for s in out["themes"][0]["subthemes"]] == ["c1", "n1"]
    assert merged[0]["themes"] == ["saude_curada", "deficiencia"]


def test_homonimo_em_outro_macrotema_nao_e_fundido() -> None:
    nav = {
        "themes": [
            {"theme_id": "comercio", "label": "Comércio", "subthemes": []},
            {"theme_id": "sidra_comercio", "label": "Comércio", "subthemes": []},
        ]
    }
    macros = [
        {"id": "comercio", "label": "Comércio", "themes": ["comercio"]},
        {"id": "servicos", "label": "Serviços", "themes": ["sidra_comercio"]},
    ]
    out, merged = MODULE.merge_homonyms(nav, macros, {"comercio"})
    assert out is nav
    assert merged is macros


def _membro(
    title: str, table: str, survey: str = "Censo Demográfico", periods: tuple[str, ...] = ("1991",)
) -> dict[str, Any]:
    return {
        "title": title,
        "table": table,
        "survey": survey,
        "periods": list(periods),
        "unit": "Unidades",
    }


def test_qualificador_minimo_usa_trecho_contiguo_do_universo() -> None:
    """ADR-0051, R4: só o que distingue, sem repetir a variável."""
    membros = [
        _membro(
            "Quantidade de bovinos abatidos", "1092", "Pesquisa Trimestral do Abate de Animais"
        ),
        _membro("Quantidade de suínos abatidos", "1093", "Pesquisa Trimestral do Abate de Animais"),
    ]
    assert MODULE.qualifiers(membros, "Quantidade de animais abatidos") == ["bovinos", "suínos"]


def test_qualificador_do_exemplo_do_mantenedor() -> None:
    """Domicílios do Censo 1991 e da PNAD: pesquisa e, entre os do Censo, o recorte."""
    label = "Domicílios particulares permanentes"
    membros = [
        _membro(f"{label} por situação e localização", "178"),
        _membro(f"{label} por situação e abastecimento de água", "179"),
        _membro(f"{label}, por situação", "1953", "Pesquisa Nacional por Amostra de Domicílios"),
    ]
    # Revisão de 08/12: os recortes saem completos, com todas as classificações.
    assert MODULE.qualifiers(membros, label) == [
        "Censo · por situação e localização",
        "Censo · por situação e abastecimento de água",
        "PNAD",
    ]


def test_qualificador_de_indicador_ods_usa_o_nome_e_nao_so_o_codigo() -> None:
    """Títulos ODS ("Indicador 2.3.1 - Nome") trazem o nome depois do hífen."""
    pesquisa = "Censo Agropecuário"
    membros = [
        _membro(
            "Indicador 2.3.1 - Volume de produção por unidade de trabalho por dimensão da "
            "empresa agrícola/pastoril/florestal",
            "10390",
            pesquisa,
        ),
        _membro(
            "Indicador 2.3.2 - Renda média dos pequenos produtores de alimentos, por sexo e "
            "condição de indígena",
            "10391",
            pesquisa,
        ),
    ]
    assert MODULE.qualifiers(membros, "Número de estabelecimentos") == [
        "Volume de produção · por unidade de trabalho por dimensão da empresa"
        " agrícola/pastoril/florestal",
        "Renda média dos pequenos produtores de alimentos · por sexo e condição de indígena",
    ]
    assert MODULE._title_parts(membros[1]["title"])[2] == "ODS 2.3.2"


def test_revisao_de_08_12_recortes_completos_sem_unidade_nem_ano_sozinho() -> None:
    """Amostra revisada pelo mantenedor em 08/12 (linhas 2, 4, 8, 9 e 13)."""
    pns = "Pesquisa Nacional de Saúde"
    rotulo = "Percentual de pessoas de 18 anos ou mais de idade com consumo recomendado"
    irmas = [
        _membro(f"{rotulo}, por nível de instrução e situação do domicílio (2013)", "4314", pns),
        _membro(f"{rotulo}, por sexo e situação do domicílio", "4315", pns),
    ]
    assert MODULE.qualifiers(irmas, rotulo) == [
        "por nível de instrução e situação do domicílio",
        "por sexo e situação do domicílio",
    ]
    escore = "Escore Geral da Atenção Primária à Saúde (0 a 10)"
    lista = [
        _membro(
            "Pessoas de 18 anos ou mais de idade que utilizaram algum serviço da Atenção "
            f"Primária de Saúde e {escore}, por sexo",
            "9001",
            pns,
        ),
        _membro(
            f"Crianças com menos de 13 anos de idade e o {escore}, por situação de ocupação",
            "9002",
            pns,
        ),
    ]
    lista[1]["unit"] = "Mil pessoas"
    assert MODULE.qualifiers(lista, escore) == [
        "Pessoas de 18 anos ou mais de idade que utilizaram algum serviço da Atenção Primária"
        " de Saúde · por sexo",
        "Crianças com menos de 13 anos de idade · por situação de ocupação",
    ]
    estab = "Número de estabelecimentos agropecuários"
    linha13 = [
        _membro(
            "Número de estabelecimentos e Área dos estabelecimentos agropecuários por condição"
            " do produtor em relação às terras e grupos e classes da atividade econômica",
            "6778",
        ),
        _membro(f"{estab} por tipologia e grupos e classes da atividade econômica", "6779"),
    ]
    assert MODULE.qualifiers(linha13, estab) == [
        "por condição do produtor em relação às terras e grupos e classes da atividade econômica",
        "por tipologia e grupos e classes da atividade econômica",
    ]
    anos = [
        {**_membro("Municípios com serviço de abastecimento de água", "1752"), "periods": ["2008"]},
        {**_membro("Municípios com serviço de abastecimento de água", "1767"), "periods": ["2017"]},
    ]
    flags = ["", ""]
    assert MODULE.qualifiers(anos, "Municípios", flags) == [
        "tabela 1752, 2008",
        "tabela 1767, 2017",
    ]
    assert flags == ["serie_candidata", "serie_candidata"]


def test_recortes_comecam_no_por_depois_da_virgula() -> None:
    """Revisão de 08/12, 5888: "por médico no último parto" é parte da variável."""
    rotulo = "Percentual de mulheres atendidas por médico no último parto"
    pns = "Pesquisa Nacional de Saúde"
    irmas = [
        _membro(
            "Mulheres atendidas por médico no último parto, por cor ou raça e situação do "
            "domicílio (2013)",
            "5888",
            pns,
        ),
        _membro(
            "Mulheres atendidas por médico no último parto, por faixas de rendimento mensal "
            "domiciliar per capita",
            "8308",
            pns,
        ),
    ]
    assert MODULE.qualifiers(irmas, rotulo) == [
        "por cor ou raça e situação do domicílio",
        "por faixas de rendimento mensal domiciliar per capita",
    ]
    assert MODULE._title_parts("Quantidade de bovinos abatidos por tipo de inspeção")[1] == (
        "tipo de inspeção"
    )
    agua = (
        "Municípios com serviço de abastecimento de água por rede geral de distribuição em "
        "funcionamento com ETAs e volume de água tratada por dia, por tipo de tratamento"
    )
    assert MODULE._title_parts("Pessoas que avaliaram como bom ou muito bom,por sexo")[1] == "sexo"
    rede = "Municípios com serviço de abastecimento de água por rede geral de distribuição"
    assert MODULE._title_parts(agua, rede)[1] == "tipo de tratamento"


def test_enumeracao_de_variaveis_nao_e_universo() -> None:
    """Revisão de 08/12, 6817 e 9917: a lista do que a tabela mede não é qualificador."""
    medidas = (
        "pessoal ocupado total, pessoal ocupado assalariado, pessoal assalariado médio, "
        "salários e outras remunerações, média de idade das empresas gazelas, salário médio "
        "mensal, por sexo e nível de escolaridade, e demais variáveis de empresas com 10 ou "
        "mais pessoal ocupado assalariado e até 5 anos de idade, segundo as seções e "
        "divisões da classificação de atividades"
    )
    pesquisa = "Demografia das Empresas e Estatísticas de Empreendedorismo"
    irmas = [
        {
            **_membro(f"Número de empresas de gazelas, {medidas}", "6817", pesquisa),
            "periods": ["2008", "2021"],
        },
        {
            **_membro(f"Número de empresas gazelas, {medidas}", "9917", pesquisa),
            "periods": ["2017", "2022"],
        },
    ]
    rotulo = "Salário médio mensal de empresas com 10 ou mais pessoas ocupadas assalariadas"
    flags = ["", ""]
    assert MODULE.qualifiers(irmas, rotulo, flags) == [
        "tabela 6817, 2008\u20132021",
        "tabela 9917, 2017\u20132022",
    ]
    assert flags == ["serie_candidata", "serie_candidata"]
    safras = [
        _membro(f"Área plantada, área colhida, quantidade produzida e rendimento médio de {c}", t)
        for c, t in (
            ("milho, 1ª e 2ª safras", "839"),
            ("batata-inglesa, 1ª, 2ª e 3ª safras", "1001"),
        )
    ]
    assert MODULE.qualifiers(safras, "Quantidade produzida") == [
        "milho, 1ª e 2ª",
        "batata-inglesa, 1ª, 2ª e 3ª",
    ]


def test_recortes_bastam_e_nivel_da_classificacao_pelo_titulo() -> None:
    """v3 (08/12): 3394 sem "idade" solto; 7245 com o nível da CNAE do título."""
    rotulo = "Pessoas de 10 anos ou mais de idade, ocupadas na semana de referência"
    ocupadas = [
        {
            **_membro(f"{rotulo}, por classes de rendimento", "3336"),
            "dims": ["Classes de rendimento"],
        },
        {
            **_membro(
                "Pessoas de 10 anos ou mais de idade por idade, ocupadas na semana de referência,"
                " por posição na ocupação",
                "3394",
            ),
            "dims": ["Posição na ocupação"],
        },
    ]
    assert MODULE.qualifiers(ocupadas, rotulo) == [
        "por classes de rendimento",
        "por posição na ocupação",
    ]
    cnae = ["Classificação Nacional de Atividades Econômicas (CNAE 2.0)"]
    pia = [
        {
            **_membro(f"Dados gerais das empresas industriais, segundo {nivel}", t),
            "dims": cnae,
        }
        for nivel, t in (
            ("as divisões e os grupos de atividades", "10474"),
            ("as divisões, os grupos e as classes de atividades", "10473"),
        )
    ]
    assert MODULE.qualifiers(pia, "Aluguéis de imóveis") == [
        "pelas divisões e os grupos de atividades",
        "pelas divisões, os grupos e as classes de atividades",
    ]


def test_rotulos_agrupam_so_os_temas_nativos() -> None:
    """R1 e R5: o título sai da navegação; o nome oficial e o título vão para a busca."""
    nav = {
        "themes": [
            {
                "theme_id": "curado",
                "label": "Saúde",
                "subthemes": [
                    {"subtheme_id": "s", "label": "Destaques", "kpis": [kpi("kc", "X", "1")]}
                ],
            },
            {
                "theme_id": "abate",
                "label": "Abate de animais",
                "subthemes": [
                    {
                        "subtheme_id": "t1",
                        "label": "Quantidade de bovinos abatidos",
                        "kpis": [kpi("k1", "Quantidade de animais abatidos", "1")],
                    },
                    {
                        "subtheme_id": "t2",
                        "label": "Quantidade de suínos abatidos",
                        "kpis": [kpi("k2", "Quantidade de animais abatidos", "2")],
                    },
                    {
                        "subtheme_id": "t3",
                        "label": "Número de informantes do abate",
                        "kpis": [kpi("k3", "Número de informantes", "3")],
                    },
                ],
            },
        ]
    }
    out, report = MODULE.apply_labels(nav, {"curado"}, lambda _t: "Pesquisa X")
    assert out["themes"][0] == nav["themes"][0]
    subs = out["themes"][1]["subthemes"]
    assert [s["label"] for s in subs] == ["Indicadores", "Quantidade de animais abatidos"]
    assert [k["label"] for k in subs[1]["kpis"]] == ["bovinos", "suínos"]
    assert (
        subs[1]["kpis"][0]["name"]
        == "Quantidade de animais abatidos — Quantidade de bovinos abatidos"
    )
    assert subs[0]["kpis"][0]["label"] == "Número de informantes"
    assert (report["grupos"], report["sozinhos"]) == (1, 1)


def test_unidade_nunca_e_usada_como_qualificador_residual() -> None:
    first = {
        "title": "População",
        "table": "10",
        "survey": "Censo",
        "periods": ["2022"],
        "unit": "Pessoas",
        "dims": [],
    }
    second = {**first, "table": "20", "unit": "Mil pessoas"}
    qualifiers = MODULE.qualifiers([first, second], "População")
    assert qualifiers == ["tabela 10", "tabela 20"]
    assert all("pessoas" not in q.casefold() for q in qualifiers)


# ------------------------------------------------- pesquisa de origem (ADR-0058)

PESQUISAS: dict[str, list[dict[str, Any]]] = {
    "pesquisas": [
        {
            "id": "censo",
            "rotulo": "Censo Demográfico",
            "sigla": "",
            "instituicao": "IBGE",
            "nomes_sidra": ["Censo Demográfico"],
        },
        {
            "id": "ods",
            "rotulo": "Objetivos de Desenvolvimento Sustentável",
            "sigla": "ODS",
            "instituicao": "IBGE",
            "compilacao": True,
            "nomes_sidra": ["Objetivos de Desenvolvimento Sustentável"],
        },
        {"id": "sim", "rotulo": "SIM", "instituicao": "DATASUS", "tabelas": ["2"]},
    ]
}


def test_l1_leva_a_pesquisa_de_cada_indicador_na_ordem_da_configuracao() -> None:
    surveys = MODULE.survey_resolver(
        PESQUISAS, {"1": "Censo  demográfico "}.get
    )  # nome do descritor com espaço e caixa diferentes
    search = MODULE.build_layers(NAV, None, now=WHEN, surveys=surveys)["search.json"]
    assert search["kpis"]["cols"][-1] == "survey"
    assert [row[-1] for row in search["kpis"]["rows"]] == [0, 0, 1]
    assert search["surveys"] == [
        {
            "id": "censo",
            "label": "Censo Demográfico",
            "short": "",
            "institution": "IBGE",
            "compilation": False,
            "names": ["Censo Demográfico"],
        },
        {
            "id": "sim",
            "label": "SIM",
            "short": "",
            "institution": "DATASUS",
            "compilation": False,
            "names": [],
        },
    ]


def test_sem_pesquisas_a_l1_fica_como_antes() -> None:
    search = MODULE.build_layers(NAV, None, now=WHEN)["search.json"]
    assert "surveys" not in search
    assert search["kpis"]["cols"] == MODULE.KPI_COLS


def test_pesquisa_sem_entrada_faz_a_geracao_falhar() -> None:
    surveys = MODULE.survey_resolver(PESQUISAS, {"1": "Pesquisa Nova"}.get)
    with pytest.raises(ValueError, match=r"tabela 1 \(Pesquisa Nova\)"):
        MODULE.build_layers(NAV, None, now=WHEN, surveys=surveys)


def test_nome_do_sidra_em_duas_pesquisas_falha() -> None:
    config = {"pesquisas": [*PESQUISAS["pesquisas"], {**PESQUISAS["pesquisas"][0], "id": "x"}]}
    with pytest.raises(ValueError, match="duas pesquisas"):
        MODULE.survey_resolver(config, lambda _t: None)


def test_configuracao_real_tem_ids_validos_e_sem_nome_repetido() -> None:
    path = Path(__file__).parents[3] / "configs/catalog/pesquisas.toml"
    config = tomllib.loads(path.read_text(encoding="utf-8"))
    entries, resolve = MODULE.survey_resolver(config, lambda _t: None)
    assert len({e["id"] for e in entries}) == len(entries)
    assert resolve("SINESP-VDE")[0] is not None
    assert resolve("SIM-DORES")[0] is not None
