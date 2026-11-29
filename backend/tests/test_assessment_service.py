import json
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.schemas.assessment import (
    AssessmentManifest,
    AssessmentRequest,
    AssessmentReview,
    ConditionPlan,
    ConditionProposal,
    EvidenceAssessment,
)
from app.services.assessment.prompt import build_prompt
from app.services.assessment.service import assess_candidates
from app.services.assessment.validation import (
    AssessmentValidationError,
    build_citations,
    verify_final_citations,
)
from app.services.requirements.provider import GenerationError, GenerationResult
from tests.test_matching_queries import requirement
from tests.test_matching_service import hit, index_manifest, match, response


def review(reason="consistent", unsupported_claim="", *, count=1):
    judgment = (
        "supported" if reason == "consistent" and not unsupported_claim else "insufficient_evidence"
    )
    return {
        "conditions": [
            {
                "condition_id": i,
                "explanation": "The quoted source was checked.",
                "judgment": judgment,
            }
            for i in range(1, count + 1)
        ]
    }


class AssessmentProvider:
    def __init__(self, outputs=None):
        self.outputs = outputs if outputs is not None else [proposal(), review()]
        self.output_index = 0
        self.calls = []
        self.last_review = None

    def generate(self, system, user, schema, *, deadline=None):
        payload = json.loads(user)
        if "proposed_classification" in payload:
            output = self.last_review
        else:
            output = self.outputs[self.output_index]
            self.output_index += 1
            if "claim" in payload:
                self.last_review = output
        self.calls.append((system, payload, schema, deadline))
        if isinstance(output, Exception):
            raise output
        if isinstance(output, GenerationResult):
            return output
        return GenerationResult(
            output if isinstance(output, str) else json.dumps(output),
            {"model_digest": "a" * 64, "eval_count": 20},
        )


def proposal(**updates):
    return {
        "conditions": [
            {
                **{
                    "condition_id": 1,
                    "classification": "direct_evidence",
                    "basis": "implementation",
                    "explanation": "The supplied handler accepts requests.",
                    "citations": [{"candidate_id": 1, "start_line": 1, "end_line": 1}],
                    "limitations": [],
                },
                **updates,
            }
        ]
    }


def retrieval(content="handle incoming requests\n", path="src/custom.xyz", items=None):
    index = index_manifest()
    found = hit(path, content, end_line=content.count("\n") + int(not content.endswith("\n")))
    result = match(
        items or [requirement("Handle incoming requests.")],
        index,
        lambda _: response(index, [found]),
    )
    return result


def assess(source=None, provider=None, **options):
    return assess_candidates(
        source or retrieval(),
        "https://github.com/o/r",
        Settings(_env_file=None, **options),
        provider or AssessmentProvider(),
    )


def test_two_pass_assessment_preserves_requirement_and_builds_exact_citations():
    source = retrieval("accept_request();\r\nreturn response;\r\n")
    provider = AssessmentProvider()
    result = assess(source, provider)
    item = result.assessments[0]
    assert item.status == "completed" and item.classification == "direct_evidence"
    assert item.requirement_id == source.requirements[0].requirement.requirement_id
    assert item.citations[0].quote == "accept_request();\r\nreturn response;\r\n"
    assert item.citations[0].source_url.endswith("src/custom.xyz#L1-L2")
    assert len(provider.calls) == 3 and len({call[3] for call in provider.calls}) == 1
    assert provider.calls[1][1]["source"][0]["quote"] == "accept_request();\r\nreturn response;\r\n"
    assert result.model_metadata["generation_requests"] == 3


def test_source_numbering_uses_github_lf_lines_not_unicode_separators():
    item = retrieval("a\u2028b\fc\r\nnext\n").requirements[0]
    _, user, _ = build_prompt(item, plan=ConditionPlan(conditions=[item.requirement.text]))
    lines = json.loads(user)["candidates"][0]["lines"]
    assert [line["line"] for line in lines] == [1, 2]
    assert lines[0]["text"] == "a\u2028b\fc\r\n"


@pytest.mark.parametrize(
    "references",
    [
        [{"candidate_id": 2, "start_line": 1, "end_line": 1}],
        [{"candidate_id": 1, "start_line": 1, "end_line": 99}],
    ],
)
def test_invented_or_outside_excerpt_references_fail_without_review(references):
    provider = AssessmentProvider([proposal(citations=references)])
    result = assess(provider=provider)
    assert result.assessments[0].status == "failed"
    assert result.assessments[0].error["code"] == "invalid_assessment"
    assert result.assessments[0].citations == []
    assert len(provider.calls) == 1


