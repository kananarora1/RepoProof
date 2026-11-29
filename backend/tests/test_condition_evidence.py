"""Deterministic contract tests: no model, network, or database required."""

import hashlib
import json
from copy import deepcopy

import pytest
from pydantic import ValidationError

from app.db.assessments import result_hash
from app.schemas.assessment import ConditionPlan
from app.services.assessment.prompt import plan_conditions
from app.services.assessment.validation import (
    AssessmentValidationError,
    validate_condition_plan,
    verify_final_citations,
)
from tests.test_assessment_service import AssessmentProvider, assess, proposal, retrieval, review
from tests.test_matching_queries import requirement


def two_conditions():
    text = "Cache user lookups; expire entries after 60 seconds."
    source = retrieval("cache.get(key);\ncache.set(key, user);\n", items=[requirement(text)])
    first = proposal()["conditions"][0]
    first["explanation"] = "The source reads from cache."
    second = {
        **first,
        "condition_id": 2,
        "classification": "no_evidence_found",
        "explanation": "The inspected lines show no expiry setting.",
        "limitations": ["The requested expiry is not established by these excerpts."],
        "citations": [{"candidate_id": 1, "start_line": 2, "end_line": 2}],
    }
    second_review = review()
    second_review["conditions"][0]["condition_id"] = 2
    provider = AssessmentProvider([{"conditions": [first, second]}, review(), second_review])
    return source, provider


@pytest.mark.parametrize(
    "text,conditions",
    [
        ("Cache; expire.", ["Cache;", "expire."]),
        ("Cache;\r\n\texpire.", ["Cache;", "expire."]),
        ("缓存；过期。", ["缓存；", "过期。"]),
        ("Cache or persist; never log secrets.", ["Cache or persist;", "never log secrets."]),
    ],
)
def test_condition_plan_preserves_literal_conditions_and_whitespace(text, conditions):
    validate_condition_plan(ConditionPlan(conditions=conditions), text)


@pytest.mark.parametrize(
    "conditions",
    [
        ["Cache user lookups;"],  # omitted qualifier
        ["expire entries after 60 seconds.", "Cache user lookups;"],  # reordered
        ["Cache user lookups", "expire entries after 60 seconds."],  # dropped punctuation
        ["Cache user lookups;", "expire entries after 30 seconds."],  # rewritten
        ["Cache user lookups;", "Cache user lookups;"],  # duplicate
        [" "],
    ],
)
def test_invalid_condition_plan_fails_before_source_assessment(conditions):
    with pytest.raises(AssessmentValidationError):
        validate_condition_plan(
            ConditionPlan(conditions=conditions),
            "Cache user lookups; expire entries after 60 seconds.",
        )


@pytest.mark.parametrize(
    "text,count",
    [
        ("Read rows before writing them and expire entries after 60 seconds.", 1),
        ("Validate user IDs. Return a structured response.", 2),
        ("Run v1.2; record the duration.", 2),
        ("Use A or B; never both.", 1),
        ('Require literal "a; b" in the payload.', 1),
        ("Keep e.g. JSON files.", 1),
        ("Cache; expire; log; report; verify; persist; close.", 6),
    ],
)
def test_planning_preserves_every_source_slice(text, count):
    plan = plan_conditions(text)
    validate_condition_plan(plan, text)
    assert len(plan.conditions) == count


def test_missing_ttl_prevents_direct_evidence_and_each_review_is_isolated():
    source, provider = two_conditions()
    result = assess(source, provider)
    item = result.assessments[0]
    assert item.classification == "partial_evidence"
    assert [c.classification for c in item.conditions] == ["direct_evidence", "no_evidence_found"]
    assert item.conditions[1].text == "expire entries after 60 seconds."
    assert len(provider.calls) == 5
    assert len({call[3] for call in provider.calls}) == 1
    for call in provider.calls[1:]:
        payload = call[1]
        assert "candidates" not in payload
        assert payload["source"][0]["quote"] == source.requirements[0].candidates[0].content
    assert "target_condition" not in provider.calls[1][1]
    assert "claim" not in provider.calls[2][1]
    verify_final_citations(result, "https://github.com/o/r")


@pytest.mark.parametrize("ids", [[1], [1, 1], [2, 1], [1, 3]])
def test_missing_duplicate_or_invented_proposal_condition_ids_fail_before_review(ids):
    source, provider = two_conditions()
    provider.outputs[0]["conditions"] = [
        {**proposal()["conditions"][0], "condition_id": i} for i in ids
    ]
    result = assess(source, provider)
    assert result.assessments[0].error["code"] == "invalid_assessment"
    assert len(provider.calls) == 1


