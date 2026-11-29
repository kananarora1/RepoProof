"""Short PostgreSQL transactions; no provider or model calls in this module."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select, text, update

from app.db.models import AnalysisJob
from app.db.reports import save_report

TERMINAL = ("completed", "completed_with_limitations", "failed")
ACTIVE = (
    "fetching_repository",
    "indexing_content",
    "extracting_requirements",
    "retrieving_evidence",
    "verifying_claims",
)


class LeaseLost(Exception):
    """The attempt may finish computing, but can no longer publish anything."""


@dataclass(frozen=True)
class Claim:
    analysis_id: UUID
    token: UUID
    attempt: int


def finish(job, now, status, error=None):
    if status not in TERMINAL:
        raise ValueError("Expected a terminal status")
    job.status, job.error = status, error
    job.completed_at = job.updated_at = now
    job.lease_token = job.lease_expires_at = None


def finish_with_report(session, job, now, status, error=None):
    finish(job, now, status, error)
    save_report(session, job)


def claim_next(factory, settings) -> Claim | None:
    with factory.begin() as session:
        session.execute(text("SET LOCAL lock_timeout = '2s'"))
        while True:
            job = session.scalar(
                select(AnalysisJob)
                .where(
                    or_(
                        and_(
                            AnalysisJob.status == "queued",
                            AnalysisJob.next_attempt_at <= func.clock_timestamp(),
                        ),
                        and_(
                            AnalysisJob.status.in_(ACTIVE),
                            or_(
                                AnalysisJob.lease_expires_at <= func.clock_timestamp(),
                                AnalysisJob.lease_token.is_(None),
                            ),
                        ),
                    )
                )
                .order_by(AnalysisJob.created_at, AnalysisJob.id)
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if job is None:
                return None
            now = session.scalar(select(func.clock_timestamp()))
            if job.attempts >= settings.worker_max_attempts:
                finish_with_report(
                    session,
                    job,
                    now,
                    "failed",
                    {
                        "code": "attempts_exhausted",
                        "message": "Worker recovery attempts exhausted.",
                        "retryable": False,
                    },
                )
                session.flush()
                continue
            job.attempts += 1
            job.lease_token = uuid4()
            job.lease_expires_at = now + timedelta(seconds=settings.worker_lease_seconds)
            job.status = "fetching_repository"
            job.error = None
            job.updated_at = now
            return Claim(job.id, job.lease_token, job.attempts)


@contextmanager
def owned_job(factory, claim):
    """Fence a checkpoint and all its stage inserts in the same transaction."""
    with factory.begin() as session:
        session.execute(text("SET LOCAL lock_timeout = '2s'"))
        job = session.scalar(
            select(AnalysisJob).where(AnalysisJob.id == claim.analysis_id).with_for_update()
        )
        now = session.scalar(select(func.clock_timestamp()))
        if (
            job is None
            or job.lease_token != claim.token
            or job.status not in ACTIVE
            or job.lease_expires_at is None
            or job.lease_expires_at <= now
        ):
            raise LeaseLost
        expires_at = job.lease_expires_at
        yield session, job, now
        # A slow save must not publish after its lease expired while holding the row lock.
        session.flush()
        saved_at = session.scalar(select(func.clock_timestamp()))
        if saved_at >= expires_at:
            raise LeaseLost
        job.updated_at = saved_at


def heartbeat(factory, claim, settings):
    with factory.begin() as session:
        session.execute(text("SET LOCAL lock_timeout = '2s'"))
        now = func.clock_timestamp()
        result = session.execute(
            update(AnalysisJob)
            .where(
                AnalysisJob.id == claim.analysis_id,
                AnalysisJob.lease_token == claim.token,
                AnalysisJob.status.in_(ACTIVE),
                AnalysisJob.lease_expires_at > now,
            )
            .values(
                lease_expires_at=now + timedelta(seconds=settings.worker_lease_seconds),
                updated_at=now,
            )
        )
        return result.rowcount == 1


def fail_attempt(factory, claim, settings, code, *, retryable=False):
    with owned_job(factory, claim) as (session, job, now):
        retry = retryable and job.attempts < settings.worker_max_attempts
        error = {
            "code": code,
            "message": "Analysis processing failed; see the error code.",
            "retryable": retry,
        }
        if retry:
            job.status, job.error = "queued", error
            job.next_attempt_at = now + timedelta(
                seconds=min(60, settings.worker_retry_seconds * 2 ** (job.attempts - 1))
            )
            job.lease_token = job.lease_expires_at = None
        else:
            finish_with_report(session, job, now, "failed", error)
