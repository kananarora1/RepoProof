import hashlib
import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import IngestionError
from app.db.models import Repository, RepositoryFile, RepositorySnapshot
from app.schemas.ingestion import Coverage, FileManifest, SnapshotManifest
from app.services.ingestion.service import IngestionResult


def save_snapshot(session: Session, result: IngestionResult) -> UUID:
    resolved = result.repository
    repository = session.scalar(
        select(Repository).where(Repository.github_id == resolved.github_id)
    )
    if repository is None:
        try:
            # A savepoint handles two concurrent ingestions discovering the same repository.
            with session.begin_nested():
                repository = Repository(
                    github_id=resolved.github_id,
                    owner=resolved.ref.owner,
                    name=resolved.ref.name,
                    canonical_url=resolved.ref.canonical_url,
                )
                session.add(repository)
                session.flush()
        except IntegrityError:
            repository = session.scalar(
                select(Repository).where(Repository.github_id == resolved.github_id)
            )
    if repository is None or repository.canonical_url != resolved.ref.canonical_url:
        raise IngestionError(
            "repository_identity_changed", "Stored repository identity conflicts with GitHub.", 409
        )
    policy_hash = hashlib.sha256(
        json.dumps(result.policy, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    snapshot = RepositorySnapshot(
        repository_id=repository.id,
        commit_sha=resolved.commit_sha,
        status=result.status.value,
        policy_hash=policy_hash,
        ingestion_config=result.policy,
        coverage_metadata=result.coverage.model_dump(mode="json"),
    )
    session.add(snapshot)
    session.flush()
    for file in result.files:
        session.add(
            RepositoryFile(
                snapshot_id=snapshot.id,
                path_hash=hashlib.sha256(file.path.encode("utf-8")).hexdigest(),
                **file.model_dump(),
                content_text=result.contents.get(file.path),
            )
        )
    session.flush()
    return snapshot.id


def get_manifest(session: Session, snapshot_id: UUID) -> SnapshotManifest:
    snapshot = session.get(RepositorySnapshot, snapshot_id)
    if snapshot is None:
        raise IngestionError("snapshot_not_found", "Repository snapshot not found.", 404)
    repository = session.get(Repository, snapshot.repository_id)
    files = session.scalars(
        select(RepositoryFile)
        .where(RepositoryFile.snapshot_id == snapshot_id)
        .order_by(RepositoryFile.path)
    ).all()
    return SnapshotManifest(
        snapshot_id=snapshot.id,
        repository_url=repository.canonical_url,
        commit_sha=snapshot.commit_sha,
        status=snapshot.status,
        created_at=snapshot.created_at,
        coverage=Coverage.model_validate(snapshot.coverage_metadata),
        files=[FileManifest.model_validate(file, from_attributes=True) for file in files],
    )
