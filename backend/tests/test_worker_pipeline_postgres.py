import copy
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event, get_ident
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.db.models import (
    AnalysisJob,
    EvidenceAssessmentRun,
    RepositoryIndex,
    RepositorySnapshot,
    RequirementExtraction,
)
from app.db.worker import claim_next
from app.main import create_app
from app.services.analysis.pipeline import AnalysisPipeline
from app.services.requirements.provider import GenerationError, GenerationResult
from app.worker import run_once
from tests.fakes import FakeEmbedder
from tests.test_assessment_service import proposal, review

pytestmark = pytest.mark.postgres


class PipelineProvider:
    """Scripted outputs verify pipeline wiring, not real model quality."""

    def __init__(self):
        self.extractions = self.proposals = 0
        self.error = None
        self.assessment_error = None
        self.assessment_digest = "a" * 64
        self.abstain = False
        self.checked_out_by_thread = None

    def generate(self, system, user, schema, *, deadline=None):
        # Heartbeat may briefly borrow its own connection. The pipeline thread must not.
        if self.checked_out_by_thread is not None:
            assert self.checked_out_by_thread[get_ident()] == 0
        payload = json.loads(user)
        if "source_lines" in payload:
            self.extractions += 1
            if self.error:
                error, self.error = self.error, None
                raise error
            result = {
                "requirements": [
                    {"s": [line["line"]], "c": "R", "p": "U", "v": "P", "k": []}
                    for line in payload["source_lines"]
                ],
                "ignored": [],
            }
            digest = "a" * 64
        elif "claim" in payload or "proposed_classification" in payload:
            result = review("unsupported" if self.abstain else "consistent")
            digest = self.assessment_digest
        else:
            self.proposals += 1
            if self.assessment_error:
                error, self.assessment_error = self.assessment_error, None
                raise error
            result, digest = proposal(), self.assessment_digest
        return GenerationResult(json.dumps(result), {"model_digest": digest})


@pytest.fixture
def pipeline(postgres, repository_client):
    engine, _, url = postgres
    settings = Settings(_env_file=None, database_url=url.render_as_string(hide_password=False))
    factory = sessionmaker(engine, expire_on_commit=False)
    github, requests = repository_client(
        {"src/handler.custom": b"HTTP handler accepts requests\r\nreturn JSON;\r\n"}
    )
    provider, embedder = PipelineProvider(), FakeEmbedder()
    checked_out, owners = Counter(), {}

    def checkout(_, record, __):
        thread = get_ident()
        owners[id(record)] = thread
        checked_out[thread] += 1

    def checkin(_, record):
        thread = owners.pop(id(record), None)
        if thread is not None:
            checked_out[thread] -= 1

    event.listen(engine, "checkout", checkout)
    event.listen(engine, "checkin", checkin)
    provider.checked_out_by_thread = checked_out
    app = create_app(settings)
    try:
        with TestClient(app) as client:
            yield client, factory, settings, embedder, provider, github.http._transport, requests
    finally:
        github.http.close()
        event.remove(engine, "checkout", checkout)
        event.remove(engine, "checkin", checkin)


def enqueue(client, count=1):
    response = client.post(
        "/api/v1/analyses",
        json={
            "repository_url": "https://github.com/o/r",
            "job_description": "\n".join(
                f"Handle HTTP requests for endpoint {i}." for i in range(count)
            ),
        },
    )
    assert response.status_code == 202, response.text
    return UUID(response.json()["analysis_id"])


def run(pipeline):
    _, factory, settings, embedder, provider, transport, _ = pipeline
    return run_once(factory, settings, embedder, provider, github_transport=transport)


def state(pipeline, job_id):
    return pipeline[0].get(f"/api/v1/analyses/{job_id}").json()


def counts(factory):
    with factory() as session:
        return tuple(
            session.scalar(select(func.count()).select_from(model))
            for model in (
                RepositorySnapshot,
                RepositoryIndex,
                RequirementExtraction,
                EvidenceAssessmentRun,
            )
        )


