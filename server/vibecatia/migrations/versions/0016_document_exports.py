"""Queue deliveries for pinned assembly and drawing revisions."""

from alembic import op

revision = "0016_document_exports"
down_revision = "0015_document_history"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("export_jobs_format_check", "export_jobs", type_="check")
    op.create_check_constraint("export_jobs_format_check", "export_jobs", """
        (format IN ('step', 'iges', 'stl', 'glb') AND task_input IS NULL AND revision IS NOT NULL)
        OR (format = 'static' AND task_input IS NOT NULL AND revision IS NOT NULL)
        OR (format IN ('preview', 'document_export') AND task_input IS NOT NULL AND revision IS NULL)
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to remove document export tasks")
