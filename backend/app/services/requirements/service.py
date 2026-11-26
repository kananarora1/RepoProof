import hashlib
from datetime import UTC, datetime
from time import monotonic
from uuid import uuid4

from pydantic import ValidationError

from app.core.config import Settings
from app.core.source_text import SOURCE_TEXT_VERSION
from app.schemas.requirements import CandidateExtraction, ExtractionManifest
from app.services.requirements.prompt import (
    build_prompt,
    parse_response,
    parse_review_response,
    prompt_configuration,
)
from app.services.requirements.provider import GenerationError, RequirementProvider
from app.services.requirements.recovery import (
    grounded_review_terms,
    restore_whole_line_text,
    review_targets,
)
from app.services.requirements.validation import GroundingError, validate_extraction


def merge_metadata(previous: dict, current: dict, purpose: str) -> dict:
    combined = {**previous, **current}
    for key in ("generation_requests", "prompt_eval_count", "eval_count", "total_duration"):
        if key in previous or key in current:
            combined[key] = previous.get(key, 0) + current.get(key, 0)
    combined["context_tokens"] = max(
        previous.get("context_tokens", 0), current.get("context_tokens", 0)
    )
    combined["passes"] = [*previous.get("passes", []), {"purpose": purpose, **current}]
    if (
        previous.get("model_digest")
        and current.get("model_digest")
        and previous["model_digest"] != current["model_digest"]
    ):
        raise GenerationError(
            "llm_model_changed", "Local model changed during extraction; retry.", combined
        )
    return combined


def extract_requirements(
    text: str, settings: Settings, provider: RequirementProvider
) -> ExtractionManifest:
    deadline = monotonic() + settings.ollama_timeout_seconds
    configuration = {
        **prompt_configuration(text),
        "source_text_version": SOURCE_TEXT_VERSION,
        "provider": "ollama",
        "model": settings.ollama_model,
        "temperature": 0,
        "seed": 0,
        "context_tokens": settings.ollama_context_tokens,
        "output_tokens": settings.ollama_output_tokens,
        "timeout_seconds": settings.ollama_timeout_seconds,
        "max_response_bytes": settings.ollama_max_response_bytes,
    }
    metadata = {}
    error = None

    def generate(targets: set[int] | None = None, context_ids: set[int] | None = None):
        nonlocal metadata
        system, user, schema = build_prompt(text, targets, context_ids)
        purpose = "initial" if targets is None else "source_review"
        try:
            generated = provider.generate(system, user, schema, deadline=deadline)
        except GenerationError as exc:
            metadata = merge_metadata(metadata, {"generation_requests": 0, **exc.metadata}, purpose)
            exc.metadata = metadata
            raise
        metadata = merge_metadata(
            metadata, {"generation_requests": 1, **generated.metadata}, purpose
        )
        if targets is not None:
            metadata["review_source_lines"] = sorted(targets)
        return (
            parse_response(generated.content)
            if targets is None
            else parse_review_response(generated.content, text, targets)
        )

    try:
        candidate = generate()
        candidate, restored_lines = restore_whole_line_text(text, candidate)
        if restored_lines:
            metadata["source_text_restored_lines"] = restored_lines
        preserved, targets = review_targets(text, candidate)
        removed_terms = 0
        if targets:
            reviewed = generate(
                targets,
                {item.source.line for item in preserved.ignored if item.reason == "context"},
            )
            references = {source.line for item in reviewed.requirements for source in item.sources}
            references.update(item.source.line for item in reviewed.ignored)
            if not references <= targets:
                raise GroundingError("review_outside_target")
            reviewed, removed_terms = grounded_review_terms(text, reviewed)
            candidate = CandidateExtraction(
                requirements=preserved.requirements + reviewed.requirements,
                ignored=preserved.ignored + reviewed.ignored,
            )
        result = validate_extraction(text, candidate)
        if targets:
            result.warnings = sorted({*result.warnings, "source_review_performed"})
            if result.status == "completed":
                result.status = "completed_with_limitations"
        if removed_terms:
            result.warnings = sorted({*result.warnings, "unsupported_review_terms_removed"})
            metadata["review_terms_removed"] = removed_terms
        if result.status == "failed":
            error = {
                "code": "no_grounded_requirements",
                "message": "No requirements were extracted and source text remains unassigned.",
            }
    except GenerationError as exc:
        metadata = exc.metadata
        error = {"code": exc.code, "message": exc.message}
    except (ValidationError, GroundingError, ValueError, RecursionError):
        error = {
            "code": "invalid_extraction",
            "message": "Model output failed validation; retry or review the description.",
        }
    if error:
        # Preserve the entire uncovered source on failures; never return partially trusted output.
        result = validate_extraction(text, CandidateExtraction(requirements=[], ignored=[]))
    return ExtractionManifest(
        extraction_id=uuid4(),
        job_description=text,
        jd_hash=hashlib.sha256(text.encode()).hexdigest(),
        status="failed" if error else result.status,
        created_at=datetime.now(UTC),
        configuration=configuration,
        model_metadata=metadata,
        coverage=result.coverage,
        requirements=result.requirements,
        ignored=result.ignored,
        warnings=result.warnings,
        error=error,
    )
