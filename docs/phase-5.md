# Phase 5 — evidence assessment and verification

Status: in progress. No new acceptance or deployment is claimed yet.

## Architecture

This slice accepts reviewed/supplied requirements and runs Phase 4 retrieval on one
existing index. It does not call JD extraction. The v7 assessment flow is:

1. Python slices the original requirement into at most six conditions at sentence and clause boundaries.
   Conditions must be ordered literal slices covering every non-whitespace character of the
   requirement. Python rejects omissions, rewrites and reordering. Alternative choices,
   negations, qualifiers and relationships must retain their original meaning; literal
   coverage prevents text loss. Ambiguous compound conditions can remain together.
2. Propose one classification, short factual explanation, limitations and citations per
   condition. Python requires every planned condition exactly once. Citations are built from
   validated source ranges. Dependencies/mentions alone cannot count as direct or partial
   implementation evidence; requested source definitions and docs/test artifacts remain valid.
3. Review each condition in a separate generation. The reviewer receives the original
   requirement, condition texts, the single proposed result and only its exact verified
   citations. Wider candidates and other conditions' evidence are excluded. It checks
   condition coverage, every factual explanation clause, limitations and the classification.
   Missing checks, wrong condition IDs, unsupported phrases and disagreement fail closed.
4. Python derives the overall class: all direct yields direct; some demonstrated behavior
   with missing conditions yields partial; declarations alone yield indirect. Any uncertain
   condition or rejected review causes abstention. The published explanation joins only the
   reviewed claims; no further generation adds unreviewed prose.

Same-model review remains a semantic safeguard, not independent proof. No static parser,
programming-language restriction or claim of guaranteed semantic correctness is introduced.

Deterministic verification checks index/snapshot membership, Git blob and content hashes,
paths, line ranges and exact text. The model cannot supply file paths, links or quotes:
Python builds them from validated candidate IDs and inclusive source ranges. Source is
rechecked in a short transaction before persistence and on retrieval. No transaction
is held during inference. Repository text and requirements are untrusted data; no
repository code or model-requested tools are executed.

Classifications are `direct_evidence`, `indirect_evidence`, `partial_evidence`,
`no_evidence_found`, `not_verifiable` and `uncertain`. No-evidence statements are scoped
to bounded inspected content and never imply lack of a person's skill. Direct evidence
means the requested artifact/behavior is visible in source, not that a code path runs
in production or tests pass. Documentation and test artifacts may directly support
requirements asking for those artifacts; declarations/technology mentions do not prove
implementation. No technology-specific decision list is used.

## Components and interfaces

- Pydantic request/result/proposal/review contracts: at most three supplied requirements
  and five candidate excerpts each; input requirements remain intact.
- Shared source-citation verification used by search and assessment persistence.
- Assessment prompt/schema builders and bounded proposal/review orchestration using the
  existing local provider and one shared time budget. One proposal call
  and one isolated review per condition give at most seven calls per item (two for one
  condition); processing stops on rejection or budget exhaustion.
- Database save/read helpers and synchronous POST/GET assessment endpoints. Background
  jobs, report UX and feedback remain later-phase work.

The existing provider's `generate(system, user, schema, deadline=...)` interface is reused
despite its historical requirement-provider name. Pydantic validates wire data; small
functions hold citation and policy logic. There is no agent framework or parser per
programming language.

## Tables

`evidence_assessment_runs`: UUID, index foreign key, created time, overall status,
retrieval manifest (requirements, queries, candidate context, snapshot, commit, coverage),
versioned configuration and model/generation metadata.

`evidence_assessments`: UUID, run foreign key, supplied requirement UUID, position,
item status, classification, explanation, citations, condition evidence, limitations, warnings, verification
outcome and controlled error. Unique run/position and run/requirement constraints prevent
duplicate results. Supplied requirement IDs are not foreign keys into extraction because
reviewed inputs can be supplied independently. Index/run deletion cascades to assessments.

