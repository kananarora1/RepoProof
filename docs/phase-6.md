# Phase 6 — asynchronous analysis service

Status: Phase 6 backend development acceptance is satisfied. Local deployment, full Kaggle
regressions, real GPU worker checks and the temporary live demo passed.
Phase 5 semantic-quality limitations remain open. The user approved proceeding with development.

## First component

FastAPI validates an analysis request and persists it as queued in PostgreSQL. Submission
performs no GitHub network call, embedding generation or LLM generation. The separate worker
claims queued rows and coordinates ingestion, indexing, extraction, retrieval and assessment.
The deployed local app leaves jobs queued until a GPU worker is connected. The current local
backend includes the worker code and lifecycle APIs, but its optional worker service is disabled.

The API contract is:

- POST /api/v1/analyses accepts repository_url and job_description and returns HTTP 202.
  Location points to the saved job. The JD keeps its exact validated text and UTF-8 hash.
  GitHub URLs use the existing canonical URL parser.
- GET /api/v1/analyses/{analysis_id} returns analysis_id, repository_url, jd_hash, status,
  creation/update/completion timestamps and a controlled error. The worker increment adds
  attempts, retry_at and artifacts (snapshot/index/extraction IDs and ordered assessment run
  IDs, including diagnostic failed-stage IDs when available). Status responses omit JD text,
  internal checkpoints, lease tokens and provider responses.
- Optional Idempotency-Key contains 1–128 ASCII letters/digits or ._:-, starting with a
  letter or digit. The same key and canonical input return the original job, including after
  an API process restart. Different input with that key returns HTTP 409. Submissions without
  a key create separate jobs, even when their inputs match.
- Global development-service admission limits default to 20 new submissions per minute
  and 100 pending jobs. Configure ANALYSIS_SUBMISSIONS_PER_MINUTE and ANALYSIS_MAX_PENDING_JOBS.
  Admission counts use database time and a short PostgreSQL transaction advisory lock shared
  by API processes. The lock has a two-second acquisition ceiling. Replays do not consume
  capacity. Full queues and rate limits return HTTP 429.
- Invalid input returns 422, unknown UUIDs 404 and unavailable storage 503. Error messages
  omit submitted text, credentials and database details. Polling and repeated submissions do
  not execute the processing pipeline; only an explicitly started worker does that.

## Modules and storage

Pydantic models in app/schemas/analyses.py define request and response DTOs.
app/api/analyses.py handles HTTP requests. app/db/analyses.py implements queue admission,
idempotency and reads. AnalysisJob in app/db/models.py maps the analyses table.
Migration 0006_analysis_jobs follows 0005_condition_evidence.

The analyses table stores UUID, canonical repository URL, original JD, JD hash, request hash,
optional unique idempotency-key hash, status, execution configuration, timestamps and error.
The captured configuration identifies the configured LLM and prompt/schema hashes. It contains
no GitHub token or database credentials. Runtime model digest, commit, embedding/index identity
and stage outputs belong to the worker component. Indexes support submission counts and
pending-job selection. A check constraint ties terminal status to a completion timestamp.

## Validation

The full mock-model regression run passed 501 tests with 46 skipped. Tests used a disposable
PostgreSQL/pgvector database, including migration/model consistency and migration round trips.
The 21 new submission/status checks cover persistence, exact Unicode/CRLF input preservation,
canonical URLs, cross-process and concurrent idempotency, key conflicts, concurrent queue caps,
rate windows, invalid input/keys, unknown IDs and transaction rollback with sanitized errors.
No real model inference ran during these checks. Ruff lint/format checks passed.

The local Docker app has been rebuilt and redeployed. The application database migrated from
0003_requirements to 0006_analysis_jobs after a verified backup. The backend and frontend are
healthy. Live checks passed for submission through the frontend proxy, saved status retrieval,
exact Unicode/CRLF hashing, idempotency replay/conflict, invalid inputs and unknown IDs. The
synthetic test job was removed. Existing application data and model volumes were preserved.

The extraction default is restored to the previously deployed jd-requirements-v2 baseline;
experimental v4 and its original tests are archived locally under the ignored
benchmarks/local_deployment/phase3_v4_candidate directory. Assessment uses evidence-assessment-v8.
The configured model remains qwen2.5-coder:7b. No real inference ran on the Mac. This redeploy
does not establish semantic quality acceptance or connect a worker; new jobs remain queued.
Backup, rollback image references and the deployment record are stored locally under the ignored
benchmarks/local_deployment directory. No commits, pushes or remote repositories were created.

