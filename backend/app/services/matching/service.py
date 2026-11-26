import re
import time
from collections.abc import Callable
from pathlib import PurePosixPath

from app.core.errors import IngestionError
from app.schemas.indexing import IndexManifest, SearchResponse
from app.schemas.matching import (
    EvidenceCandidate,
    MatchingRequest,
    MatchingResponse,
    RequirementCandidates,
    normalized,
)
from app.services.embeddings.provider import EmbeddingError
from app.services.matching.queries import QueryBudgetError, plan_queries

POLICY_VERSION = "requirement-candidates-v1"


def source_kind(path: str) -> str:
    """Non-exhaustive hints only: no file type is excluded or called implementation."""
    file = PurePosixPath(path.casefold())
    if file.name in {
        "package.json",
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "pyproject.toml",
        "requirements.txt",
        "poetry.lock",
        "uv.lock",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "go.mod",
        "go.sum",
        "cargo.toml",
        "cargo.lock",
        "gemfile",
        "gemfile.lock",
        "composer.json",
        "composer.lock",
        "packages.config",
        "mix.exs",
        "pubspec.yaml",
    } or file.suffix in {".csproj", ".fsproj", ".vbproj"}:
        return "dependency_declaration"
    if (
        file.suffix in {".md", ".rst", ".adoc"}
        or file.stem in {"readme", "changelog", "contributing", "license"}
        or "docs" in file.parts[:-1]
    ):
        return "documentation"
    return "unclassified"


def rank_candidates(
    responses: list[SearchResponse], floor: float, limit: int, concepts: tuple[str, ...] = ()
):
    merged = {}
    for query_index, response in enumerate(responses, start=1):
        seen = set()
        for rank, hit in enumerate(response.hits, start=1):
            matched = [
                concept
                for concept in concepts
                if re.search(
                    rf"(?<!\w){re.escape(normalized(concept))}(?!\w)", normalized(hit.content)
                )
            ]
            if hit.chunk_id in seen or (hit.semantic_similarity < floor and not matched):
                continue
            seen.add(hit.chunk_id)
            if hit.chunk_id not in merged:
                merged[hit.chunk_id] = EvidenceCandidate(
                    **hit.model_dump(),
                    query_indices=[],
                    matched_concepts=matched,
                    retrieval_score=0,
                    source_kind=source_kind(hit.path),
                )
            item = merged[hit.chunk_id]
            citation_fields = (
                "path",
                "start_line",
                "end_line",
                "content",
                "content_hash",
                "commit_sha",
                "source_url",
            )
            if any(getattr(item, field) != getattr(hit, field) for field in citation_fields):
                raise IngestionError("source_integrity", "Conflicting source citations.", 409)
            item.query_indices.append(query_index)
            item.retrieval_score += 1 / (60 + rank)
            item.semantic_similarity = max(item.semantic_similarity, hit.semantic_similarity)
    # Metadata breaks query-rank ties; it never implies implementation or support.
    hint_order = {"unclassified": 0, "documentation": 1, "dependency_declaration": 2}
    ranked = sorted(
        merged.values(),
        key=lambda item: (
            -item.retrieval_score,
            hint_order[item.source_kind],
            -item.semantic_similarity,
            item.path,
            item.start_line,
            item.end_line,
            str(item.chunk_id),
        ),
    )
    unique = []
    hashes = set()
    for item in ranked:
        if item.content_hash in hashes:
            continue
        if any(
            old.path == item.path
            and max(0, min(old.end_line, item.end_line) - max(old.start_line, item.start_line) + 1)
            / min(old.end_line - old.start_line + 1, item.end_line - item.start_line + 1)
            >= 0.8
            for old in unique
        ):
            continue
        unique.append(item)
        hashes.add(item.content_hash)
    selected, deferred, paths = [], [], {}
    for item in unique:
        if paths.get(item.path, 0) < 2:
            selected.append(item)
            paths[item.path] = paths.get(item.path, 0) + 1
        else:
            deferred.append(item)
        if len(selected) == limit:
            break
    selected.extend(deferred[: limit - len(selected)])
    positions = {item.chunk_id: i for i, item in enumerate(ranked)}
    return sorted(selected, key=lambda item: positions[item.chunk_id])


def match_requirements(
    request: MatchingRequest,
    index: IndexManifest,
    retrieve: Callable[[str], SearchResponse],
    count_tokens: Callable[[str], int],
    *,
    max_tokens: int,
    min_similarity: float,
    max_seconds: float,
    clock: Callable[[], float] = time.monotonic,
) -> MatchingResponse:
    deadline = clock() + max_seconds
    results = []
    warnings = ["candidates_are_not_assessments"]
    if index.status != "completed":
        warnings.append("incomplete_repository_coverage")
    for requirement in request.requirements:
        item = RequirementCandidates(requirement=requirement, status="not_searched")
        results.append(item)
        if requirement.verifiability != "potentially_verifiable":
            item.reason = requirement.verifiability
            continue
        if clock() >= deadline:
            item.reason = "matching_budget_exceeded"
            continue
        if not index.coverage.chunk_count:
            item.status, item.reason = "no_candidates", "empty_index"
            continue
        try:
            item.queries = plan_queries(requirement, count_tokens, max_tokens)
            responses = []
            for query in item.queries:
                if clock() >= deadline:
                    raise IngestionError(
                        "matching_budget_exceeded", "Matching time budget exceeded.", 503
                    )
                response = retrieve(query)
                item.queries_completed += 1
                if (
                    response.index_id != index.index_id
                    or response.source_snapshot_id != index.source_snapshot_id
                    or response.commit_sha != index.commit_sha
                    or any(hit.commit_sha != index.commit_sha for hit in response.hits)
                ):
                    raise IngestionError("source_integrity", "Search snapshot changed.", 409)
                if clock() >= deadline:
                    raise IngestionError(
                        "matching_budget_exceeded", "Matching time budget exceeded.", 503
                    )
                responses.append(response)
            item.candidates = rank_candidates(
                responses,
                min_similarity,
                request.limit_per_requirement,
                tuple(requirement.technical_concepts),
            )
            item.status = "candidates_found" if item.candidates else "no_candidates"
            item.reason = None if item.candidates else "no_candidates_above_retrieval_floor"
        except QueryBudgetError:
            item.reason = "query_budget_exceeded"
        except EmbeddingError:
            item.status, item.reason = "retrieval_failed", "embedding_failed"
            item.error = {"code": "embedding_failed", "message": "Query tokenization unavailable."}
        except IngestionError as error:
            if error.http_status in {404, 409}:
                raise
            item.status, item.reason = "retrieval_failed", error.code
            item.error = {
                "code": error.code,
                "message": "Candidate retrieval failed; retry or review input.",
            }
    limited = index.status != "completed" or any(
        r.status == "retrieval_failed"
        or r.reason in {"matching_budget_exceeded", "query_budget_exceeded", "uncertain"}
        for r in results
    )
    return MatchingResponse(
        index_id=index.index_id,
        source_snapshot_id=index.source_snapshot_id,
        commit_sha=index.commit_sha,
        status="completed_with_limitations" if limited else "completed",
        configuration={
            "policy_version": POLICY_VERSION,
            "min_semantic_similarity": min_similarity,
            "max_queries_per_requirement": 4,
            "candidate_pool_per_query": 20,
            "limit_per_requirement": request.limit_per_requirement,
            "max_seconds": max_seconds,
            "assessment": "not_assessed",
            "eligibility": "semantic_floor_or_explicit_concept_in_content",
            "index_configuration": index.configuration,
        },
        coverage=index.coverage,
        requirements=results,
        warnings=warnings,
    )
