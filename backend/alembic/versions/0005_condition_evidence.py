"""Persist reviewed condition evidence without changing existing assessment rows."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0005_condition_evidence"
down_revision = "0004_assessments"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "evidence_assessments",
        sa.Column(
            "conditions", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
    )
    op.alter_column("evidence_assessments", "conditions", server_default=None)


def downgrade():
    op.drop_column("evidence_assessments", "conditions")
