import hashlib
import os
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from alembic import command
from app.core.config import Settings
from app.main import create_app
from app.services.github.client import GitHubClient
from tests.fakes import FakeEmbedder


@pytest.fixture
def postgres(monkeypatch):
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL/pgvector integration tests")
    url = make_url(database_url)
    if url.get_backend_name() != "postgresql":
        pytest.fail("TEST_DATABASE_URL must be PostgreSQL")
    schema = f"repoproof_test_{uuid4().hex}"
    admin = create_engine(url, hide_parameters=True)
    with admin.begin() as connection:
        # The extension is database-wide. Keep it outside disposable test schemas so
        # separate test processes cannot hide or drop each other's vector type.
        connection.execute(text("SELECT pg_advisory_xact_lock(72184501)"))
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public"))
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped_url = url.update_query_dict({"options": f"-csearch_path={schema},public"})
    monkeypatch.setenv("DATABASE_URL", scoped_url.render_as_string(hide_password=False))
    engine = create_engine(scoped_url, hide_parameters=True)
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.attributes["version_table_schema"] = schema
    try:
        command.upgrade(config, "head")
        yield engine, config, scoped_url
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


@pytest.fixture
def repository_client():
    """Serve real Git object hashes through HTTPX's in-memory transport."""

    def make(files, *, settings=None, entries=None, truncated=False, blob_status=None):
        settings = settings or Settings(_env_file=None)
        blobs = {}
        tree = []
        for path, body in files.items():
            sha = hashlib.sha1(f"blob {len(body)}\0".encode() + body).hexdigest()
            blobs[sha] = body
            tree.append(
                {"path": path, "sha": sha, "type": "blob", "mode": "100644", "size": len(body)}
            )
        tree.extend(entries or [])
        requests = []

        def handler(request):
            requests.append(request)
            path = request.url.path
            if path == "/repos/o/r":
                return httpx.Response(
                    200,
                    json={
                        "id": 100,
                        "name": "r",
                        "owner": {"login": "o"},
                        "private": False,
                        "default_branch": "main",
                    },
                )
            if "/commits/" in path:
                return httpx.Response(
                    200, json={"sha": "a" * 40, "commit": {"tree": {"sha": "b" * 40}}}
                )
            if "/trees/" in path:
                return httpx.Response(
                    200, json={"sha": "b" * 40, "tree": tree, "truncated": truncated}
                )
            if blob_status:
                return httpx.Response(blob_status)
            return httpx.Response(200, content=blobs[path.rsplit("/", 1)[1]])

        github = GitHubClient(
            settings, httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda _: None
        )
        return github, requests

    return make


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
