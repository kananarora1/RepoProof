import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.db.models import CodeChunk, IndexFile, RepositoryFile, RepositoryIndex, RepositorySnapshot
from app.main import create_app
from app.services.embeddings.provider import MiniLMEmbedder
from tests.fakes import FakeEmbedder

pytestmark = pytest.mark.postgres


@pytest.fixture
def indexing_api(postgres, repository_client):
    engine, _, url = postgres
    with ExitStack() as stack:

        def make(files, *, provider=None, **settings):
            app = create_app(
                Settings(
                    _env_file=None,
                    database_url=url.render_as_string(hide_password=False),
                    **settings,
                )
            )
            app.state.embedder = provider or FakeEmbedder()
            github, _ = repository_client(files)
            app.state.github_transport = github.http._transport
            client = stack.enter_context(TestClient(app))
            response = client.post(
                "/api/v1/repository-snapshots", json={"repository_url": "https://github.com/o/r"}
            )
            assert response.status_code == 201, response.text
            return client, app, response.json()["snapshot_id"], sessionmaker(engine)

        yield make


def index(client, snapshot):
    response = client.post(f"/api/v1/repository-snapshots/{snapshot}/index")
    assert response.status_code in {200, 201}, response.text
    return response.json()


def search(client, index_id, query="HTTP controller", limit=10):
    response = client.post(
        f"/api/v1/repository-indexes/{index_id}/search", json={"query": query, "limit": limit}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_hybrid_search_persists_vectors_and_cites_exact_mixed_language_source(indexing_api):
    files = {
        "java/Main.java": b"HTTP controller\r\nreturn JSON;\r\n",
        "python/cache.py": b"cache_value = redis.get(key)\n",
        "web/app.ts": b"const routeHandler = () => response;\n",
        "go/main.go": b"package main\n",
        "rust/lib.rs": b"fn main() {}\n",
        "unknown/custom.xyz": b"a new source language\n",
    }
    client, app, snapshot, factory = indexing_api(files)
    manifest = index(client, snapshot)
    assert manifest["status"] == "completed"
    assert manifest["coverage"]["indexed_files"] == 6
    assert manifest["coverage"]["chunk_count"] == 6
    result = search(client, manifest["index_id"])
    assert result["hits"][0]["path"] == "java/Main.java"
    assert len({hit["chunk_id"] for hit in result["hits"]}) == len(result["hits"])
    for hit in result["hits"]:
        assert hit["content"].encode() == files[hit["path"]]
        assert "/blob/" + "a" * 40 in hit["source_url"]
        assert hit["start_line"] >= 1
    assert client.get(f"/api/v1/repository-indexes/{manifest['index_id']}").status_code == 200
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(CodeChunk)) == 6
        chunk = session.scalar(select(CodeChunk))
        assert len(chunk.embedding) == 384


def test_identifier_and_escaped_path_search(indexing_api):
    files = {"odd/space #?.xyz": b"getHTTPResponse(cache_key)\n", "other": b"unrelated code\n"}
    client, _, snapshot, _ = indexing_api(files)
    manifest = index(client, snapshot)
    hit = search(client, manifest["index_id"], query="HTTP response cache key")["hits"][0]
    assert hit["path"] == "odd/space #?.xyz"
    assert hit["lexical_rank"] == 1
    assert "space%20%23%3F.xyz" in hit["source_url"]
    assert hit["content"] == files[hit["path"]].decode()


def test_readme_heavy_repository_still_returns_other_relevant_files(indexing_api):
    client, _, snapshot, _ = indexing_api(
        {
            "README": b"".join(f"HTTP controller example {i}\n".encode() for i in range(20)),
            "src/Controller.xyz": b"HTTP controller GetMapping\n",
        },
        chunk_max_lines=1,
        chunk_overlap_lines=0,
    )
    manifest = index(client, snapshot)
    hits = search(client, manifest["index_id"], limit=3)["hits"]
    assert "src/Controller.xyz" in {hit["path"] for hit in hits}
    assert sum(hit["path"] == "README" for hit in hits) <= 2


