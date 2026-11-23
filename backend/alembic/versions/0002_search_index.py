"""Store versioned repository indexes, file outcomes, and searchable source chunks."""

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0002_search_index"
down_revision = "0001_ingestion"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "repository_indexes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "source_snapshot_id",
            sa.Uuid(),
            sa.ForeignKey("repository_snapshots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_fingerprint", sa.String(64), nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("reuse_key", sa.String(64), unique=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("embedding_model", sa.String(200), nullable=False),
        sa.Column("embedding_revision", sa.String(40), nullable=False),
        sa.Column("embedding_dimensions", sa.Integer(), nullable=False),
        sa.Column("indexing_config", postgresql.JSONB(), nullable=False),
        sa.Column("coverage_metadata", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('completed', 'completed_with_limitations', 'failed')",
            name="ck_index_status",
        ),
        sa.CheckConstraint("embedding_dimensions = 384", name="ck_index_dimensions"),
    )
    op.create_index(
        "ix_index_source_config", "repository_indexes", ["source_fingerprint", "config_hash"]
    )
    op.create_table(
        "index_files",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "index_id",
            sa.Uuid(),
            sa.ForeignKey("repository_indexes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "file_id",
            sa.Uuid(),
            sa.ForeignKey("repository_files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(64)),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.UniqueConstraint("index_id", "file_id", name="uq_index_file"),
        sa.CheckConstraint(
            "(status = 'indexed' AND chunk_count > 0 AND reason IS NULL) OR "
            "(status = 'empty' AND chunk_count = 0 AND reason IS NULL) OR "
            "(status IN ('failed', 'unprocessed') AND chunk_count = 0 AND reason IS NOT NULL)",
            name="ck_index_file_outcome",
        ),
    )
    op.create_table(
        "code_chunks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "index_file_id",
            sa.Uuid(),
            sa.ForeignKey("index_files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(384), nullable=False),
        sa.Column("lexical_text", sa.Text(), nullable=False),
        sa.Column(
            "lexical_vector",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('simple'::regconfig, lexical_text)", persisted=True),
            nullable=False,
        ),
        sa.UniqueConstraint("index_file_id", "ordinal", name="uq_chunk_ordinal"),
        sa.CheckConstraint("start_line >= 1 AND end_line >= start_line", name="ck_chunk_lines"),
        sa.CheckConstraint("token_count > 0 AND token_count <= 256", name="ck_chunk_tokens"),
        sa.CheckConstraint("length(content) > 0", name="ck_chunk_content"),
    )
    op.create_index("ix_chunk_lexical", "code_chunks", ["lexical_vector"], postgresql_using="gin")


def downgrade():
    op.drop_index("ix_chunk_lexical", table_name="code_chunks")
    op.drop_table("code_chunks")
    op.drop_table("index_files")
    op.drop_index("ix_index_source_config", table_name="repository_indexes")
    op.drop_table("repository_indexes")
