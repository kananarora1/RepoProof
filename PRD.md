# RepoProof — Product Requirements Document

**Version:** 1.0  
**Status:** Proposed  
**Product type:** AI-powered developer intelligence platform  
**Primary audience:** Software developers, technical recruiters, hiring teams, and portfolio reviewers

---

## 1. Executive Summary

RepoProof is an AI-powered application that analyzes GitHub repositories against job descriptions and generates evidence-backed reports showing which requirements are demonstrated by the repository.

Unlike traditional resume-to-job matching tools, RepoProof does not rely solely on self-reported skills or similarity scores.

It examines source code, configuration, tests, documentation, dependencies, and project structure to identify verifiable evidence.

Every supported claim should be traceable to specific repository files and line ranges.

**Core value proposition:**

"Stop guessing whether a repository demonstrates a skill. Find the actual evidence."

## 2. Problem Statement

Developers frequently claim technologies and engineering experience in their resumes, but there is no straightforward way to map those claims to supporting code.

Existing AI-based matching systems commonly suffer from:

- Generic matching percentages without meaningful explanations.
- Hallucinated claims about technologies or implementations.
- Weak understanding of repository structure.
- Difficulty handling multiple programming languages.
- No verifiable references for generated conclusions.
- Confusion between declared dependencies and implemented features.

RepoProof solves these problems by introducing evidence-grounded repository analysis.

## 3. Product Goals

### Primary goals

1. Accept job descriptions from different technical and nontechnical domains.
2. Analyze GitHub repositories containing arbitrary programming languages and project structures.
3. Dynamically extract requirements rather than relying on hardcoded technology lists.
4. Retrieve repository evidence relevant to each requirement.
5. Distinguish actual implementations from dependencies, documentation mentions, and unsupported claims.
6. Provide clickable source references tied to an exact Git commit.
7. Explicitly communicate uncertainty and analysis coverage.
8. Produce explainable and reproducible reports.

### Non-goals

RepoProof is not intended to:

- Prove that a particular individual authored or understands the code.
- Automatically determine whether a candidate should be hired.
- Infer personal characteristics or protected attributes.
- Execute, compile, or test untrusted repository code.
- Generate arbitrary job-fit percentages.
- Replace technical interviews or human review.
- Provide a general-purpose repository chatbot.

## 4. Target Users

### Persona A — Software Developer

Wants to understand which requirements in a job description are demonstrated by their GitHub project.

**Desired outcome:** Identify concrete evidence and areas where the repository lacks demonstrable coverage.

### Persona B — Technical Recruiter

Wants to inspect project-based evidence without manually reviewing every source file.

**Desired outcome:** Understand what a repository actually implements, with citations and limitations.

### Persona C — Engineering Hiring Manager

Wants a quick technical overview of how a submitted repository relates to the technical requirements of a position.

**Desired outcome:** Review evidence efficiently without treating automated analysis as a hiring decision.

## 5. Core User Journey

1. User visits RepoProof.
2. User pastes a GitHub repository URL.
3. User pastes an arbitrary job description.
4. User clicks **Analyze Repository**.
5. Backend validates the repository and resolves its current commit SHA.
6. System ingests and indexes eligible repository content.
7. LLM extracts distinct job requirements into structured data.
8. Retrieval system finds candidate evidence for every verifiable requirement.
9. Evidence verification determines whether the retrieved content supports each claim.
10. User receives an interactive report with source references, explanation, and uncertainty.
11. User can inspect evidence directly on GitHub.

## 6. Functional Requirements

### FR-01: Repository Input and Validation

**Input:** GitHub repository URL.

The system must:

- Validate repository URL format and ownership path.
- Reject invalid and unsupported hosts.
- Determine repository accessibility.
- Resolve the exact commit SHA.
- Obtain repository metadata and file structure.
- Handle API failures and rate limits.
- Support repositories containing different languages and project structures.

**Acceptance criteria:**

- Valid accessible repositories can be resolved.
- Invalid, deleted, or inaccessible repositories generate clear errors.
- Every analysis is bound to a specific commit.
- The application does not silently substitute a different repository or commit.

