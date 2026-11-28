"""Create independent immutable assembly revisions inside an owned project."""

from alembic import op

revision = "0005_assemblies"
down_revision = "0004_project_assets"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE assemblies (
            id UUID PRIMARY KEY,
            project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            current_revision INTEGER NOT NULL DEFAULT 0 CHECK (current_revision >= 0),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX assemblies_by_project ON assemblies (project_id, created_at)")
    op.execute("""
        CREATE TABLE assembly_revisions (
            assembly_id UUID NOT NULL REFERENCES assemblies (id) ON DELETE CASCADE,
            revision INTEGER NOT NULL CHECK (revision >= 1),
            base_revision INTEGER NOT NULL CHECK (base_revision >= 0),
            command_id UUID NOT NULL,
            document JSONB NOT NULL,
            measurements JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (assembly_id, revision),
            UNIQUE (assembly_id, command_id)
        )
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to roll back assembly revisions")
