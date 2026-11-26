from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.db.models import Base, Repository, RepositoryFile, RepositorySnapshot
from app.main import create_app


@pytest.fixture
def api(repository_client):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(
        engine,
        tables=[
            Repository.__table__,
            RepositorySnapshot.__table__,
            RepositoryFile.__table__,
        ],
    )
    app = create_app(Settings(_env_file=None))
    app.state.session_factory = sessionmaker(engine, expire_on_commit=False)
    github, _ = repository_client({"src/unknown.custom": b"one\r\ntwo\r\n", ".env": b"secret"})
    app.state.github_transport = github.http._transport
    with TestClient(app) as client:
        yield client, app.state.session_factory
    engine.dispose()


def test_ingest_persist_and_read_manifest_without_exposing_source(api):
    client, factory = api
    response = client.post(
        "/api/v1/repository-snapshots", json={"repository_url": "https://github.com/o/r.git"}
    )
    assert response.status_code == 201, response.text
    manifest = response.json()
    assert manifest["commit_sha"] == "a" * 40
    assert manifest["status"] == "completed_with_limitations"
    assert manifest["coverage"]["skipped_files"] == 1
    assert "one" not in response.text
    assert "secret" not in response.text
    assert client.get(f"/api/v1/repository-snapshots/{manifest['snapshot_id']}").json() == manifest
    with factory() as session:
        file = session.scalar(select(RepositoryFile).where(RepositoryFile.status == "accepted"))
        assert file.content_text == "one\r\ntwo\r\n"
        assert file.line_count == 2
        snapshot = session.get(RepositorySnapshot, file.snapshot_id)
        assert snapshot.ingestion_config["version"] == "ingestion-v1"
        assert "github_token" not in snapshot.ingestion_config


def test_repeated_attempts_keep_distinct_snapshots_and_files(api):
    client, factory = api
    snapshots = [
        client.post(
            "/api/v1/repository-snapshots", json={"repository_url": "https://github.com/o/r"}
        ).json()
        for _ in range(2)
    ]
    assert snapshots[0]["snapshot_id"] != snapshots[1]["snapshot_id"]
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(Repository)) == 1
        assert session.scalar(select(func.count()).select_from(RepositorySnapshot)) == 2
        assert session.scalar(select(func.count()).select_from(RepositoryFile)) == 4
        # Deleting one snapshot cannot delete another snapshot's files.
        session.delete(session.get(RepositorySnapshot, UUID(snapshots[0]["snapshot_id"])))
        session.commit()
        assert session.scalar(select(func.count()).select_from(RepositoryFile)) == 2


def test_database_enforces_unique_paths_and_content_status(api):
    client, factory = api
    client.post("/api/v1/repository-snapshots", json={"repository_url": "https://github.com/o/r"})
    with factory() as session:
        original = session.scalar(select(RepositoryFile))
        duplicate = RepositoryFile(
            snapshot_id=original.snapshot_id,
            path=original.path,
            path_hash=original.path_hash,
            blob_sha=original.blob_sha,
            size_bytes=original.size_bytes,
            status="skipped",
            reason="excluded_directory",
        )
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
        session.add(
            RepositoryFile(
                snapshot_id=original.snapshot_id,
                path="invalid",
                path_hash="b" * 64,
                blob_sha="a" * 40,
                size_bytes=1,
                status="accepted",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_identity_reuse_is_rejected_without_partial_storage(api):
    client, factory = api
    with factory.begin() as session:
        session.add(
            Repository(github_id=999, owner="o", name="r", canonical_url="https://github.com/o/r")
        )
    response = client.post(
        "/api/v1/repository-snapshots", json={"repository_url": "https://github.com/o/r"}
    )
    assert response.status_code == 409
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(RepositorySnapshot)) == 0


def test_invalid_requests_unknown_snapshots_and_bounded_bodies(api):
    client, _ = api
    assert client.get(f"/api/v1/repository-snapshots/{uuid4()}").status_code == 404
    assert client.get("/api/v1/repository-snapshots/invalid").status_code == 422
    for payload in [
        {},
        {"repository_url": "http://localhost/secret"},
        {"repository_url": "https://github.com/o/r", "job_description": "later"},
    ]:
        response = client.post("/api/v1/repository-snapshots", json=payload)
        assert response.status_code == 422
        assert "localhost" not in response.text
    oversized = client.post("/api/v1/repository-snapshots", content=b"x" * 131073)
    assert oversized.status_code == 413
    assert "X-Request-ID" in oversized.headers


def test_unavailable_storage_is_a_redacted_retryable_error():
    app = create_app(Settings(_env_file=None, database_url="sqlite://"))
    with TestClient(app) as client:
        response = client.get(f"/api/v1/repository-snapshots/{uuid4()}")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "storage_unavailable"
    assert "SELECT" not in response.text
