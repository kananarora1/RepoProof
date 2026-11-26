# Phase 0–1 architecture and implementation guide

For the subsequent chunking and search implementation, read [the Phase 2 guide](phase-2.md).

## Scope and flow

This is a modular monolith. A thin synchronous FastAPI route validates a GitHub
URL, calls the GitHub integration, runs deterministic ingestion, and commits a
snapshot transaction. PostgreSQL stores the source and manifest. React is only
a project starter in this increment. There is no worker or job broker yet: those
arrive in Phase 6, after the analysis pipeline exists.

The steps are deliberately separate:

1. `parse_repository_url(str) -> RepositoryRef` accepts an HTTPS GitHub owner/repo
   URL, normalizes case, and removes an optional `.git` suffix and trailing slash.
2. `GitHubClient.resolve_repository(ref) -> ResolvedRepository` validates public
   accessibility and identity and resolves the default branch to a commit and tree SHA.
3. `GitHubClient.get_tree(repository) -> TreeResponse` requests that exact tree.
4. `ingest_repository(ref, github, settings) -> IngestionResult` applies path,
   content, and resource rules; blob requests use the tree's immutable object IDs.
5. `save_snapshot(session, result) -> UUID` saves identity, coverage, file outcomes,
   and accepted source in one transaction.
6. `get_manifest(session, id) -> SnapshotManifest` retrieves only the manifest,
   without source text. It can be called immediately after a save or in a later request.

The GitHub client accepts an `httpx.Client`. Tests give it a `MockTransport` with
controlled responses and real Git blob hashes. This is the replaceable external
provider boundary for these phases; a parallel hierarchy of interfaces, factories,
and implementations would not help yet.

## Repository identity and source integrity

All HTTP requests go to `api.github.com` using paths built by our code. Provider
URLs and redirects are not followed. URL validation rejects credentials, ports,
queries, fragments, extra paths, encoded path segments, whitespace, and other hosts.
If GitHub reports a different owner/name, ingestion fails instead of silently
following a rename or transfer.

The default branch is resolved once. Tree and blob fetches then use Git object
IDs, so branch movement during ingestion cannot mix source versions. Each downloaded
blob must have the size from the pinned tree and the expected Git SHA-1 object hash.
Accepted bytes also receive an independent SHA-256 content hash.

GitHub's numeric repository ID is stored alongside its canonical URL. If a URL is
reused by a different repository, persistence rejects the identity conflict. A later
phase can add an explicit repository-rename policy; Phase 1 never silently merges identities.

## Database tables

`repositories`:

- UUID primary key; unique numeric `github_id`.
- Normalized `owner`, `name`, and unique `canonical_url`.
- Unique `(owner, name)` and a timezone-aware creation timestamp.

`repository_snapshots`:

- UUID primary key and repository foreign key with cascade deletion.
- Exact `commit_sha`, constrained terminal `status`, and creation timestamp.
- JSONB `ingestion_config` containing the policy version and resource/exclusion settings.
- SHA-256 `policy_hash` and JSONB `coverage_metadata`.
- Lookup index on `(repository_id, commit_sha, policy_hash)`.

Repeated ingestion creates a distinct snapshot attempt, even for the same commit.
This preserves retry history without reusing partial results. Cache reuse is deferred.
No token or database credential enters the stored policy.

`repository_files`:

- UUID primary key and snapshot foreign key with cascade deletion.
- Exact original `path`, SHA-256 `path_hash`, Git `blob_sha`, and declared `size_bytes`.
- `status`, a controlled `reason` for nonaccepted files, accepted `content_hash`,
  `line_count`, and `content_text`.
- Unique `(snapshot_id, path_hash)` enforces path identity using a bounded index
  key. Indexing arbitrarily long path text directly could exceed PostgreSQL's B-tree
  entry size. A digest collision would conservatively reject the transaction.
- Check constraints require accepted files to have text/hash/line count and no
  skip reason; all other outcomes must have a reason and no stored text/hash/line count.

There is no language column yet because Phase 1 does not identify languages.
Extension-based guesses are unnecessary for reading text. There are no chunk,
embedding, analysis, requirement, evidence, or feedback tables yet.

Alembic enables `vector` but creates no vectors. Downgrade removes our tables and
leaves the extension, which could be shared with other applications. Tests explicitly
scope the Alembic version table to their temporary schema, including when another
version table exists in `public`.

## Content and source lines

We use the tree/blob APIs instead of archives. No archive is downloaded or extracted,
which removes archive traversal and archive decompression from the ingestion path.
Paths are still validated before fetching blobs. Absolute and traversing paths,
backslashes, control/format characters, and drive-like paths are ineligible.
Malformed tree metadata fails explicitly. Symlinks and submodules are recorded and
skipped; their targets are never read.

Any extension, including no extension, is eligible. Strict UTF-8 decoding accepts
text without changing bytes; NUL and nontext ASCII controls are rejected. Unreadable
encodings are recorded rather than decoded with lossy replacement. UTF-16 and legacy
encodings are therefore reported as omitted in this increment. UTF-8 BOMs are preserved.

Configurable directory and glob exclusions cover common dependencies and generated
artifacts. A conservative generated-header heuristic is also used. These are
heuristics, not guarantees of identifying all generated files. Likely credential
paths are skipped; this is not a comprehensive secret scanner. There is no external
LLM transmission in these phases.

Source uses 1-based, inclusive LF-delimited line ranges. CRLF is preserved. A final
newline does not create a phantom line, and an empty file has zero lines.
`source_lines(text, start, end)` rejects nonexistent ranges and returns the exact
stored characters, including the relevant original line endings. Unicode paragraph
separators do not change GitHub-style LF line numbering.

