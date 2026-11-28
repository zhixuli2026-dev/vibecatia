"""Register reusable project snapshots in the accessible project catalogue."""

from alembic import op

revision = "0014_project_templates"
down_revision = "0013_geometry_preview_jobs"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE projects ADD COLUMN is_template BOOLEAN NOT NULL DEFAULT FALSE")


def downgrade():
    raise RuntimeError("Restore an application backup to remove project template settings")
