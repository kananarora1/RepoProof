from sqlalchemy import select, text

from app.core.analysis_policy import can_retry
from app.core.errors import IngestionError
from app.db.analyses import submit_analysis
from app.db.analysis_sources import cache_guard, release_unused_sources
from app.db.models import AnalysisJob, AnalysisSourceRef
from app.schemas.analyses import AnalysisSubmission


def retry_analysis(session, analysis_id, settings, idempotency_key=None):
    # Match admission lock order, so retries share submission rate/cap controls.
    session.execute(text("SET LOCAL lock_timeout = '2s'"))
    session.execute(text("SELECT pg_advisory_xact_lock(72184502)"))
    job = session.scalar(
        select(AnalysisJob).where(AnalysisJob.id == analysis_id).with_for_update(read=True)
    )
    if job is None:
        raise IngestionError("analysis_not_found", "Analysis not found.", 404)
    if not can_retry(job):
        raise IngestionError(
            "analysis_not_retryable",
            "Only a failed analysis with a recoverable error can be retried.",
            409,
        )
    return submit_analysis(
        session,
        AnalysisSubmission(repository_url=job.repository_url, job_description=job.job_description),
        settings,
        idempotency_key,
        retry_of_id=job.id,
    )


def delete_analysis(session, analysis_id):
    session.execute(text("SET LOCAL lock_timeout = '2s'"))
    job = session.scalar(select(AnalysisJob).where(AnalysisJob.id == analysis_id).with_for_update())
    if job is None:
        raise IngestionError("analysis_not_found", "Analysis not found.", 404)
    cache_guard(session)
    ref = session.get(AnalysisSourceRef, job.id)
    snapshots = {ref.snapshot_id} if ref else set()
    indexes = {ref.index_id} if ref and ref.index_id else set()
    session.delete(job)
    session.flush()
    # FK cascades remove every analysis-owned attempt, JD and report. Shared source
    # rows are deleted only after their last reference and standalone owner disappear.
    release_unused_sources(session, snapshots, indexes)
