from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.db.models import (
    AnalysisJob,
    AnalysisReportRecord,
    AnalysisSourceRef,
    RepositoryIndex,
    RepositorySnapshot,
)
from app.main import create_app
from app.services.requirements.provider import GenerationError
from tests.test_worker_pipeline_postgres import counts, enqueue, run, state
from tests.test_worker_pipeline_postgres import pipeline as pipeline

pytestmark = pytest.mark.postgres


def failed_job(pipeline):
    client, _, settings, _, provider, _, _ = pipeline
    settings.worker_max_attempts = 1
    job_id = enqueue(client)
    provider.error = GenerationError("llm_unavailable", "private details")
    assert run(pipeline)
    assert state(pipeline, job_id)["can_retry"]
    return job_id


def test_retry_creates_fresh_job_and_preserves_failed_attempt_and_report(pipeline):
    client, _, _, _, _, _, _ = pipeline
    parent = failed_job(pipeline)
    previous = client.get(f"/api/v1/analyses/{parent}/report").json()
    headers = {"Idempotency-Key": "manual-retry"}
    response = client.post(f"/api/v1/analyses/{parent}/retry", headers=headers)
    assert response.status_code == 202, response.text
    child = response.json()
    assert child["retry_of_id"] == str(parent) and child["analysis_id"] != str(parent)
    assert child["attempts"] == 0 and child["status"] == "queued"
    assert client.post(f"/api/v1/analyses/{parent}/retry", headers=headers).json() == child
    assert run(pipeline)
    assert state(pipeline, child["analysis_id"])["status"] == "completed"
    assert client.get(f"/api/v1/analyses/{parent}/report").json() == previous


def test_concurrent_retry_replays_are_deduplicated(pipeline):
    _, _, settings, *_ = pipeline
    parent = failed_job(pipeline)

    def retry(_):
        with TestClient(create_app(settings)) as client:
            response = client.post(
                f"/api/v1/analyses/{parent}/retry", headers={"Idempotency-Key": "same-retry"}
            )
            assert response.status_code == 202, response.text
            return response.json()["analysis_id"]

    with ThreadPoolExecutor(max_workers=3) as pool:
        assert len(set(pool.map(retry, range(3)))) == 1


def test_retry_respects_queue_limits_and_rejects_nonrecoverable_states(pipeline):
    client, _, settings, _, provider, _, _ = pipeline
    queued = enqueue(client)
    assert client.post(f"/api/v1/analyses/{queued}/retry").status_code == 409
    assert run(pipeline)
    assert client.post(f"/api/v1/analyses/{queued}/retry").status_code == 409
    parent = failed_job(pipeline)
    settings.analysis_max_pending_jobs = 1
    enqueue(client)
    assert client.post(f"/api/v1/analyses/{parent}/retry").status_code == 429
    assert client.post(f"/api/v1/analyses/{uuid4()}/retry").status_code == 404
    assert (
        client.post(f"/api/v1/analyses/{parent}/retry", json={"model": "other"}).status_code == 422
    )


def test_invalid_output_is_not_marked_recoverable(pipeline):
    client, _, _, _, provider, _, _ = pipeline
    job_id = enqueue(client)
    provider.error = GenerationError("invalid_extraction", "private")
    assert run(pipeline)
    assert not state(pipeline, job_id)["can_retry"]
    assert client.post(f"/api/v1/analyses/{job_id}/retry").status_code == 409


def test_delete_last_analysis_removes_owned_jds_reports_and_sources(pipeline):
    client, factory, *_ = pipeline
    job_id = enqueue(client)
    assert run(pipeline)
    assert client.delete(f"/api/v1/analyses/{job_id}").status_code == 204
    assert client.get(f"/api/v1/analyses/{job_id}").status_code == 404
    assert client.get(f"/api/v1/analyses/{job_id}/report").status_code == 404
    assert counts(factory) == (0, 0, 0, 0)
    with factory() as session:
        for model in (AnalysisJob, AnalysisSourceRef, AnalysisReportRecord):
            assert session.scalar(select(func.count()).select_from(model)) == 0
    assert client.delete(f"/api/v1/analyses/{job_id}").status_code == 404