@pytest.mark.parametrize(
    "value",
    [
        '{"classification":"direct_evidence","classification":"uncertain"}',
        {**proposal(), "path": "invented.py"},
        proposal(citations=[]),
        proposal(classification="supported"),
        {"verdict": "accept", "reason": "overstated"},
    ],
)
def test_malformed_duplicate_json_or_invented_fields_cannot_be_accepted(value):
    result = assess(provider=AssessmentProvider([value]))
    assert result.assessments[0].status == "failed"
    assert not result.assessments[0].citations


@pytest.mark.parametrize(
    "reason", ["overstated", "unrelated_sources", "unsupported_explanation", "instruction_attack"]
)
def test_semantic_review_rejects_unsupported_claims_without_publishing_draft_prose(reason):
    provider = AssessmentProvider(
        [
            proposal(explanation="FABRICATED unsupported operation."),
            review(reason),
        ]
    )
    result = assess(provider=provider)
    item = result.assessments[0]
    assert item.status == "abstained" and item.classification == "uncertain"
    assert not item.citations
    assert "FABRICATED" not in result.model_dump_json()
    assert result.status == "completed_with_limitations"


@pytest.mark.parametrize("path", ["pom.xml"])
def test_declaration_or_readme_implementation_claim_is_downgraded_before_review(path):
    provider = AssessmentProvider()
    result = assess(retrieval("Redis\n", path), provider)
    item = result.assessments[0]
    assert item.classification == "indirect_evidence"
    assert "classification_downgraded" in item.warnings
    assert provider.calls[2][1]["proposed_classification"] == "indirect_evidence"


def test_documentation_artifact_can_support_a_documentation_requirement():
    provider = AssessmentProvider([proposal(basis="documentation_artifact"), review()])
    item = assess(
        retrieval("Document the endpoint.\n", "README.md", [requirement("Document the endpoint.")]),
        provider,
    ).assessments[0]
    assert item.classification == "direct_evidence"


@pytest.mark.parametrize(
    "failure",
    [
        GenerationError("llm_timeout", "PRIVATE model details"),
        GenerationError("llm_unavailable", "PRIVATE model details"),
    ],
)
def test_generation_failures_never_become_no_evidence(failure):
    result = assess(provider=AssessmentProvider([proposal(), failure]))
    item = result.assessments[0]
    assert item.status == "failed" and item.classification == "uncertain"
    assert not item.citations and "PRIVATE" not in result.model_dump_json()


def test_model_change_between_passes_fails_closed():
    provider = AssessmentProvider(
        [
            GenerationResult(json.dumps(proposal()), {"model_digest": "a" * 64}),
            GenerationResult(json.dumps(review()), {"model_digest": "b" * 64}),
        ]
    )
    result = assess(provider=provider)
    assert result.status == "failed"
    assert result.assessments[0].error["code"] == "llm_model_changed"
    assert not result.assessments[0].citations


def test_source_budget_is_explicit_and_does_not_call_model():
    source = retrieval("x" * 2000 + "\n")
    provider = AssessmentProvider()
    result = assess(source, provider, assessment_max_source_chars=1000)
    assert result.assessments[0].error["code"] == "evidence_context_budget"
    assert not provider.calls


def test_nonverifiable_uncertain_and_no_candidates_are_distinct_without_model():
    items = [
        requirement().model_copy(update={"verifiability": v})
        for v in [
            "not_reliably_verifiable",
            "uncertain",
            "potentially_verifiable",
        ]
    ]
    source = retrieval(items=items)
    source.requirements[-1].status = "no_candidates"
    source.requirements[-1].candidates = []
    provider = AssessmentProvider()
    result = assess(source, provider)
    assert [a.classification for a in result.assessments] == [
        "not_verifiable",
        "uncertain",
        "no_evidence_found",
    ]
    assert not provider.calls


def test_quote_validation_rejects_changed_content_and_empty_lines():
    item = retrieval("\ntext\n").requirements[0]
    with pytest.raises(AssessmentValidationError):
        build_citations(
            ConditionProposal.model_validate(proposal()["conditions"][0]).citations,
            item.candidates,
            "https://github.com/o/r",
        )
    item.candidates[0].content = "changed"
    with pytest.raises(AssessmentValidationError):
        build_citations(
            ConditionProposal.model_validate(proposal()["conditions"][0]).citations,
            item.candidates,
            "https://github.com/o/r",
        )


def test_request_limits_and_duplicate_requirement_ids_are_validated():
    item = requirement()
    for items in ([item, item], [requirement() for _ in range(4)]):
        with pytest.raises(ValidationError):
            AssessmentRequest(requirements=items)