## Resource limits and failures

Settings use environment variables with validated upper and lower bounds:

- `MAX_FILE_BYTES`: 512,000 bytes per eligible file.
- `MAX_TOTAL_BYTES`: 10,000,000 received response-body bytes, including metadata,
  failed attempts, and retries; checked at every transport read.
- `MAX_FILES`: 500 blob download attempts; skips do not consume this count.
- `MAX_TREE_ENTRIES`: 10,000 retained tree entries, sorted by path before selecting.
- `MAX_API_REQUESTS`: 550 HTTP attempts, including retries.
- `MAX_RESPONSE_BYTES`: 8,000,000 bytes for any response, also capped to expected
  file size for blob responses.
- `MAX_INGESTION_SECONDS`: 60 seconds for GitHub reading and content ingestion.
- `GITHUB_TIMEOUT_SECONDS`: 10 seconds per network operation, bounded by remaining time.
- `GITHUB_RETRIES`: two retries for transport errors and HTTP 5xx, using bounded backoff.
- `EXCLUDED_DIRECTORIES` and `EXCLUDED_GLOBS`: JSON arrays when set through environment variables.

The incoming JSON body is capped before parsing, including chunked requests.
Phase 2 raised the cap from 2,048 to 8,192 bytes for bounded search queries.
Phase 3 raises the current cap to 131,072 bytes for JSON-escaped JD text; endpoint
schemas apply their own tighter field limits before any provider call.
The ingestion request's only field is `repository_url`; other fields are rejected.
No submitted URL becomes a configurable HTTP host. Compressed GitHub responses are
rejected, and the client requests identity encoding.

Every discovered retained file is accepted, skipped, failed, or unprocessed. A
truncated GitHub tree reports `tree_complete=false`; the undiscovered count is
unknown. `entries_not_recorded` reports known entries omitted by our tree budget,
including directories, and is not an estimate of unknown GitHub omissions.

Any omissions or failures result in `completed_with_limitations`. File failures
with no accepted source yield `failed`. A tree-fetch failure after commit resolution
is stored as a failed snapshot with a warning. Invalid URLs and resolution failures
have no pinned commit and produce an HTTP error without creating a snapshot.

Rate limits, access denial, exhausted request/time/download budgets, and exhausted
transient retries stop further blob requests. Individual missing or corrupt blobs
are recorded without preventing inspection of unrelated files. Remaining eligible
files have explicit unprocessed reasons. Storage failure rolls back the transaction
and returns 503. A 201 response means a manifest was stored, not that it succeeded.

The API creates its own request UUID and returns `X-Request-ID`. Logs contain that
ID, method, and status; they omit bodies, source, provider messages, credentials,
and user-supplied IDs. Unexpected failures become a generic 500. SQLAlchemy hides
bound parameters; the documented Uvicorn command disables access logs containing
user-supplied paths. `/health` is intentionally liveness-only.

This is a localhost development service. User authentication, deployment hardening,
concurrency/rate controls, background jobs, cache reuse, and deletion endpoints are
outside this increment. Shared-token access to private repositories is refused until
there is an authorization model.

## Python concepts, with Java comparisons

- **Modules and packages:** a `.py` file is a module; directories with `__init__.py`
  group modules into packages. There is no need for one class per file.
- **Type hints:** `str | None` is an optional string, and `list[FileManifest]` is a
  typed list. Hints help readers/tools but do not enforce runtime validation.
- **Pydantic:** request/response and GitHub boundary models validate real data.
  This plays the role of request DTOs with Jakarta Validation. Strict metadata
  fields prevent surprising coercion of malformed provider data.
- **Data classes:** `@dataclass(frozen=True)` provides simple immutable values,
  similar to Java records. The mutable `IngestionResult` collects an ingestion attempt.
- **Functions:** content policies are ordinary functions. Stateless behavior does
  not require a Spring-style `@Service` class.
- **Context managers:** `with httpx.Client(...)` closes connections automatically;
  `with factory.begin() as session` commits on success and rolls back on exceptions.
  Think try-with-resources plus a transaction boundary.
- **Exceptions:** `IngestionError` carries a controlled error code, safe message,
  and HTTP status. Raw provider/database exceptions never become response bodies.
- **ORM typing:** `Mapped[str]` declares a mapped attribute; `mapped_column(...)`
  defines its database column. `Base.metadata` describes the expected schema, while
  Alembic migrations apply versioned changes, like Flyway/Liquibase.
- **Synchronous routes:** FastAPI runs normal `def` routes in a thread pool. This
  keeps blocking HTTP/database work off the event loop, but does not create a durable
  asynchronous job. That distinction is why no 202/queued analysis API exists yet.

## Test boundaries

Unit tests cover strict URLs, identity, immutable commit/tree/blob addressing,
hash integrity, malformed responses, redirect refusal, bounded retries, rate limits,
timeouts, response and total-byte limits, request budgets, unsafe paths, symlinks,
submodules, binary/unreadable files, sensitive/generated exclusions, and exact lines.
Fixtures cover Java, Python, TypeScript, Go, Rust, unknown extensions, documentation,
infrastructure, and mixed-language layouts without external network access.

API tests verify health/request IDs, body limits, schema validation, saved manifest
retrieval, omitted source text, rollback, distinct snapshots, and database constraints.
SQLite is used only for fast mapping/API tests. PostgreSQL integration tests run the
actual Alembic upgrade/downgrade, compare the migration with ORM metadata, persist
mixed-language source, test long paths, and exercise concurrent repository creation.
They do not replace PostgreSQL with SQLite when verifying migrations.
