"""O catálogo Sinesp cobre os eventos e conserva identidades e unidades existentes."""

from __future__ import annotations

import tomllib
from pathlib import Path

from odb_ingestion import load_sources
from odb_modeling.contracts import fact_contract
from odb_processing.sinesp import slug
from odb_semantics import load_scope
from odb_semantics.portal import dimension_share_basis, load_portal
from tests.unit.processing.test_sinesp import EVENTS

ROOT = Path(__file__).resolve().parents[3]


def test_percentual_por_sexo_usa_total_publicado_sem_ampliar_os_demais_eixos() -> None:
    """Aceite de 18/12 estende o método existente aos eventos com vítimas e Sexo."""
    portal = load_portal(ROOT / "configs/portal", "demografia")
    checked = 0
    for kpi in portal.kpis():
        if not kpi.id.startswith("sinesp_"):
            continue
        for dim in kpi.dimensions:
            if dim.classification == "sexosinesp":
                assert dimension_share_basis("Vítimas", "additive", dim) == "published_total"
                checked += 1
            else:
                assert dim.share_basis == "none"
    assert checked == 17


def test_catalogo_cobre_31_eventos_e_dimensoes_compativeis_com_os_fatos() -> None:
    catalog = load_scope(ROOT / "configs/indicators", "demografia")
    portal = load_portal(ROOT / "configs/portal", "demografia")
    indicators = [i for i in catalog.indicators if i.dataset == "mjsp-sinesp-vde"]
    assert len(indicators) == 31
    assert {i.variable for i in indicators} == {slug(name) for name in EVENTS}
    for indicator in indicators:
        kpi = portal.kpi(indicator.id)
        assert kpi is not None
        fact = catalog.fact(indicator.fact)
        assert {d.classification for d in kpi.dimensions} == set(fact.classifications)
        assert kpi.require_published_selection
        assert fact_contract(catalog, fact, flags=False).version == "1.6.0"
        for dim in kpi.dimensions:
            classification = catalog.classification(dim.classification)
            allowed = {c for p in classification.partitions for c in p.categories}
            assert set(dim.category_ids) <= allowed
    other = next(f for f in catalog.facts if f.dataset != "mjsp-sinesp-vde")
    assert fact_contract(catalog, other, flags=False).version == catalog.config_version


def test_seis_identidades_preservadas_e_feminicidio_expoe_sexo() -> None:
    catalog = load_scope(ROOT / "configs/indicators", "demografia")
    portal = load_portal(ROOT / "configs/portal", "demografia")
    indicators = {i.id: i for i in catalog.indicators}
    for kid in (
        "sinesp_homicidio_doloso",
        "sinesp_feminicidio",
        "sinesp_latrocinio",
        "sinesp_estupro",
        "sinesp_morte_intervencao",
        "sinesp_roubo_veiculo",
    ):
        kpi = portal.kpi(kid)
        assert kpi is not None
        assert kpi.indicator == kid
        assert indicators[kid].unit == (
            "Ocorrências" if kid == "sinesp_roubo_veiculo" else "Vítimas"
        )
    fem = portal.kpi("sinesp_feminicidio")
    assert fem is not None
    assert any(d.classification == "sexosinesp" for d in fem.dimensions)
    assert any("masculino" in note for note in indicators[fem.indicator].caveats)


def test_fontes_anuais_habilitam_origem_conjunta_e_unidades_sao_literais() -> None:
    sources = load_sources(ROOT / "configs/sources")
    annual = [d for d in sources.datasets.values() if d.silver.get("transformer") == "sinesp_vde"]
    assert len(annual) == 12
    assert all(d.silver["observation_mode"] == "joint" for d in annual)
    table = tomllib.loads((ROOT / "configs/catalog/unidades.toml").read_text())
    units = {u["publicada"]: u for u in table["unidades"]}
    for name in ["Armas", "Mandados", "Alvarás", "Vistorias", "Atendimentos", "Gigagramas"]:
        assert not units[name]["abreviar"]
        assert "fator" not in units[name]
