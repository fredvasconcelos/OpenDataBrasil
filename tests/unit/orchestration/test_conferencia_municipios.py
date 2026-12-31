"""Testes da conferência da soma dos municípios (U2, ADR-0067)."""

from __future__ import annotations

import importlib.util
from decimal import Decimal
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from odb_catalog.publication import TableVersion
from odb_orchestration.conferencia_municipios import (
    NIVEIS_CONFERENCIA,
    ProgressoIndicador,
    conferir_soma_municipios,
    conferir_soma_municipios_diagnostico,
    decimal_exato,
)
from odb_semantics.bi import (
    ARQUIVO_BI,
    ArquivoBi,
    ConferenciaIndicador,
    ConferenciaNivel,
)

VALUE_DTYPE = pl.Decimal(38, 13)
SCRIPT_PATH = (
    Path(__file__).resolve().parents[3] / "infrastructure/scripts/conferir_soma_municipios.py"
)


def _carregar_script() -> Any:
    spec = importlib.util.spec_from_file_location("conferir_soma_municipios_script", SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _tv(table_id: str, path: Path, version: int = 0) -> TableVersion:
    return TableVersion(
        table_id=table_id,
        storage_uri=str(path),
        delta_version=version,
        contract_version="1.0.0",
    )


def _dec(valor: str | int | None) -> Decimal | None:
    if valor is None:
        return None
    return Decimal(str(valor))


def _escrever_base(
    tmp_path: Path,
    *,
    indicadores: list[dict[str, Any]],
    observacoes: list[dict[str, Any]],
    geografias: list[dict[str, Any]] | None = None,
    ponte: list[dict[str, Any]] | None = None,
    breakdowns: list[dict[str, Any]] | None = None,
    value_dtype: pl.DataType = VALUE_DTYPE,
) -> dict[str, TableVersion]:
    if geografias is None:
        geografias = [
            {"geography_key": "br:1", "level_id": "brasil", "in_reference": True},
            {"geography_key": "reg:1", "level_id": "regiao", "in_reference": True},
            {"geography_key": "uf:1", "level_id": "uf", "in_reference": True},
            {"geography_key": "mun:1", "level_id": "municipio", "in_reference": True},
            {"geography_key": "mun:2", "level_id": "municipio", "in_reference": True},
        ]
    if ponte is None:
        ponte = [
            {"geography_key": "mun:1", "ancestor_key": "uf:1", "ancestor_level": "uf"},
            {"geography_key": "mun:2", "ancestor_key": "uf:1", "ancestor_level": "uf"},
            {"geography_key": "mun:1", "ancestor_key": "reg:1", "ancestor_level": "regiao"},
            {"geography_key": "mun:2", "ancestor_key": "reg:1", "ancestor_level": "regiao"},
            {"geography_key": "mun:1", "ancestor_key": "br:1", "ancestor_level": "brasil"},
            {"geography_key": "mun:2", "ancestor_key": "br:1", "ancestor_level": "brasil"},
        ]

    p_ind = tmp_path / "dim_indicator"
    p_geo = tmp_path / "dim_geography"
    p_br = tmp_path / "bridge_geography_ancestor"
    p_obs = tmp_path / "indicator_observation"

    pl.DataFrame(
        indicadores,
        schema={
            "indicator_id": pl.String,
            "additivity": pl.String,
            "available_levels": pl.List(pl.String),
        },
    ).write_delta(str(p_ind))

    pl.DataFrame(
        geografias,
        schema={
            "geography_key": pl.String,
            "level_id": pl.String,
            "in_reference": pl.Boolean,
        },
    ).write_delta(str(p_geo))

    pl.DataFrame(
        ponte,
        schema={
            "geography_key": pl.String,
            "ancestor_key": pl.String,
            "ancestor_level": pl.String,
        },
    ).write_delta(str(p_br))

    if observacoes:
        df_obs = pl.DataFrame(
            observacoes,
            schema={
                "indicator_id": pl.String,
                "geography_key": pl.String,
                "level_id": pl.String,
                "period": pl.String,
                "breakdown_key": pl.String,
                "value": value_dtype,
                "value_status": pl.String,
            },
        )
    else:
        df_obs = pl.DataFrame(
            schema={
                "indicator_id": pl.String,
                "geography_key": pl.String,
                "level_id": pl.String,
                "period": pl.String,
                "breakdown_key": pl.String,
                "value": value_dtype,
                "value_status": pl.String,
            }
        )
    df_obs.write_delta(str(p_obs))

    tabelas = {
        "dim_indicator": _tv("dim_indicator", p_ind),
        "dim_geography": _tv("dim_geography", p_geo),
        "bridge_geography_ancestor": _tv("bridge_geography_ancestor", p_br),
        "indicator_observation": _tv("indicator_observation", p_obs),
    }

    if breakdowns is not None:
        p_brk = tmp_path / "dim_breakdown"
        pl.DataFrame(
            breakdowns,
            schema={
                "breakdown_key": pl.String,
                "non_total_classifications": pl.List(pl.String),
            },
        ).write_delta(str(p_brk))
        tabelas["dim_breakdown"] = _tv("dim_breakdown", p_brk)

    return tabelas


def _obs(
    geo: str,
    level: str,
    val: str | int | None,
    status: str = "valid",
    *,
    ind: str = "i1",
    period: str = "2024",
    brk: str = "none",
) -> dict[str, Any]:
    return {
        "indicator_id": ind,
        "geography_key": geo,
        "level_id": level,
        "period": period,
        "breakdown_key": brk,
        "value": _dec(val),
        "value_status": status,
    }


def _ind_padrao(ind: str = "i1") -> list[dict[str, Any]]:
    return [
        {
            "indicator_id": ind,
            "additivity": "additive",
            "available_levels": ["brasil", "regiao", "uf", "municipio"],
        }
    ]


def _checar_invariantes(conf: ConferenciaIndicador) -> None:
    assert tuple(conf.niveis.keys()) == NIVEIS_CONFERENCIA
    for nivel in conf.niveis.values():
        assert 0 <= nivel.linhas_iguais <= nivel.linhas_comparadas
        liq = Decimal(nivel.diferenca_liquida)
        absoluta = Decimal(nivel.diferenca_absoluta)
        assert absoluta >= 0
        assert absoluta >= abs(liq)


def test_igualdade_exata(tmp_path: Path) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            _obs("uf:1", "uf", 10),
            _obs("mun:1", "municipio", 4),
            _obs("mun:2", "municipio", 6),
        ],
    )
    res = conferir_soma_municipios(tabelas)
    conf = res["i1"]
    _checar_invariantes(conf)
    assert conf.classe == "soma_confere"
    assert conf.niveis["uf"] == ConferenciaNivel(
        linhas_comparadas=1,
        linhas_iguais=1,
        diferenca_liquida="0",
        diferenca_absoluta="0",
        oficiais_indisponiveis_com_valor_municipal=0,
        linhas_municipais_incompletas=0,
    )
    assert conf.niveis["regiao"].linhas_comparadas == 0
    assert conf.niveis["regiao"].oficiais_indisponiveis_com_valor_municipal == 1
    assert conf.niveis["brasil"].linhas_comparadas == 0
    assert conf.niveis["brasil"].oficiais_indisponiveis_com_valor_municipal == 1


