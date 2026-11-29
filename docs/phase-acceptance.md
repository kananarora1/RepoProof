# Phase acceptance

This file records verification, not planned functionality. A configured workflow
alone does not prove CI has run successfully.

## Phase 0 — complete

- Frontend and backend applications, Python environment, lockfiles, configuration,
  safe logging/request IDs, SQLAlchemy, Alembic, pgvector, and Compose are implemented.
- Local Git repository initialized on `main`.
- Compose startup, API health, frontend health proxy, and pgvector enablement verified.
- Frontend HTTP readiness is checked before Compose startup is reported as healthy.
- PostgreSQL migration upgrade/downgrade and ORM consistency verified by integration tests.
- Frontend TypeScript check and production build verified.
- Private GitHub repository initialized at <https://github.com/kananarora1/RepoProof>.
- [Remote CI](https://github.com/kananarora1/RepoProof/actions/workflows/ci.yml)
  checks backend lint/format/tests, frontend build, and fresh Compose startup/health checks.

## Phase 1 — complete

- Commit-pinned, language-independent ingestion, persisted source/file manifests,
  explicit omissions, configurable budgets, and controlled provider failures implemented.
- Deterministic mixed-ecosystem tests and real PostgreSQL/API tests pass.
- At Phase 1 completion, **100 tests passed**, including real PostgreSQL tests; Ruff lint passed.
- A slow-stream regression test verifies the deadline is checked at every transport read,
  without waiting for a larger buffered chunk.
- Live end-to-end ingestion and persisted manifest retrieval verified for
  `octocat/Hello-World`, commit `7fd1a60b01f91b314f59955a4e4d4e80d8edf11d`.
- Its manifest reported one accepted file, complete tree coverage, no omissions,
  and validated Git blob/content hashes. Multi-ecosystem behavior is verified with
  deterministic Python, Java, TypeScript, Go, Rust, unknown-language, and monorepo fixtures.

## Phase 2 — complete

- Whole-line chunking, bounded overlap, tokenizer-aware limits, and source integrity implemented.
- Local pinned MiniLM embeddings, batch validation, PostgreSQL lexical/exact vector search,
  reciprocal-rank fusion, and citation validation implemented.
- Index/file/chunk storage and safe reuse across equivalent commits/manifests implemented.
- Real-model paraphrase and keyword-free code retrieval tests pass.
- **162 tests passed** across Phases 0–2, including PostgreSQL integration, real-model
  keyword-free technical retrieval, malformed vectors, cache races, and citation corruption.
- Formatting and Ruff lint passed. CI now provisions/caches verified model assets
  and runs the real-model tests as part of its backend job.
- Live ingestion/index/search verified on `spring-guides/gs-rest-service` at commit
  `e15fec6773dc1eb6028055630e3e68cbd8653240`. A natural-language HTTP/greeting query
  returned [the Java controller, lines 1–19](https://github.com/spring-guides/gs-rest-service/blob/e15fec6773dc1eb6028055630e3e68cbd8653240/complete/src/main/java/com/example/restservice/GreetingController.java#L1-L19).
- That snapshot indexed all 51 accepted files into 281 chunks. Six files were
  intentionally skipped and two remained uninspected after a GitHub rate limit;
  the index reports `completed_with_limitations`, and search preserves that coverage.
- README-heavy results exposed a live retrieval issue; bounded candidate breadth
  and generic file diversity now prevent one file from filling every result slot.
- Repeated indexing returned HTTP 200 and the same reusable index without reembedding.

## Phase 3 — complete

The original Phase 3 acceptance results below describe v1. The accepted long-JD follow-up
and current v2 verification results are recorded after the normalization follow-up.

- Strict extraction schema, local Ollama transport, versioned prompt, exact source
  validation, deduplication, verifiability safeguards, coverage, persistence, and APIs
  are implemented separately from repository search.
- **213 backend tests passed locally**, including strict input/output validation,
  provider budgets/failures, exact Unicode citations, safe casing restoration,
  PostgreSQL migration/model consistency, transactional rollback, persisted API
  responses, and the existing real-embedding retrieval checks.
- All **15 real Ollama cases passed** against the final implementation: eight labeled
  roles from the plan plus headings/duplicates, mixed instruction attacks, context-only
  text, negation, OR alternatives, independent AND clauses, and overlapping paraphrases.
  The DevOps case was rerun after correcting the test to accept grounded concept
  phrases such as `AWS certification` as representing AWS; no production change was needed.
- Verified with Ollama `0.40.14`, local `qwen2.5-coder:7b`, digest
  `dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364`.
  Prompt/schema versions are `jd-requirements-v1` / `requirements-v1`; prompt hash
  `4845842dcc7814fbdf0be6716220362698619058449094982cd4fad7dcd931a7`.
- Live POST returned HTTP 201 and `completed` for three requirements; GET returned
  HTTP 200 and an identical persisted manifest. Exact source quotes, explicit
  required/preferred/unspecified priorities, and unverifiable communication skills
  were checked. Saved extraction: `4b19d1aa-756b-4179-8a44-6559f741f0da`.
- The live backend uses the same prompt hash and model digest as the regression run.
  Docker startup/migration, existing index retrieval, frontend build, Ruff lint,
  and formatting checks passed.
- These are initial synthetic English regressions. Source accounting and valid quotes
  do not prove semantic completeness; broader extraction-quality evaluation remains
  Phase 8. No universal accuracy or hiring judgment is claimed.

### JD input normalization follow-up

- Shared request decoding now accepts UTF-8 plain text (Swagger's default) and JSON,
  including raw multiline/tabbed JSON strings. Quotes, backslashes, Unicode, bullets,
  and original whitespace are preserved. UTF-8 transport BOMs are consumed.
- Line discovery recognizes eleven separator forms and preserves original code-point
  offsets. The same line rules enforce the 128-nonblank-line limit. Configuration
  records `source_text_version=unicode-lines-v1`; no schema migration was required.
- **270 backend tests passed**, including 57 added normalization/citation/API cases
  and the existing PostgreSQL and real-embedding tests. The 15 opt-in Ollama
  regression cases were skipped in this follow-up; the extraction prompt is unchanged.
- Live plain-text submission of the originally pasted intern JD returned HTTP 201
  and 14 requirements. GET returned identical saved data, original text was retained,
  and every returned source quote matched its original offsets. The model reported
  `completed_with_limitations`: it left the `Required Skills` heading unassigned and
  marked a database responsibility as ambiguous. These limitations remain explicit.
  Saved extraction: `a9bb7af4-3460-4d19-9eaa-f2f7115ebf93`.
- A second live request accepted raw multiline JSON with CRLF, tabs, quotes,
  C++/C#, accented text, and emoji, preserving decoded text and valid Unicode offsets.
- The real Swagger UI was checked: `text/plain` is selected by default and its
  editable example contains actual line breaks and unescaped quotation marks.
- Malformed/duplicate JSON fields, unsupported encodings/media types, invalid controls,
  invisible-only/oversized input, and unknown fields have bounded, redacted failures.

### Long-JD timeout follow-up

- Compact source references avoid generating repeated JD text and source quotes. Python
  supplies exact wording and offsets. Readable classification values are retained.
- Context allocation follows a conservative prompt bound, up to the configured ceiling.
- One targeted source review can replace invalid citations and recover unassigned lines,
  within the same deadline. The combined result is grounded again before persistence.
- **321 deterministic/backend tests passed**, including the existing PostgreSQL and
  real-embedding checks, recovery target isolation, retained merged sources, deadline
  sharing, model changes between passes, and controlled review failures.
- All **16 real Ollama cases passed** against the final implementation, including the
  original eight roles and seven edge cases. The longer platform JD returned **32 requirements
  in 260.61 seconds**, with all 25 checked duty/qualification lines represented, all five
  preferred qualifications preserved, and exact source citations.
- The long case reports `completed_with_limitations`: `source_casing_restored`,
  `source_review_performed`, and `uncertain_verifiability`. Recovered lines remain whole
  requirements; their grouping and semantic classifications still need human review.
- Prompt/schema versions are `jd-requirements-v2` / `requirements-v2`; initial prompt hash
  `2c8cff2d7201f206a4435570f921316e08c5d76773ca49dcd21df894dc76f3a1`;
  review hash `cc644ba0e8b829f468bb2e2cb3c5e61ffd3e606065ca73b83fdc66f269640e9d`.
  The same local Ollama version/model/digest as the original acceptance run were verified.
- Default total generation budget is 600 seconds, shared by at most two passes.
- Live POST returned HTTP 201 in **251.09 seconds**, with 32 requirements and complete
  source accounting. GET returned HTTP 200 and an identical saved manifest. Original
  JD/hash, every quote/offset, all 25 checked substantive lines, all five preferred
  qualifications, and the illustrative-tool priority were verified. The same three
  explicit limitations above remain. Saved extraction: `33818f47-b285-4886-b985-e40caa7a21b1`.
- The healthy live backend uses the verified v2 initial/review prompt hashes and local
  model digest. Formatting, Ruff lint, migration/startup, and Compose checks passed.
  Temporary test containers were removed/stopped; backend, frontend, database and Ollama
  remain available for manual testing.

At the end of the Phase 3 increment, no Phase 4 or later acceptance was claimed.
The later Phase 4 record appears below.

### GPU accuracy follow-up (under evaluation)

- Frozen v2/7B passed all 16 original assertions on a single Kaggle T4; the long
  case took 65.46 seconds. Initial Qwen3-8B greedy passed 12/16, so model size alone
  did not justify replacing the accepted configuration.
- Eight public source-linked JD excerpts now have manual critical-fact checks, split
  into four development and four held-out cases. These excerpts are not a full-posting
  or population benchmark. Original model assertions have not been weakened.
- The candidate restores lone grounded fragments from whole-line citations while
  retaining real splits and rejecting invented wording/invalid references. An added
  guard prevents replacing text grounded only in a later citation with an unrelated
  first source. This guard reproduced 32 saved screen outputs unchanged offline.
- The candidate prompt clarifies priorities, named concepts inside employment claims,
  nontechnical categories and duplicate merging. Qwen3 thinking is an explicitly
  separate benchmark profile, not a production model switch.
- **330 backend tests passed**, including PostgreSQL and real embedding checks, with the
  16 opt-in model cases tested separately on Kaggle. The benchmark harness has **14 passing
  checks**. Python lint and formatting passed. The disposable test database was stopped.
- Round 3 full development runs passed 15/16 original checks for each candidate;
  public critical checks were 170/173 for 7B and 164/173 for 8B thinking. Neither
  qualified for promotion. The next screen was stopped after both failed AND splitting,
  with partial results and the stop reason archived. The four held-out excerpts remain
  unevaluated; latest standalone prompt examples are unbenchmarked. The GPU session was
  stopped and the local running backend was not rebuilt or switched. No new accuracy
  acceptance or later-phase completion is claimed. Historical v2
  acceptance evidence above remains distinct from these candidate experiments.
- Reproducible notebooks, source hashes, rejected attempts and audit correction
  details are in `benchmarks/kaggle_qwen3/README.md`.


### Concise prompt and dataset preparation (2026-11-25)

- The user requested a short generic prompt as an SFT starting point. v4 freezes a
  241-word initial prompt and a 190-word review prompt; public schema v2 is unchanged.
  The prompt was not revised after benchmark failures.
- The interactive attempt expired before export. Observed summaries were 4/16 original
  cases and 135/173 public checks for 7B; 7/16 and 160/173 for 8B greedy. Raw outputs were
  lost, thinking remained incomplete and the four reserved excerpts remained unused.
  These observations are not replayable acceptance evidence or a completed comparison.
- The user chose to run a prepared saved batch notebook and return its archive to reduce
  repeated browser monitoring. The remaining comparison is pending that archive.
- Downloaded 123,849 public postings; prepared a reproducible 1,000-JD unlabeled sample
  from 107,528 unique nonblank descriptions, preserving original text. Downloaded the
  pinned public SkillSpan sentence annotations separately. Source metadata, publisher
  license listings, hashes and limitations are in `benchmarks/jd_data/README.md`.
- 331 backend tests, 18 benchmark checks and 3 sample-preparation checks passed. The
  16 model cases were skipped locally. Saved-run success and failure archive paths are
  tested; this does not establish semantic extraction accuracy.
- No SFT, model deployment, new accuracy acceptance or later-phase completion is claimed.


### Completed concise-prompt baseline (2026-11-25)

- All eight manual-run experiments completed and their ZIP was recovered locally.
  Source hashes, unchanged assertions, fixed candidate prompt hashes, at-most-two passes,
  GPU residency and independent public rescoring were verified. This supersedes the
  pending-manual-run status above; the earlier interrupted attempt remains historical.
- Strict original scores: 7B 4/16, 8B greedy 7/16, 8B thinking 6/16. Public development
  checks: 135/173, 160/173, 152/173; reserved checks: 144/157, 151/157, 152/157.
  The frozen v2/7B public control scored 168/173 development and 143/157 reserved.
- The short prompt is now a measured SFT starting point. No candidate meets the original
  regression gate, and no new accuracy acceptance or phase completion is claimed.
  No SFT or model deployment has started. The idle draft GPU session was stopped.
- Full evidence and limitations are recorded in
  `benchmarks/kaggle_qwen3/results/2026-11-25-simple-v4-saved/README.md`.

### Bounded recovery iteration (2026-11-26)

- The selected reference remains frozen v2/Qwen2.5-Coder 7B on Kaggle T4. The latest
  isolated candidate adds empty-result review plus a 60-word review eligibility rule;
  its initial prompt, model, schema, original assertions and two-pass budget stay fixed.
- Both variants passed all 16 original assertions. Observed development checks improved
  **670/839 to 773/839**, but context false positives increased **7 to 10**. On five
  additional full validation postings, both scored **111/157**, with six missing
  requirement lines, one context false positive and three priority-check failures each.
- The predeclared adoption gate failed. The candidate remains experimental; no backend
  image, default provider, selected baseline or deployment was changed. Broader extraction
  quality remains unresolved despite the historical Phase 3 contract acceptance above.
- 30 local benchmark/policy/SFT harness tests and Ruff checks passed. No database/API
  change or training occurred. Rebuilt SFT bundles reserve all twenty full postings.
- Results and limitations:
  `benchmarks/kaggle_qwen3/results/2026-11-26-context-review-v2/README.md`.
  No later-phase completion or new extraction-quality acceptance is claimed.

## Phase 4 — complete (candidate retrieval backend)

- Strict supplied-requirement contracts and bounded, deterministic, token-aware query
  planning implemented. Ten requirements and four queries per requirement are the
  maximum; oversized work is explicitly unsearched rather than truncated silently.
- The new requirement-candidates POST endpoint reuses the commit-pinned hybrid index
  search, with query inference outside database transactions. No extractor/verifier
  call is needed; tests explicitly forbid an LLM call.
- Query-rank fusion, content/chunk/overlap deduplication, bounded file diversity and
  non-exhaustive documentation/dependency filename hints are implemented. Unknown
  language/source extensions remain eligible. Every result is `not_assessed`.
- Cosine similarity is exposed as a retrieval signal. A configurable initial 0.15
  floor filters unrelated nearest neighbors; exact supplied concept matches in content
  remain candidates. These are heuristics, not calibrated confidence or proof.
- Original requirement IDs/text/classifications and exact source citations survive.
  Non-verifiable/uncertain inputs, empty indexes, below-policy results, provider/query
  budgets and failures have distinct outcomes. Partial repository coverage remains
  visible; corruption and snapshot/version mismatches fail closed.
- **376 backend tests passed**, including real PostgreSQL/pgvector, migrations, existing
  regression checks, matching integration, source/vector corruption, and real local
  embedding positive/four-negative retrieval. Sixteen unchanged opt-in Ollama cases
  were skipped. Ruff lint/format and Compose configuration checks passed.
- No new database tables, dependencies, migration, analysis persistence, UI, jobs or
  evidence strength assessment were added. The existing running backend image was
  not rebuilt/restarted. Full extraction and evidence-quality evaluation remain open.
- Contracts, example, settings, measured retrieval-floor limitation and verification
  details are in [the Phase 4 guide](phase-4.md).

No Phase 5 or later acceptance is claimed by this increment.


## Phase 6 — backend development acceptance satisfied

The development plan requires nonblocking submission of multiple analyses and correct terminal
states or explicit recoverable errors. Submission/status, dedicated PostgreSQL queue/worker,
persisted reports, bounded automatic retries and explicit manual retry, idempotency, snapshot
cache reuse, deletion, admission limits and validation are implemented and tested.

- Final local and Kaggle regressions: **567 passed, 47 skipped**. Real disposable PostgreSQL
  and migrations were used; model/GitHub responses in these regressions were simulated.
- The separate **real 7B Kaggle GPU worker case passed**, processing two queued synthetic JDs
  with real embeddings. Source/report integrity, responsiveness, reuse and deletion passed.
- A public GitHub example submitted through the live notebook controls returned 202,
  reached completed and returned a report with 200. No qualifying evidence was reported
  for the tiny repository's project-purpose requirement; no positive claim was invented.
- Local backend/frontend/database are healthy at 0008_reports_lifecycle after a verified
  backup. The Mac worker remains disabled. All real model inference ran on Kaggle.
- Temporary Kaggle API/database/worker demo passed every gate and started successfully.
  The Mac and Kaggle databases are separate. Kaggle session termination ends the demo.
- Both observed heartbeat failures were test-fixture races, corrected with thread-specific
  connection ownership and generation-entry synchronization. Strict safety assertions and
  model prompts/classification labels were retained. Ruff lint/format passed.

This accepts backend orchestration for development, not general extraction/evidence accuracy,
production capacity or persistent deployment. The 47 skipped tests are not passing evidence.
Earlier Phase 5 semantic-quality limitations remain open. Phase 7 work has not started.
See [the Phase 6 guide](phase-6.md) for contracts, lifecycle rules and final run identifiers.
