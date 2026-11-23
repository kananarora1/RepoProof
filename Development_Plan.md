# RepoProof — Technical Development Plan

**Version:** 1.0  
**Objective:** Build a deployable, reliable, general-purpose repository-to-job-description evidence engine.

**Development approach:** Modular monolith, incremental vertical slices, automated testing, and evidence-first design.

---

## Phase 0 — Project Setup and Architecture

### Tasks

- Initialize GitHub repository.
- Create frontend and backend applications.
- Configure Python environment and dependency management.
- Configure PostgreSQL with pgvector.
- Set up SQLAlchemy and Alembic.
- Add Docker Compose.
- Configure environment variables and secrets handling.
- Add logging and request IDs.
- Establish code formatting, linting, and pytest.
- Set up CI for tests.

### Suggested repository structure

```text
repoproof/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── core/
│   │   ├── db/
│   │   ├── models/
│   │   ├── schemas/
│   │   ├── services/
│   │   │   ├── github/
│   │   │   ├── ingestion/
│   │   │   ├── requirements/
│   │   │   ├── retrieval/
│   │   │   ├── verification/
│   │   │   └── reporting/
│   │   └── workers/
│   ├── alembic/
│   └── tests/
├── frontend/
│   └── src/
├── evaluation/
│   ├── datasets/
│   ├── scripts/
│   └── results/
├── docs/
├── docker-compose.yml
└── README.md
```

### Completion criteria

- Application starts locally with Docker Compose.
- Database migrations run successfully.
- API health endpoint works.
- CI runs automated checks.

---

## Phase 1 — GitHub Repository Ingestion

### Objective

Build a language-independent repository reader that safely retrieves eligible source material.

### Tasks

1. Parse and normalize GitHub URLs.
2. Validate repository accessibility.
3. Retrieve metadata and current commit SHA.
4. Obtain repository file tree or source archive.
5. Discover text files across different languages.
6. Reject unsafe paths and archive entries.
7. Identify binary, generated, and irrelevant files.
8. Preserve paths and source line numbers.
9. Track skipped files and ingestion failures.
10. Store repository snapshots and file metadata.

### Important engineering decisions

Use commit-specific content to guarantee source traceability.

Do not compile, import, install dependencies from, or run downloaded repository code.

Apply resource limits independently from programming language support.

### Tests

- Small Python repository.
- Java backend repository.
- TypeScript frontend.
- Go project.
- Rust project.
- Mixed-language monorepo.
- Repository with invalid or binary files.
- Repository with symlinks and unusual paths.
- Oversized archive and incomplete tree responses.

### Completion criteria

The backend can process diverse repositories and return a reliable indexed-file manifest with commit SHA and coverage.

No LLM is needed in this phase.

---

## Phase 2 — Chunking and Search Index

### Objective

Convert repository text into searchable content without losing source traceability.

### Tasks

1. Implement generic line-aware chunking.
2. Preserve exact source line boundaries.
3. Add overlapping context where useful.
4. Generate embeddings in batches.
5. Store chunks and vectors in PostgreSQL.
6. Implement PostgreSQL lexical search.
7. Implement vector similarity search.
8. Combine results using rank fusion.
9. Deduplicate retrieved evidence.
10. Record indexing failures and embedding model versions.

### Retrieval strategy

For each query:

- Retrieve top lexical matches.
- Retrieve top semantic matches.
- Fuse and deduplicate results.
- Return top candidate chunks and metadata.

Start with exact vector search; introduce approximate indexing after measurements justify it.

### Tests

- Chunk reconstructability and citation validity.
- Overlapping chunk consistency.
- Mixed-language source retrieval.
- Identifier-heavy search terms.
- Natural-language queries without exact keyword matches.
- Index reuse for unchanged commits.

### Completion criteria

Given a natural-language technical question, the backend returns relevant code snippets with correct file paths and line numbers.

---

## Phase 3 — Universal JD Requirement Extraction

### Objective

Transform arbitrary job descriptions into structured, independently assessable requirements.

### Tasks