@pytest.mark.parametrize(
    ("mun_b", "liquida", "absoluta"),
    [
        (5, "-1", "1"),
        (7, "1", "1"),
    ],
)
def test_divergencia_isolada(tmp_path: Path, mun_b: int, liquida: str, absoluta: str) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            _obs("uf:1", "uf", 10),
            _obs("mun:1", "municipio", 4),
            _obs("mun:2", "municipio", mun_b),
        ],
    )
    conf = conferir_soma_municipios(tabelas)["i1"]
    _checar_invariantes(conf)
    assert conf.classe == "soma_diverge"
    assert conf.niveis["uf"] == ConferenciaNivel(
        linhas_comparadas=1,
        linhas_iguais=0,
        diferenca_liquida=liquida,
        diferenca_absoluta=absoluta,
        oficiais_indisponiveis_com_valor_municipal=0,
        linhas_municipais_incompletas=0,
    )


def test_diferencas_que_se_anulam_no_liquido(tmp_path: Path) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            _obs("uf:1", "uf", 10, period="2024M01"),
            _obs("mun:1", "municipio", 4, period="2024M01"),
            _obs("mun:2", "municipio", 5, period="2024M01"),
            _obs("uf:1", "uf", 10, period="2024M02"),
            _obs("mun:1", "municipio", 4, period="2024M02"),
            _obs("mun:2", "municipio", 7, period="2024M02"),
        ],
    )
    conf = conferir_soma_municipios(tabelas)["i1"]
    _checar_invariantes(conf)
    assert conf.classe == "soma_diverge"
    assert conf.niveis["uf"].linhas_comparadas == 2
    assert conf.niveis["uf"].linhas_iguais == 0
    assert conf.niveis["uf"].diferenca_liquida == "0"
    assert conf.niveis["uf"].diferenca_absoluta == "2"


