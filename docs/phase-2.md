# Phase 2 — source chunking and hybrid search

## Scope and request flow

Phase 2 operates on persisted, commit-pinned snapshots from Phase 1. It does not
fetch newer branches while indexing or searching. The API remains synchronous;
durable background jobs come in Phase 6. Requirement extraction and evidence
classification are not part of this phase.

The endpoints are:

- `POST /api/v1/repository-snapshots/{snapshot_id}/index`: build an index, or return
  a compatible cached index. Returns 201 for a persisted attempt and 200 for reuse.
- `GET /api/v1/repository-indexes/{index_id}`: retrieve configuration, per-file
  indexing outcomes, and source/index coverage.
- `POST /api/v1/repository-indexes/{index_id}/search`: accept a nonblank query up
  to 500 characters and a result limit from 1 to 20, then return candidate snippets.

Inspect index status even after a 201 response. A failed attempt is persisted for
inspection and is not searchable. Limited indexes remain searchable with explicit
coverage. An empty source can produce an empty index and an empty search response.

## Components and contracts

- `indexing/chunking.py`: `iter_chunks(text, config, count_tokens)` yields exact,
  immutable `TextChunk` values. There is no language argument or parser allowlist.
- `embeddings/provider.py`: the `Embedder` protocol defines model identity,
  `count_tokens(text)`, and `encode(texts)`; the real implementation uses local CPU ONNX.
- `indexing/service.py`: `build_index(source, configuration, embedder)` returns
  file outcomes, successful chunks/vectors, fingerprints, and coverage without DB writes.
- `db/indexes.py`: load a snapshot, find a reusable index, and atomically save or
  read an index. Database transactions do not span model inference.
- `indexing/lexical.py`: expand generic camelCase, acronym, and snake_case identifiers.
- `indexing/search.py`: PostgreSQL lexical/vector queries, reciprocal-rank fusion,
  deduplication, and source-integrity validation.
- `api/indexes.py`: request validation, service coordination, controlled errors,
  and concurrent-cache-conflict handling.

## Chunk guarantees

Chunks use whole, 1-based inclusive LF-delimited source lines. Stored text, CRLF,
BOMs, whitespace, and final-newline behavior remain unchanged. Blank-line boundaries
in the latter half of a window are preferred. Overlap is bounded, and each emitted
chunk must cover new source. Overlap is dropped if it would only repeat old context.

Each window must fit line, character, and actual tokenizer limits. Token counts
include special tokens. If a single line cannot fit, the entire file is marked
`failed` with `line_budget`; no truncated snippet or partial file is silently stored.
Empty files are reported separately. Chunk and time budgets disclose unprocessed files.

Source size, line count, SHA-256 content hash, and original Git blob hash are checked
before chunking. Query results are checked again for snapshot membership, safe path,
source/blob integrity, existing line ranges, and exact snippet/hash agreement before
constructing the commit-specific GitHub citation.

## Local embedding model