Migration `0005_condition_evidence` adds a non-null JSONB `conditions` column with an
empty-list backfill for existing records. Each accepted condition stores its ID, original
requirement slice, class, evidence basis, explanation, exact citations and limitations.
Save/read verification checks condition coverage, IDs, source citations, derived class and
agreement with the overall explanation/citation list. Existing pre-v4 result checksums remain
compatible when their condition list is empty. No application database migration is applied
by this coding session.

## Tests and acceptance

Test exact LF/CRLF/Unicode excerpts, unknown candidate IDs, invented fields/paths, bad or
out-of-window ranges, cross-index references, changed hashes/source, model changes between
passes, budget/timeouts, duplicate JSON keys, malformed outputs, review disagreement,
declaration/documentation safeguards, missing qualifiers, unrelated-file combinations,
test/mock/example limits and repository instruction attacks. Verify PostgreSQL migrations,
atomic persistence/readback, no transactions during inference and rollback on invalid rows.

Freeze a small multi-ecosystem positive/negative real-model evaluation before running it.
It must include genuine implementation, mere mentions, dependency-only and README claims,
partial implementations, unrelated evidence, mocks/examples and prompt injection. Initial
model evaluation is a development regression suite, not proof across stacks/complexity.
Phase 5 remains incomplete unless the pipeline, citation checks and initial evaluation
gate pass. Broad quality measurements remain Phase 8.

## Current implementation checkpoint

The service, citation verification, persistence helpers, migrations and POST/GET routes are
implemented. Kaggle Version 9 (`evidence-assessment-v3`) passed 438 regressions with 35 skipped
and 15/19 model checks. The remaining failures were dependency-only partial evidence and
three accepted unsupported proposals (dependency absence, uncited behavior, unrelated-file
connections). These failures motivate the v4 condition/citation isolation changes.

The v4 mock-model regression run passed **474 tests, with 40 skipped**, including real
PostgreSQL migrations and persistence with mocked model responses. Kaggle Version 1 of the
user-created notebook (`scriptVersionId=374733285`) then passed **477 regressions, with 37
skipped**, with real embeddings enabled. Lint and formatting also passed.

The v4 real-model gate failed **all 21 checks**. Seventeen assessment flows stopped after
condition planning: the model dropped punctuation, rewrote/capitalized words and split
qualifiers into fragments, violating the literal-source coverage contract. They did not
reach evidence proposal/review. All four standalone adversarial reviewer cases incorrectly
accepted unsupported claims. This is a regression, not an accuracy improvement. Model
weights were fully allocated to Kaggle GPU; the runner finished in 406.5 seconds. The verified
archive and report are stored locally under
`benchmarks/phase5/results/kaggle_v4_conditions_20261127/` (ignored by Git).

Further work must address condition source references without requiring verbatim generation,
and independently establish that claim verification rejects unsupported statements. The v4
model gate does not satisfy Phase 5 acceptance.

**All further model evaluations must run on Kaggle GPU, never on the user's Mac.**
The real Phase 5 test module and notebook runner refuse execution outside Kaggle.
The backend's manually operated local Ollama integration is unchanged.

The frozen suite has 14 synthetic assessment cases (six require reviewed direct evidence),
four unsupported-proposal review cases, two additional condition-level cases (genuine
cache/expiry and missing expiry), and one real embedding/model API round trip: 21 checks total.
The original 14 labels remain unchanged. Their SHA-256 is
`acbd4a0f503eea15d188219d3770bb89826a7e4c8dd2963919e5181bc886253d`.
The four review regressions were added after inspecting initial explanation overclaims;
they are development regressions, not a held-out accuracy estimate.

Use `benchmarks/phase5/repoproof_phase5_kaggle.ipynb` with Internet and T4 x2 enabled
(inference uses GPU 0). The self-contained notebook verifies source/model checksums and
GPU allocation, runs lint/format/regression/model gates, and saves a ZIP containing status,
logs, JUnit reports, frozen source and synthetic generations. It never exports credentials,
Git history, model weights or database storage. `run_status.json` must report complete;
a successful notebook save alone is not acceptance.

## API contract

- `POST /api/v1/repository-indexes/{index_id}/evidence-assessments` creates a run.
  The body has `requirements` (one to three reviewed/supplied requirements) and
  `limit_per_requirement` (one to five, default three).
