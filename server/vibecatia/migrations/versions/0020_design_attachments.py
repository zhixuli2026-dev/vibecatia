"""Pin conversation uploads to immutable native source part revisions."""

from alembic import op

revision = "0020_design_attachments"
down_revision = "0019_project_parts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE design_attachments (
            id uuid PRIMARY KEY,
            thread_id uuid NOT NULL REFERENCES design_threads(id) ON DELETE CASCADE,
            part_id uuid NOT NULL,
            revision integer NOT NULL,
            asset_id uuid NOT NULL,
            name text NOT NULL,
            format text NOT NULL CHECK (format IN ('step', 'iges', 'dxf')),
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (part_id, revision) REFERENCES revisions(project_id, revision),
            FOREIGN KEY (part_id, asset_id) REFERENCES project_assets(project_id, id)
        )
    """)
    op.execute("CREATE INDEX design_attachments_thread ON design_attachments (thread_id, created_at, id)")


def downgrade():
    raise RuntimeError("Restore an application backup to remove design attachments")
