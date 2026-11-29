import hashlib
from datetime import UTC, datetime
from time import monotonic
from uuid import uuid4

from pydantic import ValidationError

from app.core.config import Settings
from app.schemas.assessment import (
    AssessmentManifest,
    AssessmentReview,
    CandidateReference,
    ConditionAssessmentProposal,
    ConditionEvidence,
    EvidenceAssessment,
    combined_classification,
)
from app.schemas.matching import MatchingResponse
from app.services.assessment.prompt import build_prompt, configuration, plan_conditions
from app.services.assessment.validation import (
    AssessmentValidationError,
    build_citations,
    conservative_proposal,
    validate_condition_ids,
    validate_condition_plan,
    validate_condition_review,
)
from app.services.requirements.prompt import load_model_json
from app.services.requirements.provider import GenerationError, RequirementProvider
from app.services.requirements.service import merge_metadata


def assess_candidates(
    retrieval: MatchingResponse,
    repository_url: str,
    settings: Settings,
    provider: RequirementProvider,
    *,
    deadline: float | None = None,
) -> AssessmentManifest:
    deadline = min(
        deadline if deadline is not None else float("inf"),
        monotonic() + settings.assessment_timeout_seconds,
    )
    metadata, assessments = {}, []
    records = []

    def generate(item, schema_type, proposal=None, citations=None, plan=None, review_scope="claim"):
        nonlocal metadata
        system, user, schema = build_prompt(
            item, proposal, citations, plan=plan, review_scope=review_scope
        )
        purpose = "assessment_proposal" if proposal is None else "assessment_review"
        if monotonic() >= deadline:
            raise GenerationError("assessment_budget_exceeded", "Assessment budget exceeded.")
        try:
            output = provider.generate(system, user, schema, deadline=deadline)
        except GenerationError as error:
            metadata = merge_metadata(
                metadata, {"generation_requests": 0, **error.metadata}, purpose
            )
            raise
        metadata = merge_metadata(metadata, {"generation_requests": 1, **output.metadata}, purpose)
        if monotonic() >= deadline:
            raise GenerationError("assessment_budget_exceeded", "Assessment budget exceeded.")
        records.append(
            {
                "requirement_id": str(item.requirement.requirement_id),
                "purpose": purpose,
                "response_hash": hashlib.sha256(output.content.encode()).hexdigest(),
            }
        )
        if proposal is not None:
            records[-1]["condition_id"] = proposal.conditions[0].condition_id
            records[-1]["review_scope"] = review_scope
        value = schema_type.model_validate(load_model_json(output.content))
        # Never publish rejected model prose as if it were an accepted explanation.
        if isinstance(value, ConditionAssessmentProposal):
            records[-1]["decision"] = {
                "classifications": [c.classification for c in value.conditions]
            }
        else:
            records[-1]["decision"] = {"verdict": value.verdict, "reason": value.decision_reason}
        return value

    model_changed = False
    for position, item in enumerate(retrieval.requirements, start=1):
        result = EvidenceAssessment(
            assessment_id=uuid4(),
            requirement_id=item.requirement.requirement_id,
            position=position,
            status="abstained",
            classification="uncertain",
            verification="abstained",
            explanation="The supplied context is insufficient for a verified assessment.",
            limitations=[
                "Assessment is limited to retrieved excerpts; "
                "production execution is not established."
            ],
        )
        assessments.append(result)
        if model_changed:
            continue
        if item.requirement.verifiability == "not_reliably_verifiable":
            result.status, result.classification, result.verification = (
                "completed",
                "not_verifiable",
                "deterministic_only",
            )
            result.explanation = (
                "This supplied requirement is not reliably verifiable from repository evidence."
            )
            continue
        if item.requirement.verifiability == "uncertain":
            result.warnings = ["uncertain_requirement_verifiability"]
            continue
        if item.status == "no_candidates":
            result.status, result.classification, result.verification = (
                "completed",
                "no_evidence_found",
                "deterministic_only",
            )
            result.explanation = (
                "No candidate excerpts passed the bounded retrieval policy for this requirement."
            )
            continue
        try:
            if item.status != "candidates_found":
                raise GenerationError(
                    item.reason or "retrieval_failed", "Candidate retrieval was incomplete."
                )
            if monotonic() >= deadline:
                raise GenerationError("assessment_budget_exceeded", "Assessment budget exceeded.")
            if sum(len(c.content) for c in item.candidates) > settings.assessment_max_source_chars:
                raise GenerationError(
                    "evidence_context_budget", "Candidate source context exceeds its budget."
                )
            plan = plan_conditions(item.requirement.text)
            records.append(
                {
                    "requirement_id": str(item.requirement.requirement_id),
                    "purpose": "assessment_conditions",
                    "decision": {"condition_count": len(plan.conditions)},
                }
            )
            validate_condition_plan(plan, item.requirement.text)
            proposal = generate(item, ConditionAssessmentProposal, plan=plan)
            validate_condition_ids(proposal.conditions, len(plan.conditions))
            warnings, citations = [], []
            for condition in proposal.conditions:
                # Validate IDs/ranges before policy code indexes the candidate list.
                build_citations(condition.citations, item.candidates, repository_url)
                # Preserve complete retrieved context for names and control flow.
                condition.citations = [
                    CandidateReference(
                        candidate_id=i,
                        start_line=item.candidates[i - 1].start_line,
                        end_line=item.candidates[i - 1].end_line,
                    )
                    for i in dict.fromkeys(ref.candidate_id for ref in condition.citations)
                ]
                bounded, changes = conservative_proposal(condition, item.candidates)
                condition_index = condition.condition_id - 1
                proposal.conditions[condition_index] = bounded
                warnings.extend(changes)
                verified = build_citations(bounded.citations, item.candidates, repository_url)
                if not verified and bounded.classification != "uncertain":
                    raise AssessmentValidationError(
                        "Every assessed condition needs inspected citations"
                    )
                citations.append(verified)
            result.warnings = list(dict.fromkeys(warnings))
            classification = combined_classification(
                [c.classification for c in proposal.conditions]
            )
            accepted = True
            for condition, verified in zip(proposal.conditions, citations, strict=True):
                # Separate calls prevent a claim from borrowing another condition's evidence.
                isolated = ConditionAssessmentProposal(conditions=[condition])
                for scope in ("claim", "condition"):
                    review = generate(
                        item, AssessmentReview, isolated, [verified], plan=plan, review_scope=scope
                    )
                    validate_condition_review(isolated, review)
                    if review.verdict != "accept":
                        result.warnings.append("semantic_review_" + review.decision_reason)
                        accepted = False
                        break
                if not accepted:
                    break
            if not accepted or classification == "uncertain":
                continue
            result.conditions = [
                ConditionEvidence(
                    condition_id=c.condition_id,
                    text=plan.conditions[c.condition_id - 1],
                    classification=c.classification,
                    basis=c.basis,
                    explanation=c.explanation,
                    citations=verified,
                    limitations=c.limitations,
                )
                for c, verified in zip(proposal.conditions, citations, strict=True)
            ]
            result.classification = classification
            result.status, result.verification = "completed", "model_reviewed"
            # Publish only the claims the reviewer checked; add no new model prose.
            result.explanation = " ".join(c.explanation for c in result.conditions)
            result.citations = []
            for condition in result.conditions:
                for citation in condition.citations:
                    if citation not in result.citations:
                        result.citations.append(citation)
            result.limitations = [
                "Assessment is limited to retrieved excerpts; "
                "production execution is not established."
            ]
        except GenerationError as error:
            result.status, result.verification = "failed", "failed"
            result.error = {
                "code": error.code,
                "message": "Evidence assessment could not be completed; retry or review input.",
            }
            result.explanation = (
                "No assessment was accepted because retrieval or model processing failed."
            )
            if error.code == "llm_model_changed":
                model_changed = True
        except (ValidationError, AssessmentValidationError, ValueError, RecursionError):
            result.status, result.verification = "failed", "failed"
            result.error = {
                "code": "invalid_assessment",
                "message": "Model assessment failed structured or citation validation.",
            }
            result.explanation = (
                "No assessment was accepted because model output failed validation."
            )
    if model_changed:
        for result in assessments:
            result.status, result.classification, result.verification = (
                "failed",
                "uncertain",
                "failed",
            )
            result.citations = []
            result.conditions = []
            result.explanation = (
                "No assessment was accepted because the local model changed during processing."
            )
            result.error = {
                "code": "llm_model_changed",
                "message": "Local model changed; retry with a fixed model.",
            }
    metadata["decisions"] = records
    status = (
        "failed"
        if all(a.status == "failed" for a in assessments)
        else "completed_with_limitations"
        if retrieval.status != "completed" or any(a.status != "completed" for a in assessments)
        else "completed"
    )
    return AssessmentManifest(
        run_id=uuid4(),
        index_id=retrieval.index_id,
        created_at=datetime.now(UTC),
        status=status,
        retrieval=retrieval,
        configuration={
            **configuration(),
            "model": settings.ollama_model,
            "temperature": 0,
            "seed": 0,
            "timeout_seconds": settings.assessment_timeout_seconds,
            "max_source_chars_per_requirement": settings.assessment_max_source_chars,
            "scope": "retrieved_excerpts_only",
            "semantic_review_is_not_a_guarantee": True,
        },
        model_metadata=metadata,
        assessments=assessments,
    )
