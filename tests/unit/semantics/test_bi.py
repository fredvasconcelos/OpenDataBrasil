"""Contrato comum da Fábrica e da Vitrine."""

from __future__ import annotations

import gzip
from dataclasses import replace

import pytest

from odb_semantics.bi import (
    ARQUIVO_BI,
    BI_SCHEMA,
    Agregacao,
    ArquivoBi,
    BiKpiMetadata,
    ConferenciaIndicador,
    ConferenciaNivel,
    Regra,
    decodificar_bi,
    regra_temporal,
)


@pytest.mark.parametrize(
    ("agregacao", "esperada"),
    [("sum", "sum"), ("last", "last"), ("mean", "last"), ("compound", "last"), (None, "last")],
)
def test_so_soma_fluxo_declarado(agregacao: Agregacao | None, esperada: Regra) -> None:
    assert regra_temporal(agregacao) == esperada


def test_contrato_estrito_e_invariantes() -> None:
    ficha = BiKpiMetadata(
        "indicador",
        "additive",
        "sum",
        "sum",
        ("mes",),
        ("uf",),
        {"uf": ("2024M02", "2024M01")},
        (),
        False,
        (),
        (),
        (),
        "Int64",
        None,
    )
    resultado = ConferenciaIndicador(
        "soma_diverge", {"uf": ConferenciaNivel(2, 1, "-1", "1", 0, 1)}
    )
    arquivo = ArquivoBi(BI_SCHEMA, "teste", {"kpi": ficha}, False, {"indicador": resultado})
    bruto = ARQUIVO_BI.dump_json(arquivo)
    assert ARQUIVO_BI.validate_json(bruto, strict=True) == arquivo
    assert decodificar_bi(gzip.compress(bruto)) == arquivo
    for invalida in (
        replace(ficha, regra_temporal="last"),
        replace(ficha, periods_by_level={}),
        replace(ficha, crossed=(("inexistente",),)),
    ):
        with pytest.raises(ValueError, match="catálogo de BI"):
            decodificar_bi(
                gzip.compress(ARQUIVO_BI.dump_json(replace(arquivo, kpis={"kpi": invalida})))
            )
    with pytest.raises(ValueError, match="linhas_iguais"):
        decodificar_bi(gzip.compress(bruto.replace(b'"linhas_iguais":1', b'"linhas_iguais":"1"')))
