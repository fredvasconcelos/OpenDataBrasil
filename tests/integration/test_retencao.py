"""Retenção de releases no catálogo PostgreSQL (ADR-0069)."""

from unittest.mock import DEFAULT, patch
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, OperationalError

from odb_api.release import ReleaseResolver, ReleaseRetiredError
from odb_catalog.migrate import current_revision, downgrade, head_revision, upgrade
from odb_catalog.publication import PapelRelease, PublicationError, PublicationService
from odb_common.settings import Settings
from odb_lakehouse import DeltaReader

pytestmark = pytest.mark.integration

_ATRIBUIR = text(
    "INSERT INTO publication.release_role (release_id, papel, motivo, decidido_por) "
    "VALUES (:id, :papel, 'teste', 'operador')"
)
_RETIRAR = text(
    "INSERT INTO publication.release_storage (release_id, disponibilidade, motivo, decidido_por) "
    "VALUES (:id, 'retirado', 'teste', 'operador')"
)


@pytest.fixture
def catalogo(engine: Engine) -> PublicationService:
    return PublicationService(engine, DeltaReader(), actor="teste")


def _release(engine: Engine, estado: str = "validated") -> str:
    with engine.begin() as conn:
        return str(
            conn.execute(
                text(
                    """
                    INSERT INTO publication.release
                        (release_id, scope, status, code_version, created_by, activated_at)
                    VALUES (gen_random_uuid(), :escopo, :estado, 'v', 'teste',
                            CASE WHEN :estado = 'active' THEN now() END)
                    RETURNING release_id
                    """
                ),
                {"escopo": f"teste-{uuid4()}", "estado": estado},
            ).scalar_one()
        )


def test_migracao_preserva_release_da_0006(
    engine: Engine, pg_settings: Settings, catalogo: PublicationService
) -> None:
    url = pg_settings.postgres_url()
    downgrade(url, "0006")
    try:
        rid = _release(engine, "active")
        anterior = catalogo.get(rid)
        assert anterior.armazenamento is None
        assert catalogo.papeis() == []
        assert catalogo.papeis_do_release(rid) == []
        upgrade(url)
        assert current_revision(engine) == head_revision()
        assert catalogo.active(anterior.scope) == anterior
        catalogo.definir_papel(rid, "vitrine", "publicado", "operador")
        assert catalogo.papeis_do_release(rid) == ["vitrine"]
        catalogo.marcar_disponibilidade(rid, "disponivel", "conferido", "operador", {})
        downgrade(url, "0006")
        assert current_revision(engine) == "0006"
        with engine.connect() as conn:
            objetos = conn.execute(
                text(
                    "SELECT to_regclass('publication.release_role'), "
                    "to_regclass('publication.release_storage'), "
                    "to_regprocedure('publication.conferir_retencao()')"
                )
            ).one()
            assert tuple(objetos) == (None, None, None)
            assert (
                conn.execute(
                    text(
                        "SELECT count(*) FROM pg_trigger "
                        "WHERE tgname IN ('conferir_papel', 'conferir_retirada')"
                    )
                ).scalar_one()
                == 0
            )
        assert catalogo.get(rid) == anterior
    finally:
        upgrade(url)
    assert current_revision(engine) == head_revision()
    assert catalogo.get(rid) == anterior
    assert catalogo.papeis() == []
    with engine.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM pg_trigger "
                    "WHERE tgname IN ('conferir_papel', 'conferir_retirada')"
                )
            ).scalar_one()
            == 2
        )


@pytest.mark.parametrize("papel", ["vitrine", "desenvolvimento", "insercao"])
def test_papel_exclusivo(engine: Engine, catalogo: PublicationService, papel: PapelRelease) -> None:
    primeiro, segundo = _release(engine), _release(engine)
    catalogo.definir_papel(primeiro, papel, "vigente", "operador")
    with pytest.raises(IntegrityError, match="release_role_papel_unico"), engine.begin() as conn:
        conn.execute(_ATRIBUIR, {"id": segundo, "papel": papel})
    catalogo.definir_papel(primeiro, "protegido", "auditoria", "operador")
    catalogo.definir_papel(segundo, "protegido", "auditoria", "operador")
    assert {item.release_id for item in catalogo.papeis()} == {primeiro, segundo}


