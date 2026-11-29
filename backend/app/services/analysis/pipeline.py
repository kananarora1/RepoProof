"""Coordinate existing services; checkpoint only after a stage has been saved."""

import copy
import hashlib
import json
import re
from time import monotonic
from uuid import UUID

import httpx
from sqlalchemy.exc import IntegrityError

from app.db.analysis_sources import (
    cache_guard,
    find_cached_snapshot,
    retain_source,
    save_managed_snapshot,
)
from app.db.assessments import get_assessment, save_assessment, verify_retrieval
from app.db.indexes import find_reusable, get_index, get_index_manifest, load_source, save_index
from app.db.models import RepositoryIndex
from app.db.requirements import get_extraction, save_extraction
from app.db.snapshots import get_manifest
from app.db.worker import LeaseLost, finish_with_report, owned_job
from app.schemas.assessment import AssessmentRequest
from app.schemas.matching import MatchingResponse, SuppliedRequirement
from app.services.assessment.prompt import configuration as assessment_configuration
from app.services.assessment.service import assess_candidates
from app.services.github.client import GitHubClient
from app.services.github.urls import parse_repository_url
from app.services.indexing.service import (
    build_index,
    index_configuration,
    reuse_key,
    source_fingerprint,
)
from app.services.ingestion.service import ingest_repository, ingestion_policy
from app.services.matching.index import retrieve_for_requirements
from app.services.requirements.prompt import prompt_configuration
from app.services.requirements.provider import GenerationError
from app.services.requirements.service import extract_requirements


class StageFailed(Exception):
    def __init__(self, code, *, retryable=False):
        self.code, self.retryable = code, retryable


TRANSIENT = {"llm_unavailable", "llm_busy", "github_unavailable", "github_rate_limited"}


class PinnedProvider:
    """Pin the first observed digest, including across extraction and all batches."""

    def __init__(self, provider, digest=None, cancelled=None):
        self.provider, self.digest, self.cancelled = provider, digest, cancelled

    def generate(self, *args, **kwargs):
        if self.cancelled and self.cancelled.is_set():
            raise LeaseLost
        output = self.provider.generate(*args, **kwargs)
        digest = output.metadata.get("model_digest", "")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise GenerationError("llm_identity_missing", "Model identity could not be verified.")
        if self.digest is not None and digest != self.digest:
            raise GenerationError("llm_model_changed", "Model changed during analysis.")
        self.digest = digest
        return output


def runtime_configuration(settings, embedder):
    # Explicit allowlist: database credentials, tokens and machine paths never enter the job.
    fields = {
        "ollama_model",
        "ollama_timeout_seconds",
        "ollama_context_tokens",
        "ollama_output_tokens",
        "ollama_max_response_bytes",
        "matching_min_similarity",
        "max_matching_seconds",
        "assessment_timeout_seconds",
        "assessment_max_source_chars",
    }
    return {
        "version": "analysis-worker-v1",
        "ingestion": ingestion_policy(settings),
        "index": index_configuration(settings, embedder),
        "inference": settings.model_dump(mode="json", include=fields),
        "batch_size": 3,
    }


def supplied_requirement(requirement):
    return SuppliedRequirement(
        **requirement.model_dump(
            include={
                "requirement_id",
                "text",
                "category",
                "priority",
                "verifiability",
                "technical_concepts",
            }
        )
    )


