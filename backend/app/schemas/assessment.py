from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.schemas.matching import MatchingRequest, MatchingResponse, SuppliedRequirement
from app.schemas.requirements import StrictModel

EvidenceClass = Literal[
    "direct_evidence",
    "indirect_evidence",
    "partial_evidence",
    "no_evidence_found",
    "not_verifiable",
    "uncertain",
]
Basis = Literal[
    "implementation",
    "source_definition",
    "documentation_artifact",
    "test_artifact",
    "declaration",
    "reference",
    "unknown",
]
Limitation = Annotated[str, Field(min_length=1, max_length=200)]


class AssessmentRequest(MatchingRequest):
    requirements: list[SuppliedRequirement] = Field(min_length=1, max_length=3)
    limit_per_requirement: int = Field(default=3, ge=1, le=5)


class CandidateReference(StrictModel):
    candidate_id: int = Field(ge=1, le=5)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)

    @model_validator(mode="after")
    def ordered_range(self):
        if self.end_line < self.start_line:
            raise ValueError("Invalid citation range")
        return self


class AssessmentProposal(StrictModel):
    classification: Literal[
        "direct_evidence", "indirect_evidence", "partial_evidence", "no_evidence_found", "uncertain"
    ]
    basis: Basis
    explanation: str = Field(min_length=1, max_length=1200)
    citations: list[CandidateReference] = Field(max_length=4)
    limitations: list[Limitation] = Field(max_length=4)

    @model_validator(mode="after")
    def supported_shape(self):
        if not self.explanation.strip() or any(not s.strip() for s in self.limitations):
            raise ValueError("Invalid explanation or limitation")
        if (
            self.classification in {"direct_evidence", "partial_evidence", "indirect_evidence"}
            and not self.citations
        ):
            raise ValueError("Positive assessments require citations")
        return self


class ConditionPlan(StrictModel):
    conditions: list[Annotated[str, Field(min_length=1, max_length=2000)]] = Field(
        min_length=1, max_length=6
    )


class ConditionProposal(AssessmentProposal):
    condition_id: int = Field(ge=1, le=6)
    citations: list[CandidateReference] = Field(min_length=1, max_length=4)


class ConditionAssessmentProposal(StrictModel):
    conditions: list[ConditionProposal] = Field(min_length=1, max_length=6)


class ConditionReview(StrictModel):
    condition_id: int = Field(ge=1, le=6)
    explanation: str = Field(min_length=1, max_length=500)
    judgment: Literal["supported", "contradicted", "insufficient_evidence"]


class AssessmentReview(StrictModel):
    conditions: list[ConditionReview] = Field(min_length=1, max_length=1)

    @property
    def decision_reason(self) -> str:
        return self.conditions[0].judgment

    @property
    def verdict(self) -> Literal["accept", "abstain"]:
        return "accept" if self.decision_reason == "supported" else "abstain"


class EvidenceCitation(StrictModel):
    chunk_id: UUID
    path: str
    start_line: int
    end_line: int
    quote: str
    content_hash: str
    commit_sha: str
    source_url: str


class ConditionEvidence(StrictModel):
    condition_id: int = Field(ge=1, le=6)
    text: str = Field(min_length=1, max_length=2000)
    classification: EvidenceClass
    basis: Basis
    explanation: str = Field(min_length=1, max_length=1200)
    citations: list[EvidenceCitation] = Field(min_length=1, max_length=4)
    limitations: list[Limitation] = Field(max_length=4)


def combined_classification(classes: list[str]) -> str:
    if not classes or "uncertain" in classes:
        return "uncertain"
    if all(c == "direct_evidence" for c in classes):
        return "direct_evidence"
    if any(c in {"direct_evidence", "partial_evidence"} for c in classes):
        return "partial_evidence"
    if "indirect_evidence" in classes:
        return "indirect_evidence"
    return "no_evidence_found"


