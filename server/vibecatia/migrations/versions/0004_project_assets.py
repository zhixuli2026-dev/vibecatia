"""Persist immutable project-owned CAD source files."""

from alembic import op

revision = "0004_project_assets"
down_revision = "0003_export_jobs"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE project_assets (
            project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            id UUID NOT NULL,
            name TEXT NOT NULL,
            artifact JSONB NOT NULL,
            measurements JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (project_id, id)
        )
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to roll back project source files")
