from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.ingestion import Coverage, SnapshotStatus


class IndexCoverage(BaseModel):
    source: Coverage
    accepted_source_files: int = 0
    indexed_files: int = 0
    empty_files: int = 0
    failed_files: int = 0
    unprocessed_files: int = 0
    chunk_count: int = 0
    warnings: list[str] = Field(default_factory=list)


class IndexedFileManifest(BaseModel):
    path: str
    status: Literal["indexed", "empty", "failed", "unprocessed"]
    reason: str | None = None
    chunk_count: int


class IndexManifest(BaseModel):
    index_id: UUID
    source_snapshot_id: UUID
    requested_snapshot_id: UUID | None = None
    repository_url: str
    commit_sha: str
    status: SnapshotStatus
    reused: bool = False
    created_at: datetime
    configuration: dict
    coverage: IndexCoverage
    files: list[IndexedFileManifest]


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=10, ge=1, le=20, strict=True)

    @field_validator("query")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip() or "\0" in value:
            raise ValueError("Query must be nonblank text without NUL characters")
        return value


class SearchHit(BaseModel):
    chunk_id: UUID
    path: str
    start_line: int
    end_line: int
    content: str
    content_hash: str
    commit_sha: str
    source_url: str
    fusion_score: float
    lexical_rank: int | None
    semantic_rank: int | None
    semantic_similarity: float = Field(ge=-1, le=1, allow_inf_nan=False)


class SearchResponse(BaseModel):
    index_id: UUID
    source_snapshot_id: UUID
    commit_sha: str
    ranking: str = "reciprocal_rank_fusion_diverse_v1"
    coverage: IndexCoverage
    hits: list[SearchHit]
