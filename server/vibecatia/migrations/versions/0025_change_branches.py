"""Preserve shared engineering branch edits and merge provenance."""

from alembic import op

revision = "0025_change_branches"
down_revision = "0024_release_groups"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE change_branches (
            id uuid PRIMARY KEY,
            scope_id uuid NOT NULL REFERENCES projects(id),
            name text NOT NULL,
            actor text NOT NULL,
            command_id uuid NOT NULL,
            version integer NOT NULL DEFAULT 0 CHECK (version >= 0),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (scope_id, actor, command_id)
        )
    """)
    op.execute("CREATE INDEX change_branch_scope ON change_branches (scope_id, created_at DESC)")
    op.execute("""
        CREATE TABLE change_branch_parts (
            branch_id uuid NOT NULL REFERENCES change_branches(id),
            project_id uuid NOT NULL,
            base_revision integer NOT NULL,
            PRIMARY KEY (branch_id, project_id),
            FOREIGN KEY (project_id, base_revision) REFERENCES revisions(project_id, revision)
        )
    """)
    op.execute("""
        CREATE TABLE change_branch_edits (
            branch_id uuid NOT NULL,
            project_id uuid NOT NULL,
            version integer NOT NULL CHECK (version > 0),
            command_id uuid NOT NULL,
            actor text NOT NULL,
            document jsonb NOT NULL,
            measurements jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (branch_id, version),
            UNIQUE (branch_id, command_id),
            FOREIGN KEY (branch_id, project_id) REFERENCES change_branch_parts(branch_id, project_id)
        )
    """)
    op.execute("CREATE INDEX change_branch_part_versions ON change_branch_edits (branch_id, project_id, version DESC)")
    op.execute("""
        CREATE TABLE change_branch_merges (
            id uuid PRIMARY KEY,
            scope_id uuid NOT NULL REFERENCES projects(id),
            actor text NOT NULL,
            command_id uuid NOT NULL,
            submission jsonb NOT NULL,
            results jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (scope_id, actor, command_id)
        )
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to remove engineering change branches")
