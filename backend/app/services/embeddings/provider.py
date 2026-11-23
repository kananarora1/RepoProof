import hashlib
import math
from pathlib import Path
from threading import Lock
from typing import Protocol

import numpy as np

from app.services.embeddings.spec import MODEL_ASSETS, MODEL_SPEC, EmbeddingSpec


class EmbeddingError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Embedder(Protocol):
    spec: EmbeddingSpec

    def count_tokens(self, text: str) -> int: ...

    def encode(self, texts: list[str]) -> list[list[float]]: ...


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def validate_vectors(vectors: list[list[float]], count: int, spec: EmbeddingSpec) -> None:
    try:
        if len(vectors) != count:
            raise EmbeddingError("invalid_embedding")
        for vector in vectors:
            if len(vector) != spec.dimensions or any(
                isinstance(v, bool) or not math.isfinite(v) for v in vector
            ):
                raise EmbeddingError("invalid_embedding")
            norm = math.sqrt(sum(float(v) ** 2 for v in vector))
            if abs(norm - 1.0) > 0.001:
                raise EmbeddingError("invalid_embedding")
    except (TypeError, ValueError, OverflowError):
        raise EmbeddingError("invalid_embedding") from None


def mean_pool_normalize(hidden: np.ndarray, attention_mask: np.ndarray) -> np.ndarray:
    if hidden.ndim != 3 or attention_mask.shape != hidden.shape[:2]:
        raise EmbeddingError("invalid_embedding")
    mask = attention_mask.astype(np.float32)[..., None]
    counts = mask.sum(axis=1)
    if not np.isfinite(hidden).all() or (counts <= 0).any():
        raise EmbeddingError("invalid_embedding")
    pooled = (hidden * mask).sum(axis=1) / counts
    norms = np.linalg.norm(pooled, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or (norms <= 1e-12).any():
        raise EmbeddingError("invalid_embedding")
    return pooled / norms


class MiniLMEmbedder:
    """CPU-only inference using verified local assets; never download inside a request."""

    spec = MODEL_SPEC

    def __init__(self, model_dir: Path, threads: int = 2, batch_size: int = 16):
        self.model_dir = model_dir / self.spec.revision
        self.threads = threads
        self.batch_size = batch_size
        self._load_lock = Lock()
        self._inference_lock = Lock()
        self._tokenizer = None
        self._session = None

    def _load(self) -> None:
        with self._load_lock:
            if self._session is not None:
                return
            try:
                import onnxruntime as ort
                from tokenizers import Tokenizer

                for asset in MODEL_ASSETS:
                    path = self.model_dir / asset.filename
                    if path.stat().st_size != asset.size or file_digest(path) != asset.sha256:
                        raise ValueError("Model integrity check failed")
                tokenizer = Tokenizer.from_file(str(self.model_dir / "tokenizer.json"))
                tokenizer.no_truncation()
                tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
                options = ort.SessionOptions()
                options.intra_op_num_threads = self.threads
                options.inter_op_num_threads = 1
                session = ort.InferenceSession(
                    str(self.model_dir / "onnx/model.onnx"),
                    sess_options=options,
                    providers=["CPUExecutionProvider"],
                )
                self._tokenizer, self._session = tokenizer, session
            except Exception:
                raise EmbeddingError("embedding_model_unavailable") from None

    def count_tokens(self, text: str) -> int:
        self._load()
        try:
            return sum(self._tokenizer.encode(text).attention_mask)
        except Exception:
            raise EmbeddingError("embedding_failed") from None

    def encode(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if len(texts) > self.batch_size:
            raise EmbeddingError("embedding_batch_budget")
        self._load()
        if not self._inference_lock.acquire(timeout=5):
            raise EmbeddingError("embedding_busy")
        try:
            encoded = self._tokenizer.encode_batch(texts)
            if any(sum(item.attention_mask) > self.spec.max_tokens for item in encoded):
                raise EmbeddingError("embedding_token_budget")
            fields = {
                "input_ids": np.asarray([item.ids for item in encoded], dtype=np.int64),
                "attention_mask": np.asarray(
                    [item.attention_mask for item in encoded], dtype=np.int64
                ),
                "token_type_ids": np.asarray([item.type_ids for item in encoded], dtype=np.int64),
            }
            inputs = {item.name: fields[item.name] for item in self._session.get_inputs()}
            hidden = self._session.run(None, inputs)[0]
            vectors = mean_pool_normalize(hidden, fields["attention_mask"]).tolist()
            validate_vectors(vectors, len(texts), self.spec)
            return vectors
        except EmbeddingError:
            raise
        except Exception:
            raise EmbeddingError("embedding_failed") from None
        finally:
            self._inference_lock.release()
