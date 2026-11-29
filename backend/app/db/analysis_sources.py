"""Commit-pinned cache ownership and last-reference cleanup."""

import hashlib
import json

from sqlalchemy import select, text

from app.core.errors import IngestionError
from app.db.indexes import load_source
from app.db.models import (
    AnalysisSourceRef,
    EvidenceAssessmentRun,
    Repository,
    RepositoryIndex,
    RepositorySnapshot,
)
from app.db.snapshots import save_snapshot
from app.services.indexing.service import source_fingerprint
from app.services.ingestion.content import line_count


def cache_guard(session):
    # Job row is always locked first. This serializes retain/release across different jobs.
    session.execute(text("SET LOCAL lock_timeout = '2s'"))
    session.execute(text("SELECT pg_advisory_xact_lock(72184503)"))


def cache_key(resolved, policy):
    value = {
        "repository": resolved.github_id,
        "url": resolved.ref.canonical_url,
        "commit": resolved.commit_sha,
        "policy": policy,
    }
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def fingerprint(source):
    value = {
        "source": source_fingerprint(source),
        "coverage": source.coverage.model_dump(mode="json"),
    }
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def find_cached_snapshot(session, resolved, policy):
    row = session.scalar(
        select(RepositorySnapshot).where(
            RepositorySnapshot.cache_key == cache_key(resolved, policy)
        )
    )
    if row is None:
        return None
    source = load_source(session, row.id)
    if (
        source.repository_url != resolved.ref.canonical_url
        or source.commit_sha != resolved.commit_sha
        or fingerprint(source) != row.cache_fingerprint
    ):
        raise IngestionError("cached_source_integrity", "Cached source failed verification.", 409)
    for file in source.files:
        if file.status != "accepted":
            continue
        data = file.content.encode() if file.content is not None else None
        if (
            data is None
            or len(data) != file.size_bytes
            or hashlib.sha256(data).hexdigest() != file.content_hash
            or hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != file.blob_sha
            or line_count(file.content) != file.line_count
        ):
            raise IngestionError(
                "cached_source_integrity", "Cached source failed verification.", 409
            )
    return row.id


def save_managed_snapshot(session, result):
    existing = find_cached_snapshot(session, result.repository, result.policy)
    if existing:
        return existing
    snapshot_id = save_snapshot(session, result)
    row = session.get(RepositorySnapshot, snapshot_id)
    row.analysis_managed = True
    coverage = result.coverage
    if (
        result.status != "failed"
        and coverage.tree_complete
        and not coverage.entries_not_recorded
        and not coverage.failed_files
        and not coverage.unprocessed_files
        and not coverage.warnings
    ):
        row.cache_key = cache_key(result.repository, result.policy)
        row.cache_fingerprint = fingerprint(load_source(session, snapshot_id))
    session.flush()
    return snapshot_id


def retain_source(session, analysis_id, snapshot_id, *, index_id=None):
    ref = session.get(AnalysisSourceRef, analysis_id)
    if ref is None:
        ref = AnalysisSourceRef(analysis_id=analysis_id, snapshot_id=snapshot_id)
        session.add(ref)
    if ref.snapshot_id != snapshot_id:
        raise IngestionError("analysis_source_mismatch", "Analysis source reference changed.", 409)
    if index_id is not None:
        ref.index_id = index_id
    session.flush()


def release_unused_sources(session, snapshot_ids, index_ids):
    # Lock candidates before checking references, including standalone artifact owners.
    for index_id in sorted(index_ids, key=str):
        row = session.scalar(
            select(RepositoryIndex).where(RepositoryIndex.id == index_id).with_for_update()
        )
        if row is None or not row.analysis_managed:
            continue
        snapshot_ids.add(row.source_snapshot_id)
        used = session.scalar(
            select(AnalysisSourceRef.analysis_id)
            .where(AnalysisSourceRef.index_id == index_id)
            .limit(1)
        )
        standalone = session.scalar(
            select(EvidenceAssessmentRun.id)
            .where(
                EvidenceAssessmentRun.index_id == index_id,
                EvidenceAssessmentRun.analysis_id.is_(None),
            )
            .limit(1)
        )
        if used is None and standalone is None:
            session.delete(row)
            session.flush()
    repository_ids = set()
    for snapshot_id in sorted(snapshot_ids, key=str):
        row = session.scalar(
            select(RepositorySnapshot).where(RepositorySnapshot.id == snapshot_id).with_for_update()
        )
        if row is None or not row.analysis_managed:
            continue
        used = session.scalar(
            select(AnalysisSourceRef.analysis_id)
            .where(AnalysisSourceRef.snapshot_id == snapshot_id)
            .limit(1)
        )
        index = session.scalar(
            select(RepositoryIndex.id)
            .where(RepositoryIndex.source_snapshot_id == snapshot_id)
            .limit(1)
        )
        if used is None and index is None:
            repository_ids.add(row.repository_id)
            session.delete(row)
            session.flush()
    for repository_id in sorted(repository_ids, key=str):
        repository = session.scalar(
            select(Repository).where(Repository.id == repository_id).with_for_update()
        )
        if (
            repository
            and session.scalar(
                select(RepositorySnapshot.id)
                .where(RepositorySnapshot.repository_id == repository_id)
                .limit(1)
            )
            is None
        ):
            session.delete(repository)
