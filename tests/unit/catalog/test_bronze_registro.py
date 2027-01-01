"""Validação e agrupamento do inventário B0 antes de abrir a transação."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import Connection, Engine

from odb_catalog.bronze_registro import RegistroInvalidoError, _ler_inventario, registrar_promocao
from odb_ingestion.bronze_promocao import PromocaoParticao

_GERADO = "2026-12-31T23:59:59+00:00"
_SHA = "a" * 64
_REGRAS = ["/logs=data/logs", "/backup=backups/bronze"]


def _linha(**campos: object) -> dict[str, Any]:
    return {
        "lote": "/logs/lote",
        "capture_key": "chave",
        "source_id": "ibge-sidra-integral",
        "dataset_id": "t123",
        "sha256": _SHA,
        "sha_conferido": True,
        "size_bytes": 100,
        "stored_as": "original",
        "stored_sha256": _SHA,
        "stored_bytes": 100,
        "locator_primary": "/logs/lote/t123/bronze/p/values.json",
        "locator_backup": None,
        "origem": {"partition": {"table": "123"}},
        "recibos": ["/logs/lote/capture.json", "/logs/lote/attempt-1.json"],
        **campos,
    }


def _gravar(pasta: Path, *linhas: dict[str, Any]) -> None:
    (pasta / "resumo.json").write_text(json.dumps({"gerado_em": _GERADO}))
    (pasta / "artefatos.jsonl").write_text("".join(json.dumps(linha) + "\n" for linha in linhas))


def test_mapeia_por_componente_mais_especifico_e_ignora_volume(tmp_path: Path) -> None:
    linha = _linha(locator_backup="/backup/copia")
    _gravar(tmp_path, {"lote": None, "sha_conferido": False}, linha, linha)
    registros = _ler_inventario(tmp_path, [*_REGRAS, "/logs/lote=arquivo/a"])
    assert registros.blobs == {
        _SHA: {
            "sha256": _SHA,
            "size_bytes": 100,
            "stored_as": "original",
            "stored_sha256": None,
            "stored_bytes": None,
            "locator_primary": "arquivo/a/t123/bronze/p/values.json",
            "locator_backup": "backups/bronze/copia",
            "verified_at": datetime.fromisoformat(_GERADO),
        }
    }
    (chave,) = registros.capturas
    assert chave == ("arquivo/a", "chave")
    captura = registros.capturas[chave]
    assert json.loads(captura["origem"]) == linha["origem"]
    assert json.loads(captura["recibos"]) == ["arquivo/a/attempt-1.json", "arquivo/a/capture.json"]


@pytest.mark.parametrize("inverter", [False, True])
def test_agrupa_pelo_sha_com_formato_do_primeiro_localizador_mapeado(
    tmp_path: Path, *, inverter: bool
) -> None:
    original = _linha(locator_backup="/backup/copia")
    gzip = _linha(
        lote="/outra/lote",
        locator_primary="/outra/corpo.gz",
        stored_as="gzip",
        stored_sha256="b" * 64,
        stored_bytes=30,
    )
    linhas = [original, gzip]
    if inverter:
        linhas.reverse()
    _gravar(tmp_path, *linhas)
    registros = _ler_inventario(tmp_path, [*_REGRAS, "/outra=arquivo"])
    assert len(registros.capturas) == 2
    (blob,) = registros.blobs.values()
    assert blob["locator_primary"] == "arquivo/corpo.gz"
    assert blob["locator_backup"] == "backups/bronze/copia"
    assert blob["stored_as"] == "gzip"
    assert blob["stored_sha256"] == "b" * 64
    assert blob["stored_bytes"] == 30


@pytest.mark.parametrize(
    ("campos", "mensagem"),
    [
        ({"sha_conferido": False}, "--conferir-sha"),
        ({"lote": "/logsx/lote"}, "sem mapeamento"),
        ({"locator_primary": "/fora/corpo"}, "sem mapeamento"),
        ({"locator_backup": "/fora/copia"}, "sem mapeamento"),
        ({"recibos": ["/logs/recibo", "/fora/recibo"]}, "sem mapeamento"),
        ({"recibos": ["/logs/../fora"]}, "sem mapeamento"),
        ({"sha256": "b" * 64}, "SHA divergente"),
        ({"size_bytes": 101}, "Tamanho divergente"),
        ({"stored_as": "gzip", "stored_bytes": -1}, "gzip inválidos"),
    ],
)
def test_recusa_divergencia_mesmo_em_linha_repetida(
    tmp_path: Path, campos: dict[str, Any], mensagem: str
) -> None:
    _gravar(tmp_path, _linha(), _linha(**campos))
    with pytest.raises(RegistroInvalidoError, match=f"linha 2: .*{mensagem}"):
        _ler_inventario(tmp_path, _REGRAS)


@pytest.mark.parametrize("regra", ["/logs", "/logs=/absoluto", "/logs=../fora", "/logs=outro"])
def test_recusa_localizador_invalido_ou_ambiguo(tmp_path: Path, regra: str) -> None:
    _gravar(tmp_path, _linha())
    with pytest.raises(RegistroInvalidoError, match=r"localizador|Substitutos"):
        _ler_inventario(tmp_path, [*_REGRAS, regra])


@pytest.mark.parametrize("resumo", [{}, {"gerado_em": "2026-12-31T23:59:59"}])
def test_recusa_resumo_sem_instante_com_fuso(tmp_path: Path, resumo: dict[str, str]) -> None:
    _gravar(tmp_path, _linha())
    (tmp_path / "resumo.json").write_text(json.dumps(resumo))
    with pytest.raises(RegistroInvalidoError, match="gerado_em"):
        _ler_inventario(tmp_path, _REGRAS)


def test_copia_da_particao_no_mesmo_lote_soma_os_recibos(tmp_path: Path) -> None:
    copia = _linha(
        locator_primary="/logs/lote/t123-history/bronze/p/values.json",
        recibos=["/logs/lote/t123-history/bronze/p/capture.json"],
    )
    _gravar(tmp_path, _linha(), copia)
    registros = _ler_inventario(tmp_path, _REGRAS)
    (captura,) = registros.capturas.values()
    assert json.loads(captura["recibos"]) == [
        "data/logs/lote/attempt-1.json",
        "data/logs/lote/capture.json",
        "data/logs/lote/t123-history/bronze/p/capture.json",
    ]
    assert (
        registros.blobs[_SHA]["locator_primary"]
        == "data/logs/lote/t123-history/bronze/p/values.json"
    )


def test_promocao_atualiza_localizador_e_confirma_transacao(tmp_path: Path) -> None:
    engine = MagicMock(spec=Engine)
    conn = engine.begin.return_value.__enter__.return_value
    promocao = PromocaoParticao(
        tmp_path / "origem", tmp_path / "destino", _SHA, "b" * 64, 42, datetime.now(UTC)
    )
    registrar_promocao(engine, promocao)
    engine.begin.assert_called_once()
    engine.begin.return_value.__exit__.assert_called_once_with(None, None, None)
    consulta, parametros = conn.execute.call_args.args
    assert "UPDATE operations.bronze_blob" in str(consulta)
    assert parametros == {
        "sha": _SHA,
        "armazenado": "b" * 64,
        "tamanho": 42,
        "uri": (tmp_path / "destino/values.json.gz").as_uri(),
        "instante": promocao.verificado_em,
    }


def test_promocao_sem_blob_compativel_nao_confirma_conexao_externa(tmp_path: Path) -> None:
    conn = MagicMock(spec=Connection)
    conn.execute.return_value.scalar_one_or_none.return_value = None
    promocao = PromocaoParticao(
        tmp_path, tmp_path / "destino", _SHA, "b" * 64, 42, datetime.now(UTC)
    )
    with pytest.raises(RegistroInvalidoError, match="Blob ausente ou SHA-256"):
        registrar_promocao(conn, promocao)
    conn.commit.assert_not_called()
