# Phase 4 — requirement-to-repository candidate retrieval

Status: candidate-retrieval backend acceptance satisfied. This phase retrieves
candidates; Phase 5 assesses whether they actually support a claim. Extraction quality
remains provisional. The previously running backend has not been rebuilt or restarted
as part of this increment.

## Architecture and interfaces

The modular monolith gains a matching service between supplied requirements and the
existing hybrid index search. No LLM or repository execution is involved. Callers can
use reviewed requirements without calling the extractor. All potentially verifiable
categories are eligible; there is no role or programming-language allowlist.

1. Strict Pydantic contracts accept at most ten supplied requirements, with stable
   UUIDs, original text, category, priority, verifiability and grounded concept names.
2. A deterministic planner produces at most four queries per requirement. It uses
   contiguous source windows that fit both the existing 500-character query limit
   and the embedding tokenizer's limit. It preserves the original requirement in the
   response and never substitutes a paraphrase. A concept query is optional only if
   there is room. Exhausted budgets produce an explicit unsearched result.
3. An index adapter embeds queries outside database transactions and reuses existing
   lexical/vector search and source validation. Search exposes cosine similarity so
   nearest unrelated chunks can be filtered using a versioned retrieval floor. Exact
   supplied concept matches in content remain candidates even below that floor, so
   unfamiliar technology names do not depend solely on the embedding vocabulary.
4. The matching service combines query ranks, deduplicates chunks/content and nearly
   identical overlapping ranges, and bounds candidates per requirement. Filename-based
   documentation/dependency hints are non-exhaustive ranking metadata, not evidence of
   an implementation. Unrecognized text files remain eligible.
5. A synchronous POST endpoint at
   `/api/v1/repository-indexes/{index_id}/requirement-candidates` returns original
   requirements, actual queries, candidates, explicit no-candidate/unsearched/failure
   reasons, and index/source coverage. Candidates remain `not_assessed`.

Python's `Callable` type lets the planner receive a token counter and the matching
service receive a search function. Tests can supply ordinary functions; production
uses the existing local embedder and index. No framework or new provider hierarchy
is needed. Pydantic plays the boundary-validation role of a validated Java DTO.

## Storage

No new tables or migration are required. Existing `repositories`,
`repository_snapshots`, `repository_files`, `repository_indexes`, `index_files`, and
`code_chunks` retain commit-pinned source and vectors. The existing extraction tables
remain independent. This phase does not persist analyses, assessments or jobs; those
belong to Phases 5 and 6. Query/ranking configuration accompanies each response.

## Failure and interpretation rules

- A retrieval floor is a configurable candidate-selection heuristic, not a calibrated
  probability or proof. No candidates means none passed this policy in indexed content;
  it does not prove a skill is absent. Coverage limitations remain visible.
- The initial floor is 0.15. A local MiniLM smoke measurement scored the existing
  keyword-free HTTP paraphrase at 0.1832; four unrelated queries had maximum scores
  0.1140, 0.0778, 0.0521 and 0.0098 across the same three source chunks. The initial
  0.35 value incorrectly rejected the positive and was replaced before acceptance.
  These development examples are not a general threshold calibration or accuracy
  benchmark. Phase 8 must measure recall/precision more broadly. A generic lexical
  word alone does not bypass the floor; only supplied, source-grounded concept names
  get that candidate-only path. `matched_concepts` exposes the reason.
- Degrees, employment history and other non-verifiable requirements are explicitly
  unsearched. Uncertain verifiability is also unsearched until reviewed.
- Provider/token/deadline errors must never become a no-candidate result. No silent
  lexical-only fallback is allowed. Source corruption and index/version mismatches
  fail closed. Source text is never executed or treated as model instructions.
- The time budget is cooperative: it is checked between tokenization/search calls;
  an in-flight local native embedding call cannot be forcibly interrupted by it.
- Dependency and README-only results can be candidates, but cannot be presented as
  verified implementation. Citations remain exact and tied to the requested index.

## Tests and acceptance

Before completion, verify bounded/lossless query windows, Unicode and unfamiliar
technology names, unchanged negation/OR text, bad/duplicate inputs, explicit budget
failures, non-verifiable skips, query fusion, duplicate/overlapping candidates,
documentation/dependency hints, unrelated nearest neighbors, partial/empty indexes,
index isolation, exact citations, corrupted source, and provider failures. Use real
PostgreSQL integration and an opt-in real embedding positive/negative retrieval check.

Phase 4 is complete only when each supplied requirement receives bounded candidates
or an explicit outcome, independently of an LLM verifier, and the implemented slice's
unit/integration checks pass. Full extraction/assessment accuracy is not claimed here.

## API example and fields

Use an already-created index ID. This endpoint accepts supplied requirements directly;
it does not invoke the extractor or certify that the input has been reviewed.

```http
POST /api/v1/repository-indexes/INDEX_ID/requirement-candidates
Content-Type: application/json

{
  "requirements": [
    {
      "requirement_id": "c7d338e3-3db1-4a1c-98d3-dfa032703beb",
      "text": "Handle incoming network requests.",
      "category": "responsibility",
      "priority": "required",
      "verifiability": "potentially_verifiable",
      "technical_concepts": []
    }
  ],
  "limit_per_requirement": 5
}
```

`requirement_id` links results back to the caller's original requirement; IDs must be
unique within a request. The original text and classifications are echoed unchanged.
Concepts, when supplied, must occur in the requirement. Each response item contains:

- `status`: `candidates_found`, `no_candidates`, `not_searched`, or `retrieval_failed`.
- `reason`/`error`: explicit empty-index, policy, verifiability, budget or failure details.
- `queries` and `queries_completed`: the bounded plan and number of completed searches.
- `candidates`: chunk IDs, unchanged content/hash, path, exact line range, commit and
  source URL, original search-channel ranks, cosine similarity, combined query-rank
  score, 1-based query indices, matching supplied concept names and filename-kind hint.
- `assessment=not_assessed`: applies to every candidate, including README/dependency hits.

Top-level coverage preserves ingestion/indexing omissions. `configuration` records the
policy version, floor, budgets, limits and index/embedding versions. All ranking numbers
are retrieval signals, not confidence or job-fit percentages. `no_candidates` applies
only to indexed content under this bounded policy; it is not proof of absent skill.

## Verification results

**376 backend tests passed**, including real PostgreSQL/pgvector, migrations, existing
search regression checks, the new matching API and source-corruption tests, and opt-in
real embedding retrieval. The existing 16 Ollama cases were skipped because extraction
was not changed; Phase 4 tests explicitly forbid LLM calls. Ruff lint and formatting
passed, and Compose configuration validation passed. No new dependencies or database
migration were needed. The disposable test database was used rather than the local
application's persisted database.

The real-model check retrieves the Java handler for a keyword-free natural-language
paraphrase, while four unrelated requirements receive no candidates in that fixture.
This is a small retrieval regression check, not the broader Phase 8 evaluation. No
evidence support/strength classifications, report UI, background jobs or extraction
quality acceptance are included.
