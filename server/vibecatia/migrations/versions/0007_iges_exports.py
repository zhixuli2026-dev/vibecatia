"""Allow IGES revision exports."""

from alembic import op

revision = "0007_iges_exports"
down_revision = "0006_project_documents"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("export_jobs_format_check", "export_jobs", type_="check")
    op.create_check_constraint("export_jobs_format_check", "export_jobs", "format IN ('step', 'iges', 'stl', 'glb')")


def downgrade():
    raise RuntimeError("Restore an application backup to roll back persisted IGES exports")
