import hashlib
import math
import re
from dataclasses import asdict, dataclass
from urllib.parse import quote
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, load_only

from app.core.errors import IngestionError
from app.db.indexes import get_index
from app.db.models import CodeChunk, IndexFile, Repository, RepositoryFile, RepositorySnapshot
from app.schemas.indexing import IndexCoverage, SearchHit, SearchRequest, SearchResponse
from app.services.embeddings.provider import Embedder, EmbeddingError, validate_vectors
from app.services.indexing.lexical import lexical_query
from app.services.indexing.service import runtime_versions
from app.services.ingestion.content import is_safe_path, source_lines


@dataclass
class FusedRank:
    chunk_id: UUID
    score: float = 0.0
    lexical_rank: int | None = None
    semantic_rank: int | None = None


def fuse_ranks(lexical: list[UUID], semantic: list[UUID]) -> list[FusedRank]:
    ranks: dict[UUID, FusedRank] = {}
    for channel, ids in (("lexical_rank", lexical), ("semantic_rank", semantic)):
        for rank, chunk_id in enumerate(dict.fromkeys(ids), start=1):
            item = ranks.setdefault(chunk_id, FusedRank(chunk_id))
            item.score += 1.0 / (60 + rank)
            setattr(item, channel, rank)
    return list(ranks.values())


def select_diverse(
    ranked: list[FusedRank],
    paths: dict[UUID, str],
    limit: int,
) -> list[FusedRank]:
    """Give other files a place before filling extra slots from a dominant file."""
    selected, deferred = [], []
    counts: dict[str, int] = {}
    for item in ranked:
        path = paths[item.chunk_id]
        if counts.get(path, 0) < 2:
            selected.append(item)
            counts[path] = counts.get(path, 0) + 1
        else:
            deferred.append(item)
        if len(selected) == limit:
            break
    selected.extend(deferred[: limit - len(selected)])
    positions = {item.chunk_id: i for i, item in enumerate(ranked)}
    return sorted(selected, key=lambda item: positions[item.chunk_id])


def encode_query(configuration: dict, query: str, embedder: Embedder) -> list[float]:
    if (
        configuration["embedding"] != asdict(embedder.spec)
        or configuration["runtime"] != runtime_versions()
    ):
        raise IngestionError(
            "embedding_version_mismatch", "Reindex with the configured embedding version.", 409
        )
    try:
        vectors = embedder.encode([query])
        validate_vectors(vectors, 1, embedder.spec)
        return vectors[0]
    except EmbeddingError as error:
        if error.code == "embedding_token_budget":
            raise IngestionError(
                "query_token_budget", "Shorten the query to fit the model token budget.", 422
            ) from None
        raise IngestionError(
            error.code, "Local embedding service is unavailable; check model setup and retry.", 503
        ) from None


def search_index(
    session: Session,
    index_id: UUID,
    request: SearchRequest,
    vector: list[float] | None,
) -> SearchResponse:
    index = get_index(session, index_id)
    if index.status == "failed":
        raise IngestionError("index_not_searchable", "A failed index cannot be searched.", 409)
    snapshot = session.get(RepositorySnapshot, index.source_snapshot_id)
    repository = session.get(Repository, snapshot.repository_id)
    coverage = IndexCoverage.model_validate(index.coverage_metadata)
    response = SearchResponse(
        index_id=index_id,
        source_snapshot_id=index.source_snapshot_id,
        commit_sha=snapshot.commit_sha,
        coverage=coverage,
        hits=[],
    )
    if not coverage.chunk_count:
        return response
    if vector is None:
        raise IngestionError("embedding_failed", "Query embedding is missing.", 503)
    # Keep enough candidates to diversify even when the requested result count is small.
    pool_size = 100
    distance = CodeChunk.embedding.cosine_distance(vector)
    base = (
        select(CodeChunk, RepositoryFile.id, RepositoryFile.path, distance)
        .options(
            load_only(
                CodeChunk.id,
                CodeChunk.start_line,
                CodeChunk.end_line,
                CodeChunk.content,
                CodeChunk.content_hash,
            )
        )
        .join(IndexFile, IndexFile.id == CodeChunk.index_file_id)
        .join(RepositoryFile, RepositoryFile.id == IndexFile.file_id)
        .where(IndexFile.index_id == index_id, IndexFile.status == "indexed")
    )
    expression = lexical_query(request.query)
    lexical = []
    if expression:
        query = func.websearch_to_tsquery("simple", expression)
        rank = func.ts_rank_cd(CodeChunk.lexical_vector, query)
        lexical = session.execute(
            base.where(CodeChunk.lexical_vector.bool_op("@@")(query))
            .order_by(rank.desc(), RepositoryFile.path, CodeChunk.start_line)
            .limit(pool_size)
        ).all()
    semantic = session.execute(
        base.order_by(
            distance,
            RepositoryFile.path,
            CodeChunk.start_line,
        ).limit(pool_size)
    ).all()
    rows = {chunk.id: (chunk, file_id, path, d) for chunk, file_id, path, d in lexical + semantic}
    fused = fuse_ranks([row[0].id for row in lexical], [row[0].id for row in semantic])
    fused.sort(
        key=lambda item: (
            -item.score,
            rows[item.chunk_id][2],
            rows[item.chunk_id][0].start_line,
        )
    )
    selected = select_diverse(fused, {key: row[2] for key, row in rows.items()}, request.limit)
    for item in selected:
        chunk, file_id, _, cosine_distance = rows[item.chunk_id]
        integrity_error = IngestionError(
            "source_integrity", "Stored source citation failed validation.", 409
        )
        if cosine_distance is None or not math.isfinite(cosine_distance):
            raise integrity_error
        file = session.get(RepositoryFile, file_id)
        if file is None:
            raise integrity_error
        data = file.content_text.encode() if file.content_text is not None else None
        if (
            file.snapshot_id != index.source_snapshot_id
            or file.status != "accepted"
            or data is None
            or not is_safe_path(file.path)
            or not re.fullmatch(r"[0-9a-f]{40}", snapshot.commit_sha)
            or len(data) != file.size_bytes
            or hashlib.sha256(data).hexdigest() != file.content_hash
            or hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != file.blob_sha
        ):
            raise integrity_error
        try:
            expected = source_lines(file.content_text, chunk.start_line, chunk.end_line)
        except ValueError:
            raise integrity_error from None
        if (
            expected != chunk.content
            or hashlib.sha256(chunk.content.encode()).hexdigest() != chunk.content_hash
        ):
            raise integrity_error
        fragment = f"L{chunk.start_line}-L{chunk.end_line}"
        source_url = (
            f"{repository.canonical_url}/blob/{snapshot.commit_sha}/"
            f"{quote(file.path, safe='/')}#{fragment}"
        )
        response.hits.append(
            SearchHit(
                chunk_id=chunk.id,
                path=file.path,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                content=chunk.content,
                content_hash=chunk.content_hash,
                commit_sha=snapshot.commit_sha,
                source_url=source_url,
                fusion_score=item.score,
                lexical_rank=item.lexical_rank,
                semantic_rank=item.semantic_rank,
                semantic_similarity=max(-1.0, min(1.0, 1.0 - cosine_distance)),
            )
        )
    return response
