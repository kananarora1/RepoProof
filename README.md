# RepoProof

RepoProof will connect job requirements to verifiable repository evidence. This
increment implements **Phase 0 (foundation)**, **Phase 1 (GitHub ingestion)**, and
**Phase 2 (chunking and hybrid search)**
from [the development plan](Development_Plan.md).

The backend reads a **public GitHub repository at an exact commit**, stores eligible
UTF-8 text without changing line endings, and returns a file manifest with coverage
and explicit omissions. Stored source can be chunked and searched using local
embeddings plus PostgreSQL full-text search. Results contain verified source lines
and commit-specific GitHub links. It never executes repository code and has no
programming-language allowlist. Job-description extraction, evidence assessment,
background analysis jobs, and a search/report UI belong to later phases.

## Run locally

Requirements: Docker Desktop with Compose. The alternative development workflow
uses Python 3.12, [uv](https://docs.astral.sh/uv/), Node 24, and PostgreSQL 18 with
[pgvector](https://github.com/pgvector/pgvector).

```sh
cp .env.example .env
docker compose up --build --wait
docker compose --profile models run --build --rm model-setup
```

- Frontend starter: <http://localhost:5173>
- Interactive API: <http://localhost:8000/docs>
- Liveness: <http://localhost:8000/health>

Compose waits for PostgreSQL, runs Alembic, starts the API, and starts the frontend.
Model setup explicitly downloads about 91 MB of pinned, hash-verified MiniLM assets
into a Docker volume. It is idempotent; the API mounts these assets read-only and
does not download models or transmit source text during embedding/search requests.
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
`completed`, `completed_with_limitations`, or `failed`.

To index and search an ingested snapshot, use the API docs or replace the IDs below:

```sh
curl --fail -X POST http://localhost:8000/api/v1/repository-snapshots/SNAPSHOT_ID/index
curl --fail http://localhost:8000/api/v1/repository-indexes/INDEX_ID
curl --fail http://localhost:8000/api/v1/repository-indexes/INDEX_ID/search \
  -H 'Content-Type: application/json' \
  -d '{"query":"handling incoming network requests","limit":5}'
```

Index creation is synchronous and returns 201 for a saved attempt or 200 for a
reused index. Inspect status and coverage: failed or unprocessed files are reported
explicitly. Fully built indexes can reuse the same commit/content/policy across
separate ingestion snapshots. Both requested and original source snapshot IDs are
returned, so reuse is visible. New commits/configurations do not reuse old vectors.
Failed/partial indexing attempts can be retried with the same POST.

Search combines lexical and exact cosine rankings using reciprocal-rank fusion.
Results are **candidate snippets**, not skill assessments. Fusion scores are ranking
values, not confidence or job-fit percentages; unrelated queries can still return
the nearest available candidates. Ingestion coverage and indexing omissions accompany
every search response. MiniLM is English-focused; readable source from any programming
language remains eligible, while retrieval quality varies.

`docker compose down` stops the stack while retaining its database volume.
Stored text has no automatic expiration in this local development increment.
`docker compose down --volumes` **deletes all local RepoProof database data and downloaded models**.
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
To run database tests, including real migrations and concurrency, use the isolated
Docker test service from the repository root:

```sh
docker compose --profile test run --build --rm test
```

The regular suite uses deterministic vectors for database tests and explicitly
skips two real-model tests. After model setup, include real semantic tests with:

```sh
docker compose --profile test run --build --rm -e RUN_REAL_EMBEDDINGS=1 test
```

It uses a separate database on temporary storage and uniquely named schemas.
Alternatively, set `TEST_DATABASE_URL` to a PostgreSQL/pgvector **test database**
before running pytest. Tests create and drop only their own schemas.

To run the backend outside Docker, copy `.env.example` to `backend/.env` and point
`DATABASE_URL` to your local PostgreSQL database. From `backend/`:

```sh
uv run alembic upgrade head
uv run python -m app.services.embeddings.download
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
formatting, unit and PostgreSQL integration tests, real-model semantic retrieval,
the frontend build, and Compose startup. Model assets are cached and verified in CI.
Network access to GitHub is not needed for automated ingestion tests.

## Structure and implementation notes

- `backend/app/core`: settings, controlled errors, HTTP input limits and request IDs.
- `backend/app/services/github`: strict URL parsing and bounded GitHub HTTP access.
- `backend/app/services/ingestion`: eligibility, exact source lines, coverage, and orchestration.
- `backend/app/services/indexing`: line-aware chunking, indexing, lexical terms, and rank fusion.
- `backend/app/services/embeddings`: pinned model setup and bounded local CPU inference.
- `backend/app/db`: SQLAlchemy models, transactions, and manifest persistence.
- `backend/app/schemas`: Pydantic input/output contracts.
- `backend/app/api`: thin synchronous HTTP endpoints.
- `backend/alembic`: versioned schema migrations.
- `backend/tests`: deterministic fixtures and real PostgreSQL checks.
- `frontend`: minimal React/TypeScript application starter.

Read [the architecture and Python guide](docs/architecture.md) for the module
contracts, database design, failure behavior, and Spring Boot comparisons.
Read [the Phase 2 guide](docs/phase-2.md) for indexing/search contracts, configuration,
reuse rules, and Python concepts introduced in this phase.
Read [phase acceptance](docs/phase-acceptance.md) for verified and pending criteria.
