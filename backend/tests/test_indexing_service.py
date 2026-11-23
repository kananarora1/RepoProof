from dataclasses import replace
from uuid import uuid4

import pytest

from app.core.config import Settings
from app.services.indexing.service import (
    build_index,
    index_configuration,
    reuse_key,
)
from tests.fakes import FakeEmbedder, make_source


def test_builds_batches_and_preserves_exact_source():
    embedder = FakeEmbedder()
    source = make_source(
        {
            "api/Main.java": "HTTP controller\r\nreturn response;\r\n",
            "web/app.ts": "export const value = 1;\n",
            "empty": "",
        }
    )
    configuration = index_configuration(Settings(_env_file=None, embedding_batch_size=1), embedder)
    result = build_index(source, configuration, embedder)
    assert result.status == "completed"
    assert result.coverage.indexed_files == 2
    assert result.coverage.empty_files == 1
    assert result.coverage.chunk_count == 2
    assert len(embedder.batches) == 2
    assert result.files[0].chunks[0].content == source.files[0].content
    assert result.reuse_key is not None


def test_oversized_line_is_a_whole_file_failure_with_visible_coverage():
    embedder = FakeEmbedder()
    source = make_source({"bad": "short\n" + "word " * 300, "good": "source\n"})
    result = build_index(source, index_configuration(Settings(_env_file=None), embedder), embedder)
    assert result.status == "completed_with_limitations"
    assert result.coverage.failed_files == 1
    assert result.files[0].reason == "line_budget"
    assert result.files[0].chunks == []
    assert result.reuse_key is None


@pytest.mark.parametrize(
    "code", ["embedding_failed", "embedding_model_unavailable", "invalid_embedding"]
)
def test_provider_failure_is_recorded_and_partial_files_are_discarded(code):
    embedder = FakeEmbedder(error=code)
    source = make_source({"a": "one\ntwo\nthree\n", "b": "four\n"})
    settings = Settings(
        _env_file=None, chunk_max_lines=2, chunk_overlap_lines=0, embedding_batch_size=1
    )
    result = build_index(source, index_configuration(settings, embedder), embedder)
    assert result.status == "failed"
    assert result.coverage.chunk_count == 0
    assert result.coverage.failed_files == 1
    assert result.coverage.unprocessed_files == 1
    assert len(embedder.batches) == 1
    assert result.reuse_key is None


def test_corrupt_source_cannot_be_chunked_or_cached():
    embedder = FakeEmbedder()
    source = make_source({"a": "source\n"})
    source.files[0] = replace(source.files[0], content="altered\n")
    result = build_index(source, index_configuration(Settings(_env_file=None), embedder), embedder)
    assert result.status == "failed"
    assert result.files[0].reason == "source_integrity"
    assert embedder.batches == []


def test_chunk_and_time_budgets_are_explicit():
    embedder = FakeEmbedder()
    source = make_source({"large": "one\ntwo\n", "small": "three\n"})
    settings = Settings(
        _env_file=None, chunk_max_lines=1, chunk_overlap_lines=0, max_index_chunks=1
    )
    configuration = index_configuration(settings, embedder)
    result = build_index(source, configuration, embedder)
    assert result.coverage.unprocessed_files == 1
    assert result.files[0].reason == "chunk_budget"
    assert result.coverage.chunk_count == 1
    times = iter([0.0, 1000.0, 1000.0])
    result = build_index(source, configuration, embedder, clock=lambda: next(times))
    assert result.coverage.unprocessed_files == 2
    assert result.coverage.chunk_count == 0
    assert result.reuse_key is None


def test_reuse_requires_same_identity_commit_manifest_and_configuration():
    source = make_source({"a": "source\n"})
    provider = FakeEmbedder()
    configuration = index_configuration(Settings(_env_file=None), provider)
    key = reuse_key(source, configuration)
    clone = replace(source, snapshot_id=uuid4(), files=[replace(source.files[0], id=uuid4())])
    assert reuse_key(clone, configuration) == key
    assert reuse_key(replace(source, commit_sha="c" * 40), configuration) != key
    assert reuse_key(replace(source, repository_id=uuid4()), configuration) != key
    clone.files[0] = replace(clone.files[0], status="unprocessed", reason="time_budget")
    assert reuse_key(clone, configuration) != key
    assert reuse_key(source, {**configuration, "version": "next"}) != key
    assert reuse_key(source, {**configuration, "embedding": {"revision": "other"}}) != key
