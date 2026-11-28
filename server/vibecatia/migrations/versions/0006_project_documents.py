"""Allow independently versioned engineering document types in a project."""

from alembic import op

revision = "0006_project_documents"
down_revision = "0005_assemblies"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE assemblies RENAME TO project_documents")
    op.execute("ALTER INDEX assemblies_by_project RENAME TO project_documents_by_project")
    op.execute("ALTER TABLE project_documents ADD COLUMN kind TEXT NOT NULL DEFAULT 'assembly'")
    op.execute("ALTER TABLE project_documents ADD CHECK (kind IN ('assembly', 'drawing'))")
    op.execute("ALTER TABLE assembly_revisions RENAME TO document_revisions")
    op.execute("ALTER TABLE document_revisions RENAME COLUMN assembly_id TO document_id")


def downgrade():
    raise RuntimeError("Restore an application backup to roll back project document types")
