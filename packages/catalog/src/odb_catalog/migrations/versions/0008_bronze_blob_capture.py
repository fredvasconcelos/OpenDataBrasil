"""Conteúdos e recibos das capturas em lote da Bronze (ADR-0070, §2.2).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-31
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Registra o conteúdo uma vez e preserva os recibos de cada captura."""
    op.execute(
        """
        CREATE TABLE operations.bronze_blob (
            sha256          char(64) PRIMARY KEY,
            size_bytes      bigint NOT NULL CHECK (size_bytes >= 0),
            stored_as       text NOT NULL DEFAULT 'original'
                CHECK (stored_as IN ('original', 'gzip')),
            stored_sha256   char(64),
            stored_bytes    bigint,
            locator_primary text NOT NULL,
            locator_backup  text,
            locator_archive text,
            verified_at     timestamptz,
            registrado_em   timestamptz NOT NULL DEFAULT now(),
            CHECK (stored_as = 'original'
                   OR (stored_sha256 IS NOT NULL AND stored_bytes IS NOT NULL))
        );
        COMMENT ON TABLE operations.bronze_blob IS
            'ADR-0070 §2.2. Uma cópia física atende vários recibos de captura em lote. '
            'O registro por ingestão continua em operations.bronze_artifact (0003).';

        CREATE TABLE operations.bronze_capture (
            capture_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            source_id     text NOT NULL,
            dataset_id    text NOT NULL,
            capture_key   text NOT NULL,
            lote          text NOT NULL,
            sha256        char(64) NOT NULL REFERENCES operations.bronze_blob (sha256),
            origem        jsonb NOT NULL DEFAULT '{}'::jsonb,
            recibos       jsonb NOT NULL DEFAULT '[]'::jsonb,
            registrado_em timestamptz NOT NULL DEFAULT now(),
            UNIQUE (lote, capture_key)
        );
        CREATE INDEX bronze_capture_sha256_idx ON operations.bronze_capture (sha256);
        COMMENT ON TABLE operations.bronze_capture IS
            'ADR-0070 §2.2. Capturas em lote fora da ingestão de operations.bronze_artifact '
            '(0003). Os recibos nunca são eliminados, mesmo quando compartilham um conteúdo.';
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'odb_pipeline') THEN
                GRANT SELECT, INSERT, UPDATE ON operations.bronze_blob TO odb_pipeline;
                GRANT SELECT, INSERT ON operations.bronze_capture TO odb_pipeline;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    """Remove os registros de lote sem alterar os artefatos da migração 0003."""
    op.execute("DROP TABLE operations.bronze_capture; DROP TABLE operations.bronze_blob;")