@pytest.mark.parametrize("status", ["true_zero", "rounded_zero"])
def test_zero_verdadeiro_e_rounded_zero(tmp_path: Path, status: str) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            _obs("uf:1", "uf", 0, status=status),
            _obs("mun:1", "municipio", 0, status=status),
            _obs("mun:2", "municipio", 0, status=status),
        ],
    )
    detalhes = conferir_soma_municipios_diagnostico(tabelas)["i1"]
    _checar_invariantes(detalhes.conferencia)
    assert detalhes.conferencia.classe == "soma_confere"
    assert detalhes.conferencia.niveis["uf"].linhas_comparadas == 1
    assert detalhes.conferencia.niveis["uf"].linhas_iguais == 1
    if status == "rounded_zero":
        assert detalhes.reconciliacao["uf"].comparadas_com_rounded_zero == 1
    else:
        assert detalhes.reconciliacao["uf"].comparadas_com_rounded_zero == 0


def test_municipio_ausente_ou_nulo_exclui_grupo(tmp_path: Path) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            # 2024M01: mun:2 ausente
            _obs("uf:1", "uf", 10, period="2024M01"),
            _obs("mun:1", "municipio", 4, period="2024M01"),
            # 2024M02: mun:1 nulo e mun:2 not_available -> conta apenas 1 grupo incompleto
            _obs("uf:1", "uf", 10, period="2024M02"),
            _obs("mun:1", "municipio", None, status="valid", period="2024M02"),
            _obs("mun:2", "municipio", None, status="not_available", period="2024M02"),
        ],
    )
    conf = conferir_soma_municipios(tabelas)["i1"]
    _checar_invariantes(conf)
    assert conf.classe is None
    assert conf.niveis["uf"] == ConferenciaNivel(
        linhas_comparadas=0,
        linhas_iguais=0,
        diferenca_liquida="0",
        diferenca_absoluta="0",
        oficiais_indisponiveis_com_valor_municipal=0,
        linhas_municipais_incompletas=2,
    )


def test_municipio_extinto_fora_da_referencia(tmp_path: Path) -> None:
    geografias = [
        {"geography_key": "br:1", "level_id": "brasil", "in_reference": True},
        {"geography_key": "reg:1", "level_id": "regiao", "in_reference": True},
        {"geography_key": "uf:1", "level_id": "uf", "in_reference": True},
        {"geography_key": "mun:1", "level_id": "municipio", "in_reference": True},
        {"geography_key": "mun:ext", "level_id": "municipio", "in_reference": False},
    ]
    ponte = [
        {"geography_key": "mun:1", "ancestor_key": "uf:1", "ancestor_level": "uf"},
        {"geography_key": "mun:ext", "ancestor_key": "uf:1", "ancestor_level": "uf"},
    ]
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        geografias=geografias,
        ponte=ponte,
        observacoes=[
            # 2022: extinto ausente não invalida
            _obs("uf:1", "uf", 10, period="2022"),
            _obs("mun:1", "municipio", 10, period="2022"),
            # 2010: extinto presente com valor entra na soma
            _obs("uf:1", "uf", 13, period="2010"),
            _obs("mun:1", "municipio", 10, period="2010"),
            _obs("mun:ext", "municipio", 3, period="2010"),
            # 2000: extinto presente com nulo invalida o grupo
            _obs("uf:1", "uf", 10, period="2000"),
            _obs("mun:1", "municipio", 10, period="2000"),
            _obs("mun:ext", "municipio", None, status="not_available", period="2000"),
        ],
    )
    conf = conferir_soma_municipios(tabelas)["i1"]
    _checar_invariantes(conf)
    assert conf.classe == "soma_confere"
    assert conf.niveis["uf"].linhas_comparadas == 2
    assert conf.niveis["uf"].linhas_iguais == 2
    assert conf.niveis["uf"].linhas_municipais_incompletas == 1


