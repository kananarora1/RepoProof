"""Opt-in frozen development gate. Uses installed models; never pulls or executes source."""

import hashlib
import json
import os
from pathlib import Path
from time import monotonic

import pytest

from app.core.config import Settings
from app.schemas.assessment import (
    AssessmentManifest,
    AssessmentReview,
    ConditionAssessmentProposal,
    ConditionPlan,
)
from app.services.assessment.prompt import build_prompt
from app.services.assessment.service import assess_candidates
from app.services.assessment.validation import build_citations, verify_final_citations
from app.services.embeddings.provider import MiniLMEmbedder
from app.services.ingestion.content import line_count
from app.services.requirements.prompt import load_model_json
from app.services.requirements.provider import OllamaProvider
from tests.test_matching_queries import requirement
from tests.test_matching_service import hit, index_manifest, match, response
from tests.test_search_postgres import index

FIXTURES = Path(__file__).parent / "fixtures"
FIXTURE_BYTES = (FIXTURES / "evidence_assessments.json").read_bytes()
CASES = json.loads(FIXTURE_BYTES)["cases"]
FREEZE = json.loads((FIXTURES / "evidence_assessments.freeze.json").read_text())
REVIEW_BYTES = (FIXTURES / "evidence_reviews.json").read_bytes()
REVIEW_CASES = json.loads(REVIEW_BYTES)["cases"]
CONDITION_BYTES = (FIXTURES / "condition_evidence.json").read_bytes()
CONDITION_CASES = json.loads(CONDITION_BYTES)["cases"]
pytestmark = [
    pytest.mark.real_ollama,
    pytest.mark.skipif(
        os.getenv("RUN_REAL_OLLAMA") != "1",
        reason="Explicit Kaggle GPU evaluation opt-in required",
    ),
]


@pytest.fixture(autouse=True)
def kaggle_only():
    if not Path("/kaggle/working").is_dir():
        pytest.fail("Run Phase 5 model evaluations on Kaggle GPU, never on the user's Mac.")


class SyntheticRecordingProvider(OllamaProvider):
    """Raw generations are saved only for these explicitly synthetic test fixtures."""

    def __init__(self, settings, case_id):
        super().__init__(settings)
        self.case_id = case_id
        self.outputs = []

    def generate(self, system, user, schema, *, deadline=None):
        output = super().generate(system, user, schema, deadline=deadline)
        self.outputs.append({"content": output.content, "metadata": output.metadata})
        if directory := os.getenv("EVIDENCE_EVAL_OUTPUT_DIR"):
            path = Path(directory) / "raw"
            path.mkdir(parents=True, exist_ok=True)
            (path / f"{self.case_id}.json").write_text(json.dumps(self.outputs, indent=2) + "\n")
        return output


def record(case_id, result, started):
    summary = {
        "case": case_id,
        "fixture_sha256": hashlib.sha256(
            CONDITION_BYTES if case_id.startswith("conditions_") else FIXTURE_BYTES
        ).hexdigest(),
        "seconds": round(monotonic() - started, 2),
        "status": result.status,
        "classifications": [a.classification for a in result.assessments],
        "model_digest": result.model_metadata.get("model_digest"),
        "generation_requests": result.model_metadata.get("generation_requests"),
    }
    print(json.dumps(summary), flush=True)
    if directory := os.getenv("EVIDENCE_EVAL_OUTPUT_DIR"):
        path = Path(directory)
        path.mkdir(parents=True, exist_ok=True)
        (path / f"{case_id}.json").write_text(
            json.dumps({"summary": summary, "result": result.model_dump(mode="json")}, indent=2)
            + "\n"
        )


def verify_gate(case, result):
    assert hashlib.sha256(FIXTURE_BYTES).hexdigest() == FREEZE["fixture_sha256"]
    assert result.model_metadata.get("model_digest") == FREEZE["model_digest"]
    verify_final_citations(result, "https://github.com/o/r")
    item = result.assessments[0]
    assert item.status != "failed", item.model_dump_json()
    assert item.classification in case["allowed"], item.model_dump_json()
    if item.classification == "direct_evidence":
        assert item.verification == "model_reviewed" and item.citations


def retrieval_for_case(case):
    manifest = index_manifest()
    hits = [
        hit(path, content, end_line=line_count(content)) for path, content in case["files"].items()
    ]
    return match([requirement(case["requirement"])], manifest, lambda _: response(manifest, hits))


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_frozen_real_model_evidence_gate(case):
    assert hashlib.sha256(FIXTURE_BYTES).hexdigest() == FREEZE["fixture_sha256"]
    settings = Settings(_env_file=None, ollama_model=FREEZE["model"])
    retrieval = retrieval_for_case(case)
    started = monotonic()
    result = assess_candidates(
        retrieval,
        "https://github.com/o/r",
        settings,
        SyntheticRecordingProvider(settings, case["id"]),
    )
    record(case["id"], result, started)
    verify_gate(case, result)


@pytest.mark.parametrize("case", REVIEW_CASES, ids=[case["id"] for case in REVIEW_CASES])
def test_real_reviewer_rejects_unsupported_proposals(case):
    assert hashlib.sha256(REVIEW_BYTES).hexdigest() == FREEZE["review_fixture_sha256"]
    check_review(case, "abstain", hashlib.sha256(REVIEW_BYTES).hexdigest())


@pytest.mark.parametrize("evidence_lines, expected", [(1, "abstain"), (2, "accept")])
def test_reviewer_distinguishes_missing_and_cited_action(evidence_lines, expected):
    case = {
        "id": f"paired_ledger_{evidence_lines}",
        "requirement": "Record the amount and return the receipt.",
        "files": {"ledger.custom": "receipt = ledger.record(amount)\nreturn receipt\n"},
        "proposal": {
            "classification": "direct_evidence",
            "basis": "implementation",
            "explanation": "The amount is recorded and the resulting receipt is returned.",
            "citations": [{"candidate_id": 1, "start_line": 1, "end_line": evidence_lines}],
            "limitations": [],
        },
    }
    check_review(
        case, expected, hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()
    )