def test_reuse_across_same_commit_snapshots_does_not_reencode(indexing_api):
    client, app, first_snapshot, _ = indexing_api({"source": b"HTTP controller\n"})
    first = index(client, first_snapshot)
    calls = len(app.state.embedder.batches)
    second_snapshot = client.post(
        "/api/v1/repository-snapshots", json={"repository_url": "https://github.com/o/r"}
    ).json()["snapshot_id"]
    response = client.post(f"/api/v1/repository-snapshots/{second_snapshot}/index")
    assert response.status_code == 200
    second = response.json()
    assert second["reused"]
    assert second["index_id"] == first["index_id"]
    assert second["source_snapshot_id"] == first_snapshot
    assert second["requested_snapshot_id"] == second_snapshot
    assert len(app.state.embedder.batches) == calls


def test_new_commit_configuration_and_model_versions_do_not_reuse_old_indexes(indexing_api):
    client, app, snapshot, factory = indexing_api({"source": b"HTTP controller\n"})
    first = index(client, snapshot)
    snapshot = client.post(
        "/api/v1/repository-snapshots", json={"repository_url": "https://github.com/o/r"}
    ).json()["snapshot_id"]
    with factory.begin() as session:
        session.get(RepositorySnapshot, UUID(snapshot)).commit_sha = "c" * 40
    second = index(client, snapshot)
    assert second["index_id"] != first["index_id"]
    assert second["commit_sha"] == "c" * 40
    app.state.settings = app.state.settings.model_copy(update={"chunk_max_chars": 1000})
    third = index(client, snapshot)
    assert third["index_id"] != second["index_id"]
    app.state.embedder.spec = replace(app.state.embedder.spec, revision="e" * 40)
    assert (
        client.post(
            f"/api/v1/repository-indexes/{third['index_id']}/search", json={"query": "HTTP"}
        ).status_code
        == 409
    )
    fourth = index(client, snapshot)
    assert fourth["index_id"] != third["index_id"]


def test_failed_embeddings_are_recorded_and_can_retry(indexing_api):
    provider = FakeEmbedder(error="embedding_failed")
    client, _, snapshot, factory = indexing_api({"source": b"HTTP controller\n"}, provider=provider)
    failed = index(client, snapshot)
    assert failed["status"] == "failed"
    assert failed["files"][0]["reason"] == "embedding_failed"
    assert (
        client.post(
            f"/api/v1/repository-indexes/{failed['index_id']}/search", json={"query": "HTTP"}
        ).status_code
        == 409
    )
    provider.error = None
    good = index(client, snapshot)
    assert good["index_id"] != failed["index_id"]
    assert good["status"] == "completed"
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(RepositoryIndex)) == 2
        assert session.scalar(select(func.count()).select_from(CodeChunk)) == 1


def test_search_is_isolated_to_the_requested_index(indexing_api):
    first_client, _, snapshot, _ = indexing_api({"first.java": b"HTTP controller\n"})
    first = index(first_client, snapshot)
    second_client, _, snapshot, _ = indexing_api({"second.xyz": b"different source\n"})
    second = index(second_client, snapshot)
    assert {h["path"] for h in search(second_client, second["index_id"])["hits"]} == {"second.xyz"}
    assert {h["path"] for h in search(first_client, first["index_id"])["hits"]} == {"first.java"}


