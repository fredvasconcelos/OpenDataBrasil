"""União de dimensões da Gold integrada (``odb_modeling.integracao``, ADR-0062)."""

from __future__ import annotations

import polars as pl
import pytest

from odb_modeling.integracao import IntegracaoError, unir_dimensao


def test_base_primeiro_e_so_chaves_novas() -> None:
    base = pl.DataFrame({"k": ["a", "b"], "rotulo": ["A", "B"]})
    adicional = pl.DataFrame({"k": ["b", "c"], "rotulo": ["B", "C"]})
    unido, info = unir_dimensao("dim_category", base, adicional, ["k"])
    assert unido["k"].to_list() == ["a", "b", "c"]
    assert info == {"curado": 2, "onda": 2, "comuns": 1, "combinado": 3}
    # A base fica intacta no começo: só se acrescentam linhas.
    assert unido.head(base.height).equals(base)


def test_chave_comum_com_atributo_diferente_interrompe() -> None:
    base = pl.DataFrame({"k": ["a"], "rotulo": ["A"]})
    adicional = pl.DataFrame({"k": ["a"], "rotulo": ["outro"]})
    with pytest.raises(IntegracaoError, match="atributos diferentes"):
        unir_dimensao("dim_category", base, adicional, ["k"])


def test_schema_diferente_interrompe() -> None:
    base = pl.DataFrame({"k": ["a"]})
    with pytest.raises(IntegracaoError, match="schema diferente"):
        unir_dimensao("dim_period", base, pl.DataFrame({"k": [1]}), ["k"])


def _indicador(ind: str, niveis: list[str], periodos: list[str], n: int) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "indicator_id": [ind],
            "unit": ["Pessoas"],
            "available_levels": [niveis],
            "periods": [periodos],
            "observation_count": [n],
            "caveats": [[]],
        },
        schema_overrides={"caveats": pl.List(pl.String)},
    )


def test_indicador_comum_so_amplia_cobertura_no_acrescimo_de_coordenadas() -> None:
    base = _indicador("i", ["uf"], ["2020"], 27)
    adicional = _indicador("i", ["brasil"], ["2021"], 1)
    unido, info = unir_dimensao(
        "dim_indicator", base, adicional, ["indicator_id"], acrescentar_coordenadas=True
    )
    linha = unido.row(0, named=True)
    assert linha["available_levels"] == ["brasil", "uf"]
    assert linha["periods"] == ["2020", "2021"]
    assert linha["observation_count"] == 28
    assert info["comuns"] == 1


def test_indicador_com_unidade_diferente_interrompe() -> None:
    base = _indicador("i", ["uf"], ["2020"], 27)
    adicional = _indicador("i", ["uf"], ["2021"], 27).with_columns(unit=pl.lit("Litros"))
    with pytest.raises(IntegracaoError, match="unidade ou método"):
        unir_dimensao(
            "dim_indicator", base, adicional, ["indicator_id"], acrescentar_coordenadas=True
        )


def _no(
    key: str, parent: str | None, depth: int, label: str, *, order: int, path: list[str]
) -> dict[str, object]:
    return {
        "node_key": key,
        "parent_key": parent,
        "depth": depth,
        "node_type": "grupo",
        "label": label,
        "sort_order": order,
        "path_labels": path,
    }


def test_arvore_raiz_comum_fica_com_rotulo_da_base_e_ordem_depois() -> None:
    schema = {"sort_order": pl.Int32, "depth": pl.Int32, "parent_key": pl.String}
    base = pl.DataFrame(
        [_no("saude", None, 0, "Saúde", order=0, path=["Saúde"])], schema_overrides=schema
    )
    adicional = pl.DataFrame(
        [
            _no("saude", None, 0, "Saude (onda)", order=0, path=["Saude (onda)"]),
            _no("saude/pns", "saude", 1, "PNS", order=1, path=["Saude (onda)", "PNS"]),
        ],
        schema_overrides=schema,
    )
    unido, info = unir_dimensao("dim_indicator_node", base, adicional, ["node_key"])
    nova = unido.filter(pl.col("node_key") == "saude/pns").row(0, named=True)
    assert nova["path_labels"] == ["Saúde", "PNS"]
    assert nova["sort_order"] == 2  # 1 + deslocamento (máximo da base + 1)
    assert info["raizes_resolvidas"] == ["saude"]
    assert info["rotulos_raiz_trocados"] == {"saude": ["Saude (onda)", "Saúde"]}