## Final validation and deployment

- Local deployment and live synthetic API checks passed at 0008_reports_lifecycle.
- Final local and Kaggle mock-model regressions each passed 567 tests with 47 skipped.
  Ruff lint/format passed; skipped opt-in suites are not counted as verified cases.
- The Kaggle real-model worker case passed, processing two queued synthetic JDs with
  Qwen2.5-Coder 7B and real embeddings. It checks nonblocking submission, persisted reports,
  commit/hash/citation integrity, source reuse and deletion.
- A separate live notebook submission against octocat/Hello-World returned 202, completed,
  and returned its persisted report with 200. The requirement "Must document the project
  purpose." received no_evidence_found: its tiny README provided no qualifying evidence.
- API, database and worker are running together in a temporary Kaggle session. They use a
  separate database from the Mac. The Mac worker remains disabled; no Mac inference ran.

These checks satisfy the development plan's Phase 6 orchestration criterion: multiple analyses
can be submitted without blocking API requests, and reach terminal states or explicit recoverable
errors. This does not establish general semantic accuracy or persistent production hosting.

## Worker component

This is a separate synchronous process, not FastAPI BackgroundTasks and not a broker service.
PostgreSQL already holds the queue. app/db/worker.py owns short claim/lease transactions;
app/services/analysis/pipeline.py coordinates the existing service functions without calling
our own HTTP routes; app/worker.py supplies the polling loop, heartbeat thread and CLI.
No programming language is selected or excluded by the worker.

Migration 0007_analysis_worker extends analyses with:

- attempts: number of claims, including recovery claims; default zero.
- next_attempt_at: database-clock eligibility time for queued retries.
- lease_token: a fresh UUID for each claim, never returned by the API.
- lease_expires_at: database-clock ownership expiry, paired with the token.
- checkpoint: JSONB containing successful stage IDs, saved retrievals, ordered batch/run
  references, a runtime configuration and the observed model digest. Existing phase tables
  remain the source of saved manifests and evidence; no new artifact table is needed.

Constraints require nonnegative attempts, paired lease fields and no lease on queued or
terminal jobs. Indexes support retry eligibility and expired leases. Existing queued jobs
migrate with zero attempts and empty checkpoints. The migration preserves their inputs.

claim_next uses SELECT FOR UPDATE SKIP LOCKED, so two workers claim different jobs and skip
locked work. The default lease is 60 seconds with a heartbeat every 10 seconds. Each heartbeat
uses its own session; SQLAlchemy sessions are never shared between threads. An ownership token
and unexpired lease are required for every checkpoint. The stage inserts and checkpoint update
commit in one transaction. A save that outlasts its lease rolls back. A stale worker cannot
renew an expired lease, overwrite a replacement worker, or publish a late model response.

Network calls, embeddings, extraction and evidence generation run outside database transactions.
The heartbeat continues during slow inference. If renewal fails, the worker discards unfinished
results and leaves recovery to lease expiry. Process death is recovered the same way. Uncommitted
network/model work may repeat after a crash; successful persisted stages and batches do not.
This is at-least-once execution with fenced publication, not exactly-once model invocation.

The pipeline follows these checkpoints:

1. Save the ingestion snapshot. Once saved, its exact commit is reused on recovery; the worker
   does not switch to a newer branch HEAD. An ingestion failure before a snapshot is committed
   can repeat repository resolution. A pinned failed ingestion is retained and stops the job.
2. Reuse a compatible index using the existing source/configuration fingerprint, or save a new
   index. Concurrent builds share the existing unique reuse key. Source/configuration/commit
   checks run again on recovery. The lifecycle/cache increment below adds cross-job snapshot reuse.
3. Save requirement extraction, including original JD and exact hash. A successful result pins
   the model digest; every later generation must use that digest. Changed model identities or
   prompt/runtime settings stop the job explicitly rather than mixing configurations.
4. Retrieve in batches of three and persist each validated retrieval before inference. All up
   to 60 extracted requirements are processed in order. Existing 2,000-character downstream
   requirement limits remain; an oversized extracted requirement fails with requirement_text_budget
   and preserves its extraction rather than being truncated.