@pytest.mark.parametrize("judgment", ["contradicted", "insufficient_evidence"])
def test_rejected_review_never_publishes_draft_claims(judgment):
    value = review()
    value["conditions"][0]["judgment"] = judgment
    result = assess(
        provider=AssessmentProvider([proposal(explanation="PRIVATE false claim"), value])
    )
    assert result.assessments[0].status == "abstained"
    assert not result.assessments[0].conditions
    assert "PRIVATE" not in result.model_dump_json()


def test_reviewer_cannot_supply_a_second_conflicting_decision():
    from app.schemas.assessment import AssessmentReview

    value = review()
    value["reason"] = "unrelated_sources"
    with pytest.raises(ValidationError):
        AssessmentReview.model_validate(value)


def test_wrong_review_condition_id_cannot_accept_another_claim():
    source, provider = two_conditions()
    provider.outputs[-1]["conditions"][0]["condition_id"] = 1
    result = assess(source, provider)
    assert result.assessments[0].status == "failed"
    assert not result.assessments[0].conditions
    assert not result.assessments[0].citations


@pytest.mark.parametrize("classification", ["direct_evidence", "partial_evidence"])
@pytest.mark.parametrize("basis", ["implementation", "declaration"])
def test_dependency_listing_cannot_be_partial_implementation(classification, basis):
    source = retrieval("library declaration\n", "pom.xml")
    provider = AssessmentProvider([proposal(classification=classification, basis=basis), review()])
    result = assess(source, provider)
    assert result.assessments[0].classification == "indirect_evidence"
    assert provider.calls[2][1]["proposed_classification"] == "indirect_evidence"
    verify_final_citations(result, "https://github.com/o/r")


def test_standalone_claim_review_receives_only_explicit_citations():
    from app.schemas.assessment import ConditionAssessmentProposal
    from app.services.assessment.prompt import build_prompt
    from app.services.assessment.validation import build_citations

    source = retrieval('get("/health");\naudit.log();\nreturn ok;\n')
    item = source.requirements[0]
    draft = ConditionAssessmentProposal.model_validate(
        proposal(
            explanation="The health endpoint logs requests and returns ok.",
            citations=[{"candidate_id": 1, "start_line": 3, "end_line": 3}],
        )
    )
    verified = build_citations(
        draft.conditions[0].citations, item.candidates, "https://github.com/o/r"
    )
    _, user, _ = build_prompt(
        item, draft, [verified], plan=ConditionPlan(conditions=[item.requirement.text])
    )
    payload = json.loads(user)
    assert payload["source"][0]["quote"] == "return ok;\n"
    assert "audit.log" not in user
    assert "target_condition" not in payload


@pytest.mark.parametrize(
    "tamper", ["condition_text", "claim", "quote", "range", "overall_class", "missing", "aggregate"]
)
def test_condition_integrity_is_rechecked_before_save_and_on_read(tamper):
    result = assess()
    item = result.assessments[0]
    condition = item.conditions[0]
    if tamper == "condition_text":
        condition.text = "An invented requirement."
    elif tamper == "claim":
        condition.explanation = "An unreviewed claim."
    elif tamper == "quote":
        condition.citations[0].quote = "forged"
    elif tamper == "range":
        condition.citations[0].end_line = 99
    elif tamper == "overall_class":
        item.classification = "partial_evidence"
    elif tamper == "missing":
        item.conditions = []
    else:
        item.citations = []
    with pytest.raises((AssessmentValidationError, ValidationError)):
        verify_final_citations(result, "https://github.com/o/r")


def test_legacy_manifest_checksum_remains_compatible_with_added_empty_conditions():
    result = assess()
    result.configuration["prompt_version"] = "evidence-assessment-v3"
    result.assessments[0].conditions = []
    old = deepcopy(result.model_dump(mode="json"))
    del old["assessments"][0]["conditions"]
    expected = hashlib.sha256(
        json.dumps(old, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    assert result_hash(result) == expected


def test_requested_documentation_survives_a_wrong_implementation_basis():
    source = retrieval(
        "Document the endpoint.\n", "README.md", [requirement("Document the endpoint.")]
    )
    result = assess(source, AssessmentProvider([proposal(basis="implementation"), review()]))
    assert result.assessments[0].classification == "direct_evidence"
    verify_final_citations(result, "https://github.com/o/r")
