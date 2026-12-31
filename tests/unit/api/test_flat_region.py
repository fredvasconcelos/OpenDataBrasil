"""Testes da associação territorial de ``regiao`` no arquivo plano municipal."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, cast

import polars as pl
import pytest

from odb_api.flat_region import acrescentar_regiao
from odb_api.gold import GoldGateway
from odb_api.release import ReleaseContext


class _GoldStub:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows
        self.calls: list[list[str]] = []

    def geography_hierarchy(
        self,
        _ctx: ReleaseContext,
        keys: Sequence[str],
    ) -> list[dict[str, Any]]:
        self.calls.append(list(keys))
        return self._rows


def _ctx() -> ReleaseContext:
    return cast(ReleaseContext, object())


def test_acrescenta_regiao_preservando_ordem_e_quantidade_de_linhas() -> None:
    data = pl.DataFrame(
        {
            "geography_key": ["municipio:3550308", "municipio:2927408", "municipio:3550308"],
            "periodo": ["2024M01", "2024M01", "2024M02"],
            "valor": [10, 20, 30],
        }
    )
    gold = _GoldStub(
        [
            {
                "geography_key": "municipio:3550308",
                "ancestor_level": "uf",
                "ancestor_name": "São Paulo",
            },
            {
                "geography_key": "municipio:3550308",
                "ancestor_level": "regiao",
                "ancestor_name": "Sudeste",
            },
            {
                "geography_key": "municipio:2927408",
                "ancestor_level": "regiao",
                "ancestor_name": "Nordeste",
            },
        ]
    )

    resultado = acrescentar_regiao(data, gold=cast(GoldGateway, gold), ctx=_ctx())

    assert gold.calls == [["municipio:2927408", "municipio:3550308"]]
    assert resultado.height == 3
    assert resultado["geography_key"].to_list() == data["geography_key"].to_list()
    assert resultado["periodo"].to_list() == data["periodo"].to_list()
    assert resultado["regiao"].to_list() == ["Sudeste", "Nordeste", "Sudeste"]
    assert resultado.schema["regiao"] == pl.String


def test_ausencia_de_regiao_nao_deduz_pelo_prefixo_do_codigo() -> None:
    data = pl.DataFrame({"geography_key": ["municipio:3550308", "municipio:9999999"]})
    gold = _GoldStub(
        [
            {
                "geography_key": "municipio:3550308",
                "ancestor_level": "uf",
                "ancestor_name": "São Paulo",
            }
        ]
    )

    resultado = acrescentar_regiao(data, gold=cast(GoldGateway, gold), ctx=_ctx())

    assert resultado["regiao"].to_list() == [None, None]
    assert resultado.schema["regiao"] == pl.String


def test_associacao_ambigua_falha_como_integridade() -> None:
    data = pl.DataFrame({"geography_key": ["municipio:3550308"]})
    gold = _GoldStub(
        [
            {
                "geography_key": "municipio:3550308",
                "ancestor_level": "regiao",
                "ancestor_name": "Sudeste",
            },
            {
                "geography_key": "municipio:3550308",
                "ancestor_level": "regiao",
                "ancestor_name": "Sul",
            },
        ]
    )

    with pytest.raises(ValueError, match="ambígua"):
        acrescentar_regiao(data, gold=cast(GoldGateway, gold), ctx=_ctx())


def test_arquivo_vazio_fica_com_coluna_string_sem_consultar_gateway() -> None:
    data = pl.DataFrame({"geography_key": pl.Series([], dtype=pl.String)})
    gold = _GoldStub([])

    resultado = acrescentar_regiao(data, gold=cast(GoldGateway, gold), ctx=_ctx())

    assert resultado.is_empty()
    assert "regiao" in resultado.columns
    assert resultado.schema["regiao"] == pl.String
    assert gold.calls == []