- Each accepted assessment exposes `conditions`: original condition text, classification,
  basis, reviewed explanation, exact citations and limitations. Rejected/failed drafts are
  not published. Top-level explanations/citations are derived from these accepted records;
  model-provided limitations are attached to their condition, with a server scope notice at
  the assessment level.
- Each requirement supplies `requirement_id`, `text`, `category`, `priority`,
  `verifiability` and `technical_concepts`, using the existing Phase 4 contract.
- `GET /api/v1/evidence-assessments/{run_id}` reads and revalidates a saved run.
- A created resource returns HTTP 201 even if model processing failed; inspect run/item
  status and controlled `error` fields. Failures never become `no_evidence_found`.
- Invalid input returns 422, unknown IDs 404, changed/invalid source 409, and unavailable
  storage 503. Errors do not echo private provider or database details.
- Inference uses a shared 600-second ceiling including retrieval, planning, proposal and isolated reviews;
  at most 12,000 source characters per requirement and six conditions are allowed.
  At most seven model calls per requirement share this ceiling. Token/response budgets
  from the existing provider also apply. No transaction is held during inference.

At this checkpoint the application had not yet been rebuilt or migrated. The Phase 6 local
redeploy subsequently resolved the Phase 3 baseline mismatch by restoring jd-requirements-v2
as the source and deployed default, and archiving experimental v4 locally. The database is now
at 0006_analysis_jobs and the deployed assessment prompt is evidence-assessment-v8. See phase-6.md
for deployment validation. This does not close the semantic-quality limitations recorded below.

Kaggle version 2 (374741824, evidence-assessment-v5) passed 482 regression tests with
39 skipped, and 14 of 23 real-model checks. Every assessment got past condition planning.
All 17 assessment flows abstained, including all six original direct-evidence positives.
The reviewer rejected all four frozen unsupported proposals and the negative ledger
control, but also rejected the supported ledger control. In the latter case both support
flags were true and the explanation supported the claim, yet the reason was unrelated_sources.
See the local ignored case report in benchmarks/phase5/results/kaggle_v5_source_slices_20261127.
Phase 5 remains **in progress**.
No GitHub changes, commits, or pushes are part of this work.


## Single-judgment reviewer evaluation

The reviewer now emits one explanation and one judgment per condition: supported,
contradicted or insufficient_evidence. Only supported is accepted. Conflicting boolean
flags and a separate final reason were removed. Exact-citation isolation, source integrity
and older saved-result checksum handling still apply.

Six paired controls cover a receipt assignment versus an explicit return, disconnected
versus connected caller/helper code, and cache writes with versus without an expiry.
The runner executes these and the four original unsupported claims before the full gate.

Kaggle Version 3 (374979607, v6) passed 482 regressions with 43 skipped and 6/10 isolated
reviewer checks. The full gate stopped at that checkpoint. Version 4 (374982242, v7)
reduced the reviewer input to its target condition and exact cited claim, then ran both
gates to collect complete diagnoses. It passed 482 regressions with 43 skipped, 7/10
isolated reviewer checks, and 23/27 full model checks. The original assessment and reviewer
fixture labels remain unchanged.

The remaining full-gate failures are a requested documentation artifact incorrectly
downgraded after the model supplied the wrong basis, an accepted dependency-absence claim,
an invented handler/helper/database connection, and an inferred receipt return from an
assignment. Manual inspection additionally found truncated SQL/test explanations and
claims about function names or control flow outside selected citation ranges. Passing
classification counts therefore do not establish full explanation/citation quality.

Verified archives and per-case reports are stored in the ignored local directories
benchmarks/phase5/results/kaggle_v6_single_judgment and kaggle_v7_single_judgment.
Phase 5 remains in progress.


## Complete-excerpt and separate-review evaluation

Version 5 (374988413, evidence-assessment-v8) passed 483 regressions with 43 skipped,
8/10 isolated reviewer controls and 25/27 full model checks. All original direct-evidence
positives, the requested documentation artifact, cache-with-expiry case and API round trip
passed. The unsupported dependency-absence and receipt-return claims still failed.

