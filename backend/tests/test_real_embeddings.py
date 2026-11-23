import os

import numpy as np
import pytest

from app.core.config import Settings
from app.services.embeddings.provider import EmbeddingError, MiniLMEmbedder

pytestmark = [
    pytest.mark.real_embeddings,
    pytest.mark.skipif(
        os.getenv("RUN_REAL_EMBEDDINGS") != "1", reason="Real-model opt-in required"
    ),
]


def test_real_model_paraphrases_padding_and_token_limits():
    provider = MiniLMEmbedder(Settings().embedding_model_dir)
    query = provider.encode(["A feline is resting on the sofa."])[0]
    candidates = provider.encode(
        [
            "A cat sleeps on a couch.",
            "A database migration creates a new table and an index.",
        ]
    )
    assert np.dot(query, candidates[0]) > np.dot(query, candidates[1]) + 0.1
    standalone = provider.encode(["A cat sleeps on a couch."])[0]
    np.testing.assert_allclose(candidates[0], standalone, atol=1e-5)
    assert provider.count_tokens("word " * 255) > provider.spec.max_tokens
    with pytest.raises(EmbeddingError, match="embedding_token_budget"):
        provider.encode(["word " * 255])
