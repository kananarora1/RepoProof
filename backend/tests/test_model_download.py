import hashlib

import httpx
import pytest

from app.services.embeddings import download
from app.services.embeddings.spec import MODEL_SPEC, ModelAsset


@pytest.mark.parametrize("body", [b"bad", b"oversized"])
def test_model_download_rejects_unverified_assets(monkeypatch, tmp_path, body):
    original_client = httpx.Client
    monkeypatch.setattr(
        download, "MODEL_ASSETS", (ModelAsset("model.onnx", 3, hashlib.sha256(b"yes").hexdigest()),)
    )
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **_: original_client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body))
        ),
    )
    with pytest.raises(ValueError):
        download.download_model(tmp_path)
    assert not (tmp_path / MODEL_SPEC.revision / "model.onnx").exists()
    assert not list((tmp_path / MODEL_SPEC.revision).iterdir())


def test_verified_assets_are_cached_and_atomically_written(monkeypatch, tmp_path):
    original_client = httpx.Client
    requests = []

    def handler(request):
        requests.append(request)
        assert MODEL_SPEC.revision in str(request.url)
        return httpx.Response(200, content=b"yes")

    monkeypatch.setattr(
        download, "MODEL_ASSETS", (ModelAsset("model.onnx", 3, hashlib.sha256(b"yes").hexdigest()),)
    )
    monkeypatch.setattr(
        httpx, "Client", lambda **_: original_client(transport=httpx.MockTransport(handler))
    )
    download.download_model(tmp_path)
    download.download_model(tmp_path)
    assert len(requests) == 1
    assert (tmp_path / MODEL_SPEC.revision / "model.onnx").read_bytes() == b"yes"