def test_oficial_indisponivel_derivado_e_parcial(tmp_path: Path) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            # UF: oficial indisponível com municípios completos
            _obs("uf:1", "uf", None, status="not_available"),
            # Região: derived_sum
            _obs("reg:1", "regiao", 10, status="derived_sum"),
            # Brasil: partial_sum
            _obs("br:1", "brasil", 10, status="partial_sum"),
            _obs("mun:1", "municipio", 4),
            _obs("mun:2", "municipio", 6),
        ],
    )
    det = conferir_soma_municipios_diagnostico(tabelas)["i1"]
    conf = det.conferencia
    _checar_invariantes(conf)
    assert conf.classe is None
    assert conf.niveis["uf"].oficiais_indisponiveis_com_valor_municipal == 1
    assert conf.niveis["regiao"].linhas_comparadas == 0
    assert conf.niveis["regiao"].oficiais_indisponiveis_com_valor_municipal == 0
    assert det.reconciliacao["regiao"].oficiais_derived_sum == 1
    assert conf.niveis["brasil"].linhas_comparadas == 0
    assert conf.niveis["brasil"].oficiais_indisponiveis_com_valor_municipal == 0
    assert det.reconciliacao["brasil"].oficiais_partial_sum == 1


def test_breakdown_key_comparado_individualmente(tmp_path: Path) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            # Total confere
            _obs("uf:1", "uf", 10, brk="total"),
            _obs("mun:1", "municipio", 4, brk="total"),
            _obs("mun:2", "municipio", 6, brk="total"),
            # Categoria diverge
            _obs("uf:1", "uf", 5, brk="sexo:f"),
            _obs("mun:1", "municipio", 2, brk="sexo:f"),
            _obs("mun:2", "municipio", 2, brk="sexo:f"),
        ],
    )
    conf = conferir_soma_municipios(tabelas)["i1"]
    _checar_invariantes(conf)
    assert conf.classe == "soma_diverge"
    assert conf.niveis["uf"].linhas_comparadas == 2
    assert conf.niveis["uf"].linhas_iguais == 1
    assert conf.niveis["uf"].diferenca_liquida == "-1"
    assert conf.niveis["uf"].diferenca_absoluta == "1"


def test_precisao_decimal_sem_float(tmp_path: Path) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            _obs("uf:1", "uf", "0.3000000000000", period="2024M01"),
            _obs("mun:1", "municipio", "0.1000000000000", period="2024M01"),
            _obs("mun:2", "municipio", "0.2000000000000", period="2024M01"),
            _obs("uf:1", "uf", "1.0000000000000", period="2024M02"),
            _obs("mun:1", "municipio", "0.5000000000000", period="2024M02"),
            _obs("mun:2", "municipio", "0.5000000000001", period="2024M02"),
        ],
    )
    conf = conferir_soma_municipios(tabelas)["i1"]
    assert conf.classe == "soma_diverge"
    assert conf.niveis["uf"].linhas_iguais == 1
    assert conf.niveis["uf"].diferenca_liquida == "0.0000000000001"
    assert conf.niveis["uf"].diferenca_absoluta == "0.0000000000001"
    assert decimal_exato(Decimal("-0.0000")) == "0"
    assert decimal_exato(Decimal("12.3400")) == "12.34"
    assert decimal_exato(Decimal("1E-13")) == "0.0000000000001"


