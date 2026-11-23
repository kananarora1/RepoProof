from dataclasses import replace

import numpy as np
import pytest

from app.services.embeddings.provider import (
    EmbeddingError,
    MiniLMEmbedder,
    mean_pool_normalize,
    validate_vectors,
)
from app.services.embeddings.spec import MODEL_SPEC


def test_mean_pooling_ignores_padding_and_normalizes():
    hidden = np.asarray([[[3.0, 0.0], [0.0, 4.0], [999.0, 999.0]]], dtype=np.float32)
    result = mean_pool_normalize(hidden, np.asarray([[1, 1, 0]]))
    np.testing.assert_allclose(result, [[0.6, 0.8]], atol=1e-6)


@pytest.mark.parametrize(
    "vectors",
    [
        [],
        [[0.0, 0.0]],
        [[float("nan"), 1.0]],
        [[1.0]],
        [[2.0, 0.0]],
        None,
        [["bad", 1.0]],
        [[True, 0.0]],
    ],
)
def test_invalid_vectors_are_rejected(vectors):
    with pytest.raises(EmbeddingError, match="invalid_embedding"):
        validate_vectors(vectors, 1, replace(MODEL_SPEC, dimensions=2))


def test_valid_vectors_and_empty_batches():
    validate_vectors([[0.0, 1.0]], 1, replace(MODEL_SPEC, dimensions=2))
    validate_vectors([], 0, MODEL_SPEC)


def test_missing_model_has_a_safe_error_and_does_not_download(tmp_path):
    provider = MiniLMEmbedder(tmp_path)
    assert provider.encode([]) == []
    with pytest.raises(EmbeddingError, match="embedding_model_unavailable"):
        provider.count_tokens("source must not be sent anywhere")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("mask", [np.asarray([[0, 0]]), np.asarray([[1]])])
def test_pooling_rejects_missing_or_invalid_masks(mask):
    with pytest.raises(EmbeddingError):
        mean_pool_normalize(np.zeros((1, 2, 3)), mask)