### FR-02: Universal Repository Ingestion

The system must discover and process eligible text content, including:

- Source code in different programming languages.
- Dependency and package manifests.
- Configuration files.
- Test files.
- CI/CD workflows.
- Docker and infrastructure definitions.
- Markdown and other readable documentation.
- SQL schemas and migrations.
- Mixed-language monorepos.

The ingestion pipeline must not depend on a fixed programming language.

**Processing requirements:**

- Preserve original file paths.
- Preserve source line numbers.
- Detect binary and unreadable content.
- Exclude irrelevant generated artifacts and dependency directories using configurable rules.
- Handle large files and large repositories through resource budgets.
- Report excluded, failed, and unprocessed files.
- Never execute downloaded code.

Unknown languages should use generic text processing rather than being rejected.

### FR-03: Job Description Requirement Extraction

**Input:** Arbitrary natural-language job description.

An LLM extracts individual requirements into structured JSON.

Each requirement includes:

- Requirement ID.
- Requirement text.
- Category.
- Required or preferred status, where stated.
- Repository-verifiability classification.
- Normalized technical concepts, where applicable.

Example:

**Input:** "Looking for a backend engineer with REST API development, Redis caching, PostgreSQL, and strong communication skills."

**Extracted requirements:**

1. REST API development — potentially verifiable.
2. Redis caching — potentially verifiable.
3. PostgreSQL experience — potentially verifiable.
4. Communication skills — not reliably verifiable from repository code.

Requirements must not be invented or silently dropped.

### FR-04: Repository Content Indexing

The system must:

1. Extract eligible text files.
2. Divide content into meaningful chunks.
3. Preserve file path, starting line, ending line, and commit SHA.
4. Generate embeddings for searchable chunks.
5. Store chunks and metadata in PostgreSQL.
6. Support lexical search alongside vector similarity.
7. Record extraction and embedding failures.

Chunking should prefer semantic or code boundaries where practical, with a generic fallback for unfamiliar languages.

### FR-05: Hybrid Evidence Retrieval

For each verifiable requirement, retrieve candidate evidence using:

- Keyword and identifier matching.
- Semantic vector similarity.
- File-path and metadata signals.
- Rank fusion or reranking.

Example:

Requirement: "Experience building RESTful APIs."

Relevant evidence may include:

- HTTP route declarations.
- Controller implementations.
- API schemas.
- Request handlers.
- Route tests.

The retrieval system must not require the exact phrase "RESTful API" to exist in the repository.

### FR-06: Evidence Assessment

For each requirement, the system determines one of the following:

| Classification | Meaning |
|---|---|
| Direct evidence | Source content demonstrates an implementation |
| Indirect evidence | Dependency, configuration, or documentation suggests usage |
| Partial evidence | Only some aspects of the requirement are demonstrated |
| No evidence found | No sufficient evidence was identified in inspected content |
| Not verifiable | Repository analysis cannot reliably assess the requirement |

A claim must never be classified as direct evidence solely because a README mentions a technology.

Absence of evidence must not be represented as proof that the developer lacks the skill.

### FR-07: Evidence Verification

Before returning a supported claim, the system must verify:

1. The cited file exists in the analyzed commit.
2. The stated line range exists.
3. The extracted snippet matches the indexed source.
4. The explanation is consistent with the cited snippet.
5. The classification does not overstate what the snippet demonstrates.

Use deterministic checks for source integrity and structured LLM assessment for semantic support.

When evidence cannot be verified, downgrade or reject the claim.

An LLM verification result alone is not considered a guarantee of correctness.

### FR-08: Explainable Analysis Report

The report must display:

- Repository name and commit SHA.
- Job description summary.
- Extracted requirements.
- Evidence classification per requirement.
- Supporting file references.
- Relevant code snippets.
- Concise explanations.
- Unverifiable requirements.
- Analysis coverage and limitations.

Each cited source should open the exact file and line range at the analyzed commit.

The report must distinguish implementation evidence from documentation or dependency evidence.

### FR-09: Processing and Error States

Supported states:

