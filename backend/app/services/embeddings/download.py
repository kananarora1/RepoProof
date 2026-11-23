"""Explicit model setup: python -m app.services.embeddings.download."""

import os
import tempfile
from pathlib import Path

import httpx

from app.core.config import Settings
from app.services.embeddings.provider import file_digest
from app.services.embeddings.spec import MODEL_ASSETS, MODEL_SPEC


def download_model(destination: Path) -> None:
    root = destination / MODEL_SPEC.revision
    with httpx.Client(follow_redirects=True, max_redirects=5, timeout=30, trust_env=False) as http:
        for asset in MODEL_ASSETS:
            path = root / asset.filename
            path.parent.mkdir(parents=True, exist_ok=True)
            if (
                path.is_file()
                and path.stat().st_size == asset.size
                and file_digest(path) == asset.sha256
            ):
                continue
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                    temporary = Path(stream.name)
                    url = (
                        f"https://huggingface.co/{MODEL_SPEC.model_name}/resolve/"
                        f"{MODEL_SPEC.revision}/{asset.filename}"
                    )
                    with http.stream(
                        "GET", url, headers={"Accept-Encoding": "identity"}
                    ) as response:
                        response.raise_for_status()
                        size = 0
                        for chunk in response.iter_bytes():
                            size += len(chunk)
                            if size > asset.size:
                                raise ValueError("Model size mismatch")
                            stream.write(chunk)
                if size != asset.size or file_digest(temporary) != asset.sha256:
                    raise ValueError("Model integrity check failed")
                os.replace(temporary, path)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        download_model(Settings().embedding_model_dir)
    except Exception:
        raise SystemExit(
            "Model setup failed. Check network access and retry the setup command."
        ) from None
    print(f"Verified embedding assets: {MODEL_SPEC.model_name}@{MODEL_SPEC.revision}")