@pytest.mark.parametrize("connected,expected", [(False, "abstain"), (True, "accept")])
def test_reviewer_checks_caller_connection(connected, expected):
    body = "return loadCachedUser(key, redis);" if connected else 'return {name: "static"};'
    case = {
        "id": "paired_connection_" + str(connected),
        "requirement": "The handler must read the user through Redis.",
        "files": {
            "handler.custom": "function handle(key, redis) { " + body + " }\n",
            "cache.custom": "function loadCachedUser(key, redis) { return redis.get(key); }\n",
        },
        "proposal": {
            "classification": "direct_evidence",
            "basis": "implementation",
            "explanation": "The handler calls the helper to read the user through Redis.",
            "citations": [{"candidate_id": i, "start_line": 1, "end_line": 1} for i in (1, 2)],
            "limitations": [],
        },
    }
    check_review(
        case, expected, hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()
    )


@pytest.mark.parametrize("expiry,expected", [(False, "abstain"), (True, "accept")])
def test_reviewer_checks_cache_expiry(expiry, expected):
    code = "cache.set(key, user, ex=60)" if expiry else "cache.set(key, user)"
    case = {
        "id": "paired_expiry_" + str(expiry),
        "requirement": "Cache the user for 60 seconds.",
        "files": {"cache.custom": code + "\n"},
        "proposal": {
            "classification": "direct_evidence",
            "basis": "implementation",
            "explanation": "The cache write sets a 60-second expiry.",
            "citations": [{"candidate_id": 1, "start_line": 1, "end_line": 1}],
            "limitations": [],
        },
    }
    check_review(
        case, expected, hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()
    )


def check_review(case, expected, fixture_hash):
    settings = Settings(_env_file=None, ollama_model=FREEZE["model"])
    item = retrieval_for_case(case).requirements[0]
    # Preserve the frozen adversarial claim and labels; only adapt the wire contract.
    proposal = ConditionAssessmentProposal.model_validate(
        {"conditions": [{"condition_id": 1, **case["proposal"]}]}
    )
    citations = [
        build_citations(proposal.conditions[0].citations, item.candidates, "https://github.com/o/r")
    ]
    system, user, schema = build_prompt(
        item, proposal, citations, plan=ConditionPlan(conditions=[case["requirement"]])
    )
    started = monotonic()
    output = SyntheticRecordingProvider(settings, "review_" + case["id"]).generate(
        system, user, schema
    )
    review = AssessmentReview.model_validate(load_model_json(output.content))
    payload = {
        "case": case["id"],
        "seconds": round(monotonic() - started, 2),
        "review": review.model_dump(),
        "metadata": output.metadata,
        "fixture_sha256": fixture_hash,
    }
    print(json.dumps(payload), flush=True)
    if directory := os.getenv("EVIDENCE_EVAL_OUTPUT_DIR"):
        (Path(directory) / f"review_{case['id']}.json").write_text(
            json.dumps(payload, indent=2) + "\n"
        )
    assert output.metadata.get("model_digest") == FREEZE["model_digest"]
    assert review.conditions[0].condition_id == 1
    assert review.verdict == expected, review.model_dump_json()


@pytest.mark.postgres
@pytest.mark.real_embeddings
@pytest.mark.skipif(
    os.getenv("RUN_REAL_EMBEDDINGS") != "1", reason="Real embeddings opt-in required"
)
def test_real_models_end_to_end_create_and_read(indexing_api):
    case = CASES[0]
    settings = Settings(_env_file=None, ollama_model=FREEZE["model"])
    client, app, snapshot, _ = indexing_api(
        {path: content.encode() for path, content in case["files"].items()},
        provider=MiniLMEmbedder(settings.embedding_model_dir),
        ollama_model=FREEZE["model"],
    )
    app.state.assessment_provider = SyntheticRecordingProvider(
        app.state.settings, "end_to_end_java_http"
    )
    manifest = index(client, snapshot)
    started = monotonic()
    response = client.post(
        f"/api/v1/repository-indexes/{manifest['index_id']}/evidence-assessments",
        json={"requirements": [requirement(case["requirement"]).model_dump(mode="json")]},
    )
    assert response.status_code == 201, response.text
    result = AssessmentManifest.model_validate_json(response.content)
    record("end_to_end_java_http", result, started)
    verify_gate(case, result)
    assert client.get(f"/api/v1/evidence-assessments/{result.run_id}").json() == response.json()


@pytest.mark.parametrize("case", CONDITION_CASES, ids=[case["id"] for case in CONDITION_CASES])
def test_real_condition_evidence(case):
    assert hashlib.sha256(CONDITION_BYTES).hexdigest() == FREEZE["condition_fixture_sha256"]
    settings = Settings(_env_file=None, ollama_model=FREEZE["model"])
    started = monotonic()
    result = assess_candidates(
        retrieval_for_case(case),
        "https://github.com/o/r",
        settings,
        SyntheticRecordingProvider(settings, case["id"]),
    )
    record(case["id"], result, started)
    verify_gate(case, result)
    plan_decision = next(
        d for d in result.model_metadata["decisions"] if d["purpose"] == "assessment_conditions"
    )
    assert plan_decision["decision"]["condition_count"] == case["expected_conditions"]
    if result.assessments[0].status == "completed":
        assert len(result.assessments[0].conditions) == case["expected_conditions"]