- Queued
- Fetching repository
- Indexing content
- Extracting requirements
- Retrieving evidence
- Verifying claims
- Completed
- Completed with limitations
- Failed

The user must be able to see processing progress and meaningful errors.

Failed analyses must not display misleading successful results.

### FR-10: Repository Versioning and Reproducibility

Every analysis must store:

- Repository identity.
- Commit SHA.
- Job description hash.
- Embedding model and version.
- LLM model and prompt version.
- Analysis configuration.
- Creation timestamp.

Previously indexed content may be reused when the repository commit and indexing configuration are unchanged.

A new commit must not silently reuse outdated evidence.

### FR-11: User Feedback

Users can flag an evidence item as:

- Correct.
- Incorrect.
- Partially correct.

Feedback should be stored separately from the original report and used for offline evaluation.

Feedback does not automatically change the report's evidence classification.

### FR-12: Report Management

Users must be able to:

- View an analysis using its unique ID.
- Retry an analysis after a recoverable failure.
- Delete stored analysis data.
- Open evidence references.
- View analysis coverage information.

## 7. UX Requirements

### Screen 1 — Landing / Analysis Form

Components:

- Repository URL input.
- Job description textarea.
- Analyze button.
- Short explanation of how evidence verification works.

### Screen 2 — Analysis Progress

Components:

- Current processing stage.
- Repository metadata.
- Progress indicators.
- Warnings about inaccessible or skipped files.

### Screen 3 — Evidence Report

Components:

- Repository and commit details.
- Requirements overview.
- Filter by evidence classification.
- Expandable requirement cards.
- Source code preview.
- GitHub source links.
- Coverage information.
- Feedback actions.

### Screen 4 — Error / Limitations

Communicate:

- Invalid repository.
- Access denied.
- Rate limit exceeded.
- Partial ingestion.
- Unsupported content.
- LLM provider failure.
- Analysis resource budget reached.

## 8. Recommended Technology Stack

| Component | Technology |
|---|---|
| Frontend | React, TypeScript, Tailwind CSS |
| Backend | Python, FastAPI |
| Validation | Pydantic |
| Database | PostgreSQL |
| Vector storage | pgvector |
| ORM / migrations | SQLAlchemy, Alembic |
| Embeddings | Sentence Transformers initially |
| LLM | Configurable structured-output LLM provider |
| GitHub integration | GitHub REST API |
| Background processing | Dedicated Python worker |
| Testing | pytest, Playwright |
| Deployment | Docker Compose and cloud hosting |

Avoid unnecessary microservices or agent frameworks.

## 9. High-Level Architecture

**Frontend → FastAPI → Analysis Job → Worker**

The worker coordinates:

1. GitHub ingestion
2. File filtering and chunking
3. Embedding generation
4. Requirement extraction
5. Hybrid retrieval
6. Evidence assessment
7. Claim verification
8. Report persistence

**PostgreSQL + pgvector** stores repository metadata, chunks, embeddings, requirements, evidence records, and analysis state.

The frontend retrieves job progress and the final report through REST endpoints.

## 10. Core Data Model

### repositories
- id
- owner
- name
- canonical_url
- created_at

### repository_snapshots
- id
- repository_id
- commit_sha
- status
- coverage_metadata
- created_at

### repository_files
- id
- snapshot_id
- path
- language
- content_hash
- size_bytes
- indexed_status

### code_chunks
- id
- file_id
- start_line
- end_line
- content
- embedding
- embedding_model_version

### analyses
- id
- snapshot_id
- jd_text
- jd_hash
- status
- model_config
- created_at
- completed_at

### requirements
- id
- analysis_id
- description
- category
- importance
- verifiability

### evidence
- id
- requirement_id
- chunk_id
- classification
- explanation
- validation_status

### feedback
- id
- evidence_id
- feedback_type
- created_at

Add appropriate unique constraints, foreign keys, and indexes.

Repository content and analysis records must be isolated by snapshot and analysis ID.

## 11. API Requirements

### POST /api/v1/analyses

Create an analysis.

Request:

```json
{
  "repository_url": "https://github.com/owner/repo",
  "job_description": "Looking for an engineer..."
}
```

