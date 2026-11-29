"""Leased worker ownership and atomic stage checkpoints."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0007_analysis_worker"
down_revision = "0006_analysis_jobs"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "analyses", sa.Column("attempts", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "analyses",
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.add_column("analyses", sa.Column("lease_token", sa.Uuid(), nullable=True))
    op.add_column(
        "analyses", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "analyses", sa.Column("checkpoint", postgresql.JSONB(), nullable=False, server_default="{}")
    )
    op.create_check_constraint("ck_analysis_attempts", "analyses", "attempts >= 0")
    op.create_check_constraint(
        "ck_analysis_lease_pair", "analyses", "(lease_token IS NULL) = (lease_expires_at IS NULL)"
    )
    op.create_check_constraint(
        "ck_analysis_inactive_lease",
        "analyses",
        "status NOT IN ('queued','completed','completed_with_limitations','failed') "
        "OR lease_token IS NULL",
    )
    op.create_index("ix_analyses_next_attempt", "analyses", ["status", "next_attempt_at"])
    op.create_index("ix_analyses_lease_expires", "analyses", ["lease_expires_at"])


def downgrade():
    op.drop_index("ix_analyses_lease_expires", "analyses")
    op.drop_index("ix_analyses_next_attempt", "analyses")
    for name in ("ck_analysis_inactive_lease", "ck_analysis_lease_pair", "ck_analysis_attempts"):
        op.drop_constraint(name, "analyses", type_="check")
    for name in ("checkpoint", "lease_expires_at", "lease_token", "next_attempt_at", "attempts"):
        op.drop_column("analyses", name)
