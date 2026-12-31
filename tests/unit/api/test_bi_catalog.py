"""Leitura do catálogo de BI sem conexões, Gold ou serviço de KPIs."""

from __future__ import annotations

import gzip
import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from odb_api.bi_catalog import BiCatalog, BiCatalogUnavailableError
from odb_api.gold import NotFoundError
from odb_semantics import SemanticError
from odb_semantics.bi import (
    ARQUIVO_BI,
    BI_FILE,
    BI_SCHEMA,
    ArquivoBi,
    BiDimensao,
    BiKpiMetadata,
    ConferenciaIndicador,
    ConferenciaNivel,
    FlatRequest,
)

RID = "release-sintetico-1"
NIVEIS = ("brasil", "uf", "municipio")
DIM = BiDimensao(
    "c1",
    "Detalhe",
    "grupo",
    "c1:T",
    {"c1:a": 1},
    {"c1:b": 2},
    {"c1:b": "c1:a", "c1:a": "c1:T"},
    (),
    True,
    True,
)
FICHA = BiKpiMetadata(
    indicator_id="indicador",
    additivity="additive",
    time_aggregation="sum",
    regra_temporal="sum",
    time_grains=("mes", "ano"),
    levels=NIVEIS,
    periods_by_level={n: ("2024M01",) for n in NIVEIS},
    dimensions=(DIM,),
    exclusive_dimensions=False,
    crossed=(),
    crossed_levels=(),
    corrections=("corr",),
    tipo_valor="Int64",
    serie_classification_id=None,
)
DIVERGE = ConferenciaIndicador("soma_diverge", {"uf": ConferenciaNivel(1, 0, "-1", "1", 0, 0)})
CONFERE = ConferenciaIndicador("soma_confere", {"uf": ConferenciaNivel(1, 1, "0", "0", 0, 0)})
ARQUIVO = ArquivoBi(BI_SCHEMA, RID, {"base": FICHA}, False, {"indicador": DIVERGE})


def _gravar(raiz: Path, arquivo: ArquivoBi = ARQUIVO, dados: bytes | None = None) -> Path:
    pasta = raiz / arquivo.release_id
    pasta.mkdir(exist_ok=True)
    if dados is None:
        dados = gzip.compress(ARQUIVO_BI.dump_json(arquivo), mtime=0)
    (pasta / BI_FILE).write_bytes(dados)
    (pasta / (BI_FILE + ".sha256")).write_text(hashlib.sha256(dados).hexdigest() + "\n")
    return pasta


def test_cache_por_release_e_falha_nao_memorizada(tmp_path: Path) -> None:
    leitor = BiCatalog(tmp_path)
    for origem in (leitor, BiCatalog(None)):
        with pytest.raises(BiCatalogUnavailableError):
            origem.get(RID, "base")
    pasta = _gravar(tmp_path)
    assert leitor.get(RID, "base") == FICHA
    (pasta / BI_FILE).write_bytes(b"alterado")
    assert leitor.conferencia(RID, "indicador") == DIVERGE
    assert leitor.sugestao(RID, "base") == ("soma_diverge", ("municipio", "uf", "brasil"))
    assert leitor.sugestao(RID, "base", within="uf:29") == ("soma_diverge", ("municipio", "uf"))
    _gravar(tmp_path, replace(ARQUIVO, release_id="segundo", conferencia_municipios={}))
    assert leitor.conferencia("segundo", "indicador") is None
    assert leitor.sugestao("segundo", "base") == (None, ())
    assert leitor.get(RID, "base") == FICHA
    with pytest.raises(NotFoundError):
        leitor.resolver(RID, FlatRequest("ausente", "uf"))
    with pytest.raises(BiCatalogUnavailableError):
        BiCatalog(tmp_path).get(RID, "base")


@pytest.mark.parametrize("defeito", ["gzip", "sha", "esquema", "release", "regra", "familias"])
def test_recusa_catalogo_invalido(tmp_path: Path, defeito: str) -> None:
    bruto = ARQUIVO_BI.dump_json(ARQUIVO)
    if defeito == "esquema":
        bruto = bruto.replace(b"odb-bi/1", b"odb-bi/2")
    if defeito == "release":
        bruto = bruto.replace(RID.encode(), b"outro")
    if defeito == "regra":
        bruto = bruto.replace(b'"regra_temporal":"sum"', b'"regra_temporal":"last"')
    if defeito == "familias":
        bruto = ARQUIVO_BI.dump_json(replace(ARQUIVO, familias=True))
    pasta = _gravar(tmp_path, dados=b"invalido" if defeito == "gzip" else gzip.compress(bruto))
    if defeito == "sha":
        (pasta / (BI_FILE + ".sha256")).write_text("0" * 64)
    if defeito == "familias":
        (pasta / "familias.json").write_text('{"release":"outro","familias":[]}')
    with pytest.raises(BiCatalogUnavailableError):
        BiCatalog(tmp_path).get(RID, "base")


