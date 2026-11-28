"""Queue revision-bound shell frequency studies alongside existing static jobs."""

from alembic import op

revision = "0028_shell_frequency"
down_revision = "0027_scan_attachments"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("export_jobs_format_check", "export_jobs", type_="check")
    op.create_check_constraint("export_jobs_format_check", "export_jobs", """
        (format IN ('step', 'iges', 'stl', 'glb') AND task_input IS NULL AND revision IS NOT NULL)
        OR (format IN ('static', 'shell_frequency') AND task_input IS NOT NULL AND revision IS NOT NULL)
        OR (format IN ('preview', 'document_export') AND task_input IS NOT NULL AND revision IS NULL)
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to remove shell frequency tasks")