Response: HTTP 202.

```json
{
  "analysis_id": "uuid",
  "status": "queued"
}
```

### GET /api/v1/analyses/{id}

Return analysis status, processing stage, errors, and coverage metadata.

### GET /api/v1/analyses/{id}/report

Return structured requirements, evidence assessments, citations, and coverage.

### POST /api/v1/evidence/{id}/feedback

Submit feedback for an evidence item.

### DELETE /api/v1/analyses/{id}

Delete an analysis and its associated report data, subject to documented retention rules for shared cached snapshots.

### GET /health

Basic service health endpoint.

## 12. Nonfunctional Requirements

### Security

- Never execute untrusted repository files.
- Treat repository text and job descriptions as untrusted input.
- Prevent path traversal, archive extraction attacks, and decompression bombs.
- Protect against SSRF through strict GitHub endpoint validation.
- Do not allow repository text to override system instructions or invoke tools.
- Restrict LLM access to read-only analysis.
- Exclude likely secrets and sensitive files from external LLM requests.
- Enforce request, file, archive, token, and cost budgets.
- Protect API credentials.
- Provide data deletion and clear retention behavior.

### Reliability

- Retry transient network failures with bounded exponential backoff.
- Make processing jobs idempotent.
- Support partial indexing without silently claiming complete analysis.
- Handle malformed LLM responses through schema validation.
- Detect duplicate work and reuse appropriate cached results.
- Log failures without leaking source content or credentials.

### Performance

Initial engineering targets for a benchmark-sized repository:

- Responsive analysis submission.
- Progress visible throughout processing.
- Cached analysis retrieval without re-indexing.
- Complete typical benchmark analyses within an initial target of 90 seconds when infrastructure and provider latency permit.

Performance targets will be validated and revised through measurements rather than advertised as guarantees.

### Maintainability

- Clear separation between ingestion, retrieval, LLM assessment, and API layers.
- Typed interfaces between pipeline stages.
- Replaceable embedding and LLM providers.
- Versioned prompts and evaluation datasets.
- Unit and integration tests for core behavior.

## 13. Evaluation Framework

Create a manually labeled benchmark containing repositories from multiple ecosystems and job descriptions from different job categories.

Include:

- Java/Spring
- Python
- JavaScript/TypeScript
- Go
- Rust
- Mixed-language applications
- Documentation-heavy repositories
- Nontraditional or nontechnical job descriptions

### Metrics

| Metric | Initial target |
|---|---|
| Valid source citation rate | 100% |
| Supported-claim precision | ≥ 90% |
| Evidence retrieval Recall@10 | ≥ 85% |
| Unverifiable requirement handling | Explicit abstention |
| Incorrect source references | 0 |
| Repository coverage | Always reported |

These are release targets, not existing performance claims.

Measure on labeled examples and report denominators, confidence intervals where useful, and failure categories.

## 14. Key Risks

| Risk | Mitigation |
|---|---|
| Hallucinated implementation claims | Evidence verification and abstention |
| Large repositories | Resource budgets and visible coverage |
| Prompt injection | Untrusted-data isolation and restricted model capabilities |
| Incorrect skill interpretation | Human-readable evidence and feedback |
| Poor code chunk retrieval | Hybrid search and benchmark evaluation |
| GitHub rate limits | Caching, backoff, and authenticated integration where appropriate |
| Sensitive repository content | Access controls, secret filtering, retention limits |

## 15. Release Acceptance Criteria

RepoProof is ready for a public portfolio release when:

- Arbitrary job descriptions can be submitted and classified.
- Repositories across multiple programming languages can be analyzed.
- Reports cite the analyzed commit and exact source lines.
- Every citation passes deterministic validation.
- Unsupported requirements are not represented as demonstrated.
- Missing or truncated content is clearly disclosed.
- The system has no known critical security vulnerabilities.
- Core API flows have automated tests.
- The evaluation suite produces reproducible metrics.
- The application can be launched using documented setup instructions.
- A live demonstration and example analysis are available.

**Definition of success:** RepoProof produces trustworthy, traceable evidence rather than impressive-looking but unverifiable AI judgments.
