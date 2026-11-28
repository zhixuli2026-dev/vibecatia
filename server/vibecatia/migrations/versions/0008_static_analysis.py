"""Store immutable inputs for static solves in the durable task queue."""

from alembic import op

revision = "0008_static_analysis"
down_revision = "0007_iges_exports"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE export_jobs ADD COLUMN task_input JSONB")
    op.drop_constraint("export_jobs_format_check", "export_jobs", type_="check")
    op.create_check_constraint("export_jobs_format_check", "export_jobs", """
        (format IN ('step', 'iges', 'stl', 'glb') AND task_input IS NULL)
        OR (format = 'static' AND task_input IS NOT NULL)
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to roll back persisted analysis tasks")