def test_troca_vitrine_preserva_desenvolvimento_e_registra_dois_eventos(
    engine: Engine, pipeline_engine: Engine, reader_engine: Engine
) -> None:
    catalogo = PublicationService(pipeline_engine, DeltaReader(), actor="teste")
    leitor = PublicationService(reader_engine, DeltaReader(), actor="api")
    primeiro, segundo = _release(engine, "active"), _release(engine)
    catalogo.definir_papel(primeiro, "vitrine", "publicado", "operador")
    catalogo.definir_papel(primeiro, "desenvolvimento", "pilha local", "operador")
    registro = leitor.armazenamento(primeiro)
    assert registro is not None
    assert registro.papeis == ["desenvolvimento", "vitrine"]
    assert registro.disponibilidade == "disponivel"
    assert leitor.papeis() == [registro]

    catalogo.definir_papel(segundo, "vitrine", "troca", "revisor")
    assert leitor.papeis_do_release(primeiro) == ["desenvolvimento"]
    assert leitor.papeis_do_release(segundo) == ["vitrine"]
    with engine.connect() as conn:
        eventos = conn.execute(
            text(
                "SELECT release_id::text, from_status, to_status, detail, occurred_at "
                "FROM publication.release_event WHERE actor = 'revisor' ORDER BY event_id"
            )
        ).all()
    saida, entrada = eventos
    assert saida.release_id == primeiro
    assert entrada.release_id == segundo
    assert saida.from_status == saida.to_status == "active"
    assert entrada.from_status == entrada.to_status == "validated"
    assert saida.occurred_at == entrada.occurred_at
    assert saida.detail == {"papel": "vitrine", "acao": "remover", "motivo": "troca"}
    assert entrada.detail == {"papel": "vitrine", "acao": "atribuir", "motivo": "troca"}
    assert leitor.get(primeiro).status == "active"
    assert leitor.get(segundo).status == "validated"


def test_falha_na_atribuicao_desfaz_troca_e_evento_anterior(
    engine: Engine, catalogo: PublicationService
) -> None:
    primeiro, segundo = _release(engine), _release(engine)
    catalogo.definir_papel(primeiro, "vitrine", "publicado", "operador")
    with (
        patch.object(
            catalogo,
            "_event",
            wraps=catalogo._event,
            side_effect=[DEFAULT, RuntimeError("falha no segundo evento")],
        ),
        pytest.raises(RuntimeError, match="segundo evento"),
    ):
        catalogo.definir_papel(segundo, "vitrine", "troca", "revisor")
    assert catalogo.papeis_do_release(primeiro) == ["vitrine"]
    assert catalogo.papeis_do_release(segundo) == []
    with engine.connect() as conn:
        assert (
            conn.execute(text("SELECT count(*) FROM publication.release_event")).scalar_one() == 1
        )


def test_somente_aposentado_pode_sair_do_disco(
    engine: Engine, catalogo: PublicationService
) -> None:
    rid = _release(engine)
    catalogo.definir_papel(rid, "retorno", "janela aberta", "operador")
    catalogo.definir_papel(rid, "protegido", "auditoria", "operador")
    catalogo.remover_papel(rid, "retorno", "janela encerrada", "operador")
    assert catalogo.papeis_do_release(rid) == ["protegido"]
    with pytest.raises(PublicationError, match="protegido"):
        catalogo.marcar_disponibilidade(rid, "retirado", "teste", "operador", {})
    with pytest.raises(IntegrityError, match="ainda tem papel"), engine.begin() as conn:
        conn.execute(_RETIRAR, {"id": rid})
    catalogo.marcar_disponibilidade(rid, "arquivado", "teste", "operador", {})
    with pytest.raises(IntegrityError, match="ainda tem papel"), engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE publication.release_storage SET disponibilidade = 'retirado' "
                "WHERE release_id = :id"
            ),
            {"id": rid},
        )
    catalogo.remover_papel(rid, "protegido", "fim da auditoria", "operador")
    assert catalogo.papeis_do_release(rid) == []
    catalogo.marcar_disponibilidade(rid, "retirado", "teste", "operador", {})