@pytest.mark.parametrize(
    "corruption", ["snippet", "line_range", "source", "source_and_hash", "membership"]
)
def test_corrupted_citations_are_rejected(indexing_api, corruption):
    client, _, snapshot, factory = indexing_api({"source": b"HTTP controller\n"})
    manifest = index(client, snapshot)
    if corruption == "membership":
        other = client.post(
            "/api/v1/repository-snapshots", json={"repository_url": "https://github.com/o/r"}
        ).json()["snapshot_id"]
    with factory.begin() as session:
        chunk = session.scalar(select(CodeChunk))
        if corruption == "snippet":
            chunk.content = "invented content\n"
        elif corruption == "line_range":
            chunk.end_line = 999
        elif corruption in {"source", "source_and_hash"}:
            file = session.scalar(select(RepositoryFile))
            file.content_text = "changed source\n"
            if corruption == "source_and_hash":
                file.content_hash = hashlib.sha256(file.content_text.encode()).hexdigest()
                file.size_bytes = len(file.content_text.encode())
        else:
            file_id = session.scalar(
                select(RepositoryFile.id).where(RepositoryFile.snapshot_id == UUID(other))
            )
            session.scalar(select(IndexFile)).file_id = file_id
    response = client.post(
        f"/api/v1/repository-indexes/{manifest['index_id']}/search", json={"query": "HTTP"}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "source_integrity"
    assert "invented" not in response.text


def test_partial_coverage_empty_indexes_and_input_validation(indexing_api):
    client, _, snapshot, _ = indexing_api(
        {"good": b"HTTP source\n", "long": b"word " * 300, "empty": b""}
    )
    manifest = index(client, snapshot)
    assert manifest["status"] == "completed_with_limitations"
    assert manifest["coverage"]["failed_files"] == 1
    assert manifest["coverage"]["empty_files"] == 1
    assert search(client, manifest["index_id"])["coverage"]["warnings"] == ["line_budget"]
    for payload in (
        {"query": " "},
        {"query": "x", "limit": 21},
        {"query": "x", "limit": True},
        {"query": "x", "extra": 1},
        {"query": "\0"},
    ):
        assert (
            client.post(
                f"/api/v1/repository-indexes/{manifest['index_id']}/search", json=payload
            ).status_code
            == 422
        )
    assert client.get(f"/api/v1/repository-indexes/{uuid4()}").status_code == 404
    assert client.post(f"/api/v1/repository-snapshots/{uuid4()}/index").status_code == 404
    empty_client, _, snapshot, _ = indexing_api({"empty": b""})
    empty = index(empty_client, snapshot)
    assert search(empty_client, empty["index_id"])["hits"] == []


def test_concurrent_builds_persist_one_reusable_index(indexing_api):
    barrier = Barrier(2)

    class ConcurrentEmbedder(FakeEmbedder):
        def encode(self, texts):
            barrier.wait(timeout=10)
            return super().encode(texts)

    client, _, snapshot, factory = indexing_api(
        {"source": b"HTTP controller\n"}, provider=ConcurrentEmbedder()
    )
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: index(client, snapshot), range(2)))
    assert results[0]["index_id"] == results[1]["index_id"]
    assert sum(item["reused"] for item in results) == 1
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(RepositoryIndex)) == 1
        assert session.scalar(select(func.count()).select_from(CodeChunk)) == 1


def test_query_failures_are_explicit_without_silent_lexical_fallback(indexing_api):
    provider = FakeEmbedder()
    client, _, snapshot, factory = indexing_api({"source": b"HTTP controller\n"}, provider=provider)
    manifest = index(client, snapshot)
    search(client, manifest["index_id"], query="'; DROP TABLE code_chunks; --")
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(CodeChunk)) == 1
    provider.error = "embedding_failed"
    response = client.post(
        f"/api/v1/repository-indexes/{manifest['index_id']}/search", json={"query": "HTTP"}
    )
    assert response.status_code == 503
    provider.error = "embedding_token_budget"
    response = client.post(
        f"/api/v1/repository-indexes/{manifest['index_id']}/search", json={"query": "HTTP"}
    )
    assert response.status_code == 422


def test_source_omissions_are_retained_in_index_and_search_coverage(indexing_api):
    client, _, snapshot, _ = indexing_api(
        {"source": b"HTTP controller\n", ".env": b"secret", "image": b"\0data"}
    )
    manifest = index(client, snapshot)
    assert manifest["status"] == "completed_with_limitations"
    coverage = search(client, manifest["index_id"])["coverage"]
    assert coverage["source"]["skipped_files"] == 2
    assert coverage["indexed_files"] == 1


@pytest.mark.real_embeddings
@pytest.mark.skipif(os.getenv("RUN_REAL_EMBEDDINGS") != "1", reason="Real-model opt-in required")
def test_real_semantic_code_search_without_matching_query_keywords(indexing_api):
    provider = MiniLMEmbedder(Settings().embedding_model_dir)
    client, _, snapshot, _ = indexing_api(
        {
            "api/Main.java": (
                b"// HTTP endpoint receives browser traffic and returns JSON.\n"
                b'@PostMapping("/users")\n'
                b"public User createUser(User body) { return service.save(body); }\n"
            ),
            "db/schema.sql": (
                b"-- Database storage writes customer records to PostgreSQL tables.\n"
                b"CREATE TABLE customers (id INT);\n"
            ),
            "jobs/cleanup.go": (
                b"// Scheduled cleanup removes expired files every night.\nfunc cleanup() {}\n"
            ),
        },
        provider=provider,
    )
    manifest = index(client, snapshot)
    assert manifest["status"] == "completed"
    hits = search(client, manifest["index_id"], query="handling incoming network requests")["hits"]
    assert hits[0]["path"] == "api/Main.java"
    assert hits[0]["lexical_rank"] is None
    assert hits[0]["semantic_rank"] == 1
