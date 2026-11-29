"""Store assessment runs and per-requirement verified outcomes."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0004_assessments"
down_revision = "0003_requirements"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "evidence_assessment_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "index_id",
            sa.Uuid(),
            sa.ForeignKey("repository_indexes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("retrieval_manifest", postgresql.JSONB(), nullable=False),
        sa.Column("configuration", postgresql.JSONB(), nullable=False),
        sa.Column("model_metadata", postgresql.JSONB(), nullable=False),
        sa.Column("result_hash", sa.String(64), nullable=False),
        sa.CheckConstraint(
            "status IN ('completed','completed_with_limitations','failed')",
            name="ck_assessment_run_status",
        ),
    )
    op.create_index("ix_assessment_run_index", "evidence_assessment_runs", ["index_id"])
    op.create_table(
        "evidence_assessments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "run_id",
            sa.Uuid(),
            sa.ForeignKey("evidence_assessment_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("requirement_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("classification", sa.String(32), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("citations", postgresql.JSONB(), nullable=False),
        sa.Column("limitations", postgresql.JSONB(), nullable=False),
        sa.Column("warnings", postgresql.JSONB(), nullable=False),
        sa.Column("verification", sa.String(24), nullable=False),
        sa.Column("error", postgresql.JSONB(none_as_null=True), nullable=True),
        sa.UniqueConstraint("run_id", "requirement_id", name="uq_assessment_run_requirement"),
        sa.UniqueConstraint("run_id", "position", name="uq_assessment_run_position"),
        sa.CheckConstraint("position >= 1", name="ck_assessment_position"),
        sa.CheckConstraint(
            "status IN ('completed','abstained','failed')", name="ck_assessment_status"
        ),
        sa.CheckConstraint(
            "classification IN ('direct_evidence','indirect_evidence','partial_evidence',"
            "'no_evidence_found','not_verifiable','uncertain')",
            name="ck_assessment_classification",
        ),
        sa.CheckConstraint(
            "verification IN ('deterministic_only','model_reviewed','abstained','failed')",
            name="ck_assessment_verification",
        ),
        sa.CheckConstraint(
            "(status = 'failed' AND classification = 'uncertain' AND error IS NOT NULL) OR "
            "(status = 'abstained' AND classification = 'uncertain' AND error IS NULL) OR "
            "(status = 'completed' AND classification <> 'uncertain' AND error IS NULL)",
            name="ck_assessment_outcome",
        ),
    )


def downgrade():
    op.drop_table("evidence_assessments")
    op.drop_index("ix_assessment_run_index", table_name="evidence_assessment_runs")
    op.drop_table("evidence_assessment_runs")
