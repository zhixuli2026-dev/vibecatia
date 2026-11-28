"""Store engineering release snapshots and reviewer votes."""

from alembic import op

revision = "0021_engineering_releases"
down_revision = "0020_design_attachments"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE engineering_releases (
            id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            requester text NOT NULL, command_id uuid NOT NULL, submission jsonb NOT NULL, delivery jsonb NOT NULL,
            state text NOT NULL DEFAULT 'in_review'
                CHECK (state IN ('in_review', 'approved', 'rejected', 'withdrawn', 'frozen')),
            supersedes uuid REFERENCES engineering_releases(id),
            export_job uuid REFERENCES export_jobs(id),
            frozen_at timestamptz, frozen_by text,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (project_id, requester, command_id)
        )
    """)
    op.execute("CREATE INDEX engineering_release_project ON engineering_releases (project_id, created_at DESC)")
    op.execute("""
        CREATE TABLE engineering_release_reviews (
            release_id uuid NOT NULL REFERENCES engineering_releases(id) ON DELETE CASCADE,
            reviewer text NOT NULL, command_id uuid NOT NULL, decision jsonb NOT NULL,
            decided_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (release_id, reviewer)
        )
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to remove engineering releases")
