"""Persist independently validated job-description extraction attempts."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0003_requirements"
down_revision = "0002_search_index"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "requirement_extractions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("job_description", sa.Text(), nullable=False),
        sa.Column("jd_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("configuration", postgresql.JSONB(), nullable=False),
        sa.Column("model_metadata", postgresql.JSONB(), nullable=False),
        sa.Column("coverage_metadata", postgresql.JSONB(), nullable=False),
        sa.Column("ignored", postgresql.JSONB(), nullable=False),
        sa.Column("warnings", postgresql.JSONB(), nullable=False),
        sa.Column("error_code", sa.String(64)),
        sa.Column("error_message", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('completed', 'completed_with_limitations', 'failed')",
            name="ck_extraction_status",
        ),
        sa.CheckConstraint(
            "(status = 'failed') = (error_code IS NOT NULL)", name="ck_extraction_error"
        ),
    )
    op.create_table(
        "requirements",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "extraction_id",
            sa.Uuid(),
            sa.ForeignKey("requirement_extractions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("category", sa.String(24), nullable=False),
        sa.Column("priority", sa.String(16), nullable=False),
        sa.Column("verifiability", sa.String(32), nullable=False),
        sa.Column("technical_concepts", postgresql.JSONB(), nullable=False),
        sa.Column("sources", postgresql.JSONB(), nullable=False),
        sa.UniqueConstraint("extraction_id", "position", name="uq_requirement_position"),
        sa.CheckConstraint(
            "position >= 1 AND length(text) > 0", name="ck_requirement_text_position"
        ),
        sa.CheckConstraint(
            "category IN ('technical','responsibility','experience','education',"
            "'certification','soft_skill','other')",
            name="ck_requirement_category",
        ),
        sa.CheckConstraint(
            "priority IN ('required','preferred','unspecified')", name="ck_requirement_priority"
        ),
        sa.CheckConstraint(
            "verifiability IN ('potentially_verifiable','not_reliably_verifiable','uncertain')",
            name="ck_requirement_verifiability",
        ),
    )


def downgrade():
    op.drop_table("requirements")
    op.drop_table("requirement_extractions")