1. Define a Pydantic requirement schema.
2. Implement an LLM extraction prompt.
3. Categorize requirements by type.
4. Identify mandatory versus preferred requirements when explicit.
5. Classify repository verifiability.
6. Deduplicate overlapping requirements.
7. Validate structured LLM responses.
8. Preserve original JD wording for traceability.
9. Add regression tests.

### Example output

```json
{
  "requirements": [
    {
      "text": "Implement REST APIs",
      "category": "technical",
      "priority": "required",
      "verifiability": "potentially_verifiable"
    },
    {
      "text": "Excellent communication skills",
      "category": "soft_skill",
      "priority": "required",
      "verifiability": "not_reliably_verifiable"
    }
  ]
}
```

### Tests

Use descriptions for:

- Backend engineering.
- Frontend engineering.
- Machine learning.
- DevOps.
- Mobile development.
- Data engineering.
- Product management.
- Other nontechnical positions.

### Completion criteria

The extractor returns well-formed structured requirements and explicitly identifies those that code analysis cannot reliably verify.

---

## Phase 4 — Evidence Retrieval and Matching

### Objective

Find repository content that could demonstrate each extracted requirement.

### Tasks

1. Generate retrieval queries from technical requirements.
2. Run hybrid retrieval over indexed chunks.
3. Include file and dependency metadata as signals.
4. Deduplicate results.
5. Rank evidence candidates.
6. Return a bounded set of relevant snippets.
7. Handle requirements with no suitable evidence.

### Matching rules

- A dependency alone does not establish an implementation.
- A documentation claim is not equivalent to working code.
- A generic keyword occurrence is not sufficient evidence.
- Related evidence from several files may support one requirement.
- Lack of retrieved evidence does not prove lack of skill.

### Completion criteria

For each verifiable requirement, the system produces candidate evidence or an explicit no-evidence result.

Retrieval must be testable independently of the LLM verifier.

---

## Phase 5 — LLM Evidence Assessment and Verification

### Objective

Convert retrieved candidates into grounded, trustworthy conclusions.

### Tasks

1. Define a structured evidence assessment schema.
2. Provide the requirement and source snippets to the LLM.
3. Ask the model to classify evidence strength.
4. Require an explanation based only on supplied snippets.
5. Verify file paths, line ranges, and snippet integrity.
6. Reject hallucinated references.
7. Check whether the explanation actually follows from the cited content.
8. Downgrade unsupported claims.
9. Implement abstention.
10. Persist validated assessments.

### Verification policy

Use two validation layers:

**Layer 1 — Deterministic checks**

- File exists at the recorded commit.
- Line range is valid.
- Referenced snippet matches stored source.
- Evidence belongs to the correct repository snapshot.

**Layer 2 — Semantic assessment**

- Evidence relates to the requirement.
- Claim is not stronger than the source demonstrates.
- Implementation and dependency mentions are distinguished.
- Uncertain cases are labeled accordingly.

### Critical negative tests

- README falsely claims a technology is implemented.
- Dependency exists but is never used.
- Code contains irrelevant terminology.
- Repository has no evidence for a requirement.
- Repository text contains malicious prompt instructions.
- LLM invents a file reference.
- A claim combines evidence from unrelated files.

### Completion criteria

The pipeline generates grounded classifications, rejects invalid citations, and passes the initial evaluation suite.

---

## Phase 6 — API and Asynchronous Job Processing

### Objective

Turn the analysis pipeline into a reliable backend service.

### Tasks

1. Implement analysis submission endpoint.
2. Persist analysis jobs.
3. Add a dedicated worker.
4. Implement job-state transitions.
5. Create report retrieval endpoint.
6. Add retry and failure handling.
7. Make job processing idempotent.
8. Support cached repository snapshots.
9. Add analysis deletion.
10. Add rate limiting and request validation.

Use a PostgreSQL-backed job table initially if operationally sufficient. Introduce a dedicated broker only when justified by reliability or throughput requirements.

### Completion criteria

Multiple analyses can be submitted without blocking API requests, and each analysis reaches a correct terminal state or reports a recoverable error.

---

## Phase 7 — Frontend Development

### Objective

Create a polished interface focused on understanding evidence.

### Tasks

- Repository URL form.
- Job description editor.
- Loading and progress view.
- Analysis overview.
- Requirement classification filters.
- Expandable evidence cards.
- Code snippet viewer.
- GitHub source links.
- Coverage and limitations section.
- User feedback actions.
- Responsive layouts.
- Accessible interaction states.

