# Phase 3: job-description requirement extraction

This increment accepts a JD and produces structured requirements. It does not
retrieve repository evidence, assess a person's skills, or create analysis jobs.
Those belong to subsequent phases in the development plan.

## Architecture and interfaces

The existing FastAPI modular monolith gains a separate extraction service.
It has no dependency on ingestion, embeddings, indexes, or search. Only the
submitted job description is sent to a locally installed Ollama model.

- `schemas/requirements.py`: strict Pydantic request and model-output contracts,
  plus the public manifest. Unknown model fields and invalid enum values fail validation.
- `api/jd_input.py`: bounded UTF-8 request decoding before DTO validation. Plain text
  and JSON share the same validated input contract.
- `core/source_text.py`: line discovery across pasted line endings with exact offsets.
- `services/requirements/prompt.py`: versioned instructions and JSON Schema.
  The original lines are supplied as JSON data with physical line numbers.
- `services/requirements/provider.py`: `RequirementProvider.generate(system, user,
  schema) -> GenerationResult`. The Ollama implementation makes bounded HTTP calls;
  test doubles implement the same method without inheriting a framework class.
- `services/requirements/validation.py`: pure functions check source quotes,
  assign offsets, normalize explicit concepts, merge exact duplicates, and calculate
  source accounting. They do not access the database or the model.
- `services/requirements/recovery.py`: isolates grounded output and identifies source
  lines needing one targeted review. Merged requirements retain all their source lines.
- `services/requirements/service.py`: orchestration, configuration fingerprint,
  source hash, a shared generation deadline, and safe terminal results for model failures.
- `db/requirements.py`: transactional save and manifest reconstruction.
- `api/requirements.py`: thin synchronous POST/GET endpoints.

Ollama receives a JSON Schema through its `format` field. The versioned system
prompt describes the contract with short, generic field definitions. Structured generation controls shape; it does not
prove that a requirement is correctly understood. Server validation is independent
of that generation setting.

No SDK, agent framework, programming-language allowlist, or new Python dependency
is necessary. Existing HTTPX provides the HTTP transport.

The v2 model response uses compact private fields to reduce local generation time.
`s` contains original source line IDs, `t` is an optional verbatim fragment, `c`, `p`,
and `v` encode category, priority and verifiability, and `k` contains exact technical
terms. Pydantic expands these into readable internal DTO fields before grounding checks.
Ordinary full-line requirements and context do not need the model to repeat source text.
Python copies the original text, quotes, and offsets from the referenced lines.
The public API continues returning the full field names and enum values described below.

The generated JSON Schema restricts source IDs to actual nonblank lines. Runtime validation
independently rejects unknown fields, duplicate JSON keys, invalid source IDs, invented text
and unsupported concepts. Unassigned source text remains visible in coverage warnings.
The schema is passed through Ollama's `format`
parameter instead of being duplicated in the language context. A separate `schema_hash`
records the input-bound schema, while `prompt_hash` records the instruction text.
`requirements-v2` identifies this internal model contract. The archived accuracy candidate
uses `jd-requirements-v4`; the current source and redeployed backend use `jd-requirements-v2`,
matching the previously deployed extraction baseline.
Prompt hashes distinguish revisions within the accuracy experiment. Changing a prompt version
does not itself establish model accuracy; see the recorded acceptance evidence.

The extraction validation layer restores a lone grounded fragment to its complete first cited line when
that citation covers the whole line. This retains leading requirements, negations, limits,
and alternatives without another model call. Multiple distinct fragments from a line remain
separate, so genuine AND splits are preserved. Invented wording and invalid citations are
never repaired this way. `model_metadata.source_text_restored_lines` records the affected
line numbers. This step changes displayed wording only; labels still depend on the model.
It does not establish semantic completeness or correct a missing second clause.

Both initial and review prompts share explicit priority and classification rules. Local
wording takes precedence over the nearest preceding section heading; unmarked duties do not
become required automatically. Employment duration, degrees, communication, and work eligibility
remain distinct from repository-verifiable work. The v4 initial prompt is 241 words and the
review prompt is 190 words; neither includes role-specific examples. Both exact texts and hashes
are frozen in `benchmarks/kaggle_qwen3/simple_prompt_v4.json` for the benchmark and future SFT baseline.
The Phase 6 local redeploy restored v2 as the default. Experimental v4 and its original
tests are preserved locally in benchmarks/local_deployment/phase3_v4_candidate. This deployment
does not promote the candidate or change the configured model.

The reproducible [GPU accuracy experiment](../benchmarks/kaggle_qwen3/README.md) compares frozen
original sources against the candidate without changing the original sixteen model assertions.
Qwen3 thinking settings are confined to the benchmark transport; the production provider and
local default model are not automatically switched by a benchmark result.

