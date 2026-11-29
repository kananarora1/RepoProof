from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select

from app.db.assessments import get_assessment, save_assessment
from app.db.models import EvidenceAssessmentRun, RepositoryFile, RepositorySnapshot
from tests.test_worker_pipeline_postgres import counts, enqueue, run, state
from tests.test_worker_pipeline_postgres import pipeline as pipeline

pytestmark = pytest.mark.postgres


def test_cache_rechecks_current_commit_but_skips_tree_and_blob_downloads(pipeline):
    client, _, _, _, _, _, requests = pipeline
    first = enqueue(client)
    assert run(pipeline)
    before = len(requests)
    second = enqueue(client)
    assert run(pipeline)
    assert [r.url.path for r in requests[before:]] == ["/repos/o/r", "/repos/o/r/commits/main"]
    assert (
        state(pipeline, first)["artifacts"]["snapshot_id"]
        == state(pipeline, second)["artifacts"]["snapshot_id"]
    )


def test_changed_commit_never_reuses_old_snapshot_or_evidence(pipeline, monkeypatch):
    client, factory, _, _, _, transport, _ = pipeline
    first = enqueue(client)
    assert run(pipeline)
    original = transport.handle_request

    def moved_branch(request):
        if "/commits/" in request.url.path:
            return httpx.Response(
                200, json={"sha": "c" * 40, "commit": {"tree": {"sha": "b" * 40}}}
            )
        return original(request)

    monkeypatch.setattr(transport, "handle_request", moved_branch)
    second = enqueue(client)
    assert run(pipeline)
    assert counts(factory) == (2, 2, 2, 2)
    assert (
        state(pipeline, first)["artifacts"]["snapshot_id"]
        != state(pipeline, second)["artifacts"]["snapshot_id"]
    )
    report = client.get(f"/api/v1/analyses/{second}/report").json()
    assert report["commit_sha"] == "c" * 40
    assert all(
        c["commit_sha"] == "c" * 40
        for item in report["requirements"]
        for c in item["assessment"]["citations"]
    )


def test_changed_ingestion_policy_does_not_reuse_snapshot(pipeline):
    client, factory, settings, *_ = pipeline
    first = enqueue(client)
    assert run(pipeline)
    settings.max_files = 10
    second = enqueue(client)
    assert run(pipeline)
    assert (
        state(pipeline, first)["artifacts"]["snapshot_id"]
        != state(pipeline, second)["artifacts"]["snapshot_id"]
    )
    assert counts(factory) == (2, 2, 2, 2)


def test_corrupt_cache_is_rejected_before_model_processing(pipeline):
    client, factory, _, _, provider, _, _ = pipeline
    enqueue(client)
    assert run(pipeline)
    with factory.begin() as session:
        session.scalar(select(RepositoryFile)).content_text = "PRIVATE corrupted source"
    second = enqueue(client)
    assert run(pipeline)
    result = state(pipeline, second)
    assert result["status"] == "failed" and result["error"]["code"] == "cached_source_integrity"
    assert provider.extractions == 1 and "PRIVATE" not in str(result)


def test_incomplete_snapshots_are_not_cached(pipeline, monkeypatch):
    client, factory, *_ = pipeline
    import app.services.analysis.pipeline as module

    ingest = module.ingest_repository

    # Use the real enum expected by snapshot persistence.
    from app.schemas.ingestion import SnapshotStatus

    def limited(*args, **kwargs):
        result = ingest(*args, **kwargs)
        result.coverage.tree_complete = False
        result.coverage.warnings.append("github_tree_truncated")
        result.status = SnapshotStatus.LIMITED
        return result

    monkeypatch.setattr(module, "ingest_repository", limited)
    first = enqueue(client)
    assert run(pipeline)
    monkeypatch.setattr(module, "ingest_repository", ingest)
    second = enqueue(client)
    assert run(pipeline)
    assert state(pipeline, first)["status"] == "completed_with_limitations"
    assert (
        state(pipeline, first)["artifacts"]["snapshot_id"]
        != state(pipeline, second)["artifacts"]["snapshot_id"]
    )
    with factory() as session:
        old = session.get(
            RepositorySnapshot, UUID(state(pipeline, first)["artifacts"]["snapshot_id"])
        )
        assert old.cache_key is None


def test_standalone_assessment_keeps_its_shared_index_after_analysis_deletion(pipeline):
    client, factory, *_ = pipeline
    job_id = enqueue(client)
    assert run(pipeline)
    run_id = UUID(state(pipeline, job_id)["artifacts"]["assessment_run_ids"][0])
    with factory.begin() as session:
        standalone = get_assessment(session, run_id).model_copy(deep=True)
        standalone.run_id = uuid4()
        for assessment in standalone.assessments:
            assessment.assessment_id = uuid4()
        save_assessment(session, standalone)
    assert client.delete(f"/api/v1/analyses/{job_id}").status_code == 204
    assert counts(factory) == (1, 1, 0, 1)
    with factory() as session:
        assert session.get(EvidenceAssessmentRun, standalone.run_id).analysis_id is None
    assert client.get(f"/api/v1/evidence-assessments/{standalone.run_id}").status_code == 200