5. Assess and save each batch using the existing condition-level proposal and two review passes.
   Saved assessment manifests remain available through the existing evidence-assessment API.
6. Revalidate saved assessment sources and require one outcome per extracted requirement before
   terminal completion. All failed assessments produce failed; mixed failures, abstentions,
   incomplete coverage or specific warnings/condition limitations produce completed_with_limitations.
   An empty requirement set also produces limitations. The universal excerpt-only scope disclaimer
   is always preserved and does not alone make processing incomplete. Completed does not mean
   every requirement was implemented or that semantic correctness is guaranteed.

Unavailable/busy model service, transient GitHub resolution failures and storage failures may
retry, with exponential delay starting at five seconds and capped at 60 seconds. At most three
claims are allowed, including crashes. Invalid model output, changed identities/configuration,
source-integrity failures, time/context budgets and unexpected application errors stop explicitly;
the worker does not repeatedly sample for a more favorable answer. Failed stage attempts remain
saved for diagnosis. Errors and logs use controlled codes, never raw exception text/tracebacks.

Settings are WORKER_LEASE_SECONDS, WORKER_HEARTBEAT_SECONDS, WORKER_POLL_SECONDS (default two),
WORKER_MAX_ATTEMPTS and WORKER_RETRY_SECONDS. Validation requires room for at least three
heartbeat intervals in a lease. SIGINT/SIGTERM stop taking new work after the current job;
forced termination leaves the lease for another worker to recover.

Python implementation notes: Claim is a frozen dataclass, comparable to a small Java record.
The owned_job context manager provides a transaction boundary with ownership checks. Checkpoints
are copied and reassigned because ordinary nested JSONB mutations are not automatically tracked
by SQLAlchemy. Event coordinates the heartbeat thread with the processing thread; it carries no
source or model data.

### Running on the GPU host

No real worker was started on the Mac, and no inference was used for this implementation.
The CLI refuses to start without --allow-inference. The Compose worker service is in an optional
worker profile and also omits that flag by default; normal docker compose up cannot launch it.
This component introduces no new dependencies or endpoint-allowlist changes.

On the Kaggle GPU host, use the same source revision and a reachable PostgreSQL database shared
with the API, the verified embedding assets, and Ollama already serving the configured model on
that GPU host's loopback endpoint. A Kaggle localhost database is a separate queue from the Mac
database. Connecting the live local API to a GPU worker requires arranging that shared private
database connection; this increment does not create a tunnel or expose the local database.
Apply the migration to the intended shared database, then from backend/ run:

```sh
uv run alembic upgrade head
uv run python -m app.worker --allow-inference --once
```

Omit --once to keep polling. Keep OLLAMA_MODEL consistent with submitted jobs; the current source
defaults are qwen2.5-coder:7b, jd-requirements-v2 and evidence-assessment-v8. Configure DATABASE_URL
and other environment values on the GPU host without embedding credentials in notebooks/source.
Poll GET /api/v1/analyses/{analysis_id}, then read GET /api/v1/analyses/{analysis_id}/report.
The existing snapshot, index, extraction and evidence-assessment endpoints remain available.

## Reports, retry, deletion and snapshot cache

Migration 0008_reports_lifecycle creates analysis_reports and analysis_source_refs. A report
record has an analysis foreign key with cascade deletion, schema version, immutable payload,
SHA-256 payload hash and timestamp. Source references have an analysis primary key and explicit
snapshot/index foreign keys that prevent removal while another analysis still needs the source.
Snapshots gain a cache key, integrity fingerprint and analysis-managed ownership marker;
indexes gain the ownership marker. Extractions and assessment runs gain nullable analysis-owner
foreign keys with cascade deletion, covering every successful and failed automatic attempt.
Standalone API artifacts keep a null analysis owner. retry_of_id records immutable lineage as a
UUID without a cascading relationship, so deleting a failed parent cannot delete its explicit retry.

GET /api/v1/analyses/{id}/report returns a persisted analysis-report-v1 resource. It includes
repository/commit, the JD hash, a bounded verbatim JD excerpt (explicitly labeled, not an LLM
summary), every extracted requirement with its outcome, condition-level basis and citations,
unverifiable requirements, coverage, limitations, and model/prompt/index provenance. Report
assembly makes no model call. Completion and report persistence share a transaction. Reads
check the payload hash and schema, compare the saved artifacts and revalidate exact source
citations. Pending reports return 409 report_not_ready, missing analyses 404, corrupt data 409
and storage failures 503. Failed reports publish an explicit failure and no earlier positive
claims; diagnostic artifacts remain separately inspectable. Reports from attempts predating
report storage return 409 report_unavailable; no GET request silently rebuilds them.

