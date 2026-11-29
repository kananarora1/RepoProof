"""Manual retry starts a new analysis; it does not resample invalid evidence automatically."""

RECOVERABLE = frozenset(
    {
        "llm_unavailable",
        "llm_busy",
        "llm_timeout",
        "llm_model_missing",
        "llm_model_changed",
        "github_unavailable",
        "github_rate_limited",
        "storage_unavailable",
        "attempts_exhausted",
        "ingestion_failed",
        "indexing_failed",
        "assessment_failed",
        "analysis_configuration_changed",
        "analysis_internal_error",
    }
)


def can_retry(job):
    return job.status == "failed" and bool(job.error) and job.error.get("code") in RECOVERABLE
