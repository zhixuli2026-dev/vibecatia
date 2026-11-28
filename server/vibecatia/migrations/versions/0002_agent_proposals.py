"""Track the original Agent proposal associated with an applied revision."""

from alembic import op

revision = "0002_agent_proposals"
down_revision = "0001_projects"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE agent_proposals (
            id UUID PRIMARY KEY,
            project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            base_revision INTEGER NOT NULL CHECK (base_revision >= 0),
            prompt TEXT NOT NULL,
            selected_feature TEXT,
            plan JSONB NOT NULL,
            document JSONB,
            measurements JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (project_id, id)
        )
    """)
    op.execute("ALTER TABLE revisions ADD COLUMN agent_proposal_id UUID")
    op.execute("""
        ALTER TABLE revisions ADD CONSTRAINT revisions_agent_proposal
        FOREIGN KEY (project_id, agent_proposal_id)
        REFERENCES agent_proposals (project_id, id)
    """)


def downgrade():
    raise RuntimeError("Restore an application backup to roll back Agent provenance")