POST /api/v1/analyses/{id}/retry accepts no body or an empty object, with optional Idempotency-Key.
Only failed analyses with a controlled recoverable error are eligible; can_retry is exposed on
status responses. The new analysis has a new ID, retry_of_id, zero attempts, current execution
configuration and no old processing checkpoint. It resolves the repository's current HEAD,
while the old failed attempt/report retain their original commit and outcome. This differs
from automatic recovery, which continues the saved commit. Retry keys are scoped to that
parent/endpoint, concurrent replays deduplicate, and retries share submission rate/queue caps.
Active/completed jobs and invalid-output/integrity failures return 409 analysis_not_retryable.
Unknown IDs return 404. A manual retry is an explicit new attempt, not an unlimited automatic loop.
Idempotency keys live with their analysis; deleting that analysis removes its key reservation.

DELETE /api/v1/analyses/{id} returns 204, or 404 if absent. It locks the job and removes its JD,
checkpoints, report, extractions/requirements, and assessment runs/records in one transaction.
It can delete an active job: the heartbeat loses ownership and late computation cannot recreate
outputs. An already dispatched model request can consume its remaining bounded runtime.
Another analysis, including an explicitly created retry, remains independently owned.

Snapshot reuse always follows fresh public-repository identity and default-branch resolution.
Only an exact numeric GitHub identity, canonical URL, commit and ingestion-policy match can hit
the cache. Tree enumeration must be complete with no failed/unprocessed files, missing entries
or provider/budget warnings. Fully recorded policy skips may be reused, with their original
coverage limitations retained. Stored fingerprints and every accepted file's byte length,
Git blob hash, SHA-256 and line count are checked before reuse. Corruption fails explicitly;
a new commit/policy never silently reuses old evidence. Concurrent saves select one cached source.

Retention is reference-based, without a background TTL: analysis-managed snapshots and indexes
remain while another analysis references them. On deletion of the last analysis reference,
unused managed indexes/chunks/vectors/files, snapshots/source text, and empty repository metadata
are removed. An index needed by a standalone assessment, or an explicitly standalone source/index,
retains its separate lifetime. The cache retain/release lock is taken after the job lock, avoiding
cross-job deletion races. Source rows are locked before the last-owner check. Existing standalone
data is not adopted or bulk-pruned by the migration. The migration adopts explicitly checkpointed
worker references/outputs; it cannot infer ownership of old unreferenced artifacts.
Deletion covers live service storage. Verified deployment backups remain locally until explicitly
removed; a DELETE request does not rewrite old backup files. Notebook outputs and manually saved
exports also have a separate lifetime and must be removed separately if no longer wanted.

Polling now exposes saved ingestion/index/extraction coverage and processed/total requirement
counts. No additional generation is performed by status, report, retry or deletion requests.

Local verification passed 566 tests with 47 skipped, using real disposable PostgreSQL/pgvector
and simulated GitHub/model responses. Tests cover report round trips and corruption, concurrent
retry keys, admission limits, full deletion/rollback, deletion during generation, shared/standalone
retention, fresh commit checks, policy changes, incomplete sources and corrupted caches. Ruff
lint/format checks and migration/model consistency passed. The separate Kaggle test uses real
embeddings and Qwen2.5-Coder 7B, a synthetic repository transport and two queued JDs; it checks
API responsiveness, report/source integrity, snapshot reuse and shared-source deletion. This is
a development integration smoke test, not an accuracy benchmark or a persistent GPU deployment.

### Lifecycle deployment checks

The local database was backed up and the dump verified before migration from 0006_analysis_jobs
to 0008_reports_lifecycle. Existing DB/model volumes were retained, and rollback image references
were saved locally. The backend, frontend and database are healthy. HTTP checks through both the
backend and frontend proxy passed for submission/replay, pending reports, persisted successful
reports with exact CRLF citations, explicit failed reports, manual retry/replay and deletion.
These checks used a synthetic GitHub transport, vectors and generation results; no real model
ran on the Mac. All test jobs and their owned artifacts were removed afterward. No worker was
started and no private database was exposed. The unstarted batch GPU run was cancelled when the
user selected an interactive demo. Its replacement interactive session passed validation and
started the demo services.
No GitHub repositories, commits or pushes were created in this increment.

