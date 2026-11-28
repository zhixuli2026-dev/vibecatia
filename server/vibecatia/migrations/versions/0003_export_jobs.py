"""Persist revision export tasks outside the queue."""

from alembic import op

revision = "0003_export_jobs"
down_revision = "0002_agent_proposals"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE export_jobs (
            id UUID PRIMARY KEY,
            project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            revision INTEGER NOT NULL,
            command_id UUID NOT NULL,
            format TEXT NOT NULL CHECK (format IN ('step', 'stl', 'glb')),
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
            attempt_id UUID,
            lease_until TIMESTAMPTZ,
            artifact JSONB,
            error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            FOREIGN KEY (project_id, revision) REFERENCES revisions (project_id, revision),
            UNIQUE (project_id, command_id)
        )
    """)
    op.execute("CREATE INDEX export_jobs_pending ON export_jobs (status, created_at)")


def downgrade():
    raise RuntimeError("Restore an application backup to roll back persisted export jobs")
