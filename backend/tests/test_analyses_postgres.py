import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.core.config import Settings
from app.db.models import AnalysisJob
from app.main import create_app

pytestmark = pytest.mark.postgres
BODY = {
    "repository_url": "https://github.com/Example/Project.git/",
    "job_description": "Build HTTP APIs.\r\nUse café data and 日本語 labels.",
}


@pytest.fixture
def analysis_api(postgres):
    engine, _, url = postgres
    app = create_app(
        Settings(_env_file=None, database_url=url.render_as_string(hide_password=False))
    )

    class ForbiddenInference:
        def generate(self, *args, **kwargs):
            pytest.fail("Job submission must not run a model.")

        def encode(self, *args, **kwargs):
            pytest.fail("Job submission must not generate embeddings.")

    app.state.requirement_provider = ForbiddenInference()
    app.state.assessment_provider = ForbiddenInference()
    app.state.embedder = ForbiddenInference()
    with TestClient(app) as client:
        yield client, app, engine


def test_submission_returns_persisted_queued_job_without_inference(analysis_api):
    client, app, _ = analysis_api
    response = client.post("/api/v1/analyses", json=BODY)
    assert response.status_code == 202, response.text
    data = response.json()
    assert data["status"] == "queued"
    assert data["repository_url"] == "https://github.com/example/project"
    assert data["jd_hash"] == hashlib.sha256(BODY["job_description"].encode()).hexdigest()
    assert data["completed_at"] is None and data["error"] is None
    assert response.headers["Location"] == f"/api/v1/analyses/{data['analysis_id']}"
    assert client.get(response.headers["Location"]).json() == data
    assert BODY["job_description"] not in response.text
    with app.state.session_factory() as session:
        row = session.get(AnalysisJob, UUID(data["analysis_id"]))
        assert row.job_description == BODY["job_description"]
        assert (
            row.execution_configuration["assessment"]["prompt_version"] == "evidence-assessment-v8"
        )
        assert "github_token" not in row.execution_configuration
        assert "database_url" not in row.execution_configuration


def test_idempotency_key_replay_is_stable_across_app_processes(analysis_api):
    client, app, _ = analysis_api
    headers = {"Idempotency-Key": "client-task-1"}
    first = client.post("/api/v1/analyses", json=BODY, headers=headers)
    app2 = create_app(app.state.settings)
    with TestClient(app2) as other:
        replay = other.post(
            "/api/v1/analyses",
            json={**BODY, "repository_url": "https://github.com/example/project"},
            headers=headers,
        )
    assert first.status_code == replay.status_code == 202
    assert replay.json() == first.json()
    with app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(AnalysisJob)) == 1
        row = session.scalar(select(AnalysisJob))
        assert row.idempotency_key_hash == hashlib.sha256(b"client-task-1").hexdigest()


def test_same_key_different_input_is_a_conflict(analysis_api):
    client, app, _ = analysis_api
    headers = {"Idempotency-Key": "same-key"}
    client.post("/api/v1/analyses", json=BODY, headers=headers)
    for changes in [
        {"job_description": "Different private input."},
        {"repository_url": "https://github.com/another/repo"},
    ]:
        response = client.post("/api/v1/analyses", json={**BODY, **changes}, headers=headers)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "idempotency_conflict"
        assert "private" not in response.text
    with app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(AnalysisJob)) == 1


def test_repeated_input_without_key_creates_separate_jobs(analysis_api):
    client, _, _ = analysis_api
    responses = [client.post("/api/v1/analyses", json=BODY) for _ in range(2)]
    assert all(r.status_code == 202 for r in responses)
    assert responses[0].json()["analysis_id"] != responses[1].json()["analysis_id"]


def test_concurrent_duplicate_requests_insert_one_job(analysis_api):
    _, app, _ = analysis_api

    def submit(_):
        other = create_app(app.state.settings)
        with TestClient(other) as client:
            response = client.post(
                "/api/v1/analyses", json=BODY, headers={"Idempotency-Key": "concurrent"}
            )
            assert response.status_code == 202, response.text
            return response.json()["analysis_id"]

    with ThreadPoolExecutor(max_workers=4) as executor:
        ids = list(executor.map(submit, range(4)))
    assert len(set(ids)) == 1
    with app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(AnalysisJob)) == 1