class AnalysisPipeline:
    def __init__(self, factory, settings, embedder, provider, *, github_transport=None):
        self.factory, self.settings = factory, settings
        self.embedder, self.provider = embedder, provider
        self.github_transport = github_transport

    def write(self, status, save=None):
        if self.cancelled and self.cancelled.is_set():
            raise LeaseLost
        with owned_job(self.factory, self.claim) as (session, job, _):
            checkpoint = copy.deepcopy(job.checkpoint)
            if save:
                save(session, checkpoint)
            job.checkpoint = checkpoint
            job.status = status
        self.checkpoint = checkpoint

    def run(self, claim, cancelled=None):
        self.claim, self.cancelled = claim, cancelled
        with owned_job(self.factory, claim) as (_, job, _):
            self.text, self.url = job.job_description, job.repository_url
            self.checkpoint = copy.deepcopy(job.checkpoint)
            expected = {
                "llm_model": self.settings.ollama_model,
                "requirements": prompt_configuration(self.text),
                "assessment": assessment_configuration(),
            }
            if (
                job.execution_configuration != expected
                or job.jd_hash != hashlib.sha256(self.text.encode()).hexdigest()
                or job.request_hash
                != hashlib.sha256(
                    json.dumps(
                        {"repository_url": self.url, "job_description": self.text},
                        sort_keys=True,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ).encode()
                ).hexdigest()
            ):
                raise StageFailed("analysis_configuration_changed")

        configuration = runtime_configuration(self.settings, self.embedder)
        if self.checkpoint.get("runtime_configuration", configuration) != configuration:
            raise StageFailed("analysis_configuration_changed")
        self.write(
            "fetching_repository", lambda _, cp: cp.update(runtime_configuration=configuration)
        )
        self.pinned_provider = PinnedProvider(
            self.provider, self.checkpoint.get("model_digest"), cancelled
        )
        self.snapshot()
        self.index()
        self.extraction()
        self.batches()
        self.complete()

    def snapshot(self):
        if "snapshot_id" not in self.checkpoint:
            with httpx.Client(trust_env=False, transport=self.github_transport) as http:
                ref = parse_repository_url(self.url)
                github = GitHubClient(self.settings, http)
                resolved = github.resolve_repository(ref)

                def reuse(session, cp):
                    cache_guard(session)
                    snapshot_id = find_cached_snapshot(
                        session, resolved, ingestion_policy(self.settings)
                    )
                    if snapshot_id:
                        retain_source(session, self.claim.analysis_id, snapshot_id)
                        cp.update(snapshot_id=str(snapshot_id), commit_sha=resolved.commit_sha)
                        cp.setdefault("coverage", {})["ingestion"] = get_manifest(
                            session, snapshot_id
                        ).coverage.model_dump(mode="json")

                self.write("fetching_repository", reuse)
                if "snapshot_id" not in self.checkpoint:
                    result = ingest_repository(ref, github, self.settings, resolved=resolved)

                    def save(session, cp):
                        cache_guard(session)
                        snapshot_id = save_managed_snapshot(session, result)
                        retain_source(session, self.claim.analysis_id, snapshot_id)
                        cp.update(snapshot_id=str(snapshot_id), commit_sha=resolved.commit_sha)
                        cp.setdefault("coverage", {})["ingestion"] = get_manifest(
                            session, snapshot_id
                        ).coverage.model_dump(mode="json")

                    self.write("fetching_repository", save)
        with self.factory() as session:
            manifest = get_manifest(session, UUID(self.checkpoint["snapshot_id"]))
        if manifest.repository_url != self.url:
            raise StageFailed("analysis_source_mismatch")
        if manifest.status == "failed":
            # A pinned failed source is retained for diagnosis, not silently replaced by a new HEAD.
            raise StageFailed("ingestion_failed")

    def index(self):
        self.write("indexing_content")
        if "index_id" not in self.checkpoint:
            configuration = self.checkpoint["runtime_configuration"]["index"]
            with self.factory() as session:
                source = load_source(session, UUID(self.checkpoint["snapshot_id"]))
                existing = find_reusable(session, reuse_key(source, configuration))
            result = None if existing else build_index(source, configuration, self.embedder)

            def save(session, cp):
                cache_guard(session)
                index_id = existing
                if index_id is None:
                    try:
                        with session.begin_nested():
                            index_id = save_index(session, result)
                            session.get(RepositoryIndex, index_id).analysis_managed = True
                    except IntegrityError:
                        index_id = (
                            find_reusable(session, result.reuse_key) if result.reuse_key else None
                        )
                        if index_id is None:
                            raise
                cp["index_id"] = str(index_id)
                cp.setdefault("coverage", {})["indexing"] = get_index_manifest(
                    session, index_id
                ).coverage.model_dump(mode="json")
                retain_source(
                    session, self.claim.analysis_id, UUID(cp["snapshot_id"]), index_id=index_id
                )

            self.write("indexing_content", save)
        with self.factory() as session:
            index = get_index_manifest(session, UUID(self.checkpoint["index_id"]))
            pinned_source = load_source(session, UUID(self.checkpoint["snapshot_id"]))
            if get_index(session, index.index_id).source_fingerprint != source_fingerprint(
                pinned_source
            ):
                raise StageFailed("analysis_source_mismatch")
        if (
            index.repository_url != self.url
            or index.configuration != self.checkpoint["runtime_configuration"]["index"]
        ):
            raise StageFailed("analysis_source_mismatch")
        with self.factory() as session:
            snapshot = get_manifest(session, UUID(self.checkpoint["snapshot_id"]))
        if index.commit_sha != snapshot.commit_sha:
            raise StageFailed("analysis_source_mismatch")
        if index.status == "failed":
            raise StageFailed("indexing_failed")

    def extraction(self):
        self.write("extracting_requirements")
        if "extraction_id" not in self.checkpoint:
            result = extract_requirements(self.text, self.settings, self.pinned_provider)

            def save(session, cp):
                save_extraction(session, result, analysis_id=self.claim.analysis_id)
                cp.setdefault("coverage", {})["extraction"] = result.coverage.model_dump(
                    mode="json"
                )
                cp["coverage"]["requirements_total"] = len(result.requirements)
                if result.status != "failed":
                    cp["extraction_id"] = str(result.extraction_id)
                    cp["model_digest"] = self.pinned_provider.digest
                else:
                    cp["last_failed_extraction_id"] = str(result.extraction_id)

            self.write("extracting_requirements", save)
            if result.status == "failed":
                code = result.error["code"]
                raise StageFailed(code, retryable=code in TRANSIENT)
        with self.factory() as session:
            self.extracted = get_extraction(session, UUID(self.checkpoint["extraction_id"]))
        if (
            self.extracted.status == "failed"
            or self.extracted.jd_hash != hashlib.sha256(self.text.encode()).hexdigest()
            or self.extracted.job_description != self.text
            or not self.checkpoint.get("model_digest")
            or self.extracted.model_metadata.get("model_digest") != self.checkpoint["model_digest"]
        ):
            raise StageFailed("analysis_source_mismatch")
        if any(len(item.text) > 2000 for item in self.extracted.requirements):
            raise StageFailed("requirement_text_budget")

    def validate_retrieval(self, retrieval, requirements):
        if retrieval.index_id != UUID(self.checkpoint["index_id"]) or [
            item.requirement for item in retrieval.requirements
        ] != [supplied_requirement(r) for r in requirements]:
            raise StageFailed("analysis_source_mismatch")

    def batches(self):
        requirements = self.extracted.requirements
        for start in range(0, len(requirements), 3):
            batch = str(start // 3)
            if batch in self.checkpoint.get("assessment_runs", {}):
                continue
            self.write("retrieving_evidence")
            if batch not in self.checkpoint.get("retrievals", {}):
                body = AssessmentRequest(
                    requirements=[supplied_requirement(r) for r in requirements[start : start + 3]]
                )
                _, retrieval = retrieve_for_requirements(
                    UUID(self.checkpoint["index_id"]),
                    body,
                    self.factory,
                    self.embedder,
                    self.settings,
                )

                def save(session, cp, retrieval=retrieval, batch=batch):
                    verify_retrieval(session, retrieval)
                    cp.setdefault("retrievals", {})[batch] = retrieval.model_dump(mode="json")

                self.write("retrieving_evidence", save)

            retrieval = MatchingResponse.model_validate_json(
                json.dumps(self.checkpoint["retrievals"][batch])
            )
            self.validate_retrieval(retrieval, requirements[start : start + 3])
            with self.factory() as session:
                repository_url = verify_retrieval(session, retrieval)
            self.write("verifying_claims")
            result = assess_candidates(
                retrieval,
                repository_url,
                self.settings,
                self.pinned_provider,
                deadline=monotonic() + self.settings.assessment_timeout_seconds,
            )
            failures = [item.error["code"] for item in result.assessments if item.error]
            # Repeating ambiguous or invalid model output is not a quality-improvement strategy.
            retry = (
                result.status == "failed"
                and failures
                and all(code in TRANSIENT for code in failures)
            )

            def save(session, cp, result=result, retry=retry, batch=batch):
                save_assessment(session, result, analysis_id=self.claim.analysis_id)
                cp["model_digest"] = self.pinned_provider.digest
                if retry:
                    cp["last_failed_assessment_run_id"] = str(result.run_id)
                else:
                    cp.setdefault("assessment_runs", {})[batch] = str(result.run_id)
                    cp.setdefault("coverage", {})["requirements_processed"] = sum(
                        len(value["requirements"])
                        for key, value in cp.get("retrievals", {}).items()
                        if key in cp["assessment_runs"]
                    )

            self.write("verifying_claims", save)
            if retry:
                raise StageFailed(failures[0], retryable=True)
            if "llm_model_changed" in failures or "llm_identity_missing" in failures:
                raise StageFailed("llm_model_changed")

    def complete(self):
        if self.cancelled and self.cancelled.is_set():
            raise LeaseLost
        with owned_job(self.factory, self.claim) as (session, job, now):
            snapshot = get_manifest(session, UUID(self.checkpoint["snapshot_id"]))
            index = get_index_manifest(session, UUID(self.checkpoint["index_id"]))
            extraction = get_extraction(session, UUID(self.checkpoint["extraction_id"]))
            runs = [
                get_assessment(session, UUID(value))
                for _, value in sorted(
                    self.checkpoint.get("assessment_runs", {}).items(),
                    key=lambda item: int(item[0]),
                )
            ]
            expected_ids = [r.requirement_id for r in extraction.requirements]
            items = [item for run in runs for item in run.assessments]
            for position, run in enumerate(runs):
                self.validate_retrieval(
                    run.retrieval, extraction.requirements[position * 3 : position * 3 + 3]
                )
            if [item.requirement_id for item in items] != expected_ids:
                raise StageFailed("analysis_incomplete")
            if items and all(item.status == "failed" for item in items):
                finish_with_report(
                    session,
                    job,
                    now,
                    "failed",
                    {
                        "code": "assessment_failed",
                        "message": "All requirement assessments failed.",
                        "retryable": False,
                    },
                )
                return
            limited = (
                not items
                or not extraction.coverage.coverage_complete
                or any(m.status != "completed" for m in (snapshot, index, extraction, *runs))
                # Every assessment carries the same scope disclaimer. It remains in the
                # artifact, but does not by itself mean processing was incomplete.
                or any(
                    item.warnings or any(c.limitations for c in item.conditions) for item in items
                )
            )
            finish_with_report(
                session, job, now, "completed_with_limitations" if limited else "completed"
            )