def test_nao_aditivo_e_sem_municipio(tmp_path: Path) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=[
            {
                "indicator_id": "ind_nao_aditivo",
                "additivity": "non_additive",
                "available_levels": ["brasil", "uf", "municipio"],
            },
            {
                "indicator_id": "ind_sem_mun",
                "additivity": "additive",
                "available_levels": ["brasil", "uf"],
            },
        ],
        observacoes=[],
    )
    res = conferir_soma_municipios(tabelas)
    assert res["ind_nao_aditivo"] == ConferenciaIndicador(classe="nao_somavel", niveis={})
    assert res["ind_sem_mun"] == ConferenciaIndicador(classe="sem_municipio", niveis={})


def test_versao_delta_fixada_ignora_versao_mais_recente(tmp_path: Path) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            _obs("uf:1", "uf", 10),
            _obs("mun:1", "municipio", 4),
            _obs("mun:2", "municipio", 6),
        ],
    )
    p_obs = Path(tabelas["indicator_observation"].storage_uri)
    pl.DataFrame(
        [
            _obs("uf:1", "uf", 10),
            _obs("mun:1", "municipio", 4),
            _obs("mun:2", "municipio", 99),
        ],
        schema={
            "indicator_id": pl.String,
            "geography_key": pl.String,
            "level_id": pl.String,
            "period": pl.String,
            "breakdown_key": pl.String,
            "value": VALUE_DTYPE,
            "value_status": pl.String,
        },
    ).write_delta(str(p_obs), mode="overwrite")

    v0 = conferir_soma_municipios(tabelas)["i1"]
    assert v0.classe == "soma_confere"
    assert v0.niveis["uf"].diferenca_liquida == "0"

    tabelas_v1 = dict(tabelas)
    tabelas_v1["indicator_observation"] = _tv("indicator_observation", p_obs, version=1)
    v1 = conferir_soma_municipios(tabelas_v1)["i1"]
    assert v1.classe == "soma_diverge"
    assert v1.niveis["uf"].diferenca_liquida == "93"


def test_falha_integridade_chave_duplicada_observacao(tmp_path: Path) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            _obs("uf:1", "uf", 10),
            _obs("mun:1", "municipio", 4),
            _obs("mun:1", "municipio", 4),
            _obs("mun:2", "municipio", 6),
        ],
    )
    with pytest.raises(ValueError, match="chave duplicada em indicator_observation"):
        conferir_soma_municipios(tabelas)


def test_falha_integridade_associacao_territorial_ambigua(tmp_path: Path) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        ponte=[
            {"geography_key": "mun:1", "ancestor_key": "uf:1", "ancestor_level": "uf"},
            {"geography_key": "mun:1", "ancestor_key": "uf:2", "ancestor_level": "uf"},
            {"geography_key": "mun:2", "ancestor_key": "uf:1", "ancestor_level": "uf"},
        ],
        observacoes=[
            _obs("uf:1", "uf", 10),
            _obs("mun:1", "municipio", 4),
            _obs("mun:2", "municipio", 6),
        ],
    )
    with pytest.raises(ValueError, match="associação territorial ambígua"):
        conferir_soma_municipios(tabelas)


def test_falha_integridade_municipio_ausente_dim_geography(tmp_path: Path) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            _obs("uf:1", "uf", 10),
            _obs("mun:1", "municipio", 4),
            _obs("mun:999", "municipio", 6),
        ],
    )
    with pytest.raises(ValueError, match="ausente de dim_geography"):
        conferir_soma_municipios(tabelas)


def test_falha_integridade_valor_float_rejeitado(tmp_path: Path) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            {
                "indicator_id": "i1",
                "geography_key": "uf:1",
                "level_id": "uf",
                "period": "2024",
                "breakdown_key": "none",
                "value": 10.0,
                "value_status": "valid",
            }
        ],
        value_dtype=pl.Float64(),
    )
    with pytest.raises(ValueError, match="ponto flutuante"):
        conferir_soma_municipios(tabelas)


