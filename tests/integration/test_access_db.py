"""Banco da API externa (ADR-0066): migrações, administração, verificação e permissões.

Roda no banco ``odb_access_test``. Ele é criado pelo ``03-access-database.sh`` com
``ODB_ACCESS_DATABASE=odb_access_test``, e as migrações são refeitas do zero aqui.

- Dono: ``ODB_PG_USER``/``ODB_PG_PASSWORD`` (``odb_owner``).
- Papéis: ``ODB_ACCESS_ADMIN_PASSWORD`` e ``ODB_ACCESS_API_PASSWORD``.

Sem as senhas, os testes são pulados. Com as senhas e sem o banco, são pulados também, ou
falham com ``ODB_REQUIRE_INTEGRATION=1`` (como no CI).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError, OperationalError, ProgrammingError

from odb_catalog.api_access import (
    AccessAdmin,
    AccessError,
    KeyVerifier,
    Plan,
    SelfServiceError,
    access_engine,
    generate_key,
    owner_url,
    personal_account,
    record_usage,
)
from odb_catalog.migrate import ACCESS, current_revision, downgrade, head_revision, upgrade
from odb_common.settings import Settings

pytestmark = pytest.mark.integration

DATABASE = "odb_access_test"
PLANS = {name: Plan(name, "teste", 30, 5, 2000, 500_000) for name in ("piloto", "pesquisa")}


def _unavailable(reason: str) -> None:
    if os.environ.get("ODB_REQUIRE_INTEGRATION") == "1":
        pytest.fail(reason)
    pytest.skip(reason)


@pytest.fixture(scope="module")
def settings(pg_settings: Settings) -> Settings:
    target = pg_settings.model_copy(update={"access_database": DATABASE})
    if not (
        target.access_admin_password.get_secret_value()
        and target.access_api_password.get_secret_value()
    ):
        # Sem senha é escolha do ambiente (Fábrica sem identidade): pula sempre. Com
        # senha e sem banco, falha sob ODB_REQUIRE_INTEGRATION=1 (o CI define as duas).
        pytest.skip("defina ODB_ACCESS_ADMIN_PASSWORD e ODB_ACCESS_API_PASSWORD")
    return target


@pytest.fixture(scope="module")
def owner(settings: Settings) -> Iterator[Engine]:
    url = owner_url(settings)
    assert DATABASE in url
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError as exc:
        engine.dispose()
        _unavailable(f"banco {DATABASE} indisponível (rode 03-access-database.sh): {exc}")
    downgrade(url, "base", ACCESS)
    upgrade(url, location=ACCESS)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def admin_engine(settings: Settings, owner: Engine) -> Iterator[Engine]:
    engine = access_engine(settings, "admin")
    assert engine is not None
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def api_engine(settings: Settings, owner: Engine) -> Iterator[Engine]:
    engine = access_engine(settings, "api")
    assert engine is not None
    yield engine
    engine.dispose()


@pytest.fixture
def admin(admin_engine: Engine, owner: Engine) -> AccessAdmin:
    with owner.begin() as conn:
        conn.execute(text("ALTER TABLE audit_event DISABLE TRIGGER audit_event_no_truncate"))
        conn.execute(text("TRUNCATE audit_event, usage_daily, api_key, account"))
        conn.execute(text("ALTER TABLE audit_event ENABLE TRIGGER audit_event_no_truncate"))
    return AccessAdmin(admin_engine, "teste:integração", PLANS)


def test_migracao_chega_ao_head(owner: Engine) -> None:
    assert current_revision(owner) == head_revision(ACCESS)


def test_fluxo_completo_conta_chave_verificacao_revogacao(
    admin: AccessAdmin, api_engine: Engine
) -> None:
    admin.create_account(" Pessoa@Exemplo.org ", "Pessoa Teste", "piloto")
    issued = admin.issue_key("pessoa@exemplo.org", "Power BI", days=30)
    verifier = KeyVerifier(api_engine)

    identity = verifier.verify(issued.token)
    assert identity is not None
    assert identity.prefix == issued.prefix
    assert identity.plan == "piloto"

    # Segredo trocado no mesmo prefixo: recusado.
    _, _, other = generate_key()
    forged = f"odb_{issued.prefix}_{other.split('_', 2)[2]}"
    assert verifier.verify(forged) is None

    admin.set_status("pessoa@exemplo.org", "suspensa", "teste de suspensão")
    assert verifier.verify(issued.token) is None
    admin.set_status("pessoa@exemplo.org", "ativa", "fim do teste")
    assert verifier.verify(issued.token) is not None

    admin.revoke_key(issued.prefix, "vazou num arquivo compartilhado")
    assert verifier.verify(issued.token) is None
    with pytest.raises(AccessError, match="já está revogada"):
        admin.revoke_key(issued.prefix, "de novo")

    (account,) = admin.accounts()
    assert account.active_keys == 0
    (key,) = admin.keys("pessoa@exemplo.org")
    assert key.revoked_reason == "vazou num arquivo compartilhado"

    actions = [e.action for e in admin.audit()]
    assert actions == [
        "chave_revogada",
        "conta_reativada",
        "conta_suspensa",
        "chave_emitida",
        "conta_criada",
    ]
    assert all(issued.token not in str(e.detail) for e in admin.audit())


def test_chave_vencida_e_recusada(admin: AccessAdmin, owner: Engine, api_engine: Engine) -> None:
    admin.create_account("vencida@exemplo.org", "Vencida", "piloto")
    issued = admin.issue_key("vencida@exemplo.org", "script", days=1)
    with owner.begin() as conn:
        conn.execute(
            text("UPDATE api_key SET created_at = :c, expires_at = :e WHERE prefix = :p"),
            {
                "c": datetime.now(UTC) - timedelta(days=3),
                "e": datetime.now(UTC) - timedelta(days=1),
                "p": issued.prefix,
            },
        )
    assert KeyVerifier(api_engine).verify(issued.token) is None


def test_recusas_da_administracao(admin: AccessAdmin) -> None:
    admin.create_account("a@exemplo.org", "A", "piloto")
    with pytest.raises(AccessError, match="já existe"):
        admin.create_account("A@exemplo.org", "Outra", "piloto")
    with pytest.raises(AccessError, match="plano desconhecido"):
        admin.create_account("b@exemplo.org", "B", "ouro")
    with pytest.raises(AccessError, match="não encontrada"):
        admin.issue_key("ninguem@exemplo.org", "x")
    with pytest.raises(AccessError, match="validade"):
        admin.issue_key("a@exemplo.org", "x", days=400)
    admin.set_plan("a@exemplo.org", "pesquisa")
    with pytest.raises(AccessError, match="já está no plano"):
        admin.set_plan("a@exemplo.org", "pesquisa")
    admin.set_status("a@exemplo.org", "suspensa", "abuso")
    with pytest.raises(AccessError, match="suspensa"):
        admin.issue_key("a@exemplo.org", "x")


def test_auditoria_so_aceita_acrescimo(admin: AccessAdmin, owner: Engine) -> None:
    admin.create_account("audit@exemplo.org", "Audit", "piloto")
    for statement in (
        "UPDATE audit_event SET actor = 'outro'",
        "DELETE FROM audit_event",
        "TRUNCATE audit_event",
    ):
        with pytest.raises(DBAPIError, match="só aceita acréscimo"), owner.begin() as conn:
            conn.execute(text(statement))


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE api_key SET secret_sha256 = sha256('x')",
        "UPDATE api_key SET prefix = 'aaaaaaaa'",
        "DELETE FROM api_key",
        "DELETE FROM account",
        "UPDATE account SET email = 'x@y.org'",
        "INSERT INTO usage_daily (day, key_id) SELECT current_date, key_id FROM api_key",
        "INSERT INTO audit_event (actor, action) VALUES ('x', 'conta_criada') RETURNING 1",
    ],
)
def test_papel_admin_nao_reescreve_segredo_nem_consumo(
    admin: AccessAdmin, admin_engine: Engine, statement: str
) -> None:
    admin.create_account("perm@exemplo.org", "Perm", "piloto")
    admin.issue_key("perm@exemplo.org", "x")
    if statement.startswith("INSERT INTO audit_event"):
        # Acrescentar à auditoria é justamente o que o admin pode.
        with admin_engine.begin() as conn:
            assert conn.execute(text(statement)).scalar_one() == 1
        return
    with pytest.raises(ProgrammingError, match="permission denied"), admin_engine.begin() as conn:
        conn.execute(text(statement))


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO account (email, display_name, plan) VALUES ('z@y.org', 'z', 'piloto')",
        "UPDATE account SET status = 'ativa'",
        "UPDATE account SET plan = 'pesquisa'",
        "UPDATE account SET email = 'x@y.org'",
        "UPDATE api_key SET secret_sha256 = sha256('x')",
        "UPDATE api_key SET prefix = 'aaaaaaaa'",
        "UPDATE api_key SET expires_at = now()",
        "DELETE FROM api_key",
        "UPDATE audit_event SET action = 'termos_aceitos'",
        "SELECT * FROM audit_event",
    ],
)
def test_api_cannot_administer_accounts_or_rewrite_keys(api_engine: Engine, statement: str) -> None:
    with pytest.raises(ProgrammingError, match="permission denied"), api_engine.begin() as conn:
        conn.execute(text(statement))


def test_papel_api_marca_uso_e_soma_consumo(admin: AccessAdmin, api_engine: Engine) -> None:
    admin.create_account("uso@exemplo.org", "Uso", "piloto")
    issued = admin.issue_key("uso@exemplo.org", "x")
    with api_engine.begin() as conn:
        conn.execute(
            text("UPDATE api_key SET last_used_at = now() WHERE key_id = :k"),
            {"k": issued.key_id},
        )
        for _ in range(2):
            conn.execute(
                text(
                    "INSERT INTO usage_daily (day, key_id, requests, rows) "
                    "VALUES (current_date, :k, 1, 10) ON CONFLICT (day, key_id) DO UPDATE "
                    "SET requests = usage_daily.requests + 1, rows = usage_daily.rows + 10"
                ),
                {"k": issued.key_id},
            )
        total = conn.execute(
            text("SELECT requests, rows FROM usage_daily WHERE key_id = :k"),
            {"k": issued.key_id},
        ).one()
    assert tuple(total) == (2, 20)
    (key,) = admin.keys("uso@exemplo.org")
    assert key.last_used_at is not None


def test_personal_account_flow(admin: AccessAdmin, api_engine: Engine) -> None:
    email = "pessoa@exemplo.org"
    sub = uuid4()
    admin.create_account(email, "Pessoa", "piloto")
    with personal_account(api_engine, sub, email.upper()) as account:
        assert account.email == email
        assert account.terms_version is None
        assert account.list_keys() == []
    with personal_account(api_engine, sub, email) as account:
        account.accept_terms("v1", "v1")
    with personal_account(api_engine, sub, "mudou@exemplo.org") as account:
        assert account.email == email
        assert account.terms_version == "v1"
        issued = account.issue_key("Planilha", 30, "v1", 1)
    assert KeyVerifier(api_engine).verify(issued.token) is not None
    day = datetime.now(UTC).date()
    record_usage(api_engine, issued.key_id, day, 2, 20, touch=True)
    record_usage(api_engine, issued.key_id, day, 3, 10, touch=False)
    with personal_account(api_engine, sub, email) as account:
        assert account.usage(day) == {"requests": 2, "rows": 5}
        assert account.usage(day - timedelta(days=1)) == {"requests": 0, "rows": 0}
        (key,) = account.list_keys()
        assert key["state"] == "active"
        assert key["last_used_at"] is not None
        assert key["expires_at"].tzinfo is not None
        assert "secret_sha256" not in key
        assert (
            account.conn.execute(
                text("SELECT bytes FROM usage_daily WHERE key_id = :key"), {"key": issued.key_id}
            ).scalar_one()
            == 30
        )
        account.revoke_key(issued.prefix, None)
    assert KeyVerifier(api_engine).verify(issued.token) is None
    assert admin.keys(email)[0].revoked_reason == "revogada pela pessoa"
    with personal_account(api_engine, sub, email) as account:
        assert account.list_keys()[0]["state"] == "revoked"
        account.issue_key("Nova", 1, "", 1)

    events = admin.audit()[:-1]
    assert [event.action for event in reversed(events)] == [
        "conta_vinculada",
        "termos_aceitos",
        "chave_emitida",
        "chave_revogada",
        "chave_emitida",
    ]
    assert all(event.actor == f"conta:{email}" for event in events)
    assert issued.token not in str(events)


def test_personal_account_refusals(admin: AccessAdmin, api_engine: Engine) -> None:
    email = "pessoa@exemplo.org"
    sub = uuid4()
    with pytest.raises(SelfServiceError) as error, personal_account(api_engine, sub, email):
        pytest.fail("conta inexistente")
    assert error.value.code == "sem_conta"
    admin.create_account(email, "Pessoa", "piloto")
    admin.create_account("outra@exemplo.org", "Outra", "piloto")
    other = admin.issue_key("outra@exemplo.org", "Outra")
    with personal_account(api_engine, sub, email) as account:
        assert account.email == email
    with pytest.raises(SelfServiceError) as error, personal_account(api_engine, uuid4(), email):
        pytest.fail("conta já vinculada")
    assert error.value.code == "conta_vinculada_a_outro"
    with personal_account(api_engine, sub, "outra@exemplo.org") as account:
        assert account.email == email
        with pytest.raises(SelfServiceError) as error:
            account.revoke_key(other.prefix, "teste")
        assert error.value.code == "chave_nao_encontrada"
        with pytest.raises(SelfServiceError) as error:
            account.accept_terms("v0", "v1")
        assert error.value.code == "termos_divergentes"
        with pytest.raises(SelfServiceError) as error:
            account.issue_key("BI", 30, "v1", 1)
        assert error.value.code == "termos_pendentes"
        account.issue_key("BI", 30, "", 1)
        with pytest.raises(SelfServiceError) as error:
            account.issue_key("BI", 30, "", 1)
        assert error.value.code == "limite_de_chaves"
    assert KeyVerifier(api_engine).verify(other.token) is not None
    admin.set_status(email, "suspensa", "teste")
    with pytest.raises(SelfServiceError) as error, personal_account(api_engine, sub, email):
        pytest.fail("conta suspensa")
    assert error.value.code == "conta_suspensa"


def test_personal_account_rollback(admin: AccessAdmin, api_engine: Engine) -> None:
    email = "x" * 115 + "@exemplo.org"
    admin.create_account(email, "Pessoa", "piloto")

    def abort() -> None:
        with personal_account(api_engine, uuid4(), email) as account:
            account.issue_key("teste", 1, "", 1)
            raise RuntimeError("desfazer")

    with pytest.raises(RuntimeError, match="desfazer"):
        abort()
    assert admin.keys(email) == []
    assert [event.action for event in admin.audit()] == ["conta_criada"]
    with personal_account(api_engine, uuid4(), email) as account:
        assert account.email == email
    assert admin.audit()[0].actor == f"conta:{email}"