def test_nativo_preserva_pedido_e_valida_recorte(tmp_path: Path) -> None:
    outra = BiDimensao("c2", "Outra", "grupo", None, {"c2:x": 1}, {}, {}, ("uf",), False, False)
    ficha = replace(
        FICHA,
        dimensions=(DIM, outra),
        exclusive_dimensions=True,
        crossed=(("c1", "c2"),),
        crossed_levels=("uf",),
    )
    _gravar(tmp_path, replace(ARQUIVO, kpis={"base": ficha}))
    leitor = BiCatalog(tmp_path)
    pedido = FlatRequest("base", "uf", "uf:29", ("2024",), ("c1", "c2"), ("c1:b",), "ano", "corr")
    recorte = leitor.resolver(RID, pedido)
    assert recorte.publico == recorte.nativo == pedido
    assert recorte.metadata == ficha
    assert recorte.conferencia == DIVERGE
    for invalido in (
        replace(pedido, level="regiao"),
        replace(pedido, level="municipio"),
        replace(pedido, within="municipio:123"),
        replace(pedido, periods=("2023",)),
        replace(pedido, grain="semestre"),
        replace(pedido, dimensions=("ausente",)),
        replace(pedido, categories=("c1:T",)),
        replace(pedido, categories=("c1:b", "c1:a")),
        replace(pedido, correction="ausente"),
    ):
        with pytest.raises(SemanticError):
            leitor.resolver(RID, invalido)


def test_familia_e_alias_por_opcao_categoria_periodo_e_nivel(tmp_path: Path) -> None:
    outra = BiDimensao("c2", "Outra", "grupo", "c2:T", {"c2:a": 1}, {}, {}, (), True, True)
    membro = replace(
        FICHA,
        indicator_id="outro",
        dimensions=(outra,),
        periods_by_level={**FICHA.periods_by_level, "uf": ("2023M12",)},
    )
    pasta = _gravar(
        tmp_path,
        replace(
            ARQUIVO,
            familias=True,
            kpis={"base": FICHA, "membro": membro},
            conferencia_municipios={"indicador": DIVERGE, "outro": CONFERE},
        ),
    )
    familia = {
        "kpi_id": "familia",
        "base": {"kpi_id": "base", "table": "1"},
        "members": [
            {"kpi_id": "base", "table": "1", "options": ["op"]},
            {"kpi_id": "membro", "table": "2", "options": ["op"]},
        ],
        "options": [{"id": "op", "label": "Opção", "members": {"1": "c1", "2": "c2"}}],
    }
    registro = {
        "release": RID,
        "familias": [
            {**familia, "legacy_families": [{**familia, "kpi_id": "antiga"}]},
        ],
    }
    (pasta / "familias.json").write_text(json.dumps(registro))
    leitor = BiCatalog(tmp_path)
    assert leitor.get(RID, "familia") == FICHA
    assert leitor.sugestao(RID, "familia") == (None, ())
    assert leitor.sugestao(RID, "membro") == ("soma_confere", ("municipio",))
    pedido = FlatRequest(
        "antiga", "uf", periods=("2023M12",), dimensions=("op",), categories=("op:a",)
    )
    recorte = leitor.resolver(RID, pedido)
    assert recorte.publico == pedido
    assert recorte.nativo == replace(
        pedido, kpi_id="membro", dimensions=("c2",), categories=("c2:a",)
    )
    assert recorte.metadata == membro
    assert recorte.conferencia == CONFERE
    assert leitor.resolver(RID, replace(pedido, periods=())).nativo.kpi_id == "base"
    with pytest.raises(SemanticError):
        leitor.resolver(RID, replace(pedido, level="municipio"))
    with pytest.raises(SemanticError):
        leitor.resolver(RID, replace(pedido, dimensions=("c2",)))
