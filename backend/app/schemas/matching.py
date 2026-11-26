import re
import unicodedata
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from app.schemas.indexing import IndexCoverage, SearchHit
from app.schemas.requirements import Category, Priority, StrictModel, Term, Verifiability


def normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


class SuppliedRequirement(StrictModel):
    requirement_id: UUID = Field(strict=False)
    text: str = Field(min_length=1, max_length=2000)
    category: Category
    priority: Priority = "unspecified"
    verifiability: Verifiability
    technical_concepts: list[Term] = Field(default_factory=list, max_length=20)

    @field_validator("text")
    @classmethod
    def substantive_text(cls, value: str) -> str:
        if not normalized(value) or not any(c.isalnum() for c in value):
            raise ValueError("Requirement must contain substantive text")
        if any(unicodedata.category(c) == "Cc" and c not in "\n\r\t" for c in value):
            raise ValueError("Unsupported controls in requirement")
        return value

    @model_validator(mode="after")
    def grounded_concepts(self):
        source = normalized(self.text)
        for concept in self.technical_concepts:
            term = normalized(concept)
            if not term or not re.search(rf"(?<!\w){re.escape(term)}(?!\w)", source):
                raise ValueError("Concepts must occur in the supplied requirement")
        return self


class MatchingRequest(StrictModel):
    requirements: list[SuppliedRequirement] = Field(min_length=1, max_length=10)
    limit_per_requirement: int = Field(default=5, ge=1, le=10)

    @field_validator("requirements")
    @classmethod
    def unique_ids(cls, values):
        if len({r.requirement_id for r in values}) != len(values):
            raise ValueError("Requirement IDs must be unique")
        return values


class EvidenceCandidate(SearchHit):
    query_indices: list[int]
    matched_concepts: list[str]
    retrieval_score: float
    source_kind: Literal["documentation", "dependency_declaration", "unclassified"]
    assessment: Literal["not_assessed"] = "not_assessed"


class RequirementCandidates(StrictModel):
    requirement: SuppliedRequirement
    status: Literal["candidates_found", "no_candidates", "not_searched", "retrieval_failed"]
    reason: str | None = None
    queries: list[str] = Field(default_factory=list)
    queries_completed: int = 0
    candidates: list[EvidenceCandidate] = Field(default_factory=list)
    error: dict[str, str] | None = None


class MatchingResponse(StrictModel):
    index_id: UUID
    source_snapshot_id: UUID
    commit_sha: str
    status: Literal["completed", "completed_with_limitations"]
    configuration: dict
    coverage: IndexCoverage
    requirements: list[RequirementCandidates]
    warnings: list[str]
