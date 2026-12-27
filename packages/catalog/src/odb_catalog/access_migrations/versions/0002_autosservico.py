"""Autosserviço de chaves da API externa (ADR-0066)."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Autoriza vínculo, aceite e gestão de chaves, mantendo a auditoria só de acréscimo."""
    # O e-mail da conta pode ter 254 caracteres, além do prefixo "conta:".
    op.execute("""
        ALTER TABLE public.audit_event
            DROP CONSTRAINT audit_event_action,
            ADD CONSTRAINT audit_event_action CHECK (action IN (
                'conta_criada', 'conta_suspensa', 'conta_reativada', 'plano_alterado',
                'chave_emitida', 'chave_revogada', 'conta_vinculada', 'termos_aceitos'
            )),
            DROP CONSTRAINT audit_event_actor_check,
            ADD CONSTRAINT audit_event_actor_check CHECK (
                length(actor) BETWEEN 1 AND 120 OR
                (left(actor, 6) = 'conta:' AND length(actor) <= 260)
            );
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'odb_access_api') THEN
                GRANT UPDATE (keycloak_sub, terms_version, terms_accepted_at, updated_at)
                    ON public.account TO odb_access_api;
                GRANT INSERT, UPDATE (revoked_at, revoked_reason)
                    ON public.api_key TO odb_access_api;
                GRANT INSERT ON public.audit_event TO odb_access_api;
            END IF;
        END
        $$;
    """)


def downgrade() -> None:
    """Restaura as regras da 0001 sem apagar eventos históricos do autosserviço."""
    # NOT VALID preserva os eventos já gravados e restringe todos os novos.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'odb_access_api') THEN
                REVOKE UPDATE (keycloak_sub, terms_version, terms_accepted_at, updated_at)
                    ON public.account FROM odb_access_api;
                REVOKE INSERT, UPDATE (revoked_at, revoked_reason)
                    ON public.api_key FROM odb_access_api;
                REVOKE INSERT ON public.audit_event FROM odb_access_api;
            END IF;
        END
        $$;
        ALTER TABLE public.audit_event
            DROP CONSTRAINT audit_event_action,
            ADD CONSTRAINT audit_event_action CHECK (action IN (
                'conta_criada', 'conta_suspensa', 'conta_reativada', 'plano_alterado',
                'chave_emitida', 'chave_revogada'
            )) NOT VALID,
            DROP CONSTRAINT audit_event_actor_check,
            ADD CONSTRAINT audit_event_actor_check CHECK (length(actor) BETWEEN 1 AND 120)
                NOT VALID;
    """)
