"""Pin product configuration evidence to the generated assembly revision."""

from alembic import op

revision = "0026_product_variants"
down_revision = "0025_change_branches"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE document_revisions ADD COLUMN configuration jsonb")


def downgrade():
    raise RuntimeError("Restore an application backup to remove product configuration revision evidence")
