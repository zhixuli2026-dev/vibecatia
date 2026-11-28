"""Keep a source audit with the restored project."""

from alembic import op

revision = "0022_native_migrations"
down_revision = "0021_engineering_releases"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE project_native_migrations (
            project_id uuid PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
            report jsonb NOT NULL
        )
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to remove migration audit records")
