"""Conteúdo compartilhado e recibos das capturas em lote (ADR-0070)."""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from odb_catalog.migrate import current_revision, downgrade, upgrade
from odb_common.settings import Settings

pytestmark = pytest.mark.integration

_SHA = "a" * 64
_BLOB = text(
    "INSERT INTO operations.bronze_blob (sha256, size_bytes, locator_primary) "
    "VALUES (:sha, 42, 'values.json')"
)
_CAPTURA = text(
    "INSERT INTO operations.bronze_capture (source_id, dataset_id, capture_key, lote, sha256) "
    "VALUES ('ibge-sidra-integral', 't123', 't123/particao', :lote, :sha)"
)


def test_migracao_preserva_registro_por_ingestao(engine: Engine, pg_settings: Settings) -> None:
    url = pg_settings.postgres_url()
    tabelas = text(
        "SELECT 'operations.bronze_artifact'::regclass::oid, "
        "to_regclass('operations.bronze_blob')::oid, "
        "to_regclass('operations.bronze_capture')::oid"
    )
    with engine.connect() as conn:
        artefato, blob, captura = conn.execute(tabelas).one()
    assert blob is not None
    assert captura is not None
    with engine.begin() as conn:
        conn.execute(_BLOB, {"sha": _SHA})
        conn.execute(_CAPTURA, {"sha": _SHA, "lote": "l1"})
    downgrade(url, "0007")
    try:
        assert current_revision(engine) == "0007"
        with engine.connect() as conn:
            assert tuple(conn.execute(tabelas).one()) == (artefato, None, None)
    finally:
        upgrade(url)
    assert current_revision(engine) == "0008"
    with engine.connect() as conn:
        original, blob, captura = conn.execute(tabelas).one()
    assert original == artefato
    assert blob is not None
    assert captura is not None


def test_capturas_de_lotes_distintos_compartilham_conteudo(pipeline_engine: Engine) -> None:
    with pipeline_engine.begin() as conn:
        conn.execute(_BLOB, {"sha": _SHA})
        conn.execute(_CAPTURA, [{"sha": _SHA, "lote": lote} for lote in ("l1", "l2")])
        linhas = conn.execute(
            text(
                "SELECT capture_id, lote, origem, recibos, stored_as, size_bytes "
                "FROM operations.bronze_capture JOIN operations.bronze_blob USING (sha256) "
                "ORDER BY lote"
            )
        ).all()
        assert conn.execute(text("SELECT count(*) FROM operations.bronze_blob")).scalar_one() == 1
    assert [linha.lote for linha in linhas] == ["l1", "l2"]
    assert linhas[0].capture_id != linhas[1].capture_id
    for linha in linhas:
        assert linha.origem == {}
        assert linha.recibos == []
        assert linha.stored_as == "original"
        assert linha.size_bytes == 42
    with pytest.raises(IntegrityError, match="unique constraint"), pipeline_engine.begin() as conn:
        conn.execute(_CAPTURA, {"sha": _SHA, "lote": "l1"})


def test_captura_exige_conteudo_registrado(engine: Engine) -> None:
    with pytest.raises(IntegrityError, match="foreign key constraint"), engine.begin() as conn:
        conn.execute(_CAPTURA, {"sha": _SHA, "lote": "l1"})


@pytest.mark.parametrize(
    ("tamanho", "formato", "sha_gravado", "bytes_gravados"),
    [(-1, "original", None, None), (42, "gzip", None, 10), (42, "gzip", "b" * 64, None)],
)
def test_recusa_tamanho_negativo_ou_gzip_incompleto(
    engine: Engine,
    tamanho: int,
    formato: str,
    sha_gravado: str | None,
    bytes_gravados: int | None,
) -> None:
    with pytest.raises(IntegrityError, match="check constraint"), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO operations.bronze_blob "
                "(sha256, size_bytes, stored_as, stored_sha256, stored_bytes, locator_primary) "
                "VALUES (:sha, :tamanho, :formato, :sha_gravado, :bytes_gravados, 'values.json')"
            ),
            {
                "sha": _SHA,
                "tamanho": tamanho,
                "formato": formato,
                "sha_gravado": sha_gravado,
                "bytes_gravados": bytes_gravados,
            },
        )


def test_leitor_da_api_sem_acesso_a_recibos_operacionais(reader_engine: Engine) -> None:
    with (
        pytest.raises(ProgrammingError, match="permission denied"),
        reader_engine.connect() as conn,
    ):
        conn.execute(text("SELECT recibos FROM operations.bronze_capture"))