def test_full_pipeline_processes_all_requirements_and_reads_saved_artifacts(pipeline):
    client, factory, _, _, provider, _, _ = pipeline
    job_id = enqueue(client, 7)
    assert run(pipeline)
    result = state(pipeline, job_id)
    assert result["status"] == "completed"
    assert result["attempts"] == 1 and result["completed_at"]
    assert provider.extractions == 1 and provider.proposals == 7
    ids = []
    for run_id in result["artifacts"]["assessment_run_ids"]:
        saved = client.get(f"/api/v1/evidence-assessments/{run_id}")
        assert saved.status_code == 200, saved.text
        ids.extend(a["requirement_id"] for a in saved.json()["assessments"])
        assert all(a["classification"] == "direct_evidence" for a in saved.json()["assessments"])
    extracted = client.get(
        f"/api/v1/requirement-extractions/{result['artifacts']['extraction_id']}"
    ).json()
    assert ids == [r["requirement_id"] for r in extracted["requirements"]]
    assert counts(factory) == (1, 1, 1, 3)
    assert not run(pipeline)


def test_two_jobs_complete_and_reuse_only_compatible_commit_pinned_index(pipeline):
    client, factory, _, _, _, _, _ = pipeline
    ids = [enqueue(client) for _ in range(2)]
    assert run(pipeline) and run(pipeline)
    results = [state(pipeline, job_id) for job_id in ids]
    assert all(r["status"] == "completed" for r in results)
    assert results[0]["artifacts"]["index_id"] == results[1]["artifacts"]["index_id"]
    assert results[0]["artifacts"]["snapshot_id"] == results[1]["artifacts"]["snapshot_id"]
    assert counts(factory) == (1, 1, 2, 2)


class SimulatedCrash(BaseException):
    pass


@pytest.mark.parametrize(
    "checkpoint_key", ["snapshot_id", "index_id", "extraction_id", "assessment_runs"]
)
def test_crash_resumes_saved_stages_without_duplicate_results(pipeline, checkpoint_key):
    client, factory, settings, embedder, provider, transport, requests = pipeline
    job_id = enqueue(client, 4)

    class CrashingPipeline(AnalysisPipeline):
        def write(self, status, save=None):
            super().write(status, save)
            if checkpoint_key in self.checkpoint:
                raise SimulatedCrash

    claim = claim_next(factory, settings)
    with pytest.raises(SimulatedCrash):
        CrashingPipeline(factory, settings, embedder, provider, github_transport=transport).run(
            claim
        )
    network_count = len(requests)
    with factory.begin() as session:
        session.get(AnalysisJob, job_id).lease_expires_at = session.scalar(
            select(func.clock_timestamp())
        ) - timedelta(seconds=1)
    assert run(pipeline)
    assert state(pipeline, job_id)["status"] == "completed"
    assert state(pipeline, job_id)["attempts"] == 2
    assert counts(factory) == (1, 1, 1, 2)
    assert provider.extractions == 1 and provider.proposals == 4
    assert len(requests) == network_count


def test_transient_extraction_failure_retries_without_refetching_or_reindexing(pipeline):
    client, factory, _, _, provider, _, requests = pipeline
    job_id = enqueue(client)
    provider.error = GenerationError("llm_unavailable", "PRIVATE token")
    assert run(pipeline)
    result = state(pipeline, job_id)
    assert result["status"] == "queued" and result["retry_at"]
    assert result["error"]["code"] == "llm_unavailable" and result["error"]["retryable"]
    assert "PRIVATE" not in json.dumps(result)
    network_count = len(requests)
    with factory.begin() as session:
        session.get(AnalysisJob, job_id).next_attempt_at = func.clock_timestamp()
    assert run(pipeline)
    assert state(pipeline, job_id)["status"] == "completed"
    assert counts(factory) == (1, 1, 2, 1)
    assert provider.extractions == 2 and len(requests) == network_count


def test_model_digest_change_between_extraction_and_verification_is_terminal(pipeline):
    client, _, _, _, provider, _, _ = pipeline
    job_id = enqueue(client)
    provider.assessment_digest = "b" * 64
    assert run(pipeline)
    result = state(pipeline, job_id)
    assert result["status"] == "failed" and result["error"]["code"] == "llm_model_changed"
    assert not result["error"]["retryable"]
    for run_id in result["artifacts"]["assessment_run_ids"]:
        run_result = client.get(f"/api/v1/evidence-assessments/{run_id}").json()
        assert all(not a["citations"] for a in run_result["assessments"])


