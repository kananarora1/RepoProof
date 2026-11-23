"""Real PostgreSQL tests: each test owns a temporary schema, never existing tables."""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from alembic import command
from app.core.config import Settings
from app.db.models import Base, Repository, RepositoryFile, RepositorySnapshot
from app.db.snapshots import save_snapshot
from app.main import create_app
from app.services.github.urls import parse_repository_url
from app.services.ingestion.service import ingest_repository

pytestmark = pytest.mark.postgres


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
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped_url = url.update_query_dict({"options": f"-csearch_path={schema},public"})
    monkeypatch.setenv("DATABASE_URL", scoped_url.render_as_string(hide_password=False))
    engine = create_engine(scoped_url, hide_parameters=True)
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    # Do not discover an unrelated version table later in the search path.
    config.attributes["version_table_schema"] = schema
    try:
        command.upgrade(config, "head")
        yield engine, config, scoped_url
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def test_migration_round_trip_and_model_consistency(postgres):
    engine, config, _ = postgres
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT extversion FROM pg_extension WHERE extname='vector'"))
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version")) == "0001_ingestion"
        )


def test_real_api_persists_mixed_language_source_and_coverage(postgres, repository_client):
    engine, _, url = postgres
    app = create_app(
        Settings(_env_file=None, database_url=url.render_as_string(hide_password=False))
    )
    github, _ = repository_client(
        {
            "api/Main.java": b"class Main {}\r\n",
            "web/App.tsx": b"export const x = 1;\n",
            "custom/unknown.extension": b"source in any language\n",
            "image": b"\0binary",
        }
    )
    app.state.github_transport = github.http._transport
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/repository-snapshots", json={"repository_url": "https://github.com/o/r"}
        )
        assert response.status_code == 201, response.text
        result = response.json()
        assert result["coverage"]["accepted_files"] == 3
        assert result["coverage"]["skipped_files"] == 1
        assert client.get(f"/api/v1/repository-snapshots/{result['snapshot_id']}").json() == result
    with sessionmaker(engine)() as session:
        source = session.scalar(
            select(RepositoryFile).where(RepositoryFile.path == "api/Main.java")
        )
        assert source.content_text == "class Main {}\r\n"


def test_concurrent_ingestions_share_identity_but_preserve_attempts(postgres, repository_client):
    engine, _, _ = postgres
    github, _ = repository_client({"code": b"source\n"})
    result = ingest_repository(
        parse_repository_url("https://github.com/o/r"), github, github.settings
    )
    factory = sessionmaker(engine)

    def persist(_):
        with factory.begin() as session:
            return save_snapshot(session, result)

    with ThreadPoolExecutor(max_workers=4) as executor:
        snapshot_ids = list(executor.map(persist, range(4)))
    assert len(set(snapshot_ids)) == 4
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(Repository)) == 1
        assert session.scalar(select(func.count()).select_from(RepositorySnapshot)) == 4
        assert session.scalar(select(func.count()).select_from(RepositoryFile)) == 4


def test_long_paths_do_not_overflow_a_postgres_index(postgres, repository_client):
    engine, _, _ = postgres
    path = "/".join(uuid4().hex for _ in range(100))
    github, _ = repository_client({path: b"source\n"})
    result = ingest_repository(
        parse_repository_url("https://github.com/o/r"), github, github.settings
    )
    with sessionmaker(engine).begin() as session:
        snapshot_id = save_snapshot(session, result)
        file = session.scalar(
            select(RepositoryFile).where(RepositoryFile.snapshot_id == snapshot_id)
        )
        assert file.path == path


def test_migration_version_lookup_cannot_escape_its_schema(postgres, monkeypatch):
    engine, _, url = postgres
    own, fallback = f"own_{uuid4().hex}", f"fallback_{uuid4().hex}"
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.attributes["version_table_schema"] = own
    with engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{own}"'))
        connection.execute(text(f'CREATE SCHEMA "{fallback}"'))
        connection.execute(text(f'CREATE TABLE "{fallback}".alembic_version (version_num TEXT)'))
        connection.execute(
            text(f"INSERT INTO {fallback}.alembic_version VALUES ('0001_ingestion')")
        )
    scoped = url.update_query_dict({"options": f"-csearch_path={own},{fallback},public"})
    monkeypatch.setenv("DATABASE_URL", scoped.render_as_string(hide_password=False))
    try:
        command.upgrade(config, "head")
        with engine.connect() as connection:
            assert connection.scalar(text(f"SELECT to_regclass('{own}.repositories')"))
            assert connection.scalar(
                text(f"SELECT version_num FROM {fallback}.alembic_version")
            ) == ("0001_ingestion")
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{own}" CASCADE'))
            connection.execute(text(f'DROP SCHEMA "{fallback}" CASCADE'))
