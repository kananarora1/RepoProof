from dataclasses import dataclass


@dataclass(frozen=True)
class EmbeddingSpec:
    model_name: str = "sentence-transformers/all-MiniLM-L6-v2"
    revision: str = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
    dimensions: int = 384
    max_tokens: int = 256
    implementation: str = "onnx-mean-pooling-normalized-v1"


@dataclass(frozen=True)
class ModelAsset:
    filename: str
    size: int
    sha256: str


MODEL_SPEC = EmbeddingSpec()
# Verified against the official files at the immutable revision above.
MODEL_ASSETS = (
    ModelAsset(
        "tokenizer.json", 466247, "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037"
    ),
    ModelAsset(
        "onnx/model.onnx",
        90405214,
        "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452",
    ),
)