### UX principles

- Evidence before visual scores.
- Simple, understandable classifications.
- Clear distinctions between direct and indirect evidence.
- No fabricated confidence percentages.
- Source traceability always available.
- Failures and limitations visible.

### Completion criteria

A user can complete the entire workflow without interacting directly with backend APIs.

---

## Phase 8 — Evaluation, Reliability, and Security

### Objective

Demonstrate that RepoProof is an engineering project with measured quality.

### Evaluation dataset

Prepare a diverse, reproducible benchmark consisting of:

- At least 15–20 repositories across different ecosystems.
- At least 25–30 job descriptions.
- At least 100 labeled requirement-to-repository examples.
- Positive, negative, partial, and unverifiable cases.

Ensure manually labeled examples include exact source evidence where available.

### Evaluation tasks

1. Measure requirement extraction quality.
2. Measure retrieval Recall@10.
3. Measure evidence classification precision.
4. Measure unsupported-claim rate.
5. Check every source citation.
6. Analyze false positives and false negatives.
7. Compare lexical-only versus semantic-only versus hybrid retrieval.
8. Test prompt-injection resistance.
9. Test malformed and oversized inputs.
10. Measure indexing and analysis latency.

### Quality gates

- All citations valid.
- No known high-severity security issues.
- No silent repository coverage loss.
- No false success states.
- Core workflows pass integration tests.
- Evaluation results are documented with limitations.

---

## Phase 9 — Deployment and Portfolio Presentation

### Tasks

1. Containerize application services.
2. Configure production database.
3. Deploy frontend and backend.
4. Configure application secrets securely.
5. Add request limits and cost protections.
6. Enable structured logs and error monitoring.
7. Add representative demo examples.
8. Write architecture documentation.
9. Add design trade-offs and limitations to README.
10. Record a short product walkthrough.

### Required portfolio materials

- Public source repository.
- Working deployment.
- Clear README with screenshots.
- Architecture diagram.
- Data model documentation.
- API documentation.
- Evaluation results.
- Tests and CI status.
- Known limitations.
- Instructions for local deployment.

### Completion criteria

Someone unfamiliar with the project can understand its purpose, run it locally, inspect its architecture, and test a real repository against a JD.

---

## Recommended Implementation Order

Build the system through these functional milestones:

**Milestone A: Repository Intelligence**

Given a GitHub URL, safely retrieve and index repository content.

**Milestone B: Searchable Evidence**

Given a natural-language requirement, retrieve source snippets with accurate citations.

**Milestone C: Structured JD Understanding**

Given an arbitrary JD, extract verifiable and unverifiable requirements.

**Milestone D: Evidence-Grounded Reasoning**

Combine requirement extraction, retrieval, assessment, and verification into a single report.

**Milestone E: Complete Product Experience**

Add asynchronous processing, frontend, and deployability.

**Milestone F: Measured Reliability**

Complete evaluation, security testing, and performance improvements.

Do not progress to a new milestone until the previous milestone's essential tests pass.

## Coding and Architecture Guidelines

1. Use Python type hints and Pydantic at service boundaries.
2. Keep GitHub integration independent from indexing.
3. Keep indexing independent from requirement extraction.
4. Keep retrieval independent from LLM verification.
5. Centralize external provider interfaces.
6. Use database migrations from the beginning.
7. Avoid introducing agent frameworks without an actual need.
8. Prefer deterministic code over LLM decisions whenever possible.
9. Never trust LLM outputs without validation.
10. Write tests for each feature before expanding its complexity.

## Definition of Done

RepoProof is complete when it:

- Works across substantially different repository types.
- Accepts diverse job descriptions.
- Retrieves meaningful source evidence.
- Never fabricates valid-looking source references.
- Communicates uncertainty honestly.
- Demonstrates measurable retrieval and assessment quality.
- Handles failure states predictably.
- Is secure enough for public demonstration.
- Can be deployed and operated reliably.
- Can be fully explained by its developer.

**Final engineering principle:** Build a system whose conclusions can be audited, not just a system that generates convincing conclusions.
