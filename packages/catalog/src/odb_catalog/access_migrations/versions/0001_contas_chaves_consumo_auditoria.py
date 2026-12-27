"""Contas, chaves de API, consumo diário e auditoria da API externa (ADR-0066).

Banco ``odb_access``, só na Vitrine. Senhas ficam no Keycloak, nunca aqui. De cada chave
guardamos o prefixo e o SHA-256 do segredo. A chave inteira aparece uma única vez, na
emissão.

Papéis (criados por ``infrastructure/postgres/init/03-access-database.sh``):

- ``odb_access_admin`` (CLI e página de administração): cria contas e chaves, suspende e
  revoga, e lê tudo. Não reescreve o segredo nem o prefixo de uma chave. Não altera nem
  apaga a auditoria.
- ``odb_access_api`` (serviço api-externa): lê contas e chaves, marca o último uso e soma
  o consumo diário. O vínculo com o login do Keycloak e o aceite dos termos ficam para a
  E4c, numa migração própria.

As permissões só são aplicadas se os papéis existirem. Num banco sem eles (testes do
esquema), a migração cria só as tabelas.

Revision ID: 0001
Revises:
Create Date: 2026-12-27
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

ACTIONS = (
    "conta_criada",
    "conta_suspensa",
    "conta_reativada",
    "plano_alterado",
    "chave_emitida",
    "chave_revogada",
)


def upgrade() -> None:
    """Cria account, api_key, usage_daily e audit_event, com as permissões."""
    op.execute(
        r"""
        CREATE TABLE public.account (
            account_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            email             text NOT NULL
                CHECK (email = lower(email) AND length(email) <= 254
                       AND email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
            display_name      text NOT NULL CHECK (length(display_name) BETWEEN 1 AND 120),
            keycloak_sub      uuid UNIQUE,
            plan              text NOT NULL CHECK (plan ~ '^[a-z][a-z0-9_]{0,31}$'),
            status            text NOT NULL DEFAULT 'ativa'
                CHECK (status IN ('ativa', 'suspensa')),
            terms_version     text,
            terms_accepted_at timestamptz,
            created_at        timestamptz NOT NULL DEFAULT now(),
            updated_at        timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT account_terms CHECK ((terms_version IS NULL) = (terms_accepted_at IS NULL)),
            CONSTRAINT account_email_unique UNIQUE (email)
        );
        COMMENT ON TABLE public.account IS
            'Contas da API externa (ADR-0066). Senha e login ficam no Keycloak.';
        COMMENT ON COLUMN public.account.email IS
            'Contato operacional (mudanças de contrato, abuso). Minúsculas.';
        COMMENT ON COLUMN public.account.keycloak_sub IS
            'Identificador (sub) do usuário no Keycloak; preenchido no primeiro login.';
        COMMENT ON COLUMN public.account.plan IS
            'Nome do plano em configs/api_externa/planos.toml (quotas).';

        CREATE TABLE public.api_key (
            key_id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            account_id     uuid NOT NULL REFERENCES public.account (account_id),
            prefix         text NOT NULL UNIQUE CHECK (prefix ~ '^[a-z2-7]{8}$'),
            secret_sha256  bytea NOT NULL CHECK (octet_length(secret_sha256) = 32),
            label          text NOT NULL CHECK (length(label) BETWEEN 1 AND 80),
            created_at     timestamptz NOT NULL DEFAULT now(),
            expires_at     timestamptz NOT NULL,
            revoked_at     timestamptz,
            revoked_reason text CHECK (length(revoked_reason) BETWEEN 1 AND 200),
            last_used_at   timestamptz,
            CONSTRAINT api_key_expiry CHECK (expires_at > created_at),
            CONSTRAINT api_key_revoked CHECK ((revoked_at IS NULL) = (revoked_reason IS NULL))
        );
        CREATE INDEX api_key_account ON public.api_key (account_id);
        COMMENT ON TABLE public.api_key IS
            'Chaves pessoais odb_<prefixo>_<segredo>. Só o SHA-256 do segredo é guardado.';

        CREATE TABLE public.usage_daily (
            day        date   NOT NULL,
            key_id     uuid   NOT NULL REFERENCES public.api_key (key_id),
            requests   bigint NOT NULL DEFAULT 0 CHECK (requests >= 0),
            rows       bigint NOT NULL DEFAULT 0 CHECK (rows >= 0),
            bytes      bigint NOT NULL DEFAULT 0 CHECK (bytes >= 0),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (day, key_id)
        );
        COMMENT ON TABLE public.usage_daily IS
            'Consumo diário por chave (dia em America/Sao_Paulo). Sem IP nem conteúdo.';

        CREATE TABLE public.audit_event (
            event_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            at         timestamptz NOT NULL DEFAULT now(),
            actor      text NOT NULL CHECK (length(actor) BETWEEN 1 AND 120),
            action     text NOT NULL,
            account_id uuid REFERENCES public.account (account_id),
            key_id     uuid REFERENCES public.api_key (key_id),
            detail     jsonb NOT NULL DEFAULT '{}'::jsonb
        );
        CREATE INDEX audit_event_account ON public.audit_event (account_id, at);
        COMMENT ON TABLE public.audit_event IS
            'Trilha das ações de administração (ADR-0066). Só acréscimo.';

        CREATE FUNCTION public.audit_event_append_only() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_event só aceita acréscimo (ADR-0066)';
        END;
        $$;
        CREATE TRIGGER audit_event_append_only
            BEFORE UPDATE OR DELETE ON public.audit_event
            FOR EACH ROW EXECUTE FUNCTION public.audit_event_append_only();
        CREATE TRIGGER audit_event_no_truncate
            BEFORE TRUNCATE ON public.audit_event
            FOR EACH STATEMENT EXECUTE FUNCTION public.audit_event_append_only();
        """
    )
    actions = ", ".join(f"'{a}'" for a in ACTIONS)
    op.execute(
        f"ALTER TABLE public.audit_event ADD CONSTRAINT audit_event_action "
        f"CHECK (action IN ({actions}))"
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'odb_access_admin') THEN
                GRANT SELECT, INSERT ON public.account TO odb_access_admin;
                GRANT UPDATE (display_name, plan, status, updated_at)
                    ON public.account TO odb_access_admin;
                GRANT SELECT, INSERT ON public.api_key TO odb_access_admin;
                GRANT UPDATE (revoked_at, revoked_reason) ON public.api_key TO odb_access_admin;
                GRANT SELECT ON public.usage_daily TO odb_access_admin;
                GRANT SELECT, INSERT ON public.audit_event TO odb_access_admin;
            END IF;
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'odb_access_api') THEN
                GRANT SELECT ON public.account TO odb_access_api;
                GRANT SELECT ON public.api_key TO odb_access_api;
                GRANT UPDATE (last_used_at) ON public.api_key TO odb_access_api;
                GRANT SELECT, INSERT, UPDATE ON public.usage_daily TO odb_access_api;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    """Remove as tabelas (desenvolvimento e testes; na Vitrine, só com backup)."""
    op.execute(
        """
        DROP TABLE public.audit_event;
        DROP FUNCTION public.audit_event_append_only();
        DROP TABLE public.usage_daily;
        DROP TABLE public.api_key;
        DROP TABLE public.account;
        """
    )
