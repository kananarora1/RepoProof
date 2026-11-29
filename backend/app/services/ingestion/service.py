import hashlib
from dataclasses import dataclass

from app.core.config import Settings
from app.core.errors import IngestionError
from app.schemas.ingestion import Coverage, FileManifest, FileStatus, SnapshotStatus
from app.services.github.client import GitHubClient, ResolvedRepository
from app.services.github.urls import RepositoryRef
from app.services.ingestion.content import decode_text, is_generated, line_count, skip_reason

POLICY_VERSION = "ingestion-v1"
STOP_ERRORS = {
    "github_rate_limited",
    "github_access_denied",
    "github_unavailable",
    "github_redirect",
    "time_budget",
    "request_budget",
    "total_byte_budget",
}


@dataclass
class IngestionResult:
    repository: ResolvedRepository
    status: SnapshotStatus
    coverage: Coverage
    files: list[FileManifest]
    contents: dict[str, str]
    policy: dict


def ingestion_policy(settings: Settings) -> dict:
    fields = (
        "max_file_bytes",
        "max_total_bytes",
        "max_files",
        "max_tree_entries",
        "max_api_requests",
        "max_response_bytes",
        "max_ingestion_seconds",
        "excluded_directories",
        "excluded_globs",
        "github_timeout_seconds",
        "github_retries",
    )
    return {"version": POLICY_VERSION, **settings.model_dump(mode="json", include=set(fields))}


def ingest_repository(
    ref: RepositoryRef,
    github: GitHubClient,
    settings: Settings,
    *,
    resolved: ResolvedRepository | None = None,
) -> IngestionResult:
    repository = resolved or github.resolve_repository(ref)
    if repository.ref != ref:
        raise IngestionError(
            "repository_identity_changed", "Resolved repository identity changed.", 409
        )
    coverage = Coverage()
    files: list[FileManifest] = []
    contents: dict[str, str] = {}
    result = IngestionResult(
        repository, SnapshotStatus.FAILED, coverage, files, contents, ingestion_policy(settings)
    )
    try:
        tree = github.get_tree(repository)
    except IngestionError as error:
        coverage.warnings.append(error.code)
        coverage.api_requests = github.request_count
        coverage.transferred_bytes = github.transferred_bytes
        return result

    coverage.tree_complete = not tree.truncated
    if tree.truncated:
        coverage.warnings.append("github_tree_truncated")
    retained = sorted(tree.tree, key=lambda item: item.path)[: settings.max_tree_entries]
    coverage.entries_not_recorded = len(tree.tree) - len(retained)
    if coverage.entries_not_recorded:
        coverage.tree_complete = False
        coverage.warnings.append("tree_entry_budget")

    attempted = 0
    stopped: str | None = None
    # Sort for predictable budget decisions, independent of GitHub's response ordering.
    for entry in sorted(retained, key=lambda item: item.path):
        if entry.type == "tree" and entry.mode == "040000":
            continue
        file = FileManifest(
            path=entry.path, blob_sha=entry.sha, size_bytes=entry.size, status=FileStatus.SKIPPED
        )
        files.append(file)
        reason = skip_reason(entry, settings)
        if reason:
            file.reason = reason
            continue
        if stopped or attempted >= settings.max_files:
            file.status = FileStatus.UNPROCESSED
            file.reason = stopped or "file_count_budget"
            continue
        # Preflight against remaining wire bytes; metadata and retries count too.
        if entry.size > settings.max_total_bytes - github.transferred_bytes:
            file.status = FileStatus.UNPROCESSED
            file.reason = "total_byte_budget"
            continue
        attempted += 1
        try:
            data = github.get_blob(ref, entry.sha, entry.size)
        except IngestionError as error:
            file.status = FileStatus.FAILED
            file.reason = error.code
            if error.code in STOP_ERRORS:
                stopped = error.code
                coverage.warnings.append(error.code)
            continue
        text, reason = decode_text(data)
        if reason:
            file.reason = reason
            continue
        assert text is not None
        if is_generated(text):
            file.reason = "generated_content"
            continue
        file.status = FileStatus.ACCEPTED
        file.content_hash = hashlib.sha256(data).hexdigest()
        file.line_count = line_count(text)
        contents[entry.path] = text
        coverage.accepted_bytes += len(data)

    coverage.discovered_files = len(files)
    coverage.accepted_files = sum(f.status == FileStatus.ACCEPTED for f in files)
    coverage.skipped_files = sum(f.status == FileStatus.SKIPPED for f in files)
    coverage.failed_files = sum(f.status == FileStatus.FAILED for f in files)
    coverage.unprocessed_files = sum(f.status == FileStatus.UNPROCESSED for f in files)
    coverage.api_requests = github.request_count
    coverage.transferred_bytes = github.transferred_bytes
    if coverage.failed_files and not coverage.accepted_files:
        result.status = SnapshotStatus.FAILED
    elif (
        coverage.warnings
        or coverage.skipped_files
        or coverage.unprocessed_files
        or coverage.failed_files
    ):
        result.status = SnapshotStatus.LIMITED
    else:
        result.status = SnapshotStatus.COMPLETED
    return result
