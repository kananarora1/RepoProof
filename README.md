# RepoProof

RepoProof will connect job requirements to verifiable repository evidence. This
increment implements **Phase 0 (foundation)** and **Phase 1 (GitHub ingestion)**
from [the development plan](Development_Plan.md).

The backend reads a **public GitHub repository at an exact commit**, stores eligible
UTF-8 text without changing line endings, and returns a file manifest with coverage
and explicit omissions. It never executes repository code. No language allowlist,
LLM, embeddings, chunking, search, job-description analysis, or report UI is included.

## Run locally

Requirements: Docker Desktop with Compose. The alternative development workflow
uses Python 3.12, [uv](https://docs.astral.sh/uv/), Node 24, and PostgreSQL 18 with
[pgvector](https://github.com/pgvector/pgvector).

```sh
cp .env.example .env
docker compose up --build --wait
```

- Frontend starter: <http://localhost:5173>
- Interactive API: <http://localhost:8000/docs>
- Liveness: <http://localhost:8000/health>

Compose waits for PostgreSQL, runs Alembic, starts the API, and starts the frontend.
Its ports bind only to localhost. Database credentials in the example are for local
development. An optional read-only `GITHUB_TOKEN` increases GitHub's API allowance;
the application still refuses private repositories. Never commit `.env` files.

```sh
curl --fail http://localhost:8000/api/v1/repository-snapshots \
  -H 'Content-Type: application/json' \
  -d '{"repository_url":"https://github.com/octocat/Hello-World"}'
```

Save the returned `snapshot_id` and retrieve it with
`GET /api/v1/repository-snapshots/{snapshot_id}`. Ingestion is synchronous in Phase 1;
HTTP 201 means a snapshot was persisted. Always inspect its `status`: it can be
`completed`, `completed_with_limitations`, or `failed`. This manifest represents
ingestion, not a searchable index or a skills assessment.

`docker compose down` stops the stack while retaining its database volume.
Stored text has no automatic expiration in this local development increment.
`docker compose down --volumes` **deletes all local RepoProof database data**.
Per-analysis deletion and retention controls belong to Phase 6.

## Development and checks

Backend, from `backend/`:

```sh
uv sync --frozen --python 3.12
uv run ruff check app tests alembic
uv run ruff format --check app tests alembic
uv run pytest -q
```

Without `TEST_DATABASE_URL`, the PostgreSQL integration tests explicitly skip.
To run **all tests**, including real migrations and concurrency, use the isolated
Docker test service from the repository root:

```sh
docker compose --profile test run --build --rm test
```

It uses a separate database on temporary storage and uniquely named schemas.
Alternatively, set `TEST_DATABASE_URL` to a PostgreSQL/pgvector **test database**
before running pytest. Tests create and drop only their own schemas.

To run the backend outside Docker, copy `.env.example` to `backend/.env` and point
`DATABASE_URL` to your local PostgreSQL database. From `backend/`:

```sh
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --no-access-log
```

`/health` is a liveness check; it does not assert database readiness. Database errors
on ingestion or retrieval produce a redacted `storage_unavailable` response.

Frontend, from `frontend/`:

```sh
npm ci
npm run build
npm run dev
```

Python and JavaScript dependency lockfiles are committed. CI checks backend lint,
formatting, unit and PostgreSQL integration tests, the frontend build, and Compose
startup. Network access to GitHub is not needed for automated ingestion tests.

## Structure and implementation notes

- `backend/app/core`: settings, controlled errors, HTTP input limits and request IDs.
- `backend/app/services/github`: strict URL parsing and bounded GitHub HTTP access.
- `backend/app/services/ingestion`: eligibility, exact source lines, coverage, and orchestration.
- `backend/app/db`: SQLAlchemy models, transactions, and manifest persistence.
- `backend/app/schemas`: Pydantic input/output contracts.
- `backend/app/api`: thin synchronous HTTP endpoints.
- `backend/alembic`: versioned schema migrations.
- `backend/tests`: deterministic fixtures and real PostgreSQL checks.
- `frontend`: minimal React/TypeScript application starter.

Read [the architecture and Python guide](docs/architecture.md) for the module
contracts, database design, failure behavior, and Spring Boot comparisons.
Read [phase acceptance](docs/phase-acceptance.md) for verified and pending criteria.
