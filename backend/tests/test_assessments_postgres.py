import copy
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from alembic import command
from app.core.config import Settings
from app.core.errors import IngestionError
from app.db.assessments import result_hash, save_assessment
from app.db.models import (
    CodeChunk,
    EvidenceAssessmentRecord,
    EvidenceAssessmentRun,
    RepositoryFile,
    RepositoryIndex,
)
from app.main import create_app
from app.schemas.assessment import AssessmentManifest
from app.schemas.matching import MatchingResponse
from app.services.assessment.service import assess_candidates
from app.services.requirements.provider import GenerationError
from tests.test_assessment_service import AssessmentProvider, proposal, review
from tests.test_matching_postgres import supplied
from tests.test_search_postgres import index

pytestmark = pytest.mark.postgres


@pytest.fixture
def assessment_api(indexing_api):
    client, app, snapshot, factory = indexing_api(
        {"src/handler.custom": b"HTTP handler accepts requests\r\nreturn JSON;\r\n"}
    )
    app.state.assessment_provider = AssessmentProvider()
    manifest = index(client, snapshot)
    return client, app, manifest["index_id"], factory


def assess(client, index_id, requirements=None, **options):
    return client.post(
        f"/api/v1/repository-indexes/{index_id}/evidence-assessments",
        json={"requirements": requirements or [supplied()], **options},
    )


def counts(factory):
    with factory() as session:
        return tuple(
            session.scalar(select(func.count()).select_from(model))
            for model in (EvidenceAssessmentRun, EvidenceAssessmentRecord)
        )


def test_assessment_round_trip_preserves_source_and_cascades_with_index(assessment_api):
    client, app, index_id, factory = assessment_api
    requirement = supplied()
    response = assess(client, index_id, [requirement])
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["status"] == "completed"
    item = result["assessments"][0]
    assert item["requirement_id"] == requirement["requirement_id"]
    assert item["classification"] == "direct_evidence"
    assert item["citations"][0]["quote"] == "HTTP handler accepts requests\r\nreturn JSON;\r\n"
    assert client.get(f"/api/v1/evidence-assessments/{result['run_id']}").json() == result
    assert len(app.state.assessment_provider.calls) == 3
    assert counts(factory) == (1, 1)
    with factory.begin() as session:
        session.delete(session.get(RepositoryIndex, UUID(index_id)))
    assert counts(factory) == (0, 0)


def test_inference_never_holds_a_database_connection(assessment_api):
    client, app, index_id, _ = assessment_api

    class ConnectionCheckingProvider(AssessmentProvider):
        def generate(self, *args, **kwargs):
            assert app.state.session_factory.kw["bind"].pool.checkedout() == 0
            return super().generate(*args, **kwargs)

    app.state.assessment_provider = ConnectionCheckingProvider()
    assert assess(client, index_id).status_code == 201
    assert len(app.state.assessment_provider.calls) == 3


def test_source_changed_during_inference_is_rejected_before_any_save(assessment_api):
    client, app, index_id, factory = assessment_api

    class MutatingProvider(AssessmentProvider):
        def generate(self, *args, **kwargs):
            result = super().generate(*args, **kwargs)
            if len(self.calls) == 3:
                with factory.begin() as session:
                    session.scalar(select(RepositoryFile)).content_text = "PRIVATE changed source"
            return result

    app.state.assessment_provider = MutatingProvider()
    response = assess(client, index_id)
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "source_integrity"
    assert "PRIVATE" not in response.text
    assert counts(factory) == (0, 0)


def test_child_insert_failure_rolls_back_the_entire_run(assessment_api):
    client, _, index_id, factory = assessment_api
    with factory.begin() as session:
        session.execute(
            text(
                "ALTER TABLE evidence_assessments ADD CONSTRAINT private_test_reject CHECK (false)"
            )
        )
    response = assess(client, index_id)
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "storage_unavailable"
    assert "private_test_reject" not in response.text
    assert counts(factory) == (0, 0)


