"""Persist recoverable unsaved work for each editor and CAD document."""

from alembic import op


revision = "0012_personal_drafts"
down_revision = "0011_project_members"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE personal_drafts (
            project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            document_id UUID NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('part', 'assembly', 'drawing')),
            actor TEXT NOT NULL,
            draft_version UUID NOT NULL,
            base_revision INTEGER NOT NULL CHECK (base_revision >= 0),
            document JSONB NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (project_id, document_id, kind, actor)
        )
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to remove personal draft records")
