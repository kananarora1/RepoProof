from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import model_validator

from app.schemas.assessment import EvidenceAssessment
from app.schemas.indexing import IndexCoverage
from app.schemas.ingestion import Coverage
from app.schemas.requirements import ExtractionCoverage, Requirement, StrictModel


class ReportRequirement(StrictModel):
    requirement: Requirement
    assessment: EvidenceAssessment | None


class ReportCoverage(StrictModel):
    ingestion: Coverage | None = None
    indexing: IndexCoverage | None = None
    extraction: ExtractionCoverage | None = None
    requirement_count: int = 0
    assessed_count: int = 0
    not_processed_count: int = 0


class AnalysisReport(StrictModel):
    schema_version: Literal["analysis-report-v1"] = "analysis-report-v1"
    analysis_id: UUID
    repository_url: str
    repository_name: str
    commit_sha: str | None
    status: Literal["completed", "completed_with_limitations", "failed"]
    created_at: datetime
    completed_at: datetime
    jd_hash: str
    job_description_excerpt: str
    excerpt_truncated: bool
    summary_method: Literal["source_excerpt"] = "source_excerpt"
    requirements: list[ReportRequirement]
    coverage: ReportCoverage
    configuration: dict
    provenance: dict
    limitations: list[str]
    error: dict[str, str | bool] | None

    @model_validator(mode="after")
    def consistent_outcomes(self):
        ids = [r.requirement.requirement_id for r in self.requirements]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate report requirements")
        if self.coverage.requirement_count != len(ids):
            raise ValueError("Requirement coverage differs from report")
        assessed = 0
        for item in self.requirements:
            if item.assessment:
                assessed += 1
                if item.assessment.requirement_id != item.requirement.requirement_id:
                    raise ValueError("Evidence belongs to another requirement")
                if self.status == "failed":
                    raise ValueError("Failed analyses do not publish successful evidence")
        if (
            self.coverage.assessed_count != assessed
            or self.coverage.not_processed_count != len(ids) - assessed
        ):
            raise ValueError("Assessment coverage differs from report")
        if self.status != "failed" and assessed != len(ids):
            raise ValueError("Successful reports require an outcome for every requirement")
        return self