@pytest.mark.parametrize(
    "updates",
    [
        {"verification": "deterministic_only"},
        {"verification": "failed"},
        {"status": "abstained", "classification": "uncertain", "citations": []},
        {"position": 0},
    ],
)
def test_inconsistent_outcomes_are_rejected_even_after_internal_copy(updates):
    item = assess().assessments[0].model_dump()
    with pytest.raises(ValidationError):
        EvidenceAssessment.model_validate({**item, **updates})


@pytest.mark.parametrize("change", ["status", "index", "membership", "missing", "duplicate"])
def test_manifest_integrity_cannot_be_bypassed_with_model_copy(change):
    result = assess()
    if change == "status":
        result.status = "failed"
    elif change == "index":
        result.index_id = uuid4()
    elif change == "membership":
        result.assessments[0].requirement_id = uuid4()
    elif change == "missing":
        result.assessments = []
    else:
        result.assessments.append(result.assessments[0])
    with pytest.raises(ValidationError):
        verify_final_citations(result, "https://github.com/o/r")
    with pytest.raises(ValidationError):
        AssessmentManifest.model_validate(result.model_dump())


@pytest.mark.parametrize("quote", ["forged", "handle incoming requests"])
def test_final_citation_must_match_exact_bytes_including_line_endings(quote):
    result = assess()
    result.assessments[0].citations[0].quote = quote
    with pytest.raises(AssessmentValidationError):
        verify_final_citations(result, "https://github.com/o/r")


def test_budget_is_enforced_before_dispatch_including_zero_deadline():
    provider = AssessmentProvider()
    result = assess_candidates(
        retrieval(),
        "https://github.com/o/r",
        Settings(_env_file=None),
        provider,
        deadline=0,
    )
    assert not provider.calls
    assert result.assessments[0].error["code"] == "assessment_budget_exceeded"


@pytest.mark.parametrize("late_pass", [1, 2, 3])
def test_late_provider_response_never_publishes_a_claim(monkeypatch, late_pass):
    clock = [100.0]
    monkeypatch.setattr("app.services.assessment.service.monotonic", lambda: clock[0])

    class LateProvider(AssessmentProvider):
        def generate(self, *args, **kwargs):
            result = super().generate(*args, **kwargs)
            if len(self.calls) == late_pass:
                clock[0] += 1000
            return result

    provider = LateProvider()
    result = assess(provider=provider)
    assert len(provider.calls) == late_pass
    assert result.assessments[0].status == "failed"
    assert result.assessments[0].error["code"] == "assessment_budget_exceeded"
    assert not result.assessments[0].citations


def test_model_change_revokes_previously_accepted_items():
    source = retrieval(items=[requirement(), requirement("Handle HTTP requests safely.")])
    provider = AssessmentProvider(
        [
            proposal(),
            review(),
            GenerationResult(json.dumps(proposal()), {"model_digest": "b" * 64}),
        ]
    )
    result = assess(source, provider)
    assert result.status == "failed"
    assert all(a.error["code"] == "llm_model_changed" for a in result.assessments)
    assert all(not a.citations for a in result.assessments)


def test_model_limitations_and_server_scope_limitation_can_all_be_verified():
    limitations = [f"Missing context {n}." for n in range(4)]
    provider = AssessmentProvider(
        [
            proposal(limitations=limitations),
            review(),
        ]
    )
    result = assess(provider=provider)
    assert result.assessments[0].conditions[0].limitations == limitations
    assert len(result.assessments[0].limitations) == 1
    verify_final_citations(result, "https://github.com/o/r")


def test_review_uses_one_decision_code_and_fails_closed_on_a_flagged_claim():
    value = AssessmentReview.model_validate(
        review(unsupported_claim="FABRICATED unsupported claim")
    )
    assert value.verdict == "abstain"
    assert value.decision_reason == "insufficient_evidence"
    result = assess(
        provider=AssessmentProvider(
            [
                proposal(),
                review(unsupported_claim="FABRICATED unsupported claim"),
            ]
        )
    )
    assert result.assessments[0].status == "abstained"
    assert not result.assessments[0].citations
    assert "FABRICATED" not in result.model_dump_json()


def test_insufficient_context_review_is_an_abstention_without_a_conflicting_verdict():
    result = assess(provider=AssessmentProvider([proposal(), review("insufficient_context")]))
    assert result.assessments[0].status == "abstained"
    assert result.assessments[0].error is None


@pytest.mark.parametrize("path", ["schema.sql", "infra/custom.unknown"])
def test_requested_source_definitions_are_not_dependency_mentions(path):
    source = retrieval("define unique user_email;\n", path, [requirement("Define unique emails.")])
    result = assess(source, AssessmentProvider([proposal(basis="source_definition"), review()]))
    assert result.assessments[0].classification == "direct_evidence"
    assert "classification_downgraded" not in result.assessments[0].warnings