def test_shared_sources_survive_until_last_analysis_is_deleted(pipeline):
    client, factory, *_ = pipeline
    first, second = enqueue(client), enqueue(client)
    assert run(pipeline) and run(pipeline)
    assert counts(factory) == (1, 1, 2, 2)
    assert client.delete(f"/api/v1/analyses/{first}").status_code == 204
    assert counts(factory) == (1, 1, 1, 1)
    assert client.get(f"/api/v1/analyses/{second}/report").status_code == 200
    assert client.delete(f"/api/v1/analyses/{second}").status_code == 204
    assert counts(factory) == (0, 0, 0, 0)


def test_delete_removes_all_automatic_retry_artifacts(pipeline):
    client, factory, _, _, provider, _, _ = pipeline
    job_id = enqueue(client)
    provider.error = GenerationError("llm_unavailable", "private")
    assert run(pipeline)
    with factory.begin() as session:
        session.get(AnalysisJob, job_id).next_attempt_at = func.clock_timestamp()
    assert run(pipeline)
    assert counts(factory) == (1, 1, 2, 1)
    assert client.delete(f"/api/v1/analyses/{job_id}").status_code == 204
    assert counts(factory) == (0, 0, 0, 0)


def test_delete_queued_job_and_unknown_ids(pipeline):
    client, *_ = pipeline
    job_id = enqueue(client)
    assert client.delete(f"/api/v1/analyses/{job_id}").status_code == 204
    assert not run(pipeline)
    assert client.delete(f"/api/v1/analyses/{uuid4()}").status_code == 404
    assert client.delete("/api/v1/analyses/bad").status_code == 422


def test_deletion_during_generation_fences_all_late_writes(pipeline):
    client, factory, _, _, provider, _, _ = pipeline
    job_id = enqueue(client)
    generate = provider.generate

    def delete_during_call(*args, **kwargs):
        result = generate(*args, **kwargs)
        assert client.delete(f"/api/v1/analyses/{job_id}").status_code == 204
        return result

    provider.generate = delete_during_call
    assert run(pipeline)
    assert counts(factory) == (0, 0, 0, 0)
    assert state(pipeline, job_id)["error"]["code"] == "analysis_not_found"


def test_deleting_parent_does_not_delete_its_explicit_retry(pipeline):
    client, _, *_ = pipeline
    parent = failed_job(pipeline)
    child = client.post(f"/api/v1/analyses/{parent}/retry").json()["analysis_id"]
    assert client.delete(f"/api/v1/analyses/{parent}").status_code == 204
    assert run(pipeline)
    assert state(pipeline, child)["status"] == "completed"


def test_preexisting_standalone_sources_are_preserved(pipeline):
    client, factory, *_ = pipeline
    job_id = enqueue(client)
    assert run(pipeline)
    with factory.begin() as session:
        session.scalar(select(RepositorySnapshot)).analysis_managed = False
        session.scalar(select(RepositoryIndex)).analysis_managed = False
    assert client.delete(f"/api/v1/analyses/{job_id}").status_code == 204
    assert counts(factory) == (1, 1, 0, 0)


def test_delete_failure_rolls_back_and_sanitizes_error(pipeline):
    client, factory, *_ = pipeline
    job_id = enqueue(client)
    assert run(pipeline)
    with factory.begin() as session:
        session.execute(
            text(
                "CREATE FUNCTION private_reject_delete() RETURNS trigger LANGUAGE plpgsql "
                "AS $$ BEGIN RAISE EXCEPTION 'PRIVATE'; END; $$"
            )
        )
        session.execute(
            text(
                "CREATE TRIGGER reject_delete BEFORE DELETE ON analyses FOR EACH ROW "
                "EXECUTE FUNCTION private_reject_delete()"
            )
        )
    response = client.delete(f"/api/v1/analyses/{job_id}")
    assert response.status_code == 503 and "PRIVATE" not in response.text
    assert counts(factory) == (1, 1, 1, 1)
    assert client.get(f"/api/v1/analyses/{job_id}/report").status_code == 200
