"""Séries unificadas na API (ADR-0052): arquivo por release, fases e exportação."""

from __future__ import annotations

import json
import runpy
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from odb_api.exports import frame
from odb_api.gold import SERIES_FILE, read_series_index
from odb_api.kpis import Observation

ROOT = Path(__file__).resolve().parents[3]
EMPACOTAR = runpy.run_path(str(ROOT / "infrastructure/scripts/empacotar_series_release.py"))
RELEASE = "2a36cf63-6392-489a-bd25-4323c42ef075"

SERIE: dict[str, Any] = {
    "id": "pia_produto",
    "label": "PIA-Produto",
    "classificacao_id": "piaprodlist",
    "regra_categorias": "codigo_e_descricao",
    "fases": [
        {"tabela": "5806", "periodos": ["2005", "2013"], "regime": "Prodlist 2013"},
        {
            "tabela": "7752",
            "periodos": ["2014", "2023"],
            "regime": "Prodlist 2016",
            "quebra": "Lista nova.",
        },
    ],
    "medidas": [
        {"id": "valor_producao", "variaveis": {"5806": "215", "7752": "215"}},
        {"id": "receita", "variaveis": {"7752": "864"}},
    ],
    "categorias": [
        {
            "key": "piaprodlist:0500_9020",
            "members": [
                {"tabela": "5806", "nome": "0500.9020 Serviço de extração de carvão mineral"},
                {
                    "tabela": "7752",
                    "nome": "0500.9020 Serviço de extração de carvão mineral e hulhas",
                },
            ],
        }
    ],
}


def grava(tmp_path: Path, release: str) -> Path:
    body = EMPACOTAR["pacote"]([SERIE], release, "abc")
    path = tmp_path / release / SERIES_FILE
    path.parent.mkdir()
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def test_indice_por_indicador_so_com_as_fases_da_variavel(tmp_path: Path) -> None:
    idx = read_series_index(grava(tmp_path, RELEASE), RELEASE)
    assert [f["tabela"] for f in idx["pia_produto_valor_producao"]["fases"]] == ["5806", "7752"]
    assert [f["tabela"] for f in idx["pia_produto_receita"]["fases"]] == ["7752"]
    nomes = idx["pia_produto_valor_producao"]["originais"]["piaprodlist:0500_9020"]
    assert nomes["5806"].endswith("carvão mineral")


def test_arquivo_de_outro_release_e_recusado(tmp_path: Path) -> None:
    path = grava(tmp_path, RELEASE)
    with pytest.raises(RuntimeError, match="outro release"):
        read_series_index(path, "outro-release")


def observacoes() -> list[Observation]:
    return [
        Observation(
            "brasil:1", "Brasil", "2013", ("piaprodlist:0500_9020",), Decimal(10), "valid", "5806"
        ),
        Observation(
            "brasil:1", "Brasil", "2014", ("piaprodlist:0500_9020",), Decimal(12), "valid", "7752"
        ),
    ]


def test_exportacao_da_serie_traz_fase_e_nome_original_sem_mudar_valor(tmp_path: Path) -> None:
    serie = read_series_index(grava(tmp_path, RELEASE), RELEASE)["pia_produto_valor_producao"]
    data = frame(
        observacoes(),
        dims=["piaprodlist"],
        labels={"piaprodlist": "Classes e produtos"},
        category_names={
            "piaprodlist:0500_9020": "0500.9020 Serviço de extração de carvão mineral e hulhas"
        },
        ufs={},
        unit="Mil Reais",
        series=serie,
    )
    assert data["fase"].to_list() == ["Prodlist 2013", "Prodlist 2016"]
    assert data["piaprodlist_nome_original"].to_list() == [
        "0500.9020 Serviço de extração de carvão mineral",
        "0500.9020 Serviço de extração de carvão mineral e hulhas",
    ]
    assert data["value_exact"].to_list() == ["10", "12"]
    assert data["source_table_id"].to_list() == ["5806", "7752"]


def test_exportacao_fora_de_serie_nao_muda() -> None:
    data = frame(
        observacoes(),
        dims=["piaprodlist"],
        labels={},
        category_names={"piaprodlist:0500_9020": "x"},
        ufs={},
        unit="Mil Reais",
    )
    assert "fase" not in data.columns
    assert "piaprodlist_nome_original" not in data.columns
