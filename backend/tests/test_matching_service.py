import hashlib
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.core.errors import IngestionError
from app.schemas.indexing import IndexCoverage, IndexManifest, SearchHit, SearchResponse
from app.schemas.ingestion import Coverage
from app.schemas.matching import MatchingRequest
from app.services.embeddings.provider import EmbeddingError
from app.services.matching.service import match_requirements, rank_candidates, source_kind
from tests.test_matching_queries import requirement, tokens


def index_manifest(**changes):
    return IndexManifest(
        index_id=uuid4(),
        source_snapshot_id=uuid4(),
        repository_url="https://github.com/o/r",
        commit_sha="a" * 40,
        status="completed",
        created_at=datetime.now(UTC),
        configuration={"embedding": {"revision": "test"}},
        coverage=IndexCoverage(source=Coverage(tree_complete=True), chunk_count=10),
        files=[],
        **changes,
    )


def hit(path="src/custom.xyz", content="handle incoming requests", **changes):
    values = dict(
        chunk_id=uuid4(),
        path=path,
        start_line=1,
        end_line=10,
        content=content,
        content_hash=hashlib.sha256(content.encode()).hexdigest(),
        commit_sha="a" * 40,
        source_url=f"https://github.com/o/r/blob/{'a' * 40}/{path}#L1-L10",
        fusion_score=1 / 61,
        lexical_rank=None,
        semantic_rank=1,
        semantic_similarity=0.8,
    )
    return SearchHit(**{**values, **changes})


def response(index, hits):
    return SearchResponse(
        index_id=index.index_id,
        source_snapshot_id=index.source_snapshot_id,
        commit_sha=index.commit_sha,
        coverage=index.coverage,
        hits=hits,
    )


def match(items, index=None, retrieve=None, **options):
    index = index or index_manifest()
    return match_requirements(
        MatchingRequest(requirements=items),
        index,
        retrieve or (lambda _: response(index, [hit()])),
        tokens,
        **{"max_tokens": 256, "min_similarity": 0.35, "max_seconds": 90, **options},
    )


def test_unknown_language_semantic_candidates_retain_full_citation_and_requirement():
    index = index_manifest()
    original = requirement("Handle incoming requests without an external service.")
    found = hit()
    result = match([original], index, lambda _: response(index, [found]))
    item = result.requirements[0]
    assert item.requirement == original
    assert item.status == "candidates_found"
    assert item.candidates[0].content == found.content
    assert item.candidates[0].source_url == found.source_url
    assert item.candidates[0].source_kind == "unclassified"
    assert item.candidates[0].assessment == "not_assessed"
    assert item.queries_completed == 1
    assert "confidence" not in result.model_dump_json()


def test_unrelated_nearest_neighbors_do_not_become_evidence():
    index = index_manifest()
    result = match(
        [requirement()], index, lambda _: response(index, [hit(semantic_similarity=0.1)])
    )
    item = result.requirements[0]
    assert item.status == "no_candidates"
    assert item.reason == "no_candidates_above_retrieval_floor"
    assert item.candidates == []


def test_exact_unfamiliar_concept_is_a_candidate_but_generic_keyword_alone_is_not():
    index = index_manifest()
    rare = hit(content="client = ZorpDB.connect()", semantic_similarity=0.01, lexical_rank=1)
    generic = hit("other", "we write things", semantic_similarity=0.01, lexical_rank=2)
    found = rank_candidates([response(index, [rare, generic])], 0.15, 5, ("ZorpDB",))
    assert [c.chunk_id for c in found] == [rare.chunk_id]
    assert found[0].matched_concepts == ["ZorpDB"]
    assert found[0].assessment == "not_assessed"
    assert rank_candidates([response(index, [generic])], 0.15, 5) == []


@pytest.mark.parametrize("value", ["uncertain", "not_reliably_verifiable"])
def test_nonverifiable_and_uncertain_requirements_never_search_or_load_model(value):
    item = requirement().model_copy(update={"verifiability": value})

    def forbidden(_):
        pytest.fail("Unsearchable requirements must not call a provider")

    result = match_requirements(
        MatchingRequest(requirements=[item]),
        index_manifest(),
        forbidden,
        forbidden,
        max_tokens=256,
        min_similarity=0.35,
        max_seconds=90,
    )
    assert result.requirements[0].status == "not_searched"
    assert result.requirements[0].reason == value


def test_empty_index_reports_no_candidates_without_tokenization():
    index = index_manifest()
    index.coverage.chunk_count = 0
    result = match([requirement()], index, lambda _: pytest.fail("Empty index searched"))
    assert result.requirements[0].reason == "empty_index"


def test_documentation_and_dependency_only_hits_stay_unassessed():
    index = index_manifest()
    found = [hit("README.md", "We use Redis."), hit("pom.xml", "<artifactId>redis</artifactId>")]
    result = match([requirement("Use Redis.")], index, lambda _: response(index, found))
    candidates = result.requirements[0].candidates
    assert {c.source_kind for c in candidates} == {"documentation", "dependency_declaration"}
    assert all(c.assessment == "not_assessed" for c in candidates)
    assert result.warnings == ["candidates_are_not_assessments"]


