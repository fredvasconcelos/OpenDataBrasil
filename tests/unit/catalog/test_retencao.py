"""Regras de retenção anteriores à escrita no catálogo."""

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import Engine

from odb_catalog.publication import (
    ArmazenamentoRelease,
    PublicationError,
    PublicationService,
    VersionVerifier,
)


@pytest.mark.parametrize(
    "papel",
    ["vitrine", "desenvolvimento", "insercao", "retorno", "contas_vigente", "protegido"],
)
def test_recusa_retirada_antes_de_escrever(papel: str) -> None:
    engine = MagicMock(spec=Engine)
    conn = engine.begin.return_value.__enter__.return_value
    registro = ArmazenamentoRelease("r1", [papel], "disponivel", None, None, None, {})
    catalogo = PublicationService(engine, MagicMock(spec=VersionVerifier), actor="teste")

    with (
        patch("odb_catalog.publication._armazenamento", return_value=registro),
        pytest.raises(PublicationError, match=papel),
    ):
        catalogo.marcar_disponibilidade("r1", "retirado", "teste", "operador", {})

    conn.execute.assert_called_once()
    assert str(conn.execute.call_args.args[0]).strip().startswith("SELECT")
