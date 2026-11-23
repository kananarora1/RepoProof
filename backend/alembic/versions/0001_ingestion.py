"""Create Phase 1 repository snapshot storage and enable pgvector for Phase 2."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0001_ingestion"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "repositories",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("github_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("owner", sa.String(39), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("canonical_url", sa.String(300), nullable=False, unique=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("owner", "name", name="uq_repository_owner_name"),
    )
    op.create_table(
        "repository_snapshots",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "repository_id",
            sa.Uuid(),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("commit_sha", sa.String(40), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("policy_hash", sa.String(64), nullable=False),
        sa.Column("ingestion_config", postgresql.JSONB(), nullable=False),
        sa.Column("coverage_metadata", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("length(commit_sha) = 40", name="ck_snapshot_commit_sha"),
        sa.CheckConstraint(
            "status IN ('completed', 'completed_with_limitations', 'failed')",
            name="ck_snapshot_status",
        ),
    )
    op.create_index(
        "ix_snapshot_repository_commit_policy",
        "repository_snapshots",
        ["repository_id", "commit_sha", "policy_hash"],
    )
    op.create_table(
        "repository_files",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "snapshot_id",
            sa.Uuid(),
            sa.ForeignKey("repository_snapshots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("path_hash", sa.String(64), nullable=False),
        sa.Column("blob_sha", sa.String(40), nullable=False),
        sa.Column("size_bytes", sa.BigInteger()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(64)),
        sa.Column("content_hash", sa.String(64)),
        sa.Column("line_count", sa.Integer()),
        sa.Column("content_text", sa.Text()),
        sa.UniqueConstraint("snapshot_id", "path_hash", name="uq_file_snapshot_path_hash"),
        sa.CheckConstraint("size_bytes IS NULL OR size_bytes >= 0", name="ck_file_size"),
        sa.CheckConstraint(
            "status IN ('accepted', 'skipped', 'failed', 'unprocessed')", name="ck_file_status"
        ),
        sa.CheckConstraint(
            "(status = 'accepted' AND content_text IS NOT NULL AND content_hash IS NOT NULL "
            "AND line_count IS NOT NULL AND line_count >= 0 AND reason IS NULL) OR "
            "(status <> 'accepted' AND content_text IS NULL AND content_hash IS NULL "
            "AND line_count IS NULL AND reason IS NOT NULL)",
            name="ck_file_content_status",
        ),
    )


def downgrade():
    op.drop_table("repository_files")
    op.drop_index("ix_snapshot_repository_commit_policy", table_name="repository_snapshots")
    op.drop_table("repository_snapshots")
    op.drop_table("repositories")
    # Extensions may be shared; leave vector installed when removing our tables.