Each condition now undergoes a claim-only review and a separate classification/target
review. Both must accept. The claim-only input excludes the target requirement. Python
widens generated references to complete selected retrieved excerpts before review and
publication, preserving names and control-flow context. Explicit narrow citations in the
standalone adversarial tests remain narrow. The documentation source-kind hint no longer
automatically erases an artifact explanation when its model-provided basis is implementation;
the semantic reviews must verify the artifact claim. Dependency ceilings still apply.

Model explanation bounds now allow 1200 characters while the prompt requests one short,
complete sentence. Manual inspection of this run found complete SQL/test explanations
and complete selected citation excerpts. The run does not establish universal explanation
quality or semantic correctness. Up to thirteen calls per requirement share the existing
deadline, so latency increased. The runner elapsed time was 782.93 seconds.

The verified archive and case report are in the ignored local directory
benchmarks/phase5/results/kaggle_v8_separate_reviews. Original fixture labels are unchanged.
A separate 14B comparison notebook uses the same application source, prompts and labels,
with the official qwen2.5-coder:14b manifest pinned to
9ec8897f747e246e970bc5cfdda85d22f1123dc2e3d34978a010a75968716849.
It was prepared and passed local mock tests, but its Kaggle upload was blocked by automatic
approval review citing an earlier usage-limit access restriction. The 14B comparison has
not run. Phase 5 remains in progress.


## Approved 14B comparison result

Kaggle Version 6 (374992996) evaluated Qwen2.5-Coder 14B Q4_K_M with the same v8 application
source, prompts, source fixtures and expected labels as the 7B run. Verified source
manifests differ only in the benchmark model/digest freeze, runner model selection and
runtime provisioning. The model digest is
9ec8897f747e246e970bc5cfdda85d22f1123dc2e3d34978a010a75968716849.

The run passed lint/format and 483 regressions with 43 skipped, 9/10 isolated reviewer
checks and 26/27 full model checks. It rejected the dependency-absence claim that 7B
accepted. All four original adversarial review cases, original 14 assessment cases,
API round trip and cache condition cases passed. The remaining failure is the negative
receipt control: the reviewer conflates receiving a value returned by a called function
with the enclosing code returning that value. The claim's return scope needs explicit
analysis before revising this control or attempting further model tuning.

Runner time was 1262.30 seconds, versus 782.93 seconds for 7B. GPU allocation recorded all
9,480,584,559 model bytes in VRAM at the allocation checkpoint. Manual inspection of
completed positive outputs found complete explanations and complete selected excerpt
citations. These development checks do not establish broad accuracy across repositories.

Verified results are saved locally under
benchmarks/phase5/results/kaggle_v8_14b_comparison. The comparison used 14B for proposals
and both review passes. Phase 5 remains in progress because the model gate is incomplete.


## First fresh webhook smoke test

Kaggle Version 7 (375423867) ran a new synthetic Ruby webhook repository with real
embeddings and Qwen2.5-Coder 14B through ingestion, indexing, retrieval, assessment,
persistence and readback. Three requirements and expected labels were frozen before
inference (cead5acb16e64af2311568d28f0a5c75290f15218be691ade535f8cb07eb2870).
No prompt or expectation was changed after the result. Runtime was 343.62 seconds.

Source/citation integrity and API save/read checks passed. Two of three class labels
were allowed, but manual inspection rejected the overall quality:
- Implemented HMAC-SHA256 validation with an early HTTP 401 halt was incorrectly uncertain.
- Durable deduplication was partial, but its accepted explanation falsely stated event_id
  was unique. The SQL primary key is id and event_id has only NOT NULL. Both reviewer passes
  accepted the false uniqueness claim.
- Malformed JSON was correctly recognized as direct evidence for HTTP 400. Its statement
  about no documentation being found was poorly scoped because README documents HTTP 400.

The frozen fixture, notebook, raw result and manual audit are saved locally in
benchmarks/phase5/fresh_webhook. This single scenario supports continued prototype
development with human review and exposes a material semantic-verification gap.
Phase 5 quality acceptance remains open.