def test_abstention_propagates_to_terminal_limitations(pipeline):
    client, _, _, _, provider, _, _ = pipeline
    job_id = enqueue(client)
    provider.abstain = True
    assert run(pipeline)
    assert state(pipeline, job_id)["status"] == "completed_with_limitations"


def test_invalid_extraction_is_failed_without_automatic_quality_retries(pipeline):
    client, _, _, _, provider, _, _ = pipeline
    job_id = enqueue(client)
    provider.error = GenerationError("invalid_extraction", "PRIVATE output")
    assert run(pipeline)
    result = state(pipeline, job_id)
    assert result["status"] == "failed" and not result["error"]["retryable"]
    assert result["artifacts"]["last_failed_extraction_id"]
    assert provider.extractions == 1


def test_configuration_drift_fails_before_network_or_inference(pipeline):
    client, _, settings, _, provider, _, requests = pipeline
    job_id = enqueue(client)
    settings.ollama_model = "different:7b"
    assert run(pipeline)
    result = state(pipeline, job_id)
    assert (
        result["status"] == "failed" and result["error"]["code"] == "analysis_configuration_changed"
    )
    assert not requests and provider.extractions == 0


def test_stage_storage_failure_does_not_commit_orphan_results_or_checkpoint(pipeline):
    client, factory, _, _, _, _, _ = pipeline
    job_id = enqueue(client)
    with factory.begin() as session:
        session.execute(
            text("ALTER TABLE requirement_extractions ADD CONSTRAINT private_reject CHECK(false)")
        )
    assert run(pipeline)
    result = state(pipeline, job_id)
    assert result["status"] == "queued" and result["error"]["code"] == "storage_unavailable"
    assert "extraction_id" not in result["artifacts"]
    assert counts(factory) == (1, 1, 0, 0)


def test_failed_assessment_save_reuses_checkpointed_retrieval_on_retry(pipeline):
    client, factory, _, embedder, _, _, _ = pipeline
    job_id = enqueue(client)
    with factory.begin() as session:
        session.execute(
            text("ALTER TABLE evidence_assessments ADD CONSTRAINT private_reject CHECK(false)")
        )
    assert run(pipeline)
    assert state(pipeline, job_id)["error"]["code"] == "storage_unavailable"
    assert counts(factory) == (1, 1, 1, 0)
    embeddings_before = len(embedder.batches)
    with factory.begin() as session:
        session.execute(text("ALTER TABLE evidence_assessments DROP CONSTRAINT private_reject"))
        session.get(AnalysisJob, job_id).next_attempt_at = func.clock_timestamp()
    assert run(pipeline)
    assert state(pipeline, job_id)["status"] == "completed"
    assert counts(factory) == (1, 1, 1, 1)
    assert len(embedder.batches) == embeddings_before


def test_expiry_during_generation_prevents_stale_result_publication(pipeline):
    client, factory, settings, embedder, provider, transport, _ = pipeline
    job_id = enqueue(client)
    generate = provider.generate
    recovered = []

    def expire_during_call(*args, **kwargs):
        result = generate(*args, **kwargs)
        if not recovered:
            with factory.begin() as session:
                session.get(AnalysisJob, job_id).lease_expires_at = session.scalar(
                    select(func.clock_timestamp())
                ) - timedelta(seconds=1)
            recovered.append(claim_next(factory, settings))
        return result

    provider.generate = expire_during_call
    assert run(pipeline)
    assert counts(factory) == (1, 1, 0, 0)
    assert state(pipeline, job_id)["attempts"] == 2
    provider.generate = generate
    AnalysisPipeline(factory, settings, embedder, provider, github_transport=transport).run(
        recovered[0]
    )
    assert state(pipeline, job_id)["status"] == "completed"
    assert counts(factory) == (1, 1, 1, 1)


