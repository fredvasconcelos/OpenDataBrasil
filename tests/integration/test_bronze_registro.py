"""Registro transacional das capturas do inventário B0 no catálogo (ADR-0070)."""

import gzip
import json
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from odb_catalog.bronze_registro import RegistroInvalidoError, registrar, registrar_promocao
from odb_ingestion.bronze_inventario import inventariar
from odb_ingestion.bronze_promocao import PromocaoParticao, promover_lote

pytestmark = pytest.mark.integration


def _inventario(raiz: Path, corpo: bytes = b"[1]") -> Path:
    logs, bronze, saida = (raiz / nome for nome in ("logs", "bronze", "saida"))
    bronze.mkdir(parents=True)
    for lote, dados in (("l1", corpo), ("l2", corpo), ("l3", b"[22]")):
        pasta = logs / lote / "t123" / "bronze" / "p"
        pasta.mkdir(parents=True)
        recibo = {
            "partition_sha256": "c" * 64,
            "partition": {"table": "123"},
            "sha256": sha256(dados).hexdigest(),
            "bytes": len(dados),
            "http_status": 200,
        }
        (pasta / "capture.json").write_text(json.dumps(recibo))
        (pasta / "attempt-1.json").write_text("{}")
        if lote == "l1":
            (pasta / "values.json.gz").write_bytes(gzip.compress(dados))
        else:
            (pasta / "values.json").write_bytes(dados)
    inventariar(capturas=[logs], bronze=bronze, saida=saida, conferir_sha=True)
    return saida


def _contagens(engine: Engine) -> tuple[int, int]:
    with engine.connect() as conn:
        blobs = conn.execute(text("SELECT count(*) FROM operations.bronze_blob")).scalar_one()
        capturas = conn.execute(text("SELECT count(*) FROM operations.bronze_capture")).scalar_one()
    return blobs, capturas


def test_ensaio_executa_e_desfaz_todas_as_insercoes(engine: Engine, tmp_path: Path) -> None:
    resumo = registrar(
        engine, inventario=_inventario(tmp_path), localizadores=[f"{tmp_path}/logs=data/logs"]
    )
    assert resumo == {
        "executado": False,
        "blobs_novos": 2,
        "blobs_existentes": 0,
        "capturas_novas": 3,
        "capturas_existentes": 0,
        "bytes": 7,
        "lotes": 3,
    }
    assert _contagens(engine) == (0, 0)


def test_pipeline_registra_uma_vez_e_preserva_localizador(
    pipeline_engine: Engine, tmp_path: Path
) -> None:
    saida = _inventario(tmp_path)
    regras = [f"{tmp_path}/logs=data/logs"]
    primeiro = registrar(pipeline_engine, inventario=saida, localizadores=regras, executar=True)
    assert primeiro["executado"] is True
    assert primeiro["blobs_novos"] == 2
    assert primeiro["capturas_novas"] == 3
    # Outro mapeamento do corpo não deve trocar o localizador já registrado.
    regras.append(f"{tmp_path}/logs/l1/t123=arquivo/t123")
    segundo = registrar(pipeline_engine, inventario=saida, localizadores=regras, executar=True)
    assert segundo["blobs_existentes"] == 2
    assert segundo["capturas_existentes"] == 3
    assert segundo["blobs_novos"] == segundo["capturas_novas"] == 0
    assert _contagens(pipeline_engine) == (2, 3)

    with pipeline_engine.connect() as conn:
        linhas = conn.execute(
            text(
                "SELECT source_id, dataset_id, lote, capture_key, sha256, origem, recibos, "
                "size_bytes, stored_as, stored_sha256, stored_bytes, locator_primary, verified_at "
                "FROM operations.bronze_capture JOIN operations.bronze_blob USING (sha256) "
                "ORDER BY lote"
            )
        ).all()
    gzip_a, gzip_b, original = linhas
    assert gzip_a.sha256 == gzip_b.sha256 == sha256(b"[1]").hexdigest()
    assert gzip_a.source_id == "ibge-sidra-integral"
    assert gzip_a.dataset_id == "t123"
    assert gzip_a.capture_key == "c" * 64
    assert gzip_a.lote == "data/logs/l1"
    assert gzip_a.origem == {"partition": {"table": "123"}, "http_status": 200}
    base = "data/logs/l1/t123/bronze/p"
    assert gzip_a.recibos == [f"{base}/attempt-1.json", f"{base}/capture.json"]
    assert gzip_a.locator_primary == f"{base}/values.json.gz"
    comprimido = (tmp_path / "logs/l1/t123/bronze/p/values.json.gz").read_bytes()
    assert gzip_a.stored_as == "gzip"
    assert gzip_a.stored_sha256 == sha256(comprimido).hexdigest()
    assert gzip_a.stored_bytes == len(comprimido)
    assert gzip_a.size_bytes == 3
    resumo = json.loads((saida / "resumo.json").read_text())
    assert gzip_a.verified_at == datetime.fromisoformat(resumo["gerado_em"])
    assert original.stored_as == "original"
    assert original.stored_sha256 is None
    assert original.stored_bytes is None


