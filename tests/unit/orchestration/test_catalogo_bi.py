"""Geração retroativa de BI sobre um release Delta sintético e fixado."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import runpy
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest

from odb_api.bi_catalog import BiCatalog
from odb_catalog.publication import Release, TableVersion
from odb_orchestration.catalogo_bi import gerar_catalogo_bi
from odb_semantics.bi import (
    ARQUIVO_BI,
    BI_FILE,
    ConferenciaIndicador,
    ConferenciaNivel,
    FlatRequest,
)

RID = "release-sintetico-1"
INDICADORES = ("serie_teste", "fracao", "excesso", "sem_valor", "negativo")
CONFERENCIA = {
    indicador: ConferenciaIndicador("soma_confere", {"uf": ConferenciaNivel(1, 1, "0", "0", 0, 0)})
    for indicador in INDICADORES
}


def _delta(raiz: Path, nome: str, dados: pl.DataFrame) -> TableVersion:
    pasta = raiz / nome
    dados.write_delta(pasta)
    return TableVersion(nome, pasta.as_uri(), 0, "1.0.0")


def _release(raiz: Path) -> Release:
    indicadores = pl.DataFrame(
        [
            {
                "indicator_id": i,
                "additivity": "additive",
                "time_aggregation": "sum" if i == "serie_teste" else None,
                "available_levels": ["uf", "municipio"],
                "time_grains": ["ano"],
                "classification_ids": ["c1"],
            }
            for i in INDICADORES
        ]
    )
    categorias = pl.DataFrame(
        {
            "classification_id": ["c1"] * 5,
            "category_key": ["c1:T", "c1:a", "c1:b", "c1:c", "c1:d"],
            "category_id": ["T", "a", "b", "c", "d"],
            "is_total": [True, False, False, False, False],
            "parent_category_key": [None, "c1:T", "c1:T", "c1:a", "c1:T"],
            "partition_id": [None, "grupo", "grupo", "outra", "outra"],
            "sort_order": [0, 5, 6, 9, 10],
        }
    )
    observacoes = pl.DataFrame(
        {
            "indicator_id": [*INDICADORES, "serie_teste"],
            "level_id": ["uf"] * 6,
            "period": ["2024"] * 5 + ["2023"],
            "value": [
                Decimal(-(2**63)),
                Decimal("1.0000000000001"),
                Decimal(2**63),
                None,
                Decimal(-(2**63) - 1),
                Decimal(2**63 - 1),
            ],
        },
        schema_overrides={"value": pl.Decimal(38, 13)},
    )
    municipais = observacoes.head(len(INDICADORES)).with_columns(
        pl.lit("municipio").alias("level_id")
    )
    observacoes = pl.concat([observacoes, municipais])
    tabelas = [
        _delta(raiz, "dim_indicator", indicadores),
        _delta(raiz, "dim_category", categorias),
        _delta(raiz, "indicator_observation", observacoes),
    ]
    observacoes.with_columns(
        pl.lit("2025").alias("period"),
        pl.lit(Decimal("0.5")).cast(pl.Decimal(38, 13)).alias("value"),
    ).write_delta(raiz / "indicator_observation", mode="overwrite")
    return Release(RID, "teste", "validated", "teste", {}, {t.table_id: t for t in tabelas})


def _entradas(raiz: Path) -> Path:
    portal = {
        "config_version": "1",
        "scope": "teste",
        "dimension_order": ["c1"],
        "themes": [
            {
                "id": "tema",
                "label": "Tema",
                "subthemes": [
                    {
                        "id": "sub",
                        "label": "Subtema",
                        "kpis": [
                            {
                                "id": f"kpi_{i}",
                                "label": "Indicador",
                                "indicator": i,
                                "dimensions": [
                                    {
                                        "classification": "c1",
                                        "partition": "grupo",
                                        "label": "Classificação completa",
                                        "native_categories": True,
                                        "category_ids": ["a"],
                                    }
                                ],
                                "corrections": [
                                    {
                                        "id": "corr",
                                        "label": "Correção",
                                        "indicator": "fracao",
                                        "reference": "period",
                                    }
                                ],
                            }
                            for i in INDICADORES
                        ],
                    }
                ],
            }
        ],
    }
    caminho = raiz / "portal-combinado.json"
    caminho.write_text(json.dumps(portal))
    pasta = raiz / RID
    pasta.mkdir()
    indice = {
        "schema": "odb-indice-metadados/1",
        "release_id": RID,
        "coverage": {
            i: {"1": {"levels": ["uf", "municipio"], "classifications": {"c1": ["uf"]}}}
            for i in INDICADORES
        },
        "periods_by_level": {
            i: {"uf": ["2023", "2024"], "municipio": ["2024"]} for i in INDICADORES
        },
        "observed_categories": {"serie_teste": {"c1": ["c1:T", "c1:a", "c1:c"]}},
    }
    (pasta / "indice-metadados.json.gz").write_bytes(gzip.compress(json.dumps(indice).encode()))
    (pasta / "series-unificadas.json").write_text(
        json.dumps(
            {
                "release_id": RID,
                "schema": "odb-series-release/1",
                "series": [{"id": "serie", "medidas": [{"id": "teste"}], "classificacao_id": "c1"}],
            }
        )
    )
    (pasta / "familias.json").write_text(
        json.dumps(
            {
                "release": RID,
                "familias": [
                    {
                        "kpi_id": "familia",
                        "base": {"kpi_id": "kpi_serie_teste", "table": "1"},
                        "members": [
                            {"kpi_id": "kpi_serie_teste", "table": "1", "options": ["op"]},
                            {"kpi_id": "kpi_fracao", "table": "2", "options": ["op"]},
                        ],
                        "options": [
                            {"id": "op", "label": "Opção", "members": {"1": "c1", "2": "c1"}}
                        ],
                    }
                ],
            }
        )
    )
    return caminho


def test_gera_deterministico_valida_e_respeita_versao(tmp_path: Path) -> None:
    release = _release(tmp_path)
    portal = _entradas(tmp_path)
    destino = tmp_path / "saida"
    pasta = destino / RID
    caminho = pasta / BI_FILE
    soma = pasta / (BI_FILE + ".sha256")
    arquivo = gerar_catalogo_bi(
        release, portal=portal, catalogo=tmp_path, destino=destino, conferencia=CONFERENCIA
    )
    dados = caminho.read_bytes()
    assert dados[4:8] == bytes(4)
    assert soma.read_bytes() == (hashlib.sha256(dados).hexdigest() + "\n").encode()
    assert set(pasta.iterdir()) == {caminho, soma}
    assert ARQUIVO_BI.validate_json(gzip.decompress(dados), strict=True) == arquivo
    assert arquivo.familias
    assert arquivo.conferencia_municipios == CONFERENCIA
    ficha = arquivo.kpis["kpi_serie_teste"]
    assert ficha.indicator_id == "serie_teste"
    assert ficha.regra_temporal == "sum"
    assert ficha.time_grains == ("ano",)
    assert ficha.tipo_valor == "Int64"
    assert ficha.corrections == ("corr",)
    assert ficha.periods_by_level["uf"] == ("2023", "2024")
    assert ficha.serie_classification_id == "c1"
    (dim,) = ficha.dimensions
    assert dim.label == "Classificação completa"
    assert dim.levels == ("uf",)
    assert dim.total_category_key == "c1:T"
    assert dim.categories == {"c1:a": 5}
    assert dim.explorable_categories == {"c1:c": 9}
    assert dim.parent_category_key == {"c1:a": "c1:T", "c1:c": "c1:a"}
    for i in INDICADORES[1:]:
        assert arquivo.kpis[f"kpi_{i}"].tipo_valor == "Float64"
        assert arquivo.kpis[f"kpi_{i}"].regra_temporal == "last"
    with caminho.open("rb") as anterior:
        gerar_catalogo_bi(
            release,
            portal=portal,
            catalogo=tmp_path,
            destino=destino,
            conferencia=dict(reversed(CONFERENCIA.items())),
        )
        assert anterior.read() == caminho.read_bytes() == dados
        assert caminho.stat().st_ino != os.fstat(anterior.fileno()).st_ino


def test_indice_antigo_e_leitura_da_familia_no_mesmo_catalogo(tmp_path: Path) -> None:
    portal = _entradas(tmp_path)
    caminho = tmp_path / RID / "indice-metadados.json.gz"
    indice = json.loads(gzip.decompress(caminho.read_bytes()))
    del indice["periods_by_level"]
    caminho.write_bytes(gzip.compress(json.dumps(indice).encode()))
    release = _release(tmp_path)
    with pytest.raises(ValueError, match="incompleta"):
        gerar_catalogo_bi(
            release,
            portal=portal,
            catalogo=tmp_path,
            destino=tmp_path,
            conferencia={"fracao": CONFERENCIA["fracao"]},
        )
    assert not (tmp_path / RID / BI_FILE).exists()
    gerar_catalogo_bi(
        release, portal=portal, catalogo=tmp_path, destino=tmp_path, conferencia=CONFERENCIA
    )
    pedido = FlatRequest("familia", "uf", periods=("2023",), categories=("op:a",))
    recorte = BiCatalog(tmp_path).resolver(RID, pedido)
    assert recorte.nativo.kpi_id == "kpi_serie_teste"
    assert recorte.nativo.categories == ("c1:a",)
    assert recorte.metadata.periods_by_level == {"uf": ("2023", "2024"), "municipio": ("2024",)}


def test_recusa_entrada_de_outro_release_sem_gravar(tmp_path: Path) -> None:
    portal = _entradas(tmp_path)
    (tmp_path / RID / "familias.json").write_text('{"release":"outro","familias":[]}')
    with pytest.raises(ValueError, match="outro release"):
        gerar_catalogo_bi(
            _release(tmp_path),
            portal=portal,
            catalogo=tmp_path,
            destino=tmp_path,
            conferencia=CONFERENCIA,
        )
    assert not (tmp_path / RID / BI_FILE).exists()


def test_mapeia_prefixo_mais_especifico_e_preserva_versao(tmp_path: Path) -> None:
    script = Path(__file__).resolve().parents[3] / "infrastructure/scripts/gerar_catalogo_bi.py"
    mapear = runpy.run_path(str(script))["_mapear"]
    tabela = TableVersion("obs", "file:///dados/gold/pasta/obs", 7, "1.0.0")
    release = Release(RID, "teste", "validated", "teste", {}, {"obs": tabela})
    regras = [f"file:///dados={tmp_path}", f"file:///dados/gold/={tmp_path}/alvo"]
    mapeada = mapear(release, regras).tables["obs"]
    assert mapeada.storage_uri == (tmp_path / "alvo/pasta/obs").as_uri()
    assert mapeada.delta_version == 7
    assert release.tables["obs"] == tabela
    with pytest.raises(ValueError, match="ambíguo"):
        mapear(release, [*regras, "file:///dados/gold=/outra"])
