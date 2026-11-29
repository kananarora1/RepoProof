import copy
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from app.db.models import AnalysisReportRecord, RepositoryFile
from app.services.requirements.provider import GenerationError
from tests.test_worker_pipeline_postgres import enqueue, run
from tests.test_worker_pipeline_postgres import pipeline as pipeline

pytestmark = pytest.mark.postgres


def test_report_is_persisted_complete_and_does_not_repeat_inference(pipeline):
    client, factory, _, embedder, provider, _, _ = pipeline
    job_id = enqueue(client, 7)
    assert run(pipeline)
    before = provider.proposals, provider.extractions, len(embedder.batches)
    response = client.get(f"/api/v1/analyses/{job_id}/report")
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["status"] == "completed" and report["schema_version"] == "analysis-report-v1"
    assert report["repository_name"] == "o/r" and report["commit_sha"] == "a" * 40
    assert report["coverage"]["requirement_count"] == report["coverage"]["assessed_count"] == 7
    assert report["coverage"]["not_processed_count"] == 0
    assert len(report["requirements"]) == 7 and len(report["provenance"]["assessment_runs"]) == 3
    assert report["provenance"]["model_digest"] == "a" * 64
    assert report["summary_method"] == "source_excerpt" and report["job_description_excerpt"]
    for item in report["requirements"]:
        assert item["assessment"]["requirement_id"] == item["requirement"]["requirement_id"]
        citation = item["assessment"]["citations"][0]
        assert citation["commit_sha"] == report["commit_sha"]
        assert citation["quote"] == "HTTP handler accepts requests\r\nreturn JSON;\r\n"
        assert "basis" in item["assessment"]["conditions"][0]
    assert client.get(f"/api/v1/analyses/{job_id}/report").json() == report
    assert before == (provider.proposals, provider.extractions, len(embedder.batches))
    with factory() as session:
        assert session.get(AnalysisReportRecord, job_id).payload == report


def test_pending_report_unknown_id_and_invalid_id_are_distinct(pipeline):
    client, *_ = pipeline
    job_id = enqueue(client)
    assert client.get(f"/api/v1/analyses/{job_id}/report").status_code == 409
    assert client.get(f"/api/v1/analyses/{uuid4()}/report").status_code == 404
    assert client.get("/api/v1/analyses/not-a-uuid/report").status_code == 422


def test_failed_report_never_publishes_earlier_successful_evidence(pipeline):
    client, _, _, _, provider, _, _ = pipeline
    job_id = enqueue(client)
    provider.assessment_digest = "b" * 64
    assert run(pipeline)
    response = client.get(f"/api/v1/analyses/{job_id}/report")
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["status"] == "failed" and report["error"]["code"] == "llm_model_changed"
    assert report["requirements"] == [] and report["coverage"]["assessed_count"] == 0
    assert report["commit_sha"] == "a" * 40


@pytest.mark.parametrize("corruption", ["payload", "hash", "source"])
def test_report_rejects_payload_checksum_or_source_corruption(pipeline, corruption):
    client, factory, *_ = pipeline
    job_id = enqueue(client)
    assert run(pipeline)
    with factory.begin() as session:
        record = session.get(AnalysisReportRecord, job_id)
        if corruption == "hash":
            record.content_hash = "0" * 64
        elif corruption == "payload":
            value = copy.deepcopy(record.payload)
            value["requirements"][0]["assessment"]["explanation"] = "PRIVATE invented claim"
            record.payload = value
        else:
            session.scalar(select(RepositoryFile)).content_text = "PRIVATE changed source"
    response = client.get(f"/api/v1/analyses/{job_id}/report")
    assert response.status_code == 409 and "PRIVATE" not in response.text


def test_failed_attempt_report_is_still_available_when_sources_are_corrupt(pipeline):
    client, factory, settings, _, provider, _, _ = pipeline
    settings.worker_max_attempts = 1
    job_id = enqueue(client)
    provider.error = GenerationError("llm_unavailable", "PRIVATE")
    assert run(pipeline)
    with factory.begin() as session:
        session.scalar(select(RepositoryFile)).content_text = "bad source"
    response = client.get(f"/api/v1/analyses/{job_id}/report")
    assert response.status_code == 200
    assert response.json()["status"] == "failed" and response.json()["requirements"] == []


def test_report_storage_error_is_sanitized(pipeline):
    client, factory, *_ = pipeline
    job_id = enqueue(client)
    assert run(pipeline)
    with factory.begin() as session:
        session.execute(text("ALTER TABLE analysis_reports RENAME TO private_missing_reports"))
    response = client.get(f"/api/v1/analyses/{job_id}/report")
    assert response.status_code == 503 and "private_missing" not in response.text


def test_report_retains_abstention_and_condition_limitations(pipeline):
    client, _, _, _, provider, _, _ = pipeline
    job_id = enqueue(client)
    provider.abstain = True
    assert run(pipeline)
    report = client.get(f"/api/v1/analyses/{job_id}/report").json()
    assert report["status"] == "completed_with_limitations"
    assert report["requirements"][0]["assessment"]["classification"] == "uncertain"
    assert report["requirements"][0]["assessment"]["warnings"]
    assert report["limitations"]
