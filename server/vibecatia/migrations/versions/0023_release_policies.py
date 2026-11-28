"""Pin the project policy that governed each engineering release."""

from alembic import op

revision = "0023_release_policies"
down_revision = "0022_native_migrations"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE project_release_policies (
            project_id uuid PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
            version integer NOT NULL CHECK (version > 0),
            rules jsonb NOT NULL
        )
    """)
    op.execute("ALTER TABLE engineering_releases ADD COLUMN policy jsonb")


def downgrade():
    raise RuntimeError("Restore an application backup to remove engineering release rules")
