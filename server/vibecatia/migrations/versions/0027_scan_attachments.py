"""Allow immutable XYZ scans as design conversation attachments."""

from alembic import op

revision = "0027_scan_attachments"
down_revision = "0026_product_variants"
branch_labels = None
depends_on = None


def formats(values):
    op.drop_constraint("design_attachments_format_check", "design_attachments", type_="check")
    op.create_check_constraint("design_attachments_format_check", "design_attachments", f"format IN ({values})")


def upgrade():
    formats("'step', 'iges', 'dxf', 'xyz'")


def downgrade():
    formats("'step', 'iges', 'dxf'")