@pytest.mark.parametrize(
    "corruption",
    [
        "quote",
        "range",
        "chunk",
        "path",
        "hash",
        "explanation",
        "file",
        "chunk_content",
        "commit",
        "condition_text",
        "condition_quote",
        "condition_claim",
    ],
)
def test_stored_or_source_corruption_never_returns_an_accepted_claim(assessment_api, corruption):
    client, _, index_id, factory = assessment_api
    response = assess(client, index_id)
    assert response.status_code == 201, response.text
    run_id = response.json()["run_id"]
    with factory.begin() as session:
        item = session.scalar(select(EvidenceAssessmentRecord))
        if corruption.startswith("condition_"):
            conditions = copy.deepcopy(item.conditions)
            if corruption == "condition_quote":
                conditions[0]["citations"][0]["quote"] = "PRIVATE forged quote"
            else:
                key = "text" if corruption == "condition_text" else "explanation"
                conditions[0][key] = "PRIVATE forged condition"
            item.conditions = conditions
        elif corruption == "explanation":
            item.explanation = "PRIVATE forged explanation"
        elif corruption == "file":
            session.scalar(select(RepositoryFile)).content_text = "PRIVATE changed source"
        elif corruption == "chunk_content":
            session.scalar(select(CodeChunk)).content = "PRIVATE forged excerpt"
        else:
            citations = copy.deepcopy(item.citations)
            citation = citations[0]
            key, value = {
                "quote": ("quote", "PRIVATE forged quote"),
                "range": ("end_line", 99),
                "chunk": ("chunk_id", str(uuid4())),
                "path": ("path", "PRIVATE/invented.xyz"),
                "hash": ("content_hash", "0" * 64),
                "commit": ("commit_sha", "b" * 40),
            }[corruption]
            citation[key] = value
            item.citations = citations
    response = client.get(f"/api/v1/evidence-assessments/{run_id}")
    assert response.status_code == 409, response.text
    assert "PRIVATE" not in response.text
    assert "assessments" not in response.json()


def test_cross_index_candidate_cannot_be_saved(assessment_api, indexing_api):
    client, app, index_id, factory = assessment_api
    other_client, _, snapshot, _ = indexing_api({"other": b"HTTP handler accepts requests\n"})
    other_index = index(other_client, snapshot)
    other = other_client.post(
        f"/api/v1/repository-indexes/{other_index['index_id']}/requirement-candidates",
        json={"requirements": [supplied()]},
    ).json()["requirements"][0]["candidates"][0]
    response = client.post(
        f"/api/v1/repository-indexes/{index_id}/requirement-candidates",
        json={"requirements": [supplied()]},
    )
    retrieval = MatchingResponse.model_validate_json(response.content)
    retrieval.requirements[0].candidates[0].chunk_id = UUID(other["chunk_id"])
    result = assess_candidates(
        retrieval, "https://github.com/o/r", app.state.settings, AssessmentProvider()
    )
    with pytest.raises(IngestionError, match="source context"), factory.begin() as session:
        save_assessment(session, result)
    assert counts(factory) == (0, 0)


def test_model_failure_is_saved_explicitly_without_becoming_no_evidence(assessment_api):
    client, app, index_id, factory = assessment_api
    app.state.assessment_provider = AssessmentProvider(
        [GenerationError("llm_unavailable", "PRIVATE local details")]
    )
    response = assess(client, index_id)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["status"] == "failed"
    assert result["assessments"][0]["classification"] == "uncertain"
    assert "PRIVATE" not in response.text
    assert counts(factory) == (1, 1)
    assert client.get(f"/api/v1/evidence-assessments/{result['run_id']}").json() == result


def test_unverifiable_requirement_skips_inference(assessment_api):
    client, app, index_id, _ = assessment_api
    response = assess(
        client,
        index_id,
        [
            supplied(
                "Five years of employment.",
                category="experience",
                verifiability="not_reliably_verifiable",
            )
        ],
    )
    assert response.status_code == 201, response.text
    assert response.json()["assessments"][0]["classification"] == "not_verifiable"
    assert not app.state.assessment_provider.calls


