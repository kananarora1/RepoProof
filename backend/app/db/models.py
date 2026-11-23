from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Repository(Base):
    __tablename__ = "repositories"
    __table_args__ = (UniqueConstraint("owner", "name", name="uq_repository_owner_name"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    github_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    owner: Mapped[str] = mapped_column(String(39))
    name: Mapped[str] = mapped_column(String(100))
    canonical_url: Mapped[str] = mapped_column(String(300), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RepositorySnapshot(Base):
    __tablename__ = "repository_snapshots"
    __table_args__ = (
        CheckConstraint(
            "status IN ('completed', 'completed_with_limitations', 'failed')",
            name="ck_snapshot_status",
        ),
        CheckConstraint("length(commit_sha) = 40", name="ck_snapshot_commit_sha"),
        Index("ix_snapshot_repository_commit_policy", "repository_id", "commit_sha", "policy_hash"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    repository_id: Mapped[UUID] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    commit_sha: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(32))
    policy_hash: Mapped[str] = mapped_column(String(64))
    ingestion_config: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    coverage_metadata: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RepositoryFile(Base):
    __tablename__ = "repository_files"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "path_hash", name="uq_file_snapshot_path_hash"),
        CheckConstraint("size_bytes IS NULL OR size_bytes >= 0", name="ck_file_size"),
        CheckConstraint(
            "status IN ('accepted', 'skipped', 'failed', 'unprocessed')", name="ck_file_status"
        ),
        CheckConstraint(
            "(status = 'accepted' AND content_text IS NOT NULL AND content_hash IS NOT NULL "
            "AND line_count IS NOT NULL AND line_count >= 0 AND reason IS NULL) OR "
            "(status <> 'accepted' AND content_text IS NULL AND content_hash IS NULL "
            "AND line_count IS NULL AND reason IS NOT NULL)",
            name="ck_file_content_status",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    snapshot_id: Mapped[UUID] = mapped_column(
        ForeignKey("repository_snapshots.id", ondelete="CASCADE")
    )
    path: Mapped[str] = mapped_column(Text)
    # A bounded key avoids PostgreSQL's B-tree entry-size limit for long paths.
    path_hash: Mapped[str] = mapped_column(String(64))
    blob_sha: Mapped[str] = mapped_column(String(40))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(64))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    line_count: Mapped[int | None] = mapped_column(Integer)
    content_text: Mapped[str | None] = mapped_column(Text)