@pytest.mark.parametrize(
    "path, expected",
    [
        ("new/runtime.weird", "unclassified"),
        ("Cargo.toml", "dependency_declaration"),
        ("docs/runtime.xyz", "documentation"),
        ("project/a.csproj", "dependency_declaration"),
    ],
)
def test_filename_hints_do_not_form_a_language_allowlist(path, expected):
    assert source_kind(path) == expected


def test_multiquery_fusion_merges_duplicate_votes_and_keeps_distinct_sources():
    index = index_manifest()
    first, second = hit(content="first"), hit("other", "second")
    result = rank_candidates(
        [
            response(index, [first, first, second]),
            response(index, [second, first]),
        ],
        0.35,
        5,
    )
    assert len(result) == 2
    by_id = {c.chunk_id: c for c in result}
    assert by_id[first.chunk_id].query_indices == [1, 2]
    assert by_id[first.chunk_id].retrieval_score == 1 / 61 + 1 / 62
    assert by_id[second.chunk_id].retrieval_score == 1 / 63 + 1 / 61


def test_overlap_content_deduplication_and_file_diversity_bound_results():
    index = index_manifest()
    base = hit(content="first")
    near = hit(content="overlapping", start_line=2, end_line=11)
    duplicate = hit("elsewhere", "first")
    later = [hit(content=f"block {n}", start_line=20 * n, end_line=20 * n + 9) for n in range(1, 5)]
    other = hit("other/new.lang", "other")
    result = rank_candidates([response(index, [base, near, duplicate, *later, other])], 0.35, 3)
    assert len(result) == 3
    assert near.chunk_id not in {c.chunk_id for c in result}
    assert duplicate.chunk_id not in {c.chunk_id for c in result}
    assert "other/new.lang" in {c.path for c in result}


@pytest.mark.parametrize("field", ["index_id", "source_snapshot_id", "commit_sha"])
def test_wrong_snapshot_fails_closed(field):
    index = index_manifest()
    bad = response(index, [hit()])
    setattr(bad, field, "b" * 40 if field == "commit_sha" else uuid4())
    with pytest.raises(IngestionError, match="Search snapshot changed"):
        match([requirement()], index, lambda _: bad)


def test_conflicting_citations_for_same_chunk_fail_closed():
    index = index_manifest()
    first = hit()
    changed = first.model_copy(update={"content": "invented"})
    with pytest.raises(IngestionError, match="Conflicting source"):
        rank_candidates([response(index, [first]), response(index, [changed])], 0.35, 5)


def test_provider_failure_does_not_return_partial_candidates_or_no_evidence():
    index = index_manifest()
    calls = []

    def retrieve(query):
        calls.append(query)
        if len(calls) == 2:
            raise IngestionError("embedding_failed", "PRIVATE provider detail", 503)
        return response(index, [hit()])

    result = match(
        [
            requirement("Use C++ without hosted infrastructure.", technical_concepts=["C++"]),
            requirement("Write documentation."),
        ],
        index,
        retrieve,
    )
    assert result.status == "completed_with_limitations"
    assert result.requirements[0].status == "retrieval_failed"
    assert result.requirements[0].candidates == []
    assert result.requirements[1].status == "candidates_found"
    assert "PRIVATE" not in result.model_dump_json()


def test_shared_time_budget_never_reports_skipped_work_as_no_evidence():
    ticks = iter([0, 0, 0, 100, 100])
    result = match([requirement(), requirement("Write reports.")], clock=lambda: next(ticks))
    assert result.requirements[0].status == "retrieval_failed"
    assert result.requirements[1].status == "not_searched"
    assert result.requirements[1].reason == "matching_budget_exceeded"


def test_tokenization_failure_is_explicit_and_partial_coverage_is_retained():
    index = index_manifest()
    index.status = "completed_with_limitations"
    index.coverage.failed_files = 1

    def broken(_):
        raise EmbeddingError("embedding_model_unavailable")

    result = match_requirements(
        MatchingRequest(requirements=[requirement()]),
        index,
        broken,
        broken,
        max_tokens=256,
        min_similarity=0.35,
        max_seconds=90,
    )
    assert result.requirements[0].status == "retrieval_failed"
    assert result.coverage.failed_files == 1
    assert "incomplete_repository_coverage" in result.warnings


def test_query_budget_failure_is_unsearched_and_retains_original_requirement():
    item = requirement("界" * 1500)
    result = match_requirements(
        MatchingRequest(requirements=[item]),
        index_manifest(),
        lambda _: pytest.fail("searched"),
        lambda text: len(text) + 2,
        max_tokens=256,
        min_similarity=0.35,
        max_seconds=90,
    )
    assert result.requirements[0].reason == "query_budget_exceeded"
    assert result.requirements[0].requirement.text == item.text
    assert result.status == "completed_with_limitations"
