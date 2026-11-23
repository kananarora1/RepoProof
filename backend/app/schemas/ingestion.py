from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class FileStatus(StrEnum):
    ACCEPTED = "accepted"
    SKIPPED = "skipped"
    FAILED = "failed"
    UNPROCESSED = "unprocessed"


class SnapshotStatus(StrEnum):
    COMPLETED = "completed"
    LIMITED = "completed_with_limitations"
    FAILED = "failed"


class IngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repository_url: str = Field(min_length=1, max_length=300)


class FileManifest(BaseModel):
    path: str
    blob_sha: str
    size_bytes: int | None
    status: FileStatus
    reason: str | None = None
    content_hash: str | None = None
    line_count: int | None = None


class Coverage(BaseModel):
    tree_complete: bool = False
    discovered_files: int = 0
    entries_not_recorded: int = 0
    accepted_files: int = 0
    skipped_files: int = 0
    failed_files: int = 0
    unprocessed_files: int = 0
    accepted_bytes: int = 0
    transferred_bytes: int = 0
    api_requests: int = 0
    warnings: list[str] = Field(default_factory=list)


class SnapshotManifest(BaseModel):
    snapshot_id: UUID
    repository_url: str
    commit_sha: str
    status: SnapshotStatus
    created_at: datetime
    coverage: Coverage
    files: list[FileManifest]
