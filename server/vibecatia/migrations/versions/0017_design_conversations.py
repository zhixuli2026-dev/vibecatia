"""Durable project-scoped design conversations."""

from alembic import op

revision = "0017_design_conversations"
down_revision = "0016_document_exports"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE design_threads (
            id uuid PRIMARY KEY,
            owner text NOT NULL,
            project_id uuid REFERENCES projects(id),
            title text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX design_threads_owner_updated ON design_threads (owner, updated_at DESC)")
    op.execute("""
        CREATE TABLE design_turns (
            id uuid PRIMARY KEY,
            sequence bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
            thread_id uuid NOT NULL REFERENCES design_threads(id) ON DELETE CASCADE,
            prompt text NOT NULL,
            context jsonb NOT NULL,
            state text NOT NULL DEFAULT 'queued'
                CHECK (state IN ('queued', 'running', 'ready', 'failed', 'cancelled', 'superseded')),
            result jsonb,
            lease uuid,
            lease_until timestamptz,
            attempts int NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX design_turns_thread_sequence ON design_turns (thread_id, sequence)")
    op.execute("""
        CREATE INDEX design_turns_pending ON design_turns (sequence)
        WHERE state IN ('queued', 'running')
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to remove design conversations")
