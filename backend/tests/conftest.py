import hashlib

import httpx
import pytest

from app.core.config import Settings
from app.services.github.client import GitHubClient


@pytest.fixture
def repository_client():
    """Serve real Git object hashes through HTTPX's in-memory transport."""

    def make(files, *, settings=None, entries=None, truncated=False, blob_status=None):
        settings = settings or Settings(_env_file=None)
        blobs = {}
        tree = []
        for path, body in files.items():
            sha = hashlib.sha1(f"blob {len(body)}\0".encode() + body).hexdigest()
            blobs[sha] = body
            tree.append(
                {"path": path, "sha": sha, "type": "blob", "mode": "100644", "size": len(body)}
            )
        tree.extend(entries or [])
        requests = []

        def handler(request):
            requests.append(request)
            path = request.url.path
            if path == "/repos/o/r":
                return httpx.Response(
                    200,
                    json={
                        "id": 100,
                        "name": "r",
                        "owner": {"login": "o"},
                        "private": False,
                        "default_branch": "main",
                    },
                )
            if "/commits/" in path:
                return httpx.Response(
                    200, json={"sha": "a" * 40, "commit": {"tree": {"sha": "b" * 40}}}
                )
            if "/trees/" in path:
                return httpx.Response(
                    200, json={"sha": "b" * 40, "tree": tree, "truncated": truncated}
                )
            if blob_status:
                return httpx.Response(blob_status)
            return httpx.Response(200, content=blobs[path.rsplit("/", 1)[1]])

        github = GitHubClient(
            settings, httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda _: None
        )
        return github, requests

    return make
