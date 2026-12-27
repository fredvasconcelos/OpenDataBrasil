"""Cadastro com e-mail verificado no banco de acesso (ADR-0066)."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """A situação, os termos e as datas continuam com os padrões da tabela."""
    op.execute("""
        ALTER TABLE public.audit_event
            DROP CONSTRAINT audit_event_action,
            ADD CONSTRAINT audit_event_action CHECK (action IN (
                'conta_criada', 'conta_suspensa', 'conta_reativada', 'plano_alterado',
                'chave_emitida', 'chave_revogada', 'conta_vinculada', 'termos_aceitos',
                'conta_criada_autosservico'
            ));
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'odb_access_api') THEN
                GRANT INSERT (email, display_name, keycloak_sub, plan)
                    ON public.account TO odb_access_api;
            END IF;
        END
        $$;
    """)


def downgrade() -> None:
    """Impede novos cadastros sem apagar as contas ou os eventos já gravados."""
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'odb_access_api') THEN
                REVOKE INSERT (email, display_name, keycloak_sub, plan)
                    ON public.account FROM odb_access_api;
            END IF;
        END
        $$;
        ALTER TABLE public.audit_event
            DROP CONSTRAINT audit_event_action,
            ADD CONSTRAINT audit_event_action CHECK (action IN (
                'conta_criada', 'conta_suspensa', 'conta_reativada', 'plano_alterado',
                'chave_emitida', 'chave_revogada', 'conta_vinculada', 'termos_aceitos'
            )) NOT VALID;
    """)
