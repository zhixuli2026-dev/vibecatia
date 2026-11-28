"""Record undo and redo ancestry for assembly and drawing revisions."""

from alembic import op

revision = "0015_document_history"
down_revision = "0014_project_templates"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE document_revisions
            ADD COLUMN undo_revision INTEGER,
            ADD COLUMN redo_revision INTEGER,
            ADD COLUMN navigation_action TEXT CHECK (navigation_action IN ('undo', 'redo')),
            ADD FOREIGN KEY (document_id, undo_revision) REFERENCES document_revisions (document_id, revision),
            ADD FOREIGN KEY (document_id, redo_revision) REFERENCES document_revisions (document_id, revision)
    """)
    op.execute("UPDATE document_revisions SET undo_revision = base_revision WHERE base_revision > 0")


def downgrade():
    raise RuntimeError("Restore an application backup to remove document history metadata")
