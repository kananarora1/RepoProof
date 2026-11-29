"""Persist asynchronous analysis submissions."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0006_analysis_jobs"
down_revision = "0005_condition_evidence"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "analyses",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("repository_url", sa.Text(), nullable=False),
        sa.Column("job_description", sa.Text(), nullable=False),
        sa.Column("jd_hash", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("idempotency_key_hash", sa.String(64), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("execution_configuration", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", postgresql.JSONB(none_as_null=True), nullable=True),
        sa.UniqueConstraint("idempotency_key_hash", name="uq_analysis_idempotency_key"),
        sa.CheckConstraint(
            "status IN ('queued','fetching_repository','indexing_content',"
            "'extracting_requirements','retrieving_evidence','verifying_claims',"
            "'completed','completed_with_limitations','failed')",
            name="ck_analysis_status",
        ),
        sa.CheckConstraint(
            "(status IN ('completed','completed_with_limitations','failed')) "
            "= (completed_at IS NOT NULL)",
            name="ck_analysis_terminal_timestamp",
        ),
    )
    op.create_index("ix_analyses_created_at", "analyses", ["created_at"])
    op.create_index("ix_analyses_status_created_at", "analyses", ["status", "created_at"])


def downgrade():
    op.drop_table("analyses")
