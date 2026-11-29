"""Keep private unsent design messages with their task."""
from alembic import op

revision = "0030_conversation_drafts"
down_revision = "0029_component_catalogs"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE design_threads ADD COLUMN composer_version UUID, ADD COLUMN composer_content JSONB")


def downgrade():
    raise RuntimeError("Restore a backup to remove private conversation drafts")