class EvidenceAssessment(StrictModel):
    assessment_id: UUID
    requirement_id: UUID
    position: int = Field(ge=1)
    status: Literal["completed", "abstained", "failed"]
    classification: EvidenceClass
    explanation: str
    citations: list[EvidenceCitation] = Field(default_factory=list)
    conditions: list[ConditionEvidence] = Field(default_factory=list, max_length=6)
    limitations: list[Limitation] = Field(default_factory=list, max_length=5)
    warnings: list[str] = Field(default_factory=list)
    verification: Literal["deterministic_only", "model_reviewed", "abstained", "failed"]
    error: dict[str, str] | None = None

    @model_validator(mode="after")
    def valid_outcome(self):
        if self.status != "completed" and (
            self.classification != "uncertain" or self.citations or self.conditions
        ):
            raise ValueError("Unaccepted assessments cannot publish evidence claims")
        if (self.status == "failed") != (self.error is not None):
            raise ValueError("Failure must be explicit")
        if self.status == "completed" and self.classification == "uncertain":
            raise ValueError("Uncertainty requires abstention")
        if self.status in {"failed", "abstained"} and self.verification != self.status:
            raise ValueError("Verification must agree with the outcome")
        if self.status == "completed" and self.verification not in {
            "deterministic_only",
            "model_reviewed",
        }:
            raise ValueError("Completed assessments require verification")
        if (
            self.classification in {"direct_evidence", "partial_evidence", "indirect_evidence"}
            and not self.citations
        ):
            raise ValueError("Positive assessments require citations")
        if (
            self.classification in {"direct_evidence", "partial_evidence", "indirect_evidence"}
            and self.verification != "model_reviewed"
        ):
            raise ValueError("Positive assessments require semantic review")
        return self


class AssessmentManifest(StrictModel):
    run_id: UUID
    index_id: UUID
    created_at: datetime
    status: Literal["completed", "completed_with_limitations", "failed"]
    retrieval: MatchingResponse
    configuration: dict
    model_metadata: dict
    assessments: list[EvidenceAssessment] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def consistent_run(self):
        if self.index_id != self.retrieval.index_id:
            raise ValueError("Assessment index differs from retrieval")
        if len(self.assessments) != len(self.retrieval.requirements):
            raise ValueError("Every supplied requirement needs one outcome")
        if len({a.assessment_id for a in self.assessments}) != len(self.assessments):
            raise ValueError("Assessment IDs must be unique")
        if len({a.requirement_id for a in self.assessments}) != len(self.assessments):
            raise ValueError("Requirement IDs must be unique")
        for position, (assessment, item) in enumerate(
            zip(self.assessments, self.retrieval.requirements, strict=True), start=1
        ):
            if (
                assessment.position != position
                or assessment.requirement_id != item.requirement.requirement_id
            ):
                raise ValueError("Assessment order differs from supplied requirements")
        expected = (
            "failed"
            if all(a.status == "failed" for a in self.assessments)
            else "completed_with_limitations"
            if self.retrieval.status != "completed"
            or any(a.status != "completed" for a in self.assessments)
            else "completed"
        )
        if self.configuration.get("prompt_version") in {
            "evidence-assessment-v4",
            "evidence-assessment-v5",
            "evidence-assessment-v6",
            "evidence-assessment-v7",
            "evidence-assessment-v8",
        }:
            for assessment in self.assessments:
                if assessment.verification == "model_reviewed" and not assessment.conditions:
                    raise ValueError("Reviewed assessments require condition evidence")
                if assessment.conditions:
                    if assessment.verification != "model_reviewed":
                        raise ValueError("Condition evidence requires semantic review")
                    if assessment.classification != combined_classification(
                        [c.classification for c in assessment.conditions]
                    ):
                        raise ValueError("Classification differs from condition evidence")
        if self.status != expected:
            raise ValueError("Run status differs from its outcomes")
        return self