def test_transient_assessment_error_retries_without_repeating_extraction(pipeline):
    client, factory, _, _, provider, _, _ = pipeline
    job_id = enqueue(client)
    provider.assessment_error = GenerationError("llm_unavailable", "PRIVATE")
    assert run(pipeline)
    assert state(pipeline, job_id)["status"] == "queued"
    with factory.begin() as session:
        session.get(AnalysisJob, job_id).next_attempt_at = func.clock_timestamp()
    assert run(pipeline)
    assert state(pipeline, job_id)["status"] == "completed"
    assert provider.extractions == 1
    assert counts(factory) == (1, 1, 1, 2)


def test_mixed_failed_assessments_remain_visible_as_limitations(pipeline):
    client, _, _, _, provider, _, _ = pipeline
    job_id = enqueue(client, 3)
    provider.assessment_error = GenerationError("invalid_output", "PRIVATE")
    assert run(pipeline)
    result = state(pipeline, job_id)
    assert result["status"] == "completed_with_limitations"
    saved = client.get(
        f"/api/v1/evidence-assessments/{result['artifacts']['assessment_run_ids'][0]}"
    ).json()
    assert [a["status"] for a in saved["assessments"]] == ["failed", "completed", "completed"]


def test_concurrent_workers_complete_jobs_without_duplicate_indexes(pipeline):
    client, factory, settings, embedder, _, transport, _ = pipeline
    ids = [enqueue(client) for _ in range(2)]

    def execute(_):
        return run_once(factory, settings, embedder, PipelineProvider(), github_transport=transport)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(pool.map(execute, range(2)))
    assert all(state(pipeline, job_id)["status"] == "completed" for job_id in ids)
    assert counts(factory) == (1, 1, 2, 2)


def test_maximum_extraction_size_is_processed_without_truncation(pipeline):
    client, factory, _, _, provider, _, _ = pipeline
    job_id = enqueue(client, 60)
    assert run(pipeline)
    result = state(pipeline, job_id)
    assert result["status"] == "completed"
    assert len(result["artifacts"]["assessment_run_ids"]) == 20
    assert provider.proposals == 60
    assert counts(factory) == (1, 1, 1, 20)


def test_long_extracted_requirement_fails_explicitly_without_silent_truncation(pipeline):
    client, _, _, _, provider, _, _ = pipeline
    response = client.post(
        "/api/v1/analyses",
        json={
            "repository_url": "https://github.com/o/r",
            "job_description": "Handle HTTP requests " + "x" * 2000,
        },
    )
    assert response.status_code == 202
    job_id = UUID(response.json()["analysis_id"])
    assert run(pipeline)
    result = state(pipeline, job_id)
    assert result["status"] == "failed" and result["error"]["code"] == "requirement_text_budget"
    assert result["artifacts"]["extraction_id"] and provider.proposals == 0


def test_heartbeats_continue_while_provider_is_running(pipeline, monkeypatch):
    import app.worker as worker

    client, factory, settings, _, provider, _, _ = pipeline
    job_id = enqueue(client)
    settings.worker_lease_seconds = 10
    settings.worker_heartbeat_seconds = 0.1
    generation_started, renewed = Event(), Event()
    original_heartbeat, generate = worker.heartbeat, provider.generate
    heartbeats = []

    def heartbeat(*args):
        value = original_heartbeat(*args)
        if generation_started.is_set():
            heartbeats.append(value)
            if len(heartbeats) >= 2:
                renewed.set()
        return value

    def slow_generation(*args, **kwargs):
        generation_started.set()
        assert renewed.wait(3)
        return generate(*args, **kwargs)

    monkeypatch.setattr(worker, "heartbeat", heartbeat)
    provider.generate = slow_generation
    assert run(pipeline)
    assert heartbeats[:2] == [True, True]
    assert state(pipeline, job_id)["status"] == "completed"
    with factory() as session:
        assert session.get(AnalysisJob, job_id).lease_token is None


