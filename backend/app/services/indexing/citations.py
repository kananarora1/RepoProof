import hashlib
import re
from urllib.parse import quote
from uuid import UUID

from app.core.errors import IngestionError
from app.db.models import CodeChunk, RepositoryFile
from app.services.ingestion.content import is_safe_path, source_lines


def source_url(repository_url: str, commit: str, path: str, start: int, end: int) -> str:
    return f"{repository_url}/blob/{commit}/{quote(path, safe='/')}#L{start}-L{end}"


def verify_chunk(file: RepositoryFile | None, chunk: CodeChunk, snapshot_id: UUID, commit: str):
    error = IngestionError("source_integrity", "Stored source citation failed validation.", 409)
    if file is None:
        raise error
    data = file.content_text.encode() if file.content_text is not None else None
    if (
        file.snapshot_id != snapshot_id
        or file.status != "accepted"
        or data is None
        or not is_safe_path(file.path)
        or not re.fullmatch(r"[0-9a-f]{40}", commit)
        or len(data) != file.size_bytes
        or hashlib.sha256(data).hexdigest() != file.content_hash
        or hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != file.blob_sha
    ):
        raise error
    try:
        expected = source_lines(file.content_text, chunk.start_line, chunk.end_line)
    except ValueError:
        raise error from None
    if (
        expected != chunk.content
        or hashlib.sha256(chunk.content.encode()).hexdigest() != chunk.content_hash
    ):
        raise error
