from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.source_text import source_lines
from app.db.models import JobRequirement, RequirementExtraction
from app.db.requirements import save_extraction
from app.main import create_app
from app.services.requirements.provider import GenerationError
from app.services.requirements.service import extract_requirements
from tests.test_jd_input import PLAIN_JD, raw_json
from tests.test_requirement_service import FakeProvider
from tests.test_requirement_validation import candidate

pytestmark = pytest.mark.postgres


@pytest.fixture
def extraction_api(postgres):
    engine, _, url = postgres
    app = create_app(
        Settings(_env_file=None, database_url=url.render_as_string(hide_password=False))
    )
    provider = FakeProvider()
    app.state.requirement_provider = provider
    with TestClient(app) as client:
        yield client, provider, sessionmaker(engine)


def test_create_read_and_repeat_extraction_preserves_exact_source(extraction_api):
    client, provider, factory = extraction_api
    results = [
        client.post("/api/v1/requirement-extractions", json={"job_description": "Python"})
        for _ in range(2)
    ]
    assert all(r.status_code == 201 for r in results)
    first, second = [r.json() for r in results]
    assert first["extraction_id"] != second["extraction_id"]
    assert first["requirements"][0]["requirement_id"] != second["requirements"][0]["requirement_id"]
    assert first["status"] == "completed"
    assert client.get(f"/api/v1/requirement-extractions/{first['extraction_id']}").json() == first
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(RequirementExtraction)) == 2
        assert session.scalar(select(func.count()).select_from(JobRequirement)) == 2
        session.delete(session.get(RequirementExtraction, UUID(first["extraction_id"])))
        session.commit()
        assert session.scalar(select(func.count()).select_from(JobRequirement)) == 1
    assert len(provider.calls) == 2


def test_provider_failure_is_saved_and_can_be_retried(extraction_api):
    client, provider, factory = extraction_api
    provider.error = GenerationError("llm_unavailable", "Local Ollama is unavailable.")
    response = client.post("/api/v1/requirement-extractions", json={"job_description": "Python"})
    assert response.status_code == 201
    failed = response.json()
    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "llm_unavailable"
    assert not failed["requirements"]
    assert client.get(f"/api/v1/requirement-extractions/{failed['extraction_id']}").json() == failed
    provider.error = None
    assert (
        client.post("/api/v1/requirement-extractions", json={"job_description": "Python"}).json()[
            "status"
        ]
        == "completed"
    )
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(RequirementExtraction)) == 2
        assert session.scalar(select(func.count()).select_from(JobRequirement)) == 1


def test_invalid_input_and_unknown_ids_do_not_call_model(extraction_api):
    client, provider, _ = extraction_api
    for body in [
        {},
        {"job_description": " "},
        {"job_description": "x" * 8001},
        {"job_description": "Python", "model": "remote"},
        {"job_description": 123},
    ]:
        assert client.post("/api/v1/requirement-extractions", json=body).status_code == 422
    assert client.get(f"/api/v1/requirement-extractions/{uuid4()}").status_code == 404
    assert client.get("/api/v1/requirement-extractions/bad").status_code == 422
    assert not provider.calls


def test_database_failure_is_redacted_and_skips_model():
    app = create_app(
        Settings(
            _env_file=None,
            database_url="postgresql+psycopg://invalid:PRIVATE@127.0.0.1:1/no?connect_timeout=1",
        )
    )
    provider = FakeProvider()
    app.state.requirement_provider = provider
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/requirement-extractions", json={"job_description": "Python"}
        )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "storage_unavailable"
    assert "PRIVATE" not in response.text
    assert not provider.calls


def test_failed_child_insert_rolls_back_entire_extraction(postgres):
    engine, _, _ = postgres
    result = extract_requirements("Python", Settings(_env_file=None), FakeProvider())
    duplicate = result.requirements[0].model_copy(deep=True)
    duplicate.requirement_id = uuid4()
    result.requirements.append(duplicate)
    factory = sessionmaker(engine)
    with pytest.raises(IntegrityError), factory.begin() as session:
        save_extraction(session, result)
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(RequirementExtraction)) == 0
        assert session.scalar(select(func.count()).select_from(JobRequirement)) == 0


@pytest.mark.parametrize("format", ["json", "raw_json", "plain", "bom_plain"])
def test_input_normalization_preserves_persisted_text_and_citations(extraction_api, format):
    client, provider, _ = extraction_api
    requirements, ignored = [], []
    for line in source_lines(PLAIN_JD):
        if line.number in {1, 4}:
            ignored.append(
                {
                    "source": {"line": line.number, "quote": line.text},
                    "reason": "context",
                    "explanation": "Priority heading.",
                }
            )
        else:
            requirements.append(
                candidate(
                    line.text,
                    line=line.number,
                    category="soft_skill" if line.number == 3 else "technical",
                    priority="preferred" if line.number == 5 else "required",
                    verifiability="not_reliably_verifiable"
                    if line.number == 3
                    else "potentially_verifiable",
                )
            )
    provider.payload = {"requirements": requirements, "ignored": ignored}
    if format == "json":
        response = client.post(
            "/api/v1/requirement-extractions", json={"job_description": PLAIN_JD}
        )
    else:
        body = raw_json(PLAIN_JD) if format == "raw_json" else PLAIN_JD.encode()
        if format == "bom_plain":
            body = b"\xef\xbb\xbf" + body
        response = client.post(
            "/api/v1/requirement-extractions",
            content=body,
            headers={"Content-Type": "application/json" if format == "raw_json" else "text/plain"},
        )
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["status"] == "completed"
    assert result["job_description"] == PLAIN_JD
    assert len(result["requirements"]) == 3
    assert result["coverage"]["coverage_complete"]
    for requirement in result["requirements"]:
        for source in requirement["sources"]:
            assert PLAIN_JD[source["start_char"] : source["end_char"]] == source["quote"]
    assert client.get(f"/api/v1/requirement-extractions/{result['extraction_id']}").json() == result
    assert len(provider.calls) == 1
