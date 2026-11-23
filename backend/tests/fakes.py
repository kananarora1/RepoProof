import hashlib
from dataclasses import replace
from uuid import uuid4

from app.schemas.ingestion import Coverage
from app.services.embeddings.provider import EmbeddingError
from app.services.embeddings.spec import MODEL_SPEC
from app.services.indexing.service import IndexSource, SourceFile


class FakeEmbedder:
    """Deterministic vectors test plumbing; real-model tests verify semantic behavior."""

    spec = replace(MODEL_SPEC, model_name="tests/deterministic", revision="f" * 40)

    def __init__(self, error=None):
        self.batches = []
        self.error = error

    def count_tokens(self, text):
        return len(text.split()) + 2

    def encode(self, texts):
        self.batches.append(texts)
        if self.error:
            raise EmbeddingError(self.error)
        result = []
        for text in texts:
            axis = 0 if any(w in text.lower() for w in ("http", "route", "controller")) else 1
            vector = [0.0] * 384
            vector[axis] = 1.0
            result.append(vector)
        return result


def make_source(files):
    source_files = []
    for path, content in files.items():
        data = content.encode()
        blob_sha = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
        source_files.append(
            SourceFile(
                uuid4(),
                path,
                "accepted",
                None,
                blob_sha,
                len(content.encode()),
                hashlib.sha256(content.encode()).hexdigest(),
                content.count("\n") + int(bool(content) and not content.endswith("\n")),
                content,
            )
        )
    return IndexSource(
        uuid4(),
        uuid4(),
        "https://github.com/o/r",
        "a" * 40,
        "completed",
        "b" * 64,
        Coverage(tree_complete=True, accepted_files=len(files)),
        source_files,
    )
