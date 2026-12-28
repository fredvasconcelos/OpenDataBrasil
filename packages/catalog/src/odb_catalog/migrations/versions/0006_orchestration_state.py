"""Estado do orquestrador da inserção (ADR-0061, item 5).

Execução, etapas, checagens e erros de ``odb orquestrar`` ficam aqui. A pasta de cada
execução continua com o espelho em arquivo (``estado.json`` e ``erros.jsonl``), que é a
leitura humana e a fonte de restauração. Os valores de estado são os do orquestrador,
em português, e entram como restrições.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-20
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Cria operations.orchestration_run, _step, _check e _error."""
    op.execute(
        """
        CREATE TABLE operations.orchestration_run (
            run_id        text PRIMARY KEY CHECK (run_id ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$'),
            profile       text NOT NULL CHECK (profile ~ '^[a-z][a-z0-9_]{0,62}$'),
            status        text NOT NULL
                CHECK (status IN ('executando', 'concluida', 'interrompida')),
            stopped_at    text,
            folder        text NOT NULL,
            parameters    jsonb NOT NULL DEFAULT '{}'::jsonb,
            started_at    timestamptz NOT NULL,
            finished_at   timestamptz,
            synced_at     timestamptz NOT NULL DEFAULT now(),
            CHECK ((status = 'executando') = (finished_at IS NULL)),
            CHECK (status <> 'interrompida' OR stopped_at IS NOT NULL)
        );
        CREATE INDEX orchestration_run_profile_idx
            ON operations.orchestration_run (profile, started_at DESC);

        CREATE TABLE operations.orchestration_step (
            run_id        text NOT NULL REFERENCES operations.orchestration_run (run_id)
                ON DELETE CASCADE,
            step_id       text NOT NULL CHECK (step_id ~ '^[a-z][a-z0-9_]{0,62}$'),
            position      integer NOT NULL CHECK (position >= 0),
            status        text NOT NULL CHECK (status IN (
                'pendente', 'executando', 'concluida', 'pulada_mesmas_entradas',
                'falhou', 'retida_decisao')),
            description   text,
            fingerprint   char(64),
            uses_network  boolean NOT NULL DEFAULT false,
            attempts      integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            resources     jsonb NOT NULL DEFAULT '{}'::jsonb,
            outputs       jsonb NOT NULL DEFAULT '{}'::jsonb,
            error         text,
            started_at    timestamptz,
            finished_at   timestamptz,
            PRIMARY KEY (run_id, step_id),
            CHECK (status <> 'falhou' OR error IS NOT NULL)
        );

        -- Uma reexecução da etapa substitui as checagens dela (como no estado.json).
        CREATE TABLE operations.orchestration_check (
            run_id         text NOT NULL REFERENCES operations.orchestration_run (run_id)
                ON DELETE CASCADE,
            position       integer NOT NULL CHECK (position >= 0),
            step_id        text,
            check_id       text NOT NULL,
            severity       text NOT NULL CHECK (severity IN ('bloqueia', 'aviso', 'info')),
            result         text NOT NULL CHECK (result IN ('pass', 'warn', 'fail')),
            expected       jsonb,
            observed       jsonb,
            message        text NOT NULL,
            evidence       text,
            known_warning  text,
            PRIMARY KEY (run_id, position)
        );
        CREATE INDEX orchestration_check_result_idx
            ON operations.orchestration_check (result, check_id);

        -- Só acréscimo, como erros.jsonl: seq é a linha do arquivo (1, 2, ...).
        CREATE TABLE operations.orchestration_error (
            run_id        text NOT NULL REFERENCES operations.orchestration_run (run_id)
                ON DELETE CASCADE,
            seq           integer NOT NULL CHECK (seq > 0),
            step_id       text NOT NULL,
            error_class   text NOT NULL CHECK (error_class IN (
                'fonte', 'infraestrutura', 'dado', 'contrato', 'decisao')),
            action        text NOT NULL CHECK (action IN ('retomar', 'decidir', 'investigar')),
            message       text NOT NULL,
            table_id      text,
            check_id      text,
            evidence      text,
            occurred_at   timestamptz NOT NULL,
            PRIMARY KEY (run_id, seq)
        );
        CREATE INDEX orchestration_error_class_idx
            ON operations.orchestration_error (error_class, occurred_at DESC);
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'odb_pipeline') THEN
                GRANT SELECT, INSERT, UPDATE ON operations.orchestration_run TO odb_pipeline;
                GRANT SELECT, INSERT, UPDATE ON operations.orchestration_step TO odb_pipeline;
                GRANT SELECT, INSERT, DELETE ON operations.orchestration_check TO odb_pipeline;
                GRANT SELECT, INSERT ON operations.orchestration_error TO odb_pipeline;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    """Remove as tabelas desta revisão."""
    op.execute(
        "DROP TABLE operations.orchestration_error; DROP TABLE operations.orchestration_check; "
        "DROP TABLE operations.orchestration_step; DROP TABLE operations.orchestration_run;"
    )
