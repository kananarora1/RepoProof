from datetime import datetime
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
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
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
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
    analysis_managed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    cache_key: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    cache_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)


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


class RepositoryIndex(Base):
    __tablename__ = "repository_indexes"
    __table_args__ = (
        CheckConstraint(
            "status IN ('completed', 'completed_with_limitations', 'failed')",
            name="ck_index_status",
        ),
        CheckConstraint("embedding_dimensions = 384", name="ck_index_dimensions"),
        Index("ix_index_source_config", "source_fingerprint", "config_hash"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    source_snapshot_id: Mapped[UUID] = mapped_column(
        ForeignKey("repository_snapshots.id", ondelete="CASCADE")
    )
    source_fingerprint: Mapped[str] = mapped_column(String(64))
    config_hash: Mapped[str] = mapped_column(String(64))
    # Only fully processed attempts receive a reusable key. Failed attempts can retry.
    reuse_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(32))
    embedding_model: Mapped[str] = mapped_column(String(200))
    embedding_revision: Mapped[str] = mapped_column(String(40))
    embedding_dimensions: Mapped[int] = mapped_column(Integer)
    indexing_config: Mapped[dict] = mapped_column(JSONB)
    coverage_metadata: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    analysis_managed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class IndexFile(Base):
    __tablename__ = "index_files"
    __table_args__ = (
        UniqueConstraint("index_id", "file_id", name="uq_index_file"),
        CheckConstraint(
            "(status = 'indexed' AND chunk_count > 0 AND reason IS NULL) OR "
            "(status = 'empty' AND chunk_count = 0 AND reason IS NULL) OR "
            "(status IN ('failed', 'unprocessed') AND chunk_count = 0 AND reason IS NOT NULL)",
            name="ck_index_file_outcome",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    index_id: Mapped[UUID] = mapped_column(ForeignKey("repository_indexes.id", ondelete="CASCADE"))
    file_id: Mapped[UUID] = mapped_column(ForeignKey("repository_files.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(64))
    chunk_count: Mapped[int] = mapped_column(Integer)


class CodeChunk(Base):
    __tablename__ = "code_chunks"
    __table_args__ = (
        UniqueConstraint("index_file_id", "ordinal", name="uq_chunk_ordinal"),
        CheckConstraint("start_line >= 1 AND end_line >= start_line", name="ck_chunk_lines"),
        CheckConstraint("token_count > 0 AND token_count <= 256", name="ck_chunk_tokens"),
        CheckConstraint("length(content) > 0", name="ck_chunk_content"),
        Index("ix_chunk_lexical", "lexical_vector", postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    index_file_id: Mapped[UUID] = mapped_column(ForeignKey("index_files.id", ondelete="CASCADE"))
    ordinal: Mapped[int] = mapped_column(Integer)
    start_line: Mapped[int] = mapped_column(Integer)
    end_line: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    token_count: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[list[float]] = mapped_column(Vector(384))
    lexical_text: Mapped[str] = mapped_column(Text)
    lexical_vector: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple'::regconfig, lexical_text)", persisted=True)
    )


class RequirementExtraction(Base):
    __tablename__ = "requirement_extractions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('completed', 'completed_with_limitations', 'failed')",
            name="ck_extraction_status",
        ),
        CheckConstraint(
            "(status = 'failed') = (error_code IS NOT NULL)", name="ck_extraction_error"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    job_description: Mapped[str] = mapped_column(Text)
    jd_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))
    configuration: Mapped[dict] = mapped_column(JSONB)
    model_metadata: Mapped[dict] = mapped_column(JSONB)
    coverage_metadata: Mapped[dict] = mapped_column(JSONB)
    ignored: Mapped[list] = mapped_column(JSONB)
    warnings: Mapped[list] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    analysis_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("analyses.id", ondelete="CASCADE"), nullable=True, index=True
    )


class JobRequirement(Base):
    __tablename__ = "requirements"
    __table_args__ = (
        UniqueConstraint("extraction_id", "position", name="uq_requirement_position"),
        CheckConstraint("position >= 1 AND length(text) > 0", name="ck_requirement_text_position"),
        CheckConstraint(
            "category IN ('technical','responsibility','experience','education',"
            "'certification','soft_skill','other')",
            name="ck_requirement_category",
        ),
        CheckConstraint(
            "priority IN ('required','preferred','unspecified')", name="ck_requirement_priority"
        ),
        CheckConstraint(
            "verifiability IN ('potentially_verifiable','not_reliably_verifiable','uncertain')",
            name="ck_requirement_verifiability",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    extraction_id: Mapped[UUID] = mapped_column(
        ForeignKey("requirement_extractions.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(24))
    priority: Mapped[str] = mapped_column(String(16))
    verifiability: Mapped[str] = mapped_column(String(32))
    technical_concepts: Mapped[list] = mapped_column(JSONB)
    sources: Mapped[list] = mapped_column(JSONB)


class EvidenceAssessmentRun(Base):
    __tablename__ = "evidence_assessment_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('completed','completed_with_limitations','failed')",
            name="ck_assessment_run_status",
        ),
        Index("ix_assessment_run_index", "index_id"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    index_id: Mapped[UUID] = mapped_column(ForeignKey("repository_indexes.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(32))
    retrieval_manifest: Mapped[dict] = mapped_column(JSONB)
    configuration: Mapped[dict] = mapped_column(JSONB)
    model_metadata: Mapped[dict] = mapped_column(JSONB)
    result_hash: Mapped[str] = mapped_column(String(64))
    analysis_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("analyses.id", ondelete="CASCADE"), nullable=True, index=True
    )


class EvidenceAssessmentRecord(Base):
    __tablename__ = "evidence_assessments"
    __table_args__ = (
        UniqueConstraint("run_id", "requirement_id", name="uq_assessment_run_requirement"),
        UniqueConstraint("run_id", "position", name="uq_assessment_run_position"),
        CheckConstraint("position >= 1", name="ck_assessment_position"),
        CheckConstraint(
            "status IN ('completed','abstained','failed')", name="ck_assessment_status"
        ),
        CheckConstraint(
            "classification IN ('direct_evidence','indirect_evidence','partial_evidence',"
            "'no_evidence_found','not_verifiable','uncertain')",
            name="ck_assessment_classification",
        ),
        CheckConstraint(
            "verification IN ('deterministic_only','model_reviewed','abstained','failed')",
            name="ck_assessment_verification",
        ),
        CheckConstraint(
            "(status = 'failed' AND classification = 'uncertain' AND error IS NOT NULL) OR "
            "(status = 'abstained' AND classification = 'uncertain' AND error IS NULL) OR "
            "(status = 'completed' AND classification <> 'uncertain' AND error IS NULL)",
            name="ck_assessment_outcome",
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("evidence_assessment_runs.id", ondelete="CASCADE")
    )
    requirement_id: Mapped[UUID] = mapped_column(Uuid)
    position: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    classification: Mapped[str] = mapped_column(String(32))
    explanation: Mapped[str] = mapped_column(Text)
    citations: Mapped[list] = mapped_column(JSONB)
    conditions: Mapped[list] = mapped_column(JSONB, default=list)
    limitations: Mapped[list] = mapped_column(JSONB)
    warnings: Mapped[list] = mapped_column(JSONB)
    verification: Mapped[str] = mapped_column(String(24))
    error: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)


class AnalysisJob(Base):
    __tablename__ = "analyses"
    __table_args__ = (
        UniqueConstraint("idempotency_key_hash", name="uq_analysis_idempotency_key"),
        CheckConstraint(
            "status IN ('queued','fetching_repository','indexing_content',"
            "'extracting_requirements','retrieving_evidence','verifying_claims',"
            "'completed','completed_with_limitations','failed')",
            name="ck_analysis_status",
        ),
        CheckConstraint(
            "(status IN ('completed','completed_with_limitations','failed')) "
            "= (completed_at IS NOT NULL)",
            name="ck_analysis_terminal_timestamp",
        ),
        Index("ix_analyses_created_at", "created_at"),
        Index("ix_analyses_status_created_at", "status", "created_at"),
        CheckConstraint("attempts >= 0", name="ck_analysis_attempts"),
        CheckConstraint(
            "(lease_token IS NULL) = (lease_expires_at IS NULL)", name="ck_analysis_lease_pair"
        ),
        CheckConstraint(
            "status NOT IN ('queued','completed','completed_with_limitations','failed') "
            "OR lease_token IS NULL",
            name="ck_analysis_inactive_lease",
        ),
        Index("ix_analyses_next_attempt", "status", "next_attempt_at"),
        Index("ix_analyses_lease_expires", "lease_expires_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    repository_url: Mapped[str] = mapped_column(Text)
    job_description: Mapped[str] = mapped_column(Text)
    jd_hash: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    idempotency_key_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="queued")
    execution_configuration: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    lease_token: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    checkpoint: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    retry_of_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True, index=True)


class AnalysisSourceRef(Base):
    __tablename__ = "analysis_source_refs"

    analysis_id: Mapped[UUID] = mapped_column(
        ForeignKey("analyses.id", ondelete="CASCADE"), primary_key=True
    )
    snapshot_id: Mapped[UUID] = mapped_column(
        ForeignKey("repository_snapshots.id", ondelete="RESTRICT"), index=True
    )
    index_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("repository_indexes.id", ondelete="RESTRICT"), nullable=True, index=True
    )


class AnalysisReportRecord(Base):
    __tablename__ = "analysis_reports"

    analysis_id: Mapped[UUID] = mapped_column(
        ForeignKey("analyses.id", ondelete="CASCADE"), primary_key=True
    )
    schema_version: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict] = mapped_column(JSONB)
    content_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
