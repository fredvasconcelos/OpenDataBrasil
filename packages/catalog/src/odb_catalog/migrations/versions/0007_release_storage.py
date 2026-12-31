"""Papéis e disponibilidade física dos releases (ADR-0069).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-31
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Separa a retenção dos arquivos do estado de publicação."""
    op.execute(
        """
        CREATE TABLE publication.release_storage (
            release_id         uuid PRIMARY KEY REFERENCES publication.release (release_id),
            disponibilidade    text NOT NULL DEFAULT 'disponivel'
                CHECK (disponibilidade IN ('disponivel', 'arquivado', 'retirado')),
            motivo             text NOT NULL,
            decidido_por       text NOT NULL,
            decidido_em        timestamptz NOT NULL DEFAULT now(),
            arquivos_removidos jsonb NOT NULL DEFAULT '{}'::jsonb
        );

        CREATE TABLE publication.release_role (
            release_id   uuid NOT NULL REFERENCES publication.release (release_id),
            papel        text NOT NULL CHECK (papel IN (
                'vitrine', 'desenvolvimento', 'insercao', 'retorno',
                'contas_vigente', 'protegido')),
            motivo       text NOT NULL,
            decidido_por text NOT NULL,
            decidido_em  timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (release_id, papel)
        );
        CREATE UNIQUE INDEX release_role_papel_unico
            ON publication.release_role (papel)
            WHERE papel IN ('vitrine', 'desenvolvimento', 'insercao');

        CREATE FUNCTION publication.conferir_retencao() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            -- As duas escritas disputam a mesma linha mesmo sem decisão anterior.
            -- Gerar uma versão sem mudar os valores também impede que duas transações
            -- em REPEATABLE READ validem a partir de fotografias incompatíveis.
            UPDATE publication.release SET code_version = code_version
            WHERE release_id = NEW.release_id;

            IF TG_TABLE_NAME = 'release_role' THEN
                IF EXISTS (SELECT FROM publication.release_storage
                           WHERE release_id = NEW.release_id AND disponibilidade = 'retirado') THEN
                    RAISE EXCEPTION 'O release % foi retirado do disco e não pode receber papel.',
                        NEW.release_id USING ERRCODE = '23514';
                END IF;
            ELSIF EXISTS (SELECT FROM publication.release_role
                          WHERE release_id = NEW.release_id) THEN
                RAISE EXCEPTION 'O release % ainda tem papel e não pode ser retirado do disco.',
                    NEW.release_id USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END
        $$;

        CREATE TRIGGER conferir_papel
            AFTER INSERT OR UPDATE OF release_id ON publication.release_role
            FOR EACH ROW EXECUTE FUNCTION publication.conferir_retencao();
        CREATE TRIGGER conferir_retirada
            AFTER INSERT OR UPDATE OF release_id, disponibilidade ON publication.release_storage
            FOR EACH ROW WHEN (NEW.disponibilidade = 'retirado')
            EXECUTE FUNCTION publication.conferir_retencao();
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'odb_pipeline') THEN
                GRANT SELECT, INSERT, UPDATE ON publication.release_storage TO odb_pipeline;
                GRANT SELECT, INSERT, DELETE ON publication.release_role TO odb_pipeline;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'odb_reader') THEN
                GRANT SELECT ON publication.release_storage, publication.release_role TO odb_reader;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    """Remove os papéis sem alterar os releases e seus eventos."""
    op.execute(
        """
        DROP TABLE publication.release_role;
        DROP TABLE publication.release_storage;
        DROP FUNCTION publication.conferir_retencao();
        """
    )
