"""Retain each owner's last continuity report for a saved part revision."""

from alembic import op

revision = "0018_surface_inspections"
down_revision = "0017_design_conversations"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE surface_inspections (
            project_id uuid NOT NULL,
            revision integer NOT NULL,
            actor text NOT NULL,
            selection jsonb NOT NULL,
            report jsonb NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (project_id, revision, actor),
            FOREIGN KEY (project_id, revision) REFERENCES revisions(project_id, revision) ON DELETE CASCADE
        )
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to remove surface inspection reports")
