import os
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.db.models import CodeChunk, RepositoryFile
from app.services.embeddings.provider import MiniLMEmbedder
from tests.fakes import FakeEmbedder
from tests.test_search_postgres import index

pytestmark = pytest.mark.postgres


def supplied(text="Handle incoming HTTP requests.", **changes):
    return {
        "requirement_id": str(uuid4()),
        "text": text,
        "category": "technical",
        "priority": "unspecified",
        "verifiability": "potentially_verifiable",
        "technical_concepts": [],
        **changes,
    }


def candidates(client, index_id, items=None, **extra):
    return client.post(
        f"/api/v1/repository-indexes/{index_id}/requirement-candidates",
        json={"requirements": items or [supplied()], **extra},
    )


def test_requirements_match_unknown_and_mixed_source_without_calling_extractor(indexing_api):
    files = {
        "src/Api.java": b"@GetMapping HTTP controller\r\nreturn JSON;\r\n",
        "new/runtime.unknown": b"route handler handles HTTP requests\n",
        "cache/data.go": b"cache values\n",
    }
    client, app, snapshot, _ = indexing_api(files)
    manifest = index(client, snapshot)

    class NoLLM:
        def generate(self, *args, **kwargs):
            pytest.fail("Phase 4 must not call an LLM")

    app.state.requirement_provider = NoLLM()
    items = [
        supplied(),
        supplied(
            "Bachelor degree required.",
            category="education",
            verifiability="not_reliably_verifiable",
        ),
    ]
    result = candidates(client, manifest["index_id"], items)
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["commit_sha"] == manifest["commit_sha"]
    assert data["source_snapshot_id"] == snapshot
    assert [r["requirement"] for r in data["requirements"]] == items
    found = data["requirements"][0]
    assert found["status"] == "candidates_found"
    assert {h["path"] for h in found["candidates"]} == {"src/Api.java", "new/runtime.unknown"}
    for h in found["candidates"]:
        assert h["content"].encode() == files[h["path"]]
        assert "/blob/" + "a" * 40 in h["source_url"]
        assert h["semantic_similarity"] == pytest.approx(1)
        assert h["assessment"] == "not_assessed"
    assert data["requirements"][1]["status"] == "not_searched"
    assert data["requirements"][1]["queries"] == []


def test_unrelated_and_empty_indexes_have_explicit_no_candidate_results(indexing_api):
    client, _, snapshot, _ = indexing_api({"unrelated": b"cache storage\n"})
    manifest = index(client, snapshot)
    item = candidates(client, manifest["index_id"]).json()["requirements"][0]
    assert item["status"] == "no_candidates"
    assert item["reason"] == "no_candidates_above_retrieval_floor"
    empty_client, app, snapshot, _ = indexing_api({"empty": b""})
    empty = index(empty_client, snapshot)
    app.state.embedder.error = "embedding_model_unavailable"
    before = len(app.state.embedder.batches)
    item = candidates(empty_client, empty["index_id"]).json()["requirements"][0]
    assert item["reason"] == "empty_index"
    assert len(app.state.embedder.batches) == before


def test_dependency_and_documentation_claims_are_candidates_not_implementation(indexing_api):
    client, _, snapshot, _ = indexing_api(
        {
            "README.md": b"HTTP controller support is claimed here\n",
            "package.json": b'{"dependencies":{"http-controller":"1"}}\n',
        }
    )
    manifest = index(client, snapshot)
    data = candidates(client, manifest["index_id"]).json()
    hits = data["requirements"][0]["candidates"]
    assert {h["source_kind"] for h in hits} == {"documentation", "dependency_declaration"}
    assert all(h["assessment"] == "not_assessed" for h in hits)
    assert data["configuration"]["assessment"] == "not_assessed"


def test_partial_coverage_is_visible_and_searches_are_isolated(indexing_api):
    first_client, _, snapshot, _ = indexing_api(
        {"first.xyz": b"HTTP controller\n", ".env": b"private"}
    )
    first = index(first_client, snapshot)
    second_client, _, snapshot, _ = indexing_api({"second.xyz": b"HTTP route handler\n"})
    second = index(second_client, snapshot)
    data = candidates(first_client, first["index_id"]).json()
    assert data["status"] == "completed_with_limitations"
    assert data["coverage"]["source"]["skipped_files"] == 1
    assert {h["path"] for h in data["requirements"][0]["candidates"]} == {"first.xyz"}
    other = candidates(second_client, second["index_id"]).json()
    assert {h["path"] for h in other["requirements"][0]["candidates"]} == {"second.xyz"}


