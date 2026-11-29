import hashlib
import json
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.analysis_policy import can_retry
from app.core.config import Settings
from app.core.errors import IngestionError
from app.db.models import AnalysisJob
from app.schemas.analyses import AnalysisState, AnalysisSubmission
from app.services.assessment.prompt import configuration as assessment_configuration
from app.services.requirements.prompt import prompt_configuration


def analysis_state(job: AnalysisJob) -> AnalysisState:
    return AnalysisState(
        analysis_id=job.id,
        repository_url=job.repository_url,
        jd_hash=job.jd_hash,
        status=job.status,
        created_at=job.created_at,
        updated_at=job.updated_at,
        completed_at=job.completed_at,
        error=job.error,
        retry_of_id=job.retry_of_id,
        can_retry=can_retry(job),
        coverage=job.checkpoint.get("coverage", {}),
        attempts=job.attempts,
        retry_at=job.next_attempt_at if job.status == "queued" and job.error else None,
        artifacts={
            **{
                key: job.checkpoint[key]
                for key in (
                    "snapshot_id",
                    "index_id",
                    "extraction_id",
                    "last_failed_extraction_id",
                    "last_failed_assessment_run_id",
                )
                if key in job.checkpoint
            },
            "assessment_run_ids": [
                value
                for _, value in sorted(
                    job.checkpoint.get("assessment_runs", {}).items(), key=lambda item: int(item[0])
                )
            ],
        },
    )


def get_analysis(session: Session, analysis_id: UUID) -> AnalysisState:
    job = session.get(AnalysisJob, analysis_id)
    if job is None:
        raise IngestionError("analysis_not_found", "Analysis not found.", 404)
    return analysis_state(job)


def submit_analysis(
    session: Session,
    body: AnalysisSubmission,
    settings: Settings,
    idempotency_key: str | None,
    *,
    retry_of_id: UUID | None = None,
) -> AnalysisState:
    fingerprint = hashlib.sha256(
        json.dumps(
            body.model_dump(), sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()
    scoped_key = (
        f"retry:{retry_of_id}:{idempotency_key}"
        if retry_of_id and idempotency_key
        else idempotency_key
    )
    key_hash = hashlib.sha256(scoped_key.encode()).hexdigest() if scoped_key else None

    # Serialize only short queue-admission transactions. The database lock also
    # coordinates separate API processes and makes limits and replays atomic.
    session.execute(text("SET LOCAL lock_timeout = '2s'"))
    session.execute(text("SELECT pg_advisory_xact_lock(72184502)"))
    if key_hash:
        existing = session.scalar(
            select(AnalysisJob).where(AnalysisJob.idempotency_key_hash == key_hash)
        )
        if existing:
            if existing.request_hash != fingerprint:
                raise IngestionError(
                    "idempotency_conflict", "Idempotency key was used for different input.", 409
                )
            return analysis_state(existing)

    # Use database time, avoiding clock drift between API processes.
    now = session.scalar(select(func.clock_timestamp()))
    recent = session.scalar(
        select(func.count())
        .select_from(AnalysisJob)
        .where(AnalysisJob.created_at >= now - timedelta(seconds=60))
    )
    pending = session.scalar(
        select(func.count())
        .select_from(AnalysisJob)
        .where(AnalysisJob.status.not_in(("completed", "completed_with_limitations", "failed")))
    )
    if recent >= settings.analysis_submissions_per_minute:
        raise IngestionError("analysis_rate_limit", "Analysis submission rate limit reached.", 429)
    if pending >= settings.analysis_max_pending_jobs:
        raise IngestionError("analysis_queue_full", "Analysis queue is full; retry later.", 429)

    job = AnalysisJob(
        retry_of_id=retry_of_id,
        repository_url=body.repository_url,
        job_description=body.job_description,
        jd_hash=hashlib.sha256(body.job_description.encode()).hexdigest(),
        request_hash=fingerprint,
        idempotency_key_hash=key_hash,
        status="queued",
        execution_configuration={
            "llm_model": settings.ollama_model,
            "requirements": prompt_configuration(body.job_description),
            "assessment": assessment_configuration(),
        },
        created_at=now,
        updated_at=now,
        completed_at=None,
        error=None,
    )
    session.add(job)
    session.flush()
    return analysis_state(job)
