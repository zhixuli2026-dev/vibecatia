"""Persist private draft preview jobs before model calculation."""

from alembic import op

revision = "0013_geometry_preview_jobs"
down_revision = "0012_personal_drafts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE export_jobs ALTER COLUMN revision DROP NOT NULL")
    op.drop_constraint("export_jobs_format_check", "export_jobs", type_="check")
    op.create_check_constraint("export_jobs_format_check", "export_jobs", """
        (format IN ('step', 'iges', 'stl', 'glb') AND task_input IS NULL AND revision IS NOT NULL)
        OR (format = 'static' AND task_input IS NOT NULL AND revision IS NOT NULL)
        OR (format = 'preview' AND task_input IS NOT NULL AND revision IS NULL)
    """)
    op.execute("""
        CREATE INDEX export_jobs_previews ON export_jobs (project_id, (task_input->>'actor'), created_at DESC)
        WHERE format = 'preview'
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to remove geometry preview jobs")