def test_sha_divergente_desfaz_inclusive_o_blob_novo(engine: Engine, tmp_path: Path) -> None:
    primeira, segunda = tmp_path / "a", tmp_path / "b"
    regras = [f"{raiz}/logs=data/logs" for raiz in (primeira, segunda)]
    registrar(engine, inventario=_inventario(primeira), localizadores=regras, executar=True)
    outra = _inventario(segunda, b"[9]")
    with pytest.raises(RegistroInvalidoError, match="SHA divergente"):
        registrar(engine, inventario=outra, localizadores=regras, executar=True)
    assert _contagens(engine) == (2, 3)


def test_tamanho_divergente_impede_registro(engine: Engine, tmp_path: Path) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO operations.bronze_blob (sha256, size_bytes, locator_primary) "
                "VALUES (:sha, 42, 'anterior')"
            ),
            {"sha": sha256(b"[1]").hexdigest()},
        )
    saida = _inventario(tmp_path)
    with pytest.raises(RegistroInvalidoError, match="Tamanho divergente"):
        registrar(engine, inventario=saida, localizadores=[f"{tmp_path}=data"], executar=True)
    assert _contagens(engine) == (1, 0)


def test_promocao_registra_gzip_e_recusa_conflitos(pipeline_engine: Engine, tmp_path: Path) -> None:
    lote = tmp_path / "logs/lote"
    origem = lote / "t123/bronze" / ("c" * 64)
    origem.mkdir(parents=True)
    dados = b"[1]\r\n"
    recibo = {
        "partition_sha256": origem.name,
        "partition": {"table": "123"},
        "sha256": sha256(dados).hexdigest(),
        "bytes": len(dados),
    }
    (origem / "capture.json").write_text(json.dumps(recibo))
    (origem / "values.json").write_bytes(dados)
    raiz, saida = tmp_path / "bronze", tmp_path / "saida"
    raiz.mkdir()
    inventariar(capturas=[lote], bronze=raiz, saida=saida, conferir_sha=True)
    registrar(
        pipeline_engine,
        inventario=saida,
        localizadores=[f"{tmp_path}/logs=data/logs"],
        executar=True,
    )
    promocoes: list[PromocaoParticao] = []

    def atualizar(promocao: PromocaoParticao) -> None:
        registrar_promocao(pipeline_engine, promocao)
        promocoes.append(promocao)

    relatorio = promover_lote(lote, destino_raiz=raiz, executar=True, ao_promover=atualizar)
    assert not relatorio.erros
    (promocao,) = promocoes
    with pipeline_engine.begin() as conn:
        registrar_promocao(conn, promocao)
        with pytest.raises(RegistroInvalidoError, match="divergente"):
            registrar_promocao(conn, replace(promocao, stored_sha256="0" * 64))
        with pytest.raises(RegistroInvalidoError, match="ausente"):
            registrar_promocao(conn, replace(promocao, sha256="0" * 64))
        linha = conn.execute(
            text(
                "SELECT sha256, stored_as, stored_sha256, stored_bytes, "
                "locator_primary, verified_at FROM operations.bronze_blob"
            )
        ).one()
    gzip_destino = promocao.destino / "values.json.gz"
    assert linha.sha256 == recibo["sha256"]
    assert linha.stored_as == "gzip"
    assert linha.stored_sha256 == sha256(gzip_destino.read_bytes()).hexdigest()
    assert linha.stored_bytes == gzip_destino.stat().st_size
    assert linha.locator_primary == gzip_destino.as_uri()
    assert linha.verified_at == promocao.verificado_em
    assert _contagens(pipeline_engine) == (1, 1)
