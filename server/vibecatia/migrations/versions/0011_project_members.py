"""Give configured identities scoped access to shared projects."""

from alembic import op


revision = "0011_project_members"
down_revision = "0010_document_proposals"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE project_members (
            project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            member TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('editor', 'viewer')),
            PRIMARY KEY (project_id, member)
        )
    """)
    op.execute("CREATE INDEX project_members_identity ON project_members (member, project_id)")


def downgrade():
    raise RuntimeError("Restore an application backup to remove project membership records")
