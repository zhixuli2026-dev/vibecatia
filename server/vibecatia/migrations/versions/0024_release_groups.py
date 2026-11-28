"""Coordinate approval and freezing across project release baselines."""

from alembic import op

revision = "0024_release_groups"
down_revision = "0023_release_policies"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE engineering_release_groups (
            id uuid PRIMARY KEY,
            requester text NOT NULL,
            command_id uuid NOT NULL,
            submission jsonb NOT NULL,
            state text NOT NULL DEFAULT 'in_review' CHECK (state IN ('in_review', 'withdrawn', 'frozen')),
            created_at timestamptz NOT NULL DEFAULT now(),
            frozen_at timestamptz,
            frozen_by text,
            UNIQUE (requester, command_id)
        )
    """)
    op.execute("ALTER TABLE engineering_releases ADD COLUMN group_id uuid REFERENCES engineering_release_groups(id)")
    op.execute("CREATE UNIQUE INDEX engineering_release_group_project ON engineering_releases (group_id, project_id)")


def downgrade():
    raise RuntimeError("Restore an application backup to remove coordinated engineering releases")
