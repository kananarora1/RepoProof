import hashlib

from app.schemas.assessment import (
    AssessmentManifest,
    AssessmentProposal,
    AssessmentReview,
    CandidateReference,
    ConditionAssessmentProposal,
    ConditionPlan,
    EvidenceCitation,
    combined_classification,
)
from app.schemas.matching import EvidenceCandidate
from app.services.indexing.citations import source_url
from app.services.ingestion.content import source_lines


class AssessmentValidationError(ValueError):
    pass


def build_citations(
    references: list[CandidateReference], candidates: list[EvidenceCandidate], repository_url: str
) -> list[EvidenceCitation]:
    citations, seen = [], set()
    for ref in references:
        if ref.candidate_id > len(candidates):
            raise AssessmentValidationError("Unknown candidate reference")
        candidate = candidates[ref.candidate_id - 1]
        if not candidate.start_line <= ref.start_line <= ref.end_line <= candidate.end_line:
            raise AssessmentValidationError("Citation outside supplied excerpt")
        if hashlib.sha256(candidate.content.encode()).hexdigest() != candidate.content_hash:
            raise AssessmentValidationError("Candidate content hash mismatch")
        key = (candidate.chunk_id, ref.start_line, ref.end_line)
        if key in seen:
            continue
        seen.add(key)
        quote = source_lines(
            candidate.content,
            ref.start_line - candidate.start_line + 1,
            ref.end_line - candidate.start_line + 1,
        )
        if not quote.strip():
            raise AssessmentValidationError("Empty citation has no source evidence")
        citations.append(
            EvidenceCitation(
                chunk_id=candidate.chunk_id,
                path=candidate.path,
                start_line=ref.start_line,
                end_line=ref.end_line,
                quote=quote,
                content_hash=hashlib.sha256(quote.encode()).hexdigest(),
                commit_sha=candidate.commit_sha,
                source_url=source_url(
                    repository_url,
                    candidate.commit_sha,
                    candidate.path,
                    ref.start_line,
                    ref.end_line,
                ),
            )
        )
    return citations


def conservative_proposal(proposal: AssessmentProposal, candidates: list[EvidenceCandidate]):
    """Bound stronger claims without generating an unreviewed replacement explanation."""
    warnings = []
    refs = [candidates[ref.candidate_id - 1] for ref in proposal.citations]
    if proposal.classification in {"direct_evidence", "partial_evidence"} and (
        proposal.basis in {"declaration", "reference", "unknown"}
        or (
            proposal.basis == "implementation"
            and refs
            and all(c.source_kind == "dependency_declaration" for c in refs)
        )
    ):
        proposal = proposal.model_copy(
            update={
                "classification": "indirect_evidence",
                "basis": "reference",
                "explanation": (
                    "The cited excerpts provide references or declarations; "
                    "implementation is not established by these citations."
                ),
                "limitations": [
                    "Implementation requires supporting behavior, not a technology mention alone."
                ],
            }
        )
        warnings.append("classification_downgraded")
    return proposal, warnings


def verify_citation_list(citations, candidates, repository_url):
    by_id = {c.chunk_id: n for n, c in enumerate(candidates, start=1)}
    if any(c.chunk_id not in by_id for c in citations):
        raise AssessmentValidationError("Citation belongs to another requirement")
    references = [
        CandidateReference(
            candidate_id=by_id[c.chunk_id], start_line=c.start_line, end_line=c.end_line
        )
        for c in citations
    ]
    if build_citations(references, candidates, repository_url) != citations:
        raise AssessmentValidationError("Stored citation does not match source")


def verify_final_citations(result: AssessmentManifest, repository_url: str):
    # Revalidate nested output even if an internal caller used model_copy or mutation.
    AssessmentManifest.model_validate(result.model_dump())
    for assessment, item in zip(result.assessments, result.retrieval.requirements, strict=True):
        by_id = {c.chunk_id: n for n, c in enumerate(item.candidates, start=1)}

        verify_citation_list(assessment.citations, item.candidates, repository_url)
        if result.configuration.get("prompt_version") not in {
            "evidence-assessment-v4",
            "evidence-assessment-v5",
            "evidence-assessment-v6",
            "evidence-assessment-v7",
            "evidence-assessment-v8",
        }:
            continue
        if assessment.verification != "model_reviewed":
            if assessment.conditions:
                raise AssessmentValidationError("Unreviewed conditions cannot be published")
            continue
        validate_condition_plan(
            ConditionPlan(conditions=[c.text for c in assessment.conditions]), item.requirement.text
        )
        validate_condition_ids(assessment.conditions, len(assessment.conditions))
        if any(c.classification in {"uncertain", "not_verifiable"} for c in assessment.conditions):
            raise AssessmentValidationError("Unaccepted condition cannot be published")
        if assessment.classification != combined_classification(
            [c.classification for c in assessment.conditions]
        ):
            raise AssessmentValidationError("Overall class differs from condition evidence")
        if assessment.explanation != " ".join(c.explanation for c in assessment.conditions):
            raise AssessmentValidationError("Explanation differs from reviewed claims")
        combined = []
        for condition in assessment.conditions:
            verify_citation_list(condition.citations, item.candidates, repository_url)
            # Reapply deterministic evidence ceilings when reading saved results.
            bounded, _ = conservative_proposal(
                AssessmentProposal(
                    classification=condition.classification,
                    basis=condition.basis,
                    explanation=condition.explanation,
                    citations=[
                        CandidateReference(
                            candidate_id=by_id[c.chunk_id],
                            start_line=c.start_line,
                            end_line=c.end_line,
                        )
                        for c in condition.citations
                    ],
                    limitations=condition.limitations,
                ),
                item.candidates,
            )
            if bounded.classification != condition.classification:
                raise AssessmentValidationError("Condition exceeds its evidence ceiling")
            for citation in condition.citations:
                if citation not in combined:
                    combined.append(citation)
        if combined != assessment.citations:
            raise AssessmentValidationError("Overall citations differ from condition citations")


def validate_condition_plan(plan: ConditionPlan, requirement: str) -> None:
    """Require ordered, literal slices covering every non-whitespace source character."""
    cursor = 0
    for condition in plan.conditions:
        if not condition.strip():
            raise AssessmentValidationError("Empty requirement condition")
        start = requirement.find(condition, cursor)
        if start < 0 or requirement[cursor:start].strip():
            raise AssessmentValidationError("Conditions omit or rewrite requirement text")
        cursor = start + len(condition)
    if requirement[cursor:].strip():
        raise AssessmentValidationError("Conditions omit requirement text")


def validate_condition_ids(values, count: int) -> None:
    if [c.condition_id for c in values] != list(range(1, count + 1)):
        raise AssessmentValidationError("Conditions must be complete, unique and ordered")


def validate_condition_review(
    proposal: ConditionAssessmentProposal, review: AssessmentReview
) -> None:
    if [c.condition_id for c in review.conditions] != [c.condition_id for c in proposal.conditions]:
        raise AssessmentValidationError("Review does not cover the assessed condition")