After a complete, typed initial response, the service checks each item independently.
Invalid citations and unassigned source lines receive at most one targeted model review.
Previously grounded context entries are supplied for interpreting headings and priority.
Already extracted requirements are excluded from the review input. Grounded items outside the
review set are retained; affected items are replaced and the combined result is validated.
The review schema requires one flat decision for every selected line, keyed by its original
number and text prefix. Python supplies its source reference and whole-line requirement text.
The model cannot invent review references, repeat context entries in an array, or generate
replacement source wording. Reviewed lines remain whole-line requirements, so multi-clause
grouping should be checked manually. Configuration records `whole-source-lines-v1`.
Runtime validation rejects missing/extra decisions, duplicate keys and injected fields.
Failures return no partially trusted
requirements, and remaining omissions stay visible. Successful reviews report
`source_review_performed`. Network, timeout, schema, and incomplete-generation failures
do not trigger this review.

After review, unsupported auxiliary keywords are omitted with
`unsupported_review_terms_removed` and a count in metadata. Requirement text and source
citations must still pass strict grounding; this cleanup never repairs or accepts invented
primary facts. Every retained technical concept is checked against its cited source.

Both passes share one absolute deadline; a review does not restart the 600-second clock.
Configuration records the two-pass limit and review prompt hash. Metadata records each
pass, reviewed source IDs, summed token counts/duration, and actual dispatched generations.
Model digest changes between passes invalidate the attempt.

## Tables

Migration `0003_requirements` adds:

- `requirement_extractions`: UUID; exact original JD and SHA-256; terminal status;
  prompt/schema/generation configuration; actual model metadata; coverage; explicitly
  ignored source text; warnings; safe error code/message; creation timestamp.
- `requirements`: UUID; extraction foreign key with cascade delete; stable position
  within the extraction; original wording; category; priority; verifiability;
  normalized explicit concepts; grounded source spans. Position is unique per
  extraction. Check constraints restrict categories, priorities, and verifiability.

There are no repository foreign keys: the same JD can later be compared with
different repositories. There is no extraction cache. Repeated requests create
distinct attempts and requirement IDs; exact duplicates inside an attempt merge.
The transaction stores the extraction and all its requirements together. Model
generation never holds a database transaction open. A cheap storage check precedes
generation, though storage can still fail afterward.

## API

`POST /api/v1/requirement-extractions` accepts UTF-8 plain text or a JSON object.
In Swagger, select **text/plain** (the default) and paste the JD directly, without
a JSON wrapper, quotes around the entire JD, or manual escaping:

```text
Required:
Build APIs with C++ or C#.
Use ".NET" and SQL.
```

For file-based clients:

```sh
curl --fail http://localhost:8000/api/v1/requirement-extractions \
  -H 'Content-Type: text/plain; charset=utf-8' --data-binary @job-description.txt
```

Existing JSON clients remain supported:

```json
{"job_description":"Must build REST APIs in Java.\nExcellent communication skills."}
```

`GET /api/v1/requirement-extractions/{extraction_id}` reconstructs the saved result.
The JSON decoder also tolerates raw line breaks and tabs inside the JD string,
which fixes multiline copy/paste into Swagger's JSON editor. It does not guess at
unescaped quotation marks, invalid backslash escapes, duplicate fields, trailing
commas, or missing delimiters. Such requests get a specific `invalid_json` error
directing the caller to plain text. JSON is decoded exactly once: literal regex
escapes and Windows paths are not repeatedly unescaped.

Input normalization standardizes the transport into an `ExtractionRequest`, not
the JD's wording. Unicode, emoji, smart quotes, bullets, nonbreaking spaces,
meaningful zero-width characters, indentation, Markdown, and literal HTML entities
are preserved. A leading UTF-8 transport BOM is consumed. Invalid encoding, blank
or invisible-only descriptions, unsupported control characters, extra JSON fields,
and resource-limit violations are rejected before storage/model work.

The POST is synchronous in Phase 3. HTTP 201 means an attempt was saved: always
inspect `status` and `error`. Ollama failures are saved as `failed` attempts with
no requirements; retry with another POST. Bad input returns 422, unknown IDs return
404, unsupported media types/charsets return 415, and unavailable storage returns
a redacted 503. Request IDs accompany responses.

The manifest contains:

- `extraction_id`, `created_at`: saved attempt identity and UTC time.
- `job_description`, `jd_hash`: exact input and its UTF-8 SHA-256.
- `status`: `completed`, `completed_with_limitations`, or `failed`.
- `configuration`: prompt/schema versions and prompt hash, requested model,
  generation parameters, and resource limits.
- `model_metadata`: local provider, resolved model/digest, server version, and actual
  token counts/duration when returned by Ollama. Durations from Ollama are nanoseconds.
