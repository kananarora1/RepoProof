# RepoProof

RepoProof will connect job requirements to verifiable repository evidence. This
increment implements **Phase 0 (foundation)**, **Phase 1 (GitHub ingestion)**, and
**Phase 2 (chunking and hybrid search)**, **Phase 3 (JD requirement extraction)**,
**Phase 4 (requirement candidate retrieval)**, **Phase 5 (condition-level evidence assessment)**,
and the **Phase 6 backend (durable jobs, reports, retries, deletion and source caching)**
from [the development plan](Development_Plan.md).

The backend reads a **public GitHub repository at an exact commit**, stores eligible
UTF-8 text without changing line endings, and returns a file manifest with coverage
and explicit omissions. Stored source can be chunked and searched using local
embeddings plus PostgreSQL full-text search. Results contain verified source lines
and commit-specific GitHub links. It never executes repository code and has no
programming-language allowlist. A separate local Ollama service extracts structured
JD requirements with exact source quotes and explicit repository verifiability.
Supplied, reviewed requirements can now retrieve bounded repository candidates without
calling the extractor. A separate opt-in worker coordinates the pipeline and persists reports.
The report UI belongs to Phase 7. JD extraction remains provisional on broader inputs; its
initial contract acceptance does not establish general extraction accuracy.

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

For model work, use Ollama on the Kaggle GPU host with `OLLAMA_NO_CLOUD=1` and make sure
`OLLAMA_MODEL` (default `qwen2.5-coder:7b`) is already installed. The API never
downloads an LLM or falls back to a cloud model. Docker Desktop reaches the host
server through `host.docker.internal` in the original local setup. Real inference is not
started on the Mac; GPU worker setup and the shared database requirement are described in
[the Phase 6 guide](docs/phase-6.md).

In Swagger, the JD endpoint defaults to **text/plain**. Paste the JD directly,
including line breaks, quotes, backslashes, and Unicode; no JSON escaping is needed.
Existing JSON clients also work, including raw multiline JD strings. Input decoding
preserves the JD's text and source offsets rather than stripping special characters.

```sh
curl --fail http://localhost:8000/api/v1/requirement-extractions \
  -H 'Content-Type: text/plain; charset=utf-8' --data-binary @job-description.txt
```

The JSON form remains available:

```sh
curl --fail http://localhost:8000/api/v1/requirement-extractions \
  -H 'Content-Type: application/json' \
  -d '{"job_description":"Must build REST APIs in Java.\nExcellent communication skills."}'
```

Retrieve the saved result with `GET /api/v1/requirement-extractions/{extraction_id}`.
HTTP 201 means an attempt was saved; inspect `status`, `warnings`, `coverage`, and
`error`. Local generation can take several minutes; the default provider budget is
600 seconds, configurable downward with `OLLAMA_TIMEOUT_SECONDS`. Each requirement includes original wording,
category, explicit/unspecified priority, repository verifiability, normalized concepts,
and exact source offsets. `potentially_verifiable` does not mean evidence was found.
This endpoint receives only a JD and does not automatically search a repository.
Read [the Phase 3 guide](docs/phase-3.md) for setup, contracts, limits, and tests.

For Phase 4, POST supplied requirements to
`/api/v1/repository-indexes/{index_id}/requirement-candidates` with `requirements` and
an optional `limit_per_requirement` (default 5). Each requirement supplies its UUID,
text, category, priority, verifiability and optional grounded `technical_concepts`.
See [the Phase 4 example and field guide](docs/phase-4.md) for the complete request.

The response preserves each requirement and returns candidate snippets with exact
commit-specific citations, or an explicit no-candidate/unsearched/failure outcome.
Uncertain and non-verifiable requirements are not searched. Every candidate is
`not_assessed`; dependency and documentation hints do not establish implementation.
Cosine similarity and query-rank scores are retrieval signals, not confidence values.
`MATCHING_MIN_SIMILARITY` defaults to 0.15; exact supplied concept matches in content
also remain eligible. `MAX_MATCHING_SECONDS` defaults to a cooperative 90-second
budget. No matching result is persisted in this phase.

`docker compose down` stops the stack while retaining its database volume.
Stored text has no automatic expiration in this local development increment.
`docker compose down --volumes` **deletes all local RepoProof database data and downloaded models**.
Use `DELETE /api/v1/analyses/{id}` to remove an analysis and its owned JD, results and report.
Shared cached sources survive while referenced, then analysis-managed sources are removed
after their last owner. Standalone ingestion/index/assessment data has an independent lifetime.

Phase 6 APIs are `POST /api/v1/analyses`, `GET /api/v1/analyses/{id}`,
`GET /api/v1/analyses/{id}/report`, `POST /api/v1/analyses/{id}/retry`, and
`DELETE /api/v1/analyses/{id}`. Reports preserve evidence classes, exact citations,
coverage, unverifiable requirements and limitations; they do not produce a hiring score.
Normal Compose startup excludes the worker. See [contracts and GPU validation](docs/phase-6.md).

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

The regular suite uses deterministic providers and explicitly skips model-dependent
tests. After model setup, include real semantic retrieval tests with:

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
- `backend/app/services/requirements`: local JD extraction, schema/source validation, and coverage.
- `backend/app/services/matching`: bounded requirement queries, candidate fusion and explicit outcomes.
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
Read [the Phase 4 guide](docs/phase-4.md) for candidate retrieval and its acceptance evidence.
Read [phase acceptance](docs/phase-acceptance.md) for verified and pending criteria.
