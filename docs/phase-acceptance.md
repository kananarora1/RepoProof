# Phase 0–1 acceptance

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
- Final isolated checks: **100 tests passed**, including real PostgreSQL tests; Ruff lint passed.
- A slow-stream regression test verifies the deadline is checked at every transport read,
  without waiting for a larger buffered chunk.
- Live end-to-end ingestion and persisted manifest retrieval verified for
  `octocat/Hello-World`, commit `7fd1a60b01f91b314f59955a4e4d4e80d8edf11d`.
- Its manifest reported one accepted file, complete tree coverage, no omissions,
  and validated Git blob/content hashes. Multi-ecosystem behavior is verified with
  deterministic Python, Java, TypeScript, Go, Rust, unknown-language, and monorepo fixtures.

No Phase 2 or later acceptance criterion is claimed by this increment.
