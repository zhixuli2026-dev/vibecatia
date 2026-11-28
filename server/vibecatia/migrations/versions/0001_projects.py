"""Store projects with immutable CAD revision snapshots."""

from alembic import op

revision = "0001_projects"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE projects (
            id UUID PRIMARY KEY,
            owner TEXT NOT NULL,
            name TEXT NOT NULL,
            current_revision INTEGER NOT NULL DEFAULT 0 CHECK (current_revision >= 0),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX projects_owner_created ON projects (owner, created_at, id)")
    op.execute("""
        CREATE TABLE revisions (
            project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            revision INTEGER NOT NULL CHECK (revision > 0),
            base_revision INTEGER NOT NULL CHECK (base_revision >= 0 AND base_revision < revision),
            command_id UUID NOT NULL,
            document JSONB NOT NULL,
            measurements JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (project_id, revision),
            UNIQUE (project_id, command_id)
        )
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to roll back this initial migration")
