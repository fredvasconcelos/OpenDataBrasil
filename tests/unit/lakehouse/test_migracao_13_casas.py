"""Migração do valor para 13 casas (ADR-0053, D-R1): nada muda, nada some."""

from __future__ import annotations

import runpy
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest

from odb_common.storage import LakehouseLayout, Layer
from odb_lakehouse.locking import InProcessLock
from odb_lakehouse.tables import CURRENT_DECIMAL, DeltaReader, DeltaWriter, TableWriteError
from odb_processing.values import VALUE_DTYPE

SCRIPT = Path(__file__).resolve().parents[3] / "infrastructure/scripts/migrar_valor_13_casas.py"
MIGRA = runpy.run_path(str(SCRIPT))
VALORES = ["1234567890123456.789012", "0.000001", "-7.5", None]


def antiga(scale: int = 6) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "dataset_id": ["a", "a", "b", "b"],
            "value": [None if v is None else Decimal(v) for v in VALORES],
        },
        schema={"dataset_id": pl.String, "value": pl.Decimal(38, scale)},
    )


def tabela(tmp_path: Path) -> tuple[DeltaWriter, str]:
    layout = LakehouseLayout(tmp_path.as_uri())
    writer = DeltaWriter(layout, InProcessLock())
    uri = layout.table_uri(Layer.GOLD, "demo", "indicator_observation")
    writer.write(uri, antiga(), run_id="r0", mode="overwrite", partition_by=["dataset_id"])
    return writer, uri


def test_escrita_com_escala_nova_em_tabela_antiga_e_recusada(tmp_path: Path) -> None:
    writer, uri = tabela(tmp_path)
    with pytest.raises(TableWriteError, match="escala decimal diferente"):
        writer.write(uri, antiga(13), run_id="r1", mode="append")
    with pytest.raises(TableWriteError, match="escala decimal diferente"):
        writer.merge(uri, antiga(13).head(1), keys=["dataset_id"], run_id="r2")


def test_migracao_preserva_valores_particao_e_versao_anterior(tmp_path: Path) -> None:
    writer, uri = tabela(tmp_path)
    assert MIGRA["old_columns"](uri) == ["value"]
    out = MIGRA["migrate"](writer, uri, ["value"])
    assert (out["versao_anterior"], out["versao_nova"]) == (0, 1)
    nova = pl.read_delta(uri, version=1).sort("dataset_id", "value", nulls_last=True)
    velha = pl.read_delta(uri, version=0).sort("dataset_id", "value", nulls_last=True)
    assert nova.schema["value"] == pl.Decimal(38, 13)
    assert velha.schema["value"] == pl.Decimal(38, 6)
    assert nova["value"].to_list() == velha["value"].cast(pl.Decimal(38, 13)).to_list()
    assert MIGRA["old_columns"](uri) == []
    # Depois da migração, a escrita com o tipo novo volta a ser aceita.
    writer.write(uri, antiga(13), run_id="r3", mode="append")
    assert pl.read_delta(uri).height == 8


def test_plano_lista_so_tabelas_com_escala_antiga(tmp_path: Path) -> None:
    _, uri = tabela(tmp_path)
    found = MIGRA["tables"](tmp_path, "gold", None)
    assert [p.as_uri() for p in found] == [uri]


def test_leitura_entrega_o_tipo_vigente_sem_mudar_a_tabela(tmp_path: Path) -> None:
    assert CURRENT_DECIMAL == VALUE_DTYPE
    _, uri = tabela(tmp_path)
    lido = DeltaReader().scan(uri, 0).collect()
    assert lido.schema["value"] == VALUE_DTYPE
    assert sorted(lido["value"].drop_nulls().to_list()) == sorted(
        Decimal(v) for v in VALORES if v is not None
    )
    assert MIGRA["old_columns"](uri) == ["value"]  # a tabela gravada não muda
