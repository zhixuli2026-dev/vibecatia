"""Retain Agent proposals and their committed document revisions."""

from alembic import op

revision = "0010_document_proposals"
down_revision = "0009_revision_navigation"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE document_proposals (
            id UUID PRIMARY KEY,
            document_id UUID NOT NULL REFERENCES project_documents(id) ON DELETE CASCADE,
            base_revision INTEGER NOT NULL CHECK (base_revision >= 0),
            prompt TEXT NOT NULL,
            selected_instance TEXT,
            plan JSONB NOT NULL,
            document JSONB,
            measurements JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX document_proposal_history ON document_proposals (document_id, created_at DESC)")
    op.execute("ALTER TABLE document_revisions ADD COLUMN document_proposal_id UUID REFERENCES document_proposals(id)")


def downgrade():
    raise RuntimeError("Restore an application backup to roll back persisted document proposals")