### Temporary Kaggle demo

The ignored benchmarks/phase6/repoproof_phase6_kaggle.ipynb bundles the verified source, locked
dependencies, GPU setup, full regressions and real-model orchestration checks. Run All in an
interactive Kaggle T4 GPU session. The runner first verifies GPU allocation and completes the
checks; with --demo it then migrates a separate demo database and launches Uvicorn plus the
worker as separate processes on that same machine. Services bind to loopback only. Credentials
are not placed in notebook output or the demo connection record. There is no tunnel to the Mac.

After demo_ready is true, the final cell displays repository/JD inputs and Submit, Status,
Report, Retry, Delete and Stop demo buttons. These are a notebook client for the same REST API,
not the Phase 7 frontend. Textarea input is serialized as JSON by Python, so line breaks and
quotes need no manual escaping. Validation output is saved before user demo inputs are entered.
Stop demo verifies saved service PIDs/commands before signalling them, stops its database and
owned Ollama process, and asks the user to end the Kaggle session to release GPU resources.
The database exists only for the session; end the runtime when finished. Saving a batch version
does not provide a persistent live demo because Kaggle ends its machine after execution.

### Kaggle heartbeat diagnostic

The first real GPU worker smoke passed, while the full regression gate failed. A separate
mock-model Kaggle diagnostic reproduced exactly one failure: 565 passed, one failed and 47
skipped. The failure was test_heartbeat_failure_discards_inflight_result_and_allows_recovery.
Its fake provider asserted that the entire SQLAlchemy connection pool was empty during
generation, which can count a valid heartbeat transaction from another thread and turn an
assertion into analysis_internal_error. This is a test-fixture ownership error, not measured
LLM extraction/evidence failure. The corrected guard tracks checkout/checkin ownership by
thread, remains enabled during heartbeat tests, and has an explicit test demonstrating that
another thread is allowed while the inference thread holding a connection is rejected.

The original session used No persistence, so its log files were unavailable after shutdown.
The diagnostic prints failures/JUnit details inline. Future runner failures now print a bounded
log tail in cell output, the invalid absolute FileLink was removed, and PostgreSQL clusters use
a per-run directory so a stopped diagnostic does not force another GPU allocation. Tests and
prompts/classification labels were not relaxed.

A second race injected heartbeat loss 100 ms after claim, so slower indexing could lose its
lease before the intended generation stage. The test now signals generation entry before
injecting failure; the renewal check also counts heartbeats only during generation. Production
model prompts and classification behavior are unchanged. The corrected full Kaggle run passed
567 tests with 47 skipped, plus its real GPU worker case, and started the live demo.

Final run: repoproof_phase6_20261129_184714. Source manifest SHA-256:
2f021720cc05cfaf3c0b1893c320a20810a03940191f70865cf5a5b43b2af9d2.
The run status records complete=true, demo_ready=true, no cleanup errors and all four gates at
exit code zero. Qwen2.5-Coder 7B digest:
dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364.
Ollama reported all 4,755,397,016 model bytes resident in Kaggle GPU VRAM. The saved result ZIP
is repoproof_phase6_20261129_184714_results.zip in the active session's output directory.
The notebook source was Quick Saved as "Phase 6 validated 7B live demo"; a saved notebook does
not preserve its live database or keep its GPU services running after the session ends.

### Worker validation (earlier checkpoint)

The full regression suite passed 539 tests with 46 skipped. Ruff lint and format checks passed,
as did Compose validation and confirmation that normal startup excludes the worker.
All inference and GitHub responses were simulated; PostgreSQL/pgvector and
Alembic migrations were real and disposable. Worker checks include concurrent claims and complete
pipelines, index races/reuse, recovery after every saved stage and first batch, stale responses,
lease expiry during saves, heartbeat renewal/failure, bounded delayed retries, storage rollback,
configuration/source/retrieval corruption, model-digest changes, mixed failed/abstained outcomes,
sanitized logs and processing all 60 requirements in 20 batches. These establish orchestration
behavior, not model accuracy. Real GPU worker validation remains outstanding.
