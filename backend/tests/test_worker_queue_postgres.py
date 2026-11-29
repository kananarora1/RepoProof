from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.db.analyses import submit_analysis
from app.db.models import AnalysisJob
from app.db.worker import LeaseLost, claim_next, fail_attempt, finish, heartbeat, owned_job
from app.schemas.analyses import AnalysisSubmission

pytestmark = pytest.mark.postgres


@pytest.fixture
def queue(postgres):
    engine, _, _ = postgres
    return sessionmaker(engine, expire_on_commit=False), Settings(_env_file=None)


def enqueue(factory, settings):
    with factory.begin() as session:
        return submit_analysis(
            session,
            AnalysisSubmission(
                repository_url="https://github.com/o/r", job_description="Build HTTP APIs."
            ),
            settings,
            None,
        ).analysis_id


def expire(factory, claim):
    with factory.begin() as session:
        session.get(AnalysisJob, claim.analysis_id).lease_expires_at = session.scalar(
            select(func.clock_timestamp())
        ) - timedelta(seconds=1)


def test_workers_claim_distinct_jobs_once(queue):
    factory, settings = queue
    ids = {enqueue(factory, settings) for _ in range(6)}
    with ThreadPoolExecutor(max_workers=6) as pool:
        claims = list(pool.map(lambda _: claim_next(factory, settings), range(6)))
    assert {c.analysis_id for c in claims} == ids
    assert all(c.attempt == 1 for c in claims)
    assert claim_next(factory, settings) is None


def test_locked_job_is_skipped_without_blocking_other_work(queue):
    factory, settings = queue
    first, second = [enqueue(factory, settings) for _ in range(2)]
    with factory.begin() as session:
        session.scalar(select(AnalysisJob).where(AnalysisJob.id == first).with_for_update())
        assert claim_next(factory, settings).analysis_id == second
    assert claim_next(factory, settings).analysis_id == first


def test_expired_claim_resumes_checkpoint_and_rejects_old_worker(queue):
    factory, settings = queue
    enqueue(factory, settings)
    old = claim_next(factory, settings)
    with owned_job(factory, old) as (_, job, _):
        job.checkpoint = {"sentinel": "saved"}
    expire(factory, old)
    new = claim_next(factory, settings)
    assert new.analysis_id == old.analysis_id and new.attempt == 2 and new.token != old.token
    assert not heartbeat(factory, old, settings)
    with pytest.raises(LeaseLost), owned_job(factory, old):
        pytest.fail("Stale worker acquired ownership")
    with owned_job(factory, new) as (_, job, _):
        assert job.checkpoint == {"sentinel": "saved"}


def test_heartbeat_renews_live_claim_but_cannot_resurrect_expired_claim(queue):
    factory, settings = queue
    enqueue(factory, settings)
    claim = claim_next(factory, settings)
    with factory() as session:
        before = session.get(AnalysisJob, claim.analysis_id).lease_expires_at
    assert heartbeat(factory, claim, settings)
    with factory() as session:
        assert session.get(AnalysisJob, claim.analysis_id).lease_expires_at >= before
    expire(factory, claim)
    assert not heartbeat(factory, claim, settings)
    with pytest.raises(LeaseLost), owned_job(factory, claim):
        pass


def test_retries_are_delayed_bounded_and_keep_checkpoints(queue):
    factory, settings = queue
    settings.worker_max_attempts = 2
    job_id = enqueue(factory, settings)
    claim = claim_next(factory, settings)
    fail_attempt(factory, claim, settings, "llm_unavailable", retryable=True)
    assert claim_next(factory, settings) is None
    with factory.begin() as session:
        row = session.get(AnalysisJob, job_id)
        assert row.status == "queued" and row.error["retryable"]
        assert row.completed_at is None and row.lease_token is None
        row.next_attempt_at = func.clock_timestamp()
    claim = claim_next(factory, settings)
    fail_attempt(factory, claim, settings, "llm_unavailable", retryable=True)
    with factory() as session:
        row = session.get(AnalysisJob, job_id)
        assert row.status == "failed" and not row.error["retryable"]
        assert row.completed_at is not None
    assert claim_next(factory, settings) is None


def test_crash_recovery_exhaustion_does_not_block_later_jobs(queue):
    factory, settings = queue
    settings.worker_max_attempts = 1
    first = enqueue(factory, settings)
    claim = claim_next(factory, settings)
    expire(factory, claim)
    second = enqueue(factory, settings)
    assert claim_next(factory, settings).analysis_id == second
    with factory() as session:
        row = session.get(AnalysisJob, first)
        assert row.status == "failed" and row.error["code"] == "attempts_exhausted"


def test_checkpoint_and_stage_writes_roll_back_together(queue):
    factory, settings = queue
    job_id = enqueue(factory, settings)
    claim = claim_next(factory, settings)
    with pytest.raises(RuntimeError), owned_job(factory, claim) as (_, job, _):
        job.checkpoint = {"not": "committed"}
        raise RuntimeError("PRIVATE")
    with factory() as session:
        assert session.get(AnalysisJob, job_id).checkpoint == {}


def test_lease_expiring_during_save_rolls_back_the_checkpoint(queue):
    factory, settings = queue
    job_id = enqueue(factory, settings)
    claim = claim_next(factory, settings)
    with factory.begin() as session:
        session.get(AnalysisJob, job_id).lease_expires_at = session.scalar(
            select(func.clock_timestamp())
        ) + timedelta(seconds=0.1)
    with pytest.raises(LeaseLost), owned_job(factory, claim) as (session, job, _):
        job.checkpoint = {"expired": "must not publish"}
        session.execute(text("SELECT pg_sleep(0.15)"))
    with factory() as session:
        assert session.get(AnalysisJob, job_id).checkpoint == {}


@pytest.mark.parametrize("status", ["completed", "completed_with_limitations", "failed"])
def test_terminal_jobs_are_not_claimed_or_heartbeated(queue, status):
    factory, settings = queue
    enqueue(factory, settings)
    claim = claim_next(factory, settings)
    with owned_job(factory, claim) as (_, job, now):
        finish(job, now, status)
    assert claim_next(factory, settings) is None
    assert not heartbeat(factory, claim, settings)


def test_lease_settings_require_room_for_heartbeats():
    with pytest.raises(ValueError):
        Settings(_env_file=None, worker_lease_seconds=10, worker_heartbeat_seconds=10)