def test_inference_connection_guard_tracks_the_processing_thread(pipeline):
    _, factory, _, _, provider, _, _ = pipeline
    ready, release = Event(), Event()

    def other_thread():
        with factory() as session:
            session.execute(text("SELECT 1"))
            ready.set()
            assert release.wait(5)

    def generate():
        return provider.generate("", json.dumps({"source_lines": [{"line": 1}]}), {})

    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(other_thread)
        try:
            assert ready.wait(5)
            assert factory.kw["bind"].pool.checkedout() == 1
            generate()  # Another thread's connection must not reject valid inference.
            with factory() as session:
                session.execute(text("SELECT 1"))
                with pytest.raises(AssertionError):
                    generate()  # This thread holding a connection remains forbidden.
        finally:
            release.set()
        running.result(timeout=5)


def test_heartbeat_failure_discards_inflight_result_and_allows_recovery(pipeline, monkeypatch):
    import app.worker as worker

    client, factory, settings, _, provider, _, _ = pipeline
    job_id = enqueue(client)
    settings.worker_heartbeat_seconds = 0.1
    generation_started, failed = Event(), Event()
    original_heartbeat, generate = worker.heartbeat, provider.generate

    def stop_renewing(*args):
        if generation_started.is_set():
            failed.set()
            return False
        return original_heartbeat(*args)

    def slow_generation(*args, **kwargs):
        generation_started.set()
        assert failed.wait(3)
        return generate(*args, **kwargs)

    monkeypatch.setattr(worker, "heartbeat", stop_renewing)
    provider.generate = slow_generation
    assert run(pipeline)
    assert counts(factory) == (1, 1, 0, 0)
    assert state(pipeline, job_id)["status"] == "extracting_requirements"
    with factory.begin() as session:
        session.get(AnalysisJob, job_id).lease_expires_at = session.scalar(
            select(func.clock_timestamp())
        ) - timedelta(seconds=1)
    monkeypatch.setattr(worker, "heartbeat", original_heartbeat)
    provider.generate = generate
    assert run(pipeline)
    assert state(pipeline, job_id)["status"] == "completed"


def test_unexpected_failure_is_terminal_without_logging_private_details(
    pipeline, monkeypatch, caplog
):
    client, _, _, _, _, _, _ = pipeline
    job_id = enqueue(client)

    def crash(*_):
        raise RuntimeError("PRIVATE source and credentials")

    monkeypatch.setattr(AnalysisPipeline, "run", crash)
    assert run(pipeline)
    result = state(pipeline, job_id)
    assert result["status"] == "failed" and result["error"]["code"] == "analysis_internal_error"
    assert "PRIVATE" not in caplog.text and "PRIVATE" not in json.dumps(result)


@pytest.mark.parametrize("corruption", ["requirement", "runtime_configuration", "source"])
def test_recovery_revalidates_saved_inputs_before_publishing(pipeline, corruption):
    from app.db.models import RepositoryFile

    client, factory, settings, embedder, provider, transport, _ = pipeline
    job_id = enqueue(client)

    class CrashingPipeline(AnalysisPipeline):
        def write(self, status, save=None):
            super().write(status, save)
            if "retrievals" in self.checkpoint:
                raise SimulatedCrash

    claim = claim_next(factory, settings)
    with pytest.raises(SimulatedCrash):
        CrashingPipeline(factory, settings, embedder, provider, github_transport=transport).run(
            claim
        )
    with factory.begin() as session:
        job = session.get(AnalysisJob, job_id)
        cp = copy.deepcopy(job.checkpoint)
        if corruption == "requirement":
            cp["retrievals"]["0"]["requirements"][0]["requirement"]["text"] = (
                "Unrelated requirement."
            )
        elif corruption == "runtime_configuration":
            cp["runtime_configuration"]["batch_size"] = 2
        else:
            session.scalar(select(RepositoryFile)).content_text = "changed source"
        job.checkpoint = cp
        job.lease_expires_at = session.scalar(select(func.clock_timestamp())) - timedelta(seconds=1)
    assert run(pipeline)
    result = state(pipeline, job_id)
    assert result["status"] == "failed"
    assert result["error"]["code"] in {"analysis_source_mismatch", "analysis_configuration_changed"}
    assert provider.proposals == 0 and counts(factory) == (1, 1, 1, 0)