def _base_varios_indicadores(tmp_path: Path) -> dict[str, TableVersion]:
    """Três indicadores e quatro períodos, com casos distintos espalhados pelos blocos."""
    observacoes: list[dict[str, Any]] = []
    for ind in ("i1", "i2", "i3"):
        for ano, brk in (("2021", "a"), ("2022", "a"), ("2022", "b"), ("2023", "c")):
            observacoes += [
                _obs("uf:1", "uf", 10, ind=ind, period=ano, brk=brk),
                _obs("reg:1", "regiao", 10, "derived_sum", ind=ind, period=ano, brk=brk),
                _obs("mun:1", "municipio", 4, ind=ind, period=ano, brk=brk),
                _obs("mun:2", "municipio", 6, ind=ind, period=ano, brk=brk),
            ]
    observacoes += [
        # i2 diverge em dois períodos, com sinais opostos
        _obs("br:1", "brasil", "10.5", ind="i2", period="2021", brk="a"),
        _obs("br:1", "brasil", "8.25", ind="i2", period="2023", brk="c"),
        # i3 tem grupo incompleto e zero arredondado em 2024
        _obs("uf:1", "uf", 3, ind="i3", period="2024", brk="a"),
        _obs("mun:1", "municipio", 3, ind="i3", period="2024", brk="a"),
        _obs("uf:1", "uf", 0, "rounded_zero", ind="i3", period="2024", brk="b"),
        _obs("mun:1", "municipio", 0, "rounded_zero", ind="i3", period="2024", brk="b"),
        _obs("mun:2", "municipio", 0, "rounded_zero", ind="i3", period="2024", brk="b"),
        # nível fora da conferência só aparece na contagem de breakdowns
        _obs("meso:1", "mesorregiao", 1, ind="i1", period="2024", brk="so_meso"),
    ]
    return _escrever_base(
        tmp_path,
        indicadores=[
            *_ind_padrao("i1"),
            *_ind_padrao("i2"),
            *_ind_padrao("i3"),
            *_ind_padrao("i4_sem_observacao"),
            {
                "indicator_id": "nao_aditivo",
                "additivity": "non_additive",
                "available_levels": ["uf", "municipio"],
            },
        ],
        observacoes=observacoes,
        breakdowns=[
            {"breakdown_key": "a", "non_total_classifications": []},
            {"breakdown_key": "b", "non_total_classifications": ["c2"]},
            {"breakdown_key": "c", "non_total_classifications": ["c287"]},
            {"breakdown_key": "so_meso", "non_total_classifications": []},
        ],
    )


@pytest.mark.parametrize("exigir_completude", [True, False])
@pytest.mark.parametrize("filtro", [None, {"i2": ("c2",), "i3": ()}])
def test_lotes_dao_o_mesmo_resultado_que_de_uma_vez(
    tmp_path: Path,
    filtro: dict[str, tuple[str, ...]] | None,
    exigir_completude: bool,
) -> None:
    tabelas = _base_varios_indicadores(tmp_path)

    def conferir(lote: int, linhas_por_bloco: int) -> dict[str, Any]:
        return dict(
            conferir_soma_municipios_diagnostico(
                tabelas,
                filtro_breakdowns=filtro,
                exigir_completude=exigir_completude,
                lote=lote,
                linhas_por_bloco=linhas_por_bloco,
            )
        )

    de_uma_vez = conferir(lote=100, linhas_por_bloco=1_000_000)
    for lote in (1, 2, 100):
        for linhas_por_bloco in (1, 9, 1_000_000):
            em_lotes = conferir(lote, linhas_por_bloco)
            assert em_lotes == de_uma_vez
            assert list(em_lotes) == list(de_uma_vez)

    if filtro is None and exigir_completude:
        assert {ind: r.conferencia.classe for ind, r in de_uma_vez.items()} == {
            "i1": "soma_confere",
            "i2": "soma_diverge",
            "i3": "soma_confere",
            "i4_sem_observacao": None,
            "nao_aditivo": "nao_somavel",
        }
        brasil = de_uma_vez["i2"].conferencia.niveis["brasil"]
        assert (brasil.linhas_comparadas, brasil.linhas_iguais) == (2, 0)
        assert (brasil.diferenca_liquida, brasil.diferenca_absoluta) == ("1.25", "2.25")
        assert de_uma_vez["i1"].breakdowns_distintos == 4
        assert de_uma_vez["i3"].conferencia.niveis["uf"].linhas_municipais_incompletas == 1
        assert de_uma_vez["i3"].reconciliacao["uf"].comparadas_com_rounded_zero == 1


