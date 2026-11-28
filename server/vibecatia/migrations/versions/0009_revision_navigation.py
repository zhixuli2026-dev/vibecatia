"""Keep the undo and redo links on immutable part revisions."""

from alembic import op

revision = "0009_revision_navigation"
down_revision = "0008_static_analysis"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE revisions
            ADD COLUMN undo_revision INTEGER CHECK (undo_revision > 0 AND undo_revision < revision),
            ADD COLUMN redo_revision INTEGER CHECK (redo_revision > 0 AND redo_revision < revision),
            ADD COLUMN navigation_action TEXT CHECK (navigation_action IN ('undo', 'redo'))
    """)
    op.execute("UPDATE revisions SET undo_revision = NULLIF(base_revision, 0)")
    op.execute("""
        ALTER TABLE revisions
            ADD FOREIGN KEY (project_id, undo_revision) REFERENCES revisions (project_id, revision),
            ADD FOREIGN KEY (project_id, redo_revision) REFERENCES revisions (project_id, revision)
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to roll back revision navigation")