The initial model is `sentence-transformers/all-MiniLM-L6-v2`, pinned to revision
`1110a243fdf4706b3f48f1d95db1a4f5529b4d41`: 384 dimensions and a 256-token input limit.
Its [model repository](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)
and [Sentence Transformers ONNX guidance](https://www.sbert.net/docs/sentence_transformer/usage/efficiency.html)
define the mean pooling and normalization used here. It is English-focused; this
does not restrict which programming-language files can be ingested or indexed.

The explicit model-setup command downloads only two named files from that pinned
revision. Expected sizes and SHA-256 hashes are checked before atomic promotion.
The API reads these verified assets locally and never downloads a model while
processing a repository/query. It does not execute Python from model repositories,
load pickle weights, or install dependencies from ingested repositories.

ONNX returns token vectors. Attention-mask-aware mean pooling excludes padding;
L2 normalization produces unit vectors. Returned batches must have exactly the
expected row count, 384 finite values per row, and unit-length nonzero vectors.
Tokenizer truncation is disabled, and oversized inputs are explicitly refused.

One model instance is loaded lazily per API process. CPU inference uses bounded
thread counts and one inference lock; a busy inference slot has a five-second wait
limit. Missing/corrupt assets yield `embedding_model_unavailable`, and query failures
do not silently fall back to lexical-only results.

## Tables and migration

Migration `0002_search_index` adds:

- `repository_indexes`: source snapshot FK, immutable source/configuration hashes,
  optional unique reusable key, terminal status, model/revision/dimensions,
  indexing configuration, coverage, and timestamp.
- `index_files`: index/file FKs, unique `(index_id, file_id)`, status, reason, and
  chunk count. Constraints distinguish indexed, empty, failed, and unprocessed files.
- `code_chunks`: indexed-file FK, ordinal, source line range, text/hash, token count,
  `vector(384)`, lexical text, and a stored generated `tsvector` with a GIN index.

The generated `tsvector` uses PostgreSQL's `simple` configuration, retaining words
without an English stop-word list. The query uses the same configuration and quotes
literal terms. Query text and vectors are SQL parameters, not SQL interpolation.
Vector search is exact cosine distance with no approximate vector index.

The model version belongs to the parent index, so all its chunks share one embedding
contract. Foreign keys cascade from indexes to indexed files to chunks. Phase 1
tables and existing snapshot contents are unchanged by the migration. Phase 2
schema behavior is tested against PostgreSQL rather than emulated in SQLite.

## Reuse, atomicity, and failures

The source fingerprint includes repository identity, commit, ingestion policy,
tree completeness, known omitted entries, warnings, and every retained file outcome
and hash. Snapshot/file UUIDs and incidental request counts are excluded so equivalent
ingestion attempts can reuse content. The configuration hash includes chunking and
budget settings, model identity/revision/implementation, tokenizer/ONNX/NumPy versions,
and the lexical policy version. Algorithm changes must bump the relevant policy version.

The canonical `source_snapshot_id` remains the snapshot that supplied stored chunks.
A reused POST also returns `requested_snapshot_id` and `reused=true`; no repository
or commit is silently substituted. Different commits or manifests never reuse an
old index. Indexes with failed/unprocessed indexing files receive no reusable key,
so a subsequent POST can retry them. Ingestion omissions remain visible even when
all eligible accepted files were successfully indexed and the index can be reused.

Files are atomic: a failed embedding batch discards every affected file's partial
vectors/chunks. Previously completed files can survive with limitations. Provider
failures stop further model work. The final index, file outcomes, and chunks are
saved in one transaction. Concurrent successful builds may do duplicate inference,
but the unique reuse key permits only one stored reusable index; the loser returns
the winner. Avoiding duplicate expensive work across workers belongs to Phase 6.

The indexing deadline is checked between chunk windows and model batches; it cannot
interrupt an ONNX native operation already running. Input/batch limits and bounded
CPU threads limit each operation. Database failures roll back persistence and
return a safe 503. Coverage distinguishes Phase 1 omissions from Phase 2 failures.

## Ranking and limitations

Lexical search considers original identifiers, their generic word components,
and path terms. Semantic search embeds the query using the same model/runtime
contract as the index. A version mismatch returns 409 and requires reindexing.
Both rankings are bounded to at most 100 candidates. Reciprocal-rank fusion adds
`1 / (60 + rank)` per channel. The same chunk appears once, with optional lexical
and semantic ranks. Selection first takes at most two chunks per file to give other
files a place, then fills any remaining slots from the deferred candidates. Selected
hits retain fusion-score order; equal scores sort by path and starting line.
Distinct source ranges/files remain distinct citations even if text repeats.
Candidate queries load chunk text and file metadata; complete source files are
loaded only for selected hits, avoiding repeated large-file transfers while ranking.

Fusion scores are ranking values, not confidence. Search returns nearest candidates
even for unrelated questions; it does not decide that a requirement is demonstrated.
Documentation and dependencies can be retrieved alongside code. Evidence strength,
abstention, requirement extraction, and report generation remain later-phase work.

## Configuration

Additional environment settings:

- `EMBEDDING_MODEL_DIR`: `.models` locally, `/models` in Docker.
- `EMBEDDING_THREADS`: 2; `EMBEDDING_BATCH_SIZE`: 16.
- `CHUNK_MAX_LINES`: 60; `CHUNK_OVERLAP_LINES`: 5 (must be smaller than max lines).
- `CHUNK_MAX_CHARS`: 3,000; `CHUNK_MAX_TOKENS`: 256, including special tokens.
- `MAX_INDEX_CHUNKS`: 5,000; `MAX_INDEX_SECONDS`: 120, checked cooperatively.

Phase 2 originally bounded HTTP JSON bodies to 8,192 bytes before parsing, including
chunked uploads. The current Phase 3 cap is 131,072 bytes to accommodate JD input;
search query and result-count limits remain unchanged.
Changing vector dimensions requires a deliberate schema/provider change, rather
than silently mixing incompatible vectors.

## Python concepts introduced here

`Protocol` provides structural typing: any provider implementing the required
attributes/methods can be used. A test double does not need to inherit an abstract
base class or register with a factory. This is a lightweight interface contract.

The chunker's generator uses `yield`, producing each chunk when the caller asks
for it. This supports budget checks while iterating. Since a later line can fail,
the coordinator discards that file's accumulated chunks before saving anything.

Data classes group internal values, much like Java records. `field(default_factory=list)`
creates a fresh list for each result instance. `zip(..., strict=True)` detects a
different number of vectors and chunks instead of silently truncating their pairing.
`with factory.begin()` provides commit/rollback around the final persistence step;
model inference deliberately happens outside that transaction.