def test_all_model_limitations_survive_persistence_with_server_scope(assessment_api):
    client, app, index_id, _ = assessment_api
    limitations = [f"Missing context {n}." for n in range(4)]
    app.state.assessment_provider = AssessmentProvider(
        [
            proposal(limitations=limitations),
            review(),
        ]
    )
    response = assess(client, index_id)
    assert response.status_code == 201, response.text
    result = response.json()
    assert len(result["assessments"][0]["conditions"][0]["limitations"]) == 4
    assert client.get(f"/api/v1/evidence-assessments/{result['run_id']}").json() == result


def test_unknown_ids_invalid_requests_and_limits_do_not_call_model(assessment_api):
    client, app, index_id, _ = assessment_api
    assert assess(client, uuid4()).status_code == 404
    assert client.get(f"/api/v1/evidence-assessments/{uuid4()}").status_code == 404
    assert client.get("/api/v1/evidence-assessments/not-a-uuid").status_code == 422
    for options in ({"limit_per_requirement": 6}, {"limit_per_requirement": True}, {"extra": 1}):
        assert assess(client, index_id, **options).status_code == 422
    assert assess(client, index_id, [supplied() for _ in range(4)]).status_code == 422
    assert not app.state.assessment_provider.calls


def test_storage_unavailability_is_redacted_and_never_calls_model():
    app = create_app(Settings(_env_file=None, database_url="sqlite://"))
    app.state.assessment_provider = AssessmentProvider()
    with TestClient(app) as client:
        response = assess(client, uuid4())
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "storage_unavailable"
        assert client.get(f"/api/v1/evidence-assessments/{uuid4()}").status_code == 503
    assert not app.state.assessment_provider.calls


def test_condition_results_survive_api_round_trip(assessment_api):
    client, app, index_id, _ = assessment_api
    first = proposal()["conditions"][0]
    second = {
        **first,
        "condition_id": 2,
        "explanation": "The source returns JSON.",
        "citations": [{"candidate_id": 1, "start_line": 2, "end_line": 2}],
    }
    second_review = review()
    second_review["conditions"][0]["condition_id"] = 2
    app.state.assessment_provider = AssessmentProvider(
        [{"conditions": [first, second]}, review(), second_review],
    )
    response = assess(client, index_id, [supplied("Handle HTTP requests. Return JSON.")])
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["assessments"][0]["classification"] == "direct_evidence"
    conditions = result["assessments"][0]["conditions"]
    assert [c["text"] for c in conditions] == ["Handle HTTP requests.", "Return JSON."]
    assert (
        conditions[1]["citations"][0]["quote"]
        == "HTTP handler accepts requests\r\nreturn JSON;\r\n"
    )
    assert client.get(f"/api/v1/evidence-assessments/{result['run_id']}").json() == result


def test_upgrade_preserves_existing_v3_rows_and_checksums(assessment_api, postgres):
    client, _, index_id, factory = assessment_api
    response = assess(client, index_id)
    assert response.status_code == 201, response.text
    legacy = AssessmentManifest.model_validate_json(response.content)
    legacy.configuration["prompt_version"] = "evidence-assessment-v3"
    legacy.assessments[0].conditions = []
    with factory.begin() as session:
        run = session.get(EvidenceAssessmentRun, legacy.run_id)
        run.configuration = legacy.configuration
        run.result_hash = result_hash(legacy)
        session.scalar(select(EvidenceAssessmentRecord)).conditions = []
    # Recreate the actual pre-v4 table, then backfill its row through the new migration.
    _, config, _ = postgres
    command.downgrade(config, "0004_assessments")
    command.upgrade(config, "head")
    read = client.get(f"/api/v1/evidence-assessments/{legacy.run_id}")
    assert read.status_code == 200, read.text
    assert read.json() == legacy.model_dump(mode="json")