- `requirements`: independently assessable requirements with server-assigned UUIDs
  and source-ordered positions.
- `ignored`: quoted context, ambiguity, or instructions, with an explanation.
- `coverage`: source accounting and duplicate removal counts, plus every unassigned span.
- `warnings`, `error`: limitations and a controlled failure code/message.

Each requirement contains `text`, `category`, `priority`, `verifiability`,
`technical_concepts`, and `sources`, in addition to its ID/position.

Categories are `technical`, `responsibility`, `experience`, `education`,
`certification`, `soft_skill`, and `other`. Priority is `required`, `preferred`, or
`unspecified`: the prompt allows explicit wording or a section heading to determine
required/preferred, and otherwise requests unspecified.

`potentially_verifiable` means repository artifacts could support the skill/activity;
it does not mean evidence has been found. Degrees, credentials, personal qualities,
and professional employment duration are `not_reliably_verifiable`. Ambiguous claims
can be `uncertain`. The server always downgrades education, certification, and
soft-skill categories; other semantic decisions depend on the model and are tested
with labeled examples.

`technical_concepts` are explicit cited terms normalized with Unicode NFKC,
case folding, and whitespace collapse. Punctuation is retained: `C++`, `C#`, and
`.NET` remain distinct. No synonym or technology is invented by normalization.
Nontechnical requirements may legitimately have an empty concepts list.
Concepts may be multiword phrases such as `AWS certification`; this phase does not
impose a canonical technology taxonomy or infer aliases.

Every source span contains a one-based physical `line`, exact `quote`, zero-based
`start_char`, and exclusive `end_char`. Offsets use **Python Unicode code points**,
not UTF-8 bytes or Java/JavaScript UTF-16 code units. The invariant is
`job_description[start_char:end_char] == quote`. Original line separators, whitespace,
and blank lines remain in the stored JD. Numbered model input recognizes LF, CRLF,
lone CR, Unicode line/paragraph separators, NEL, and copied page/record breaks.
The separators are excluded from individual quotes but included in offset advances.
Quotes cannot cross one of these line boundaries. Configuration records
`source_text_version=unicode-lines-v1`; no database migration is required.

Requirement text and technical terms must be substrings of exact cited quotes. If only capitalization
differs, the validator can restore the original casing when exactly one spelling
matches inside those quotes. This produces `source_casing_restored` and a limited
result. Different words, whitespace edits, ambiguous spellings, and fabricated
prefixes fail validation. Source quotes themselves must always match exactly.
Whole-line references have their text and quotes copied directly from the stored JD;
model-generated fragments still pass the same verbatim/casing checks. Missing optional
context explanations use explicitly generic classification explanations, not invented details.

Coverage counts nonblank physical lines. Substantive-character accounting excludes
whitespace and Unicode punctuation, and unions overlapping citations. Unassigned
text and repeated-quote ambiguity produce limitations. A fully quoted line can
still contain a semantically omitted qualification: coverage proves accounting,
not semantic completeness. Context-only input can validly return zero requirements.

## Local setup and boundaries

Install Ollama and explicitly install the desired model once. The default is the
existing `qwen2.5-coder:7b` model; the backend never downloads or substitutes a model.
Start Ollama with cloud access disabled:

```sh
OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:11434 ollama serve
```

Use `ollama list` to check installed models. An explicit `ollama pull MODEL` is only
needed if the chosen model is absent. Model downloads can be several gigabytes.
The HTTP API accepts no model/host override from callers.

Native backend defaults to `http://127.0.0.1:11434`. Docker Desktop Compose uses
`http://host.docker.internal:11434`; keep the host Ollama listener on loopback.
Configure `OLLAMA_MODEL` in the environment if choosing another installed local
GGUF model. Only loopback and the Docker host bridge are allowed destinations;
redirects and proxy environment variables are disabled. Metadata must identify a
local GGUF model, and cloud/remote model metadata is rejected. Ollama itself must
also be configured with cloud disabled, as above.

Defaults: 600-second total generation budget (maximum 600); 32,768 context-token ceiling;
4,096 output tokens; 262,144 response bytes. The prompt's UTF-8 byte count plus
output allowance and 2,048 framing tokens must fit the configured context. This is
conservative and can reject a long Unicode JD before sending it. Both truncation
and context shifting are disabled. Incomplete responses are failures. Actual model
digests are checked before and after generation; changes invalidate the attempt.
The request allocates only the context needed by that conservative bound, rounded up
in 4,096-token steps and capped at the configured ceiling. This avoids reserving a large
unused KV cache on short descriptions. `configuration.context_tokens` is the ceiling;
`model_metadata.context_tokens` records the actual allocation.

