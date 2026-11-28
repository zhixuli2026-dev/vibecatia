"""Immutable, project-owned editions of enterprise component libraries."""

from alembic import op

revision = "0029_component_catalogs"
down_revision = "0028_shell_frequency"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE component_catalog_editions(
          project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          catalog_key TEXT NOT NULL,
          edition INTEGER NOT NULL CHECK(edition > 0),
          command_id UUID NOT NULL,
          document JSONB NOT NULL,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          PRIMARY KEY(project_id,catalog_key,edition),
          UNIQUE(project_id,catalog_key,command_id)
        )
    """)


def downgrade():
    raise RuntimeError("Restore a backup to remove enterprise component library editions")