@pytest.mark.parametrize("corruption", ["snippet", "file", "range", "zero_vector"])
def test_source_or_vector_corruption_never_returns_candidate_success(indexing_api, corruption):
    client, _, snapshot, factory = indexing_api({"source": b"HTTP controller\n"})
    manifest = index(client, snapshot)
    with factory.begin() as session:
        chunk = session.scalar(select(CodeChunk))
        if corruption == "snippet":
            chunk.content = "invented snippet"
        elif corruption == "file":
            session.scalar(select(RepositoryFile)).content_text = "changed source"
        elif corruption == "range":
            chunk.end_line = 999
        else:
            chunk.embedding = [0.0] * 384
    result = candidates(client, manifest["index_id"])
    assert result.status_code == 409, result.text
    assert result.json()["error"]["code"] == "source_integrity"
    assert "invented snippet" not in result.text


def test_embedding_failure_is_failed_retrieval_and_version_mismatch_fails_closed(indexing_api):
    client, app, snapshot, _ = indexing_api({"source": b"HTTP controller\n"})
    manifest = index(client, snapshot)
    app.state.embedder.error = "embedding_failed"
    result = candidates(client, manifest["index_id"])
    assert result.status_code == 200, result.text
    item = result.json()["requirements"][0]
    assert item["status"] == "retrieval_failed"
    assert item["error"]["code"] == "embedding_failed"
    assert item["candidates"] == []
    app.state.embedder.error = None
    app.state.embedder.spec = replace(app.state.embedder.spec, revision="b" * 40)
    assert candidates(client, manifest["index_id"]).status_code == 409


def test_failed_unknown_indexes_and_invalid_requests_are_explicit(indexing_api):
    client, _, snapshot, _ = indexing_api(
        {"source": b"HTTP source"}, provider=FakeEmbedder(error="embedding_failed")
    )
    failed = index(client, snapshot)
    assert candidates(client, failed["index_id"]).status_code == 409
    assert candidates(client, uuid4()).status_code == 404
    duplicate = supplied()
    for payload in (
        {"requirements": []},
        {"requirements": [duplicate, duplicate]},
        {"requirements": [supplied()] * 11},
        {"requirements": [supplied()], "limit_per_requirement": True},
        {"requirements": [supplied()], "limit_per_requirement": 11},
        {"requirements": [supplied(technical_concepts=["invented"])]},
        {"requirements": [supplied()], "extra": 1},
    ):
        result = client.post(
            f"/api/v1/repository-indexes/{uuid4()}/requirement-candidates", json=payload
        )
        assert result.status_code == 422
        assert "invented" not in result.text


@pytest.mark.real_embeddings
@pytest.mark.skipif(os.getenv("RUN_REAL_EMBEDDINGS") != "1", reason="Real-model opt-in required")
def test_real_embedding_paraphrase_and_unrelated_requirement(indexing_api):
    provider = MiniLMEmbedder(Settings(_env_file=None).embedding_model_dir)
    client, _, snapshot, _ = indexing_api(
        {
            "api/Main.java": (
                b"// HTTP endpoint receives browser traffic and returns JSON.\n"
                b'@PostMapping("/users")\n'
                b"public User createUser(User body) { return service.save(body); }\n"
            ),
            "db/schema.sql": b"CREATE TABLE customers (id INT);\n",
            "jobs/cleanup.go": (
                b"// Scheduled cleanup removes expired files every night.\nfunc cleanup() {}\n"
            ),
        },
        provider=provider,
    )
    manifest = index(client, snapshot)
    result = candidates(
        client,
        manifest["index_id"],
        [
            supplied("handling incoming network requests"),
            supplied("Reconcile payroll and statutory tax liabilities.", category="responsibility"),
            supplied("Perform cardiac surgery.", category="responsibility"),
            supplied("Produce botanical illustrations.", category="responsibility"),
            supplied(
                "Develop oceanographic sensor calibration procedures.", category="responsibility"
            ),
        ],
    )
    assert result.status_code == 200, result.text
    positive, *negatives = result.json()["requirements"]
    assert positive["status"] == "candidates_found"
    assert positive["candidates"][0]["path"] == "api/Main.java"
    assert positive["candidates"][0]["lexical_rank"] is None
    assert all(item["status"] == "no_candidates" for item in negatives), negatives