One generation at a time is allowed per provider instance/process; concurrent attempts fail
with `llm_busy` rather than building an unbounded local queue. Metadata connectivity
checks retry once. Failed generation is not automatically repeated after dispatch because
a timeout can happen after Ollama has already performed work. The source review described
above follows a completed response and handles only its identified source problems.

Input bounds are 8,000 code points, 24,000 UTF-8 bytes, and 128 nonblank lines;
blank/NUL/invalid-Unicode input is rejected. The line budget applies to all recognized
line separators. Every HTTP body is bounded at 128 KiB before decoding/parsing,
including plain text and JSON-escaped Unicode. Candidate output is bounded
at 60 requirements, 20 concepts and 10 sources per requirement, and 128 ignored entries.

Model payloads and JDs are not logged by RepoProof. Exact JDs are stored in PostgreSQL
and returned by the GET endpoint; local database retention is the same as other
saved source data. Ports bind to localhost. Authentication, deletion, and background
processing remain future-phase work.

## Tests and Python concepts

Unit tests cover input limits, Unicode/CRLF offsets, fabricated quotes/concepts,
duplicates and priority conflicts, unverifiable categories, source omissions,
context-only input, strict output validation, and provider failures. HTTP tests cover
local-only destinations, redirects, cloud models, context budgets, response bytes,
timeouts, model drift, concurrency admission, and bounded retry behavior.
Recovery tests cover wrong citations, missing duties, retained source groups, target
isolation, shared deadlines, cross-pass model changes, redacted review failures, and no loops.
Fixed review decisions are tested for source completeness, strict types, whole-source grounding,
and attempted reference injection. Unsupported review keywords cannot enter saved concepts.
PostgreSQL tests cover migration up/down and ORM consistency, atomic persistence,
POST/GET equality, repeated attempts, cascade behavior, redacted failures, invalid
input, and missing records.

Normalization regressions cover the originally pasted intern JD, raw multiline
JSON, plain text, quotes, backslashes, single-pass escapes, UTF-8 BOMs, eleven line
separator styles, mixed Unicode/layout, duplicate JSON keys, malformed/deep JSON,
invalid encodings, invisible-only text, control characters, and oversized requests.
PostgreSQL round trips verify that normal JSON, raw multiline JSON, plain text, and
BOM-prefixed plain text all preserve exactly the same decoded JD and valid citations.

Eight labeled JD fixtures cover backend, frontend, ML, DevOps, mobile, data,
product management, and nontechnical work. Seven additional cases check section
headings/duplicates, instructions mixed with valid requirements, context-only input,
negation, OR alternatives, independent AND clauses, and overlapping paraphrases.
The real-model tests are opt-in:

```sh
docker compose --profile test run --build --rm \
  -e RUN_REAL_OLLAMA=1 -e OLLAMA_BASE_URL=http://host.docker.internal:11434 \
  test pytest -q -s tests/test_real_ollama.py
```

The suite also includes a long multi-section platform-engineering JD. It checks the
configured time budget, coverage of responsibility/qualification lines, preferred-section
scope, and original source citations. A faster response that drops duties does not pass.

CI runs deterministic/provider/database tests without downloading an LLM. Local
real-model regressions are separately recorded in phase acceptance. Eight short
English JDs are an initial regression set, not a universal extraction benchmark;
broader quality evaluation remains Phase 8.

Pydantic models play the role of validated request/response DTOs in Spring.
`Literal` restricts a field to enumerated strings; `extra="forbid"` rejects unknown
fields instead of silently discarding them. `Protocol` checks the shape of a
provider interface through type hints without requiring inheritance. Dataclasses
hold internal values without database or HTTP behavior. `with factory.begin()`
commits on success and rolls back on exceptions, much like a transaction boundary.
`default_factory=list` gives each object its own list rather than sharing mutable
state between instances.

Source restoration uses `model_copy(update=...)` to create a DTO with a controlled field
change while retaining its classifications and citations. This resembles copying a Java DTO
through a builder. Pydantic does not revalidate these updates automatically, so the service
checks grounding before restoration and validates the combined output afterward. A Python
`set` tracks distinct fragments: two copies of the same fragment do not count as two different
tasks. No inheritance hierarchy or additional model call is needed for this normalization.

Pydantic `Field(alias=...)` is similar to Jackson's `@JsonProperty`: the model uses
short wire names while Python code keeps names such as `category` and `sources`.
Classification values sent to the model remain readable enum strings. Validators with
`mode="before"` expand integer source IDs into source DTOs first; the ordinary
strict type validation and deterministic grounding checks then run on canonical values.

Endpoints use normal `def` functions because the SQLAlchemy and HTTPX clients are
synchronous. FastAPI runs those handlers in a worker thread, similar to blocking
Spring MVC handlers. Merely changing them to `async def` would not make blocking
I/O asynchronous. Moving long analyses out of HTTP requests belongs to Phase 6.