def test_queue_cap_is_atomic_and_idempotent_replays_still_work(analysis_api):
    client, app, _ = analysis_api
    app.state.settings.analysis_max_pending_jobs = 1
    first = client.post("/api/v1/analyses", json=BODY, headers={"Idempotency-Key": "admitted"})

    def submit(i):
        with TestClient(create_app(app.state.settings)) as other:
            return other.post(
                "/api/v1/analyses", json=BODY, headers={"Idempotency-Key": f"later-{i}"}
            ).status_code

    with ThreadPoolExecutor(max_workers=3) as executor:
        assert list(executor.map(submit, range(3))) == [429, 429, 429]
    assert (
        client.post("/api/v1/analyses", json=BODY, headers={"Idempotency-Key": "admitted"}).json()
        == first.json()
    )
    with app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(AnalysisJob)) == 1


def test_concurrent_submissions_respect_last_queue_slot(analysis_api):
    _, app, _ = analysis_api
    app.state.settings.analysis_max_pending_jobs = 1

    def submit(_):
        with TestClient(create_app(app.state.settings)) as client:
            return client.post("/api/v1/analyses", json=BODY).status_code

    with ThreadPoolExecutor(max_workers=3) as executor:
        assert sorted(executor.map(submit, range(3))) == [202, 429, 429]


def test_submission_rate_uses_database_time_and_replays_are_free(analysis_api):
    client, app, _ = analysis_api
    app.state.settings.analysis_submissions_per_minute = 1
    headers = {"Idempotency-Key": "first"}
    first = client.post("/api/v1/analyses", json=BODY, headers=headers)
    assert client.post("/api/v1/analyses", json=BODY).status_code == 429
    assert client.post("/api/v1/analyses", json=BODY, headers=headers).json() == first.json()
    with app.state.session_factory.begin() as session:
        job = session.scalar(select(AnalysisJob))
        job.created_at = session.scalar(select(func.clock_timestamp())) - timedelta(seconds=61)
    assert client.post("/api/v1/analyses", json=BODY).status_code == 202


@pytest.mark.parametrize(
    "changes",
    [
        {"repository_url": "http://127.0.0.1/repo"},
        {"repository_url": "https://github.com/a/b?token=PRIVATE"},
        {"job_description": " "},
        {"job_description": "x" * 8001},
        {"job_description": "x\0PRIVATE"},
        {"job_description": ["PRIVATE"]},
        {"status": "completed"},
    ],
)
def test_invalid_input_does_not_enqueue_or_echo_secrets(analysis_api, changes):
    client, app, _ = analysis_api
    response = client.post("/api/v1/analyses", json={**BODY, **changes})
    assert response.status_code == 422, response.text
    assert "PRIVATE" not in response.text
    with app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(AnalysisJob)) == 0


@pytest.mark.parametrize("key", ["x" * 129, "contains spaces", "bad/key", ""])
def test_invalid_idempotency_keys_are_rejected(analysis_api, key):
    client, _, _ = analysis_api
    assert (
        client.post("/api/v1/analyses", json=BODY, headers={"Idempotency-Key": key}).status_code
        == 422
    )


def test_unknown_and_invalid_analysis_ids_are_distinct(analysis_api):
    client, _, _ = analysis_api
    assert client.get(f"/api/v1/analyses/{uuid4()}").status_code == 404
    assert client.get("/api/v1/analyses/not-a-uuid").status_code == 422


def test_storage_failure_is_sanitized_and_rolls_back(analysis_api):
    client, app, _ = analysis_api
    with app.state.session_factory.begin() as session:
        session.execute(text("ALTER TABLE analyses ADD CONSTRAINT private_reject CHECK(false)"))
    response = client.post("/api/v1/analyses", json=BODY)
    assert response.status_code == 503
    assert "private_reject" not in response.text
    with app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(AnalysisJob)) == 0