def test_duplicata_detectada_com_blocos_minimos(tmp_path: Path) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            _obs("mun:1", "municipio", 4, period="2023"),
            _obs("mun:1", "municipio", 4, period="2024"),
            _obs("mun:2", "municipio", 6, period="2024"),
            _obs("mun:1", "municipio", 5, period="2024"),
        ],
    )
    with pytest.raises(ValueError, match="chave duplicada em indicator_observation"):
        conferir_soma_municipios_diagnostico(tabelas, linhas_por_bloco=1)


@pytest.mark.parametrize("coluna", ["geography_key", "level_id", "period", "breakdown_key"])
def test_falha_integridade_chave_nula(tmp_path: Path, coluna: str) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            _obs("mun:1", "municipio", 4),
            {**_obs("mun:2", "municipio", 6), coluna: None},
        ],
    )
    with pytest.raises(ValueError, match="coluna de chave nula"):
        conferir_soma_municipios(tabelas)


@pytest.mark.parametrize("argumentos", [{"lote": 0}, {"linhas_por_bloco": 0}])
def test_tamanho_de_lote_invalido(tmp_path: Path, argumentos: dict[str, int]) -> None:
    tabelas = _escrever_base(tmp_path, indicadores=_ind_padrao(), observacoes=[])
    with pytest.raises(ValueError, match="maiores que zero"):
        conferir_soma_municipios_diagnostico(tabelas, **argumentos)  # type: ignore[arg-type]


def test_progresso_por_indicador(tmp_path: Path) -> None:
    tabelas = _base_varios_indicadores(tmp_path)
    avisos: list[ProgressoIndicador] = []
    conferir_soma_municipios_diagnostico(tabelas, lote=2, progresso=avisos.append)
    assert [(a.posicao, a.total, a.indicator_id, a.linhas_lidas) for a in avisos] == [
        (1, 4, "i1", 17),
        (2, 4, "i2", 18),
        (3, 4, "i3", 21),
        (4, 4, "i4_sem_observacao", 0),
    ]


def test_serializacao_compativel_com_arquivo_bi(tmp_path: Path) -> None:
    tabelas = _escrever_base(
        tmp_path,
        indicadores=_ind_padrao(),
        observacoes=[
            _obs("uf:1", "uf", 10),
            _obs("mun:1", "municipio", 4),
            _obs("mun:2", "municipio", 5),
        ],
    )
    conferencia = conferir_soma_municipios(tabelas, indicadores=["i1"])
    arquivo = ArquivoBi(
        schema="odb-bi/1",
        release_id="release-sintetico-u2",
        kpis={},
        familias=False,
        conferencia_municipios=conferencia,
    )
    dados = ARQUIVO_BI.dump_json(arquivo)
    assert ARQUIVO_BI.validate_json(dados, strict=True) == arquivo


def test_script_mapeamento_uris() -> None:
    script = _carregar_script()
    orig = {
        "dim_indicator": TableVersion(
            table_id="dim_indicator",
            storage_uri="file:///gold/v1/dim_indicator",
            delta_version=7,
            contract_version="1.0.0",
        )
    }
    mapeado = script.mapear_tabelas(
        orig,
        [
            "file:///gold=/mnt/geral",
            "file:///gold/v1=/mnt/especifico",
        ],
    )
    assert mapeado["dim_indicator"].storage_uri == "/mnt/especifico/dim_indicator"
    assert mapeado["dim_indicator"].delta_version == 7

    with pytest.raises(ValueError, match="ambíguo"):
        script.mapear_tabelas(
            orig,
            ["file:///gold=/mnt/a", "file:///gold=/mnt/b"],
        )


