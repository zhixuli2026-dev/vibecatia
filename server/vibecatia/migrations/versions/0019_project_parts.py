"""Group independent native part revisions under their owning design project."""

from alembic import op

revision = "0019_project_parts"
down_revision = "0018_surface_inspections"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE projects ADD COLUMN parent_project_id uuid REFERENCES projects(id)")
    op.execute("ALTER TABLE projects ADD CHECK (parent_project_id IS NULL OR parent_project_id <> id)")
    op.execute("CREATE INDEX projects_parent ON projects (parent_project_id, created_at, id) WHERE parent_project_id IS NOT NULL")


def downgrade():
    raise RuntimeError("Restore an application backup to remove the project part hierarchy")
