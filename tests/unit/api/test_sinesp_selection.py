"""Seleções Sinesp distinguem cruzamento ausente de célula publicada indisponível."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from odb_api.gold import GoldGateway
from odb_api.kpis import KpiService
from odb_api.release import ReleaseContext
from odb_semantics import IndicatorMeta, SemanticError
from odb_semantics.portal import KpiConfig, load_portal

ROOT = Path(__file__).resolve().parents[3]


def _service(count: int) -> tuple[KpiService, KpiConfig, ReleaseContext, list[Any]]:
    portal = load_portal(ROOT / "configs/portal", "demografia")
    kpi = portal.kpi("sinesp_morte_agente")
    assert kpi is not None
    categories = {
        "agentesinesp": ("pf", "policia-militar"),
        "abrangsinesp": ("estadual", "policia-federal", "policia-rodoviaria-federal"),
        "sexosinesp": ("masculino", "feminino", "nao-informado"),
    }
    plans: list[Any] = []

    def support(_ctx: object, plan: object) -> int:
        plans.append(plan)
        return count

    meta = IndicatorMeta(
        kpi.indicator,
        "Agentes",
        "Vítimas",
        "additive",
        "agentes",
        ("uf",),
        ("2023M01",),
        tuple(categories),
    )
    gold = SimpleNamespace(
        indicator_meta=lambda _ctx: {kpi.indicator: meta},
        total_category=lambda _ctx, cid: {"category_id": "T", "category_key": cid + ":T"},
        partition_categories=lambda _ctx, cid, _partition: [
            {"category_id": value, "category_key": cid + ":" + value} for value in categories[cid]
        ],
        count_plan=support,
    )
    ctx = cast(ReleaseContext, SimpleNamespace(release_id="teste"))
    return KpiService(cast(GoldGateway, gold), portal, page_max=1000), kpi, ctx, plans


def test_cruzamento_sem_observacao_e_recusado_sem_validar_pelo_total() -> None:
    service, kpi, ctx, plans = _service(0)
    selected = {
        "agentesinesp": frozenset({"agentesinesp:pf"}),
        "abrangsinesp": frozenset({"abrangsinesp:estadual"}),
    }
    with pytest.raises(SemanticError, match="não publicada"):
        service._observation_plan(
            ctx,
            kpi,
            level="uf",
            within="uf:12",
            periods=["2023M01"],
            dims=[],
            grain=None,
            selected=selected,
        )
    # O plano de suporte não pode incluir T como alternativa às categorias filtradas.
    serialized = str(plans[0].params)
    assert "policia-militar" not in serialized
    assert "'T'" not in serialized


def test_celula_publicada_sem_valor_tem_suporte_e_nao_e_recusada() -> None:
    # count(*) inclui a observação cujo valor é NULL: ausência não vira inexistência.
    service, kpi, ctx, plans = _service(1)
    service._observation_plan(
        ctx,
        kpi,
        level="uf",
        within=None,
        periods=["2023M01"],
        dims=[],
        grain=None,
        selected={
            "agentesinesp": frozenset({"agentesinesp:pf"}),
            "abrangsinesp": frozenset({"abrangsinesp:policia-federal"}),
        },
    )
    assert len(plans) == 1


def test_abrangencia_nao_publicada_pelo_evento_nao_e_oferecida() -> None:
    service, _, ctx, _ = _service(1)
    kpi = service._portal.kpi("sinesp_homicidio_doloso")
    assert kpi is not None
    scope = next(d for d in kpi.dimensions if d.classification == "abrangsinesp")
    assert [c["category_id"] for c in service._partition(ctx, scope, None)] == ["estadual"]
    with pytest.raises(SemanticError, match="fora das dimensões"):
        service._selection(ctx, kpi, ["abrangsinesp:policia-federal"])
