"""Persisted reports, artifact ownership and shared source retention."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0008_reports_lifecycle"
down_revision = "0007_analysis_worker"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "repository_snapshots",
        sa.Column("analysis_managed", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column("repository_snapshots", sa.Column("cache_key", sa.String(64), nullable=True))
    op.add_column(
        "repository_snapshots", sa.Column("cache_fingerprint", sa.String(64), nullable=True)
    )
    op.create_unique_constraint(
        "uq_repository_snapshots_cache_key", "repository_snapshots", ["cache_key"]
    )
    op.add_column(
        "repository_indexes",
        sa.Column("analysis_managed", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column("analyses", sa.Column("retry_of_id", sa.Uuid(), nullable=True))
    op.create_index("ix_analyses_retry_of_id", "analyses", ["retry_of_id"])
    for table in ("requirement_extractions", "evidence_assessment_runs"):
        op.add_column(table, sa.Column("analysis_id", sa.Uuid(), nullable=True))
        op.create_foreign_key(
            f"fk_{table}_analysis", table, "analyses", ["analysis_id"], ["id"], ondelete="CASCADE"
        )
        op.create_index(f"ix_{table}_analysis_id", table, ["analysis_id"])
    op.create_table(
        "analysis_source_refs",
        sa.Column(
            "analysis_id",
            sa.Uuid(),
            sa.ForeignKey("analyses.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "snapshot_id",
            sa.Uuid(),
            sa.ForeignKey("repository_snapshots.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "index_id",
            sa.Uuid(),
            sa.ForeignKey("repository_indexes.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_index("ix_analysis_source_refs_snapshot_id", "analysis_source_refs", ["snapshot_id"])
    op.create_index("ix_analysis_source_refs_index_id", "analysis_source_refs", ["index_id"])
    op.create_table(
        "analysis_reports",
        sa.Column(
            "analysis_id",
            sa.Uuid(),
            sa.ForeignKey("analyses.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("schema_version", sa.String(32), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    # Preserve ownership for worker artifacts created before this migration. Only explicitly
    # checkpointed rows are adopted; pre-existing standalone API data remains independently owned.
    op.execute("""INSERT INTO analysis_source_refs (analysis_id, snapshot_id, index_id)
        SELECT id, (checkpoint->>'snapshot_id')::uuid, (checkpoint->>'index_id')::uuid
        FROM analyses WHERE checkpoint ? 'snapshot_id'""")
    for table, key in (
        ("requirement_extractions", "extraction_id"),
        ("requirement_extractions", "last_failed_extraction_id"),
        ("evidence_assessment_runs", "last_failed_assessment_run_id"),
    ):
        op.execute(
            f"UPDATE {table} a SET analysis_id=j.id FROM analyses j "
            f"WHERE a.id=(j.checkpoint->>'{key}')::uuid"
        )
    op.execute("""UPDATE evidence_assessment_runs a SET analysis_id=j.id
        FROM analyses j,
        LATERAL jsonb_each_text(COALESCE(j.checkpoint->'assessment_runs','{}'::jsonb)) b
        WHERE a.id=b.value::uuid""")


def downgrade():
    op.drop_table("analysis_reports")
    op.drop_table("analysis_source_refs")
    for table in ("evidence_assessment_runs", "requirement_extractions"):
        op.drop_index(f"ix_{table}_analysis_id", table)
        op.drop_constraint(f"fk_{table}_analysis", table, type_="foreignkey")
        op.drop_column(table, "analysis_id")
    op.drop_index("ix_analyses_retry_of_id", "analyses")
    op.drop_column("analyses", "retry_of_id")
    op.drop_column("repository_indexes", "analysis_managed")
    op.drop_constraint("uq_repository_snapshots_cache_key", "repository_snapshots", type_="unique")
    for name in ("cache_fingerprint", "cache_key", "analysis_managed"):
        op.drop_column("repository_snapshots", name)