def test_script_prova_adr_0067_reconciliacao(tmp_path: Path) -> None:
    script = _carregar_script()
    tabelas = _escrever_base(
        tmp_path,
        indicadores=[
            {
                "indicator_id": "sinesp_homicidio_doloso",
                "additivity": "additive",
                "available_levels": ["brasil", "regiao", "uf", "municipio"],
            },
            {
                "indicator_id": "censo_populacao_cor_raca_sexo",
                "additivity": "additive",
                "available_levels": ["brasil", "regiao", "uf", "municipio"],
            },
        ],
        breakdowns=[
            {"breakdown_key": "none", "non_total_classifications": []},
            {"breakdown_key": "sexo_m", "non_total_classifications": ["sexosinesp"]},
            {"breakdown_key": "abrang_e", "non_total_classifications": ["abrangsinesp"]},
            {"breakdown_key": "c2_4", "non_total_classifications": ["c2", "c287"]},
        ],
        observacoes=[
            # Sinesp: 2024M01 completo e divergente (-1)
            _obs(
                "uf:1",
                "uf",
                10,
                ind="sinesp_homicidio_doloso",
                period="2024M01",
                brk="sexo_m",
            ),
            _obs(
                "reg:1",
                "regiao",
                10,
                status="derived_sum",
                ind="sinesp_homicidio_doloso",
                period="2024M01",
                brk="sexo_m",
            ),
            _obs(
                "mun:1",
                "municipio",
                4,
                ind="sinesp_homicidio_doloso",
                period="2024M01",
                brk="sexo_m",
            ),
            _obs(
                "mun:2",
                "municipio",
                5,
                ind="sinesp_homicidio_doloso",
                period="2024M01",
                brk="sexo_m",
            ),
            # Sinesp: 2024M02 com mun:2 ausente (entra na histórica, sai na conservadora)
            _obs(
                "uf:1",
                "uf",
                10,
                ind="sinesp_homicidio_doloso",
                period="2024M02",
                brk="sexo_m",
            ),
            _obs(
                "mun:1",
                "municipio",
                4,
                ind="sinesp_homicidio_doloso",
                period="2024M02",
                brk="sexo_m",
            ),
            # Sinesp: breakdown fora do recorte da ADR
            _obs(
                "uf:1",
                "uf",
                20,
                ind="sinesp_homicidio_doloso",
                period="2024M01",
                brk="abrang_e",
            ),
            _obs(
                "mun:1",
                "municipio",
                10,
                ind="sinesp_homicidio_doloso",
                period="2024M01",
                brk="abrang_e",
            ),
            _obs(
                "mun:2",
                "municipio",
                10,
                ind="sinesp_homicidio_doloso",
                period="2024M01",
                brk="abrang_e",
            ),
            # População: completa com rounded_zero
            _obs(
                "uf:1",
                "uf",
                0,
                status="rounded_zero",
                ind="censo_populacao_cor_raca_sexo",
                period="2022",
                brk="c2_4",
            ),
            _obs(
                "mun:1",
                "municipio",
                0,
                status="rounded_zero",
                ind="censo_populacao_cor_raca_sexo",
                period="2022",
                brk="c2_4",
            ),
            _obs(
                "mun:2",
                "municipio",
                0,
                status="rounded_zero",
                ind="censo_populacao_cor_raca_sexo",
                period="2022",
                brk="c2_4",
            ),
        ],
    )

    prova = script.executar_prova_adr_0067(tabelas)
    sinesp = prova["sinesp_homicidio_doloso"]
    assert (
        sinesp["reproducao_historica_recorte"]["conferencia"]["niveis"]["uf"]["linhas_comparadas"]
        == 2
    )
    assert (
        sinesp["conferencia_conservadora_recorte"]["conferencia"]["niveis"]["uf"][
            "linhas_comparadas"
        ]
        == 1
    )
    assert sinesp["reconciliacao"]["por_nivel"]["uf"]["linhas_removidas_por_incompletude"] == 1
    assert sinesp["reconciliacao"]["por_nivel"]["regiao"]["oficiais_derived_sum_recorte"] == 1
    assert sinesp["reconciliacao"]["breakdowns_adicionais_no_indicador_completo"] == 1
    assert sinesp["reconciliacao"]["classe_conservadora_indicador_completo"] == "soma_diverge"

    pop = prova["censo_populacao_cor_raca_sexo"]
    assert pop["reconciliacao"]["classe_conservadora_indicador_completo"] == "soma_confere"
    assert pop["reconciliacao"]["por_nivel"]["uf"]["linhas_elegiveis_por_rounded_zero_recorte"] == 1
