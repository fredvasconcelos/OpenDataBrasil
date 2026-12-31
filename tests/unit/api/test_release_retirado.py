"""Disponibilidade do release na resolução e no tratamento HTTP."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from odb_api import errors
from odb_api.release import ReleaseResolver, ReleaseRetiredError, ReleaseUnavailableError
from odb_catalog.publication import ArmazenamentoRelease, Release, ReleaseStatus

_RETIRADA = ArmazenamentoRelease(
    release_id="r1",
    papeis=[],
    disponibilidade="retirado",
    motivo="janela de retorno encerrada",
    decidido_por="operador",
    decidido_em=datetime(2026, 12, 31, tzinfo=UTC),
    arquivos_removidos={},
)
_MENSAGEM = "release r1 retirado do disco em 2026-12-31T00:00:00+00:00: janela de retorno encerrada"


@pytest.mark.parametrize("estado", ["active", "validated"])
def test_recusa_retirado_ativo_ou_fixado(estado: ReleaseStatus) -> None:
    release = Release("r1", "demo", estado, "v", {}, armazenamento=_RETIRADA)
    with pytest.raises(ReleaseRetiredError) as erro:
        ReleaseResolver(lambda: release, ttl_s=5).current()
    assert str(erro.value) == _MENSAGEM


def test_sem_decisao_ou_arquivado_continua_disponivel() -> None:
    release = Release("r1", "demo", "active", "v", {})
    resolver = ReleaseResolver(lambda: release, ttl_s=0)
    assert resolver.current().release == release
    release = replace(release, armazenamento=replace(_RETIRADA, disponibilidade="arquivado"))
    assert resolver.current().release == release


def test_falha_do_catalogo_nao_reutiliza_release_apos_retirada() -> None:
    release = Release("r1", "demo", "active", "v", {})
    falha = False

    def carregar() -> Release:
        if falha:
            raise RuntimeError("catálogo indisponível")
        return release

    resolver = ReleaseResolver(carregar, ttl_s=0)
    assert resolver.current().release_id == "r1"
    release = replace(release, armazenamento=_RETIRADA)
    with pytest.raises(ReleaseRetiredError):
        resolver.current()
    falha = True
    with pytest.raises(ReleaseUnavailableError, match="inacessível"):
        resolver.current()


def test_retirada_reutiliza_erro_http_de_release_indisponivel() -> None:
    app = FastAPI()
    errors.install(app)
    release = Release("r1", "demo", "active", "v", {}, armazenamento=_RETIRADA)
    resolver = ReleaseResolver(lambda: release, ttl_s=0)

    @app.get("/health")
    def consultar() -> str:
        return resolver.current().release_id

    with TestClient(app) as cliente:
        resposta = cliente.get("/health")
    assert resposta.status_code == 503
    assert resposta.json() == {"error": {"code": "release_unavailable", "message": _MENSAGEM}}
