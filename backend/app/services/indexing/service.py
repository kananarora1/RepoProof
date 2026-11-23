import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from importlib.metadata import version
from uuid import UUID

from app.core.config import Settings
from app.schemas.indexing import IndexCoverage
from app.schemas.ingestion import Coverage, SnapshotStatus
from app.services.embeddings.provider import Embedder, EmbeddingError, validate_vectors
from app.services.indexing.chunking import ChunkingConfig, ChunkingError, TextChunk, iter_chunks
from app.services.ingestion.content import line_count


@dataclass(frozen=True)
class SourceFile:
    id: UUID
    path: str
    status: str
    reason: str | None
    blob_sha: str
    size_bytes: int | None
    content_hash: str | None
    line_count: int | None
    content: str | None


@dataclass(frozen=True)
class IndexSource:
    snapshot_id: UUID
    repository_id: UUID
    repository_url: str
    commit_sha: str
    status: str
    policy_hash: str
    coverage: Coverage
    files: list[SourceFile]


@dataclass
class BuiltFile:
    source: SourceFile
    status: str = "pending"
    reason: str | None = None
    chunks: list[TextChunk] = field(default_factory=list)
    vectors: list[list[float]] = field(default_factory=list)

    def omit(self, status: str, reason: str) -> None:
        self.status, self.reason = status, reason
        self.chunks.clear()
        self.vectors.clear()


@dataclass
class IndexResult:
    source: IndexSource
    configuration: dict
    source_fingerprint: str
    config_hash: str
    reuse_key: str | None
    status: SnapshotStatus
    coverage: IndexCoverage
    files: list[BuiltFile]


def digest_json(value: dict) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def runtime_versions() -> dict[str, str]:
    return {name: version(name) for name in ("onnxruntime", "tokenizers", "numpy")}


def index_configuration(settings: Settings, embedder: Embedder) -> dict:
    chunking = ChunkingConfig(
        max_lines=settings.chunk_max_lines,
        overlap_lines=settings.chunk_overlap_lines,
        max_chars=settings.chunk_max_chars,
        max_tokens=min(settings.chunk_max_tokens, embedder.spec.max_tokens),
    )
    return {
        "version": "line-index-v1",
        "chunking": chunking.model_dump(),
        "embedding": asdict(embedder.spec),
        "runtime": runtime_versions(),
        "batch_size": settings.embedding_batch_size,
        "max_chunks": settings.max_index_chunks,
        "max_seconds": settings.max_index_seconds,
        "lexical": "simple-identifiers-v1",
    }


def source_fingerprint(source: IndexSource) -> str:
    files = []
    for file in sorted(source.files, key=lambda f: f.path):
        item = asdict(file)
        item.pop("id")
        content = item.pop("content")
        item["actual_content_hash"] = (
            hashlib.sha256(content.encode()).hexdigest() if content is not None else None
        )
        files.append(item)
    return digest_json(
        {
            "repository_id": str(source.repository_id),
            "commit": source.commit_sha,
            "ingestion_policy": source.policy_hash,
            "status": source.status,
            "tree_complete": source.coverage.tree_complete,
            "entries_not_recorded": source.coverage.entries_not_recorded,
            "warnings": sorted(source.coverage.warnings),
            "files": files,
        }
    )


def reuse_key(source: IndexSource, configuration: dict) -> str:
    return digest_json(
        {"source": source_fingerprint(source), "configuration": digest_json(configuration)}
    )


def build_index(
    source: IndexSource,
    configuration: dict,
    embedder: Embedder,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> IndexResult:
    """Build in memory, outside a DB transaction. Only whole successful files survive."""
    deadline = clock() + configuration["max_seconds"]
    chunking = ChunkingConfig.model_validate(configuration["chunking"])
    files = [
        BuiltFile(file)
        for file in sorted(source.files, key=lambda f: f.path)
        if file.status == "accepted"
    ]
    planned = 0
    stopped = None
    for file in files:
        if stopped or clock() >= deadline:
            file.omit("unprocessed", stopped or "index_time_budget")
            continue
        content = file.source.content
        data = content.encode() if content is not None else None
        if (
            data is None
            or len(data) != file.source.size_bytes
            or hashlib.sha256(data).hexdigest() != file.source.content_hash
            or hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
            != file.source.blob_sha
            or line_count(content) != file.source.line_count
        ):
            file.omit("failed", "source_integrity")
            continue
        if not content:
            file.status = "empty"
            continue
        try:
            for chunk in iter_chunks(content, chunking, embedder.count_tokens):
                if clock() >= deadline:
                    stopped = "index_time_budget"
                    file.omit("unprocessed", stopped)
                    break
                if planned + len(file.chunks) >= configuration["max_chunks"]:
                    file.omit("unprocessed", "chunk_budget")
                    break
                file.chunks.append(chunk)
            if file.status == "pending":
                planned += len(file.chunks)
        except ChunkingError:
            file.omit("failed", "line_budget")
        except EmbeddingError as error:
            stopped = error.code
            file.omit("failed", error.code)

    pending = [(file, chunk) for file in files if file.status == "pending" for chunk in file.chunks]
    batch_size = configuration["batch_size"]
    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        if stopped or clock() >= deadline:
            stopped = stopped or "index_time_budget"
            break
        try:
            vectors = embedder.encode([chunk.content for _, chunk in batch])
            validate_vectors(vectors, len(batch), embedder.spec)
            if clock() >= deadline:
                raise EmbeddingError("index_time_budget")
            for (file, _), vector in zip(batch, vectors, strict=True):
                file.vectors.append(vector)
        except EmbeddingError as error:
            stopped = error.code
            for file, _ in batch:
                file.omit("failed", error.code)
            break
    for file in files:
        if file.status == "pending":
            if len(file.vectors) == len(file.chunks):
                file.status = "indexed"
            else:
                file.omit("unprocessed", stopped or "embedding_failed")

    coverage = IndexCoverage(
        source=source.coverage,
        accepted_source_files=len(files),
        indexed_files=sum(f.status == "indexed" for f in files),
        empty_files=sum(f.status == "empty" for f in files),
        failed_files=sum(f.status == "failed" for f in files),
        unprocessed_files=sum(f.status == "unprocessed" for f in files),
        chunk_count=sum(len(f.chunks) for f in files),
        warnings=sorted({f.reason for f in files if f.reason}),
    )
    reusable = not coverage.failed_files and not coverage.unprocessed_files
    status = SnapshotStatus.COMPLETED
    if (coverage.failed_files or coverage.unprocessed_files) and not (
        coverage.indexed_files or coverage.empty_files
    ):
        status = SnapshotStatus.FAILED
    elif not reusable or source.status != "completed":
        status = SnapshotStatus.LIMITED
    return IndexResult(
        source,
        configuration,
        source_fingerprint(source),
        digest_json(configuration),
        reuse_key(source, configuration) if reusable else None,
        status,
        coverage,
        files,
    )