def test_gatilho_impede_papel_em_release_retirado(engine: Engine) -> None:
    rid, outro = _release(engine), _release(engine)
    with engine.begin() as conn:
        conn.execute(_RETIRAR, {"id": rid})
        conn.execute(_ATRIBUIR, {"id": outro, "papel": "vitrine"})
    with pytest.raises(IntegrityError, match="retirado do disco"), engine.begin() as conn:
        conn.execute(_ATRIBUIR, {"id": rid, "papel": "retorno"})
    with pytest.raises(IntegrityError, match="retirado do disco"), engine.begin() as conn:
        conn.execute(
            text("UPDATE publication.release_role SET release_id = :id WHERE release_id = :outro"),
            {"id": rid, "outro": outro},
        )


@pytest.mark.parametrize("retirar_primeiro", [True, False])
def test_decisoes_concorrentes_nao_validam_estados_incompativeis(
    engine: Engine, retirar_primeiro: bool
) -> None:
    rid = _release(engine)
    papel = (_ATRIBUIR, {"id": rid, "papel": "protegido"})
    retirada = (_RETIRAR, {"id": rid})
    primeira, segunda = (retirada, papel) if retirar_primeiro else (papel, retirada)
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as antiga:
        # A segunda transação já leu o catálogo antes do compromisso da primeira.
        antiga.execute(
            text("SELECT status FROM publication.release WHERE release_id = :id"), {"id": rid}
        )
        with engine.begin() as conn:
            conn.execute(*primeira)
        with pytest.raises(OperationalError, match="could not serialize"):
            antiga.execute(*segunda)


@pytest.mark.parametrize("estado", ["active", "validated"])
def test_retirada_preserva_status_registra_evento_e_bloqueia_api(
    engine: Engine, catalogo: PublicationService, estado: str
) -> None:
    rid = _release(engine, estado)
    escopo = catalogo.get(rid).scope
    resolver = ReleaseResolver(
        lambda: catalogo.active(escopo) if estado == "active" else catalogo.get(rid), ttl_s=0
    )
    assert resolver.current().release_id == rid
    arquivos = {"contagem": 2, "bytes": 42, "sha256": "a" * 64}
    catalogo.marcar_disponibilidade(rid, "retirado", "fim da retenção", "revisor", arquivos)
    registro = catalogo.armazenamento(rid)
    assert registro is not None
    assert registro.arquivos_removidos == arquivos
    assert registro.decidido_por == "revisor"
    assert catalogo.get(rid).status == estado
    with pytest.raises(ReleaseRetiredError, match=f"release {rid} retirado .*: fim da retenção"):
        resolver.current()
    with engine.connect() as conn:
        evento = conn.execute(
            text(
                "SELECT from_status, to_status, actor, detail, occurred_at "
                "FROM publication.release_event WHERE release_id = :id"
            ),
            {"id": rid},
        ).one()
    assert evento.from_status == evento.to_status == estado
    assert evento.actor == "revisor"
    assert evento.occurred_at == registro.decidido_em
    assert evento.detail == {
        "papeis": [],
        "disponibilidade_anterior": "disponivel",
        "disponibilidade": "retirado",
        "motivo": "fim da retenção",
        "arquivos_removidos": arquivos,
    }


def test_falha_no_evento_desfaz_retirada(
    engine: Engine, catalogo: PublicationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    rid = _release(engine)
    anterior = catalogo.armazenamento(rid)

    def falhar(*args: object, **kwargs: object) -> None:
        raise RuntimeError("falha no evento")

    monkeypatch.setattr(catalogo, "_event", falhar)
    with pytest.raises(RuntimeError, match="falha no evento"):
        catalogo.marcar_disponibilidade(rid, "retirado", "teste", "revisor", {})
    assert catalogo.armazenamento(rid) == anterior


def test_troca_de_papel_nao_apaga_decisao_de_retirada(
    engine: Engine, catalogo: PublicationService
) -> None:
    rid = _release(engine)
    catalogo.marcar_disponibilidade(rid, "retirado", "fim da retenção", "revisor", {})
    retirada = catalogo.armazenamento(rid)
    with pytest.raises(PublicationError, match="restaure"):
        catalogo.definir_papel(rid, "protegido", "auditoria", "operador")
    assert catalogo.armazenamento(rid) == retirada
    catalogo.marcar_disponibilidade(rid, "disponivel", "restaurado", "revisor", {})
    catalogo.definir_papel(rid, "protegido", "auditoria", "operador")
    registro = catalogo.armazenamento(rid)
    assert registro is not None
    assert registro.papeis == ["protegido"]
    assert registro.motivo == "restaurado"
    assert registro.disponibilidade == "disponivel"
