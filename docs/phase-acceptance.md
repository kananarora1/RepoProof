# Phase 0–2 acceptance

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

No Phase 3 or later acceptance criterion is claimed by this increment.
