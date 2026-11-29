from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator

from app.schemas.requirements import ExtractionRequest, StrictModel
from app.services.github.urls import parse_repository_url

AnalysisStatus = Literal[
    "queued",
    "fetching_repository",
    "indexing_content",
    "extracting_requirements",
    "retrieving_evidence",
    "verifying_claims",
    "completed",
    "completed_with_limitations",
    "failed",
]


class AnalysisSubmission(ExtractionRequest):
    repository_url: str = Field(min_length=1, max_length=250)

    @field_validator("repository_url")
    @classmethod
    def canonical_repository(cls, value: str) -> str:
        return parse_repository_url(value).canonical_url


class AnalysisState(StrictModel):
    analysis_id: UUID
    repository_url: str
    jd_hash: str
    status: AnalysisStatus
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    error: dict[str, str | bool] | None
    attempts: int = 0
    retry_at: datetime | None = None
    artifacts: dict[str, str | list[str]] = Field(default_factory=dict)
    retry_of_id: UUID | None = None
    can_retry: bool = False
    coverage: dict = Field(default_factory=dict)


class RetryRequest(StrictModel):
    pass
