import hashlib
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import IngestionError
from app.db.models import (
    CodeChunk,
    IndexFile,
    Repository,
    RepositoryFile,
    RepositoryIndex,
    RepositorySnapshot,
)
from app.schemas.indexing import IndexCoverage, IndexedFileManifest, IndexManifest
from app.schemas.ingestion import Coverage
from app.services.indexing.lexical import lexical_document
from app.services.indexing.service import IndexResult, IndexSource, SourceFile


def load_source(session: Session, snapshot_id: UUID) -> IndexSource:
    snapshot = session.get(RepositorySnapshot, snapshot_id)
    if snapshot is None:
        raise IngestionError("snapshot_not_found", "Repository snapshot not found.", 404)
    if snapshot.status == "failed":
        raise IngestionError("snapshot_not_indexable", "A failed ingestion cannot be indexed.", 409)
    repository = session.get(Repository, snapshot.repository_id)
    files = session.scalars(
        select(RepositoryFile).where(RepositoryFile.snapshot_id == snapshot_id)
    ).all()
    return IndexSource(
        snapshot.id,
        repository.id,
        repository.canonical_url,
        snapshot.commit_sha,
        snapshot.status,
        snapshot.policy_hash,
        Coverage.model_validate(snapshot.coverage_metadata),
        [
            SourceFile(
                file.id,
                file.path,
                file.status,
                file.reason,
                file.blob_sha,
                file.size_bytes,
                file.content_hash,
                file.line_count,
                file.content_text,
            )
            for file in files
        ],
    )


def find_reusable(session: Session, key: str) -> UUID | None:
    return session.scalar(select(RepositoryIndex.id).where(RepositoryIndex.reuse_key == key))


def save_index(session: Session, result: IndexResult) -> UUID:
    model = result.configuration["embedding"]
    index = RepositoryIndex(
        source_snapshot_id=result.source.snapshot_id,
        source_fingerprint=result.source_fingerprint,
        config_hash=result.config_hash,
        reuse_key=result.reuse_key,
        status=result.status.value,
        embedding_model=model["model_name"],
        embedding_revision=model["revision"],
        embedding_dimensions=model["dimensions"],
        indexing_config=result.configuration,
        coverage_metadata=result.coverage.model_dump(mode="json"),
    )
    session.add(index)
    session.flush()
    for file in result.files:
        record = IndexFile(
            index_id=index.id,
            file_id=file.source.id,
            status=file.status,
            reason=file.reason,
            chunk_count=len(file.chunks),
        )
        session.add(record)
        session.flush()
        for ordinal, (chunk, vector) in enumerate(zip(file.chunks, file.vectors, strict=True)):
            session.add(
                CodeChunk(
                    index_file_id=record.id,
                    ordinal=ordinal,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    content=chunk.content,
                    content_hash=hashlib.sha256(chunk.content.encode()).hexdigest(),
                    token_count=chunk.token_count,
                    embedding=vector,
                    lexical_text=lexical_document(file.source.path, chunk.content),
                )
            )
    session.flush()
    return index.id


def get_index(session: Session, index_id: UUID) -> RepositoryIndex:
    index = session.get(RepositoryIndex, index_id)
    if index is None:
        raise IngestionError("index_not_found", "Repository index not found.", 404)
    return index


def get_index_manifest(
    session: Session,
    index_id: UUID,
    *,
    requested_snapshot_id: UUID | None = None,
    reused: bool = False,
) -> IndexManifest:
    index = get_index(session, index_id)
    snapshot = session.get(RepositorySnapshot, index.source_snapshot_id)
    repository = session.get(Repository, snapshot.repository_id)
    rows = session.execute(
        select(IndexFile, RepositoryFile.path)
        .join(RepositoryFile)
        .where(IndexFile.index_id == index_id)
        .order_by(RepositoryFile.path)
    ).all()
    return IndexManifest(
        index_id=index.id,
        source_snapshot_id=index.source_snapshot_id,
        requested_snapshot_id=requested_snapshot_id,
        repository_url=repository.canonical_url,
        commit_sha=snapshot.commit_sha,
        status=index.status,
        reused=reused,
        created_at=index.created_at,
        configuration=index.indexing_config,
        coverage=IndexCoverage.model_validate(index.coverage_metadata),
        files=[
            IndexedFileManifest(
                path=path, status=file.status, reason=file.reason, chunk_count=file.chunk_count
            )
            for file, path in rows
        ],
    )
