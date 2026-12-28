"""Dimensão sem Total publicado (ADR-0053, D-R2 caso 3): o KPI é sempre detalhado.

A API nunca lê nem soma o Total virtual: sem detalhar nem escolher, vale a primeira
categoria publicada, e as combinações não têm linha do Total virtual.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest

from odb_api.gold import GoldGateway
from odb_api.kpis import KpiService
from odb_api.release import ReleaseContext
from odb_semantics.portal import DimensionConfig, KpiConfig, PortalConfig

DIM = "t9651c2"
CATS = [
    {"category_key": f"{DIM}:semtotal", "category_id": "semtotal", "is_total": True},
    {"category_key": f"{DIM}:4", "category_id": "4", "is_total": False},
    {"category_key": f"{DIM}:5", "category_id": "5", "is_total": False},
]


def kpi() -> KpiConfig:
    return KpiConfig(
        id="sidra_t9651_v13062",
        label="Proporção que se sente segura",
        indicator="sidra_t9651_v13062",
        category_shares=False,
        dimensions=(
            DimensionConfig(
                classification=DIM,
                partition="psemtotal",
                label="Sexo",
                native_categories=True,
                sum_categories=False,
                share_basis="none",
                total_published=False,
            ),
        ),
    )


def service(rows: Sequence[tuple[Any, ...]] = ()) -> tuple[KpiService, ReleaseContext]:
    gold = SimpleNamespace(
        partition_categories=lambda _ctx, _cid, _pid: [c for c in CATS if not c["is_total"]],
        total_category=lambda _ctx, _cid: CATS[0],
        categories=lambda _ctx: {c["category_key"]: c for c in CATS},
        indicators=lambda _ctx: {"sidra_t9651_v13062": {"unit": "%", "additivity": "non_additive"}},
        run_plan=lambda *_a, **_k: SimpleNamespace(
            columns=[
                "geography_key",
                "territory_name",
                "period",
                "breakdown_key",
                "value",
                "value_status",
            ],
            rows=list(rows),
            truncated=False,
        ),
    )
    portal = cast(PortalConfig, SimpleNamespace())
    ctx = cast(ReleaseContext, SimpleNamespace(release_id="teste"))
    return KpiService(cast(GoldGateway, gold), portal, page_max=1000), ctx


def test_sem_detalhar_nem_escolher_vale_a_primeira_categoria() -> None:
    svc, ctx = service()
    assert svc._with_required(ctx, kpi(), (), {}) == {DIM: frozenset({f"{DIM}:4"})}


@pytest.mark.parametrize(
    ("dims", "sel"),
    [((DIM,), {}), ((), {DIM: frozenset({f"{DIM}:5"})})],
)
def test_detalhar_ou_escolher_mantem_a_escolha(
    dims: tuple[str, ...], sel: dict[str, frozenset[str]]
) -> None:
    svc, ctx = service()
    assert svc._with_required(ctx, kpi(), dims, sel) == sel


def test_combinacoes_nao_tem_o_total_virtual() -> None:
    svc, ctx = service()
    assert svc._combos(ctx, kpi(), [DIM]) == [(f"{DIM}:4",), (f"{DIM}:5",)]


def test_categoria_escolhida_ocupa_o_lugar_do_total_sem_soma(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        ("regiao:1", "Norte", "2021", f"{DIM}:4", Decimal("70.1"), "valid"),
        ("regiao:1", "Norte", "2021", f"{DIM}:5", Decimal("61.2"), "valid"),
    ]
    svc, ctx = service(rows)
    monkeypatch.setattr(
        svc,
        "_observation_plan",
        lambda *_a, **_k: (SimpleNamespace(aliases={}, derived=False), [DIM], [DIM]),
    )
    obs, _ = svc._observations(
        ctx,
        kpi(),
        level="regiao",
        within=None,
        periods=("2021",),
        dims=(),
        max_rows=10,
        selected={DIM: frozenset({f"{DIM}:5"})},
    )
    assert [(o.combo, o.value) for o in obs] == [((), Decimal("61.2"))]
    obs, _ = svc._observations(
        ctx, kpi(), level="regiao", within=None, periods=("2021",), dims=(), max_rows=10
    )
    assert [(o.combo, o.value) for o in obs] == [((), Decimal("70.1"))]


def test_dimensao_sem_total_nao_aceita_soma_nem_participacao() -> None:
    with pytest.raises(ValueError, match="não soma"):
        DimensionConfig(
            classification=DIM,
            partition="psemtotal",
            label="Sexo",
            total_published=False,
        )
