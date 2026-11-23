import hashlib
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import Settings
from app.core.errors import IngestionError
from app.services.github.urls import RepositoryRef

SHA = r"^[0-9a-f]{40}$"


class TreeEntry(BaseModel):
    model_config = ConfigDict(strict=True)
    path: str = Field(min_length=1, max_length=4096, pattern=r"^[^\x00]+$")
    mode: str
    type: str
    sha: str = Field(pattern=SHA)
    size: int | None = Field(default=None, ge=0)


class TreeResponse(BaseModel):
    model_config = ConfigDict(strict=True)
    sha: str = Field(pattern=SHA)
    truncated: bool
    tree: list[TreeEntry]


class OwnerResponse(BaseModel):
    login: str


class MetadataResponse(BaseModel):
    model_config = ConfigDict(strict=True)
    id: int = Field(gt=0)
    name: str
    owner: OwnerResponse
    private: bool
    default_branch: str = Field(min_length=1, max_length=255)


class GitTree(BaseModel):
    sha: str = Field(pattern=SHA)


class GitCommit(BaseModel):
    tree: GitTree


class CommitResponse(BaseModel):
    sha: str = Field(pattern=SHA)
    commit: GitCommit


@dataclass(frozen=True)
class ResolvedRepository:
    ref: RepositoryRef
    github_id: int
    commit_sha: str
    tree_sha: str


class GitHubClient:
    """Bounded, read-only requests to a fixed host; never follow provider URLs."""

    def __init__(
        self,
        settings: Settings,
        http: httpx.Client,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.settings = settings
        self.http = http
        self.sleep = sleep
        self.clock = clock
        self.deadline = clock() + settings.max_ingestion_seconds
        self.request_count = 0
        self.transferred_bytes = 0

    def check_budget(self) -> float:
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            raise IngestionError("time_budget", "Repository ingestion time budget reached.", 422)
        if self.request_count >= self.settings.max_api_requests:
            raise IngestionError("request_budget", "GitHub request budget reached.", 422)
        return remaining

    def _request(self, path: str, *, raw: bool = False, limit: int | None = None) -> bytes:
        headers = {
            "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
            "Accept-Encoding": "identity",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "RepoProof/0.1",
        }
        token = self.settings.github_token.get_secret_value()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        limit = min(limit or self.settings.max_response_bytes, self.settings.max_response_bytes)
        for attempt in range(self.settings.github_retries + 1):
            remaining = self.check_budget()
            self.request_count += 1
            try:
                with self.http.stream(
                    "GET",
                    f"https://api.github.com{path}",
                    headers=headers,
                    timeout=min(remaining, self.settings.github_timeout_seconds),
                    follow_redirects=False,
                ) as response:
                    status = response.status_code
                    if status == 429 or (
                        status == 403
                        and (
                            response.headers.get("X-RateLimit-Remaining") == "0"
                            or "Retry-After" in response.headers
                        )
                    ):
                        raise IngestionError(
                            "github_rate_limited", "GitHub rate limit reached; retry later.", 429
                        )
                    if status == 404:
                        raise IngestionError(
                            "repository_unavailable",
                            "Repository or object is inaccessible or missing.",
                            404,
                        )
                    if status in {401, 403}:
                        raise IngestionError("github_access_denied", "GitHub access denied.", 403)
                    if status == 409:
                        raise IngestionError("empty_repository", "Repository has no commit.", 422)
                    if 300 <= status < 400:
                        raise IngestionError(
                            "github_redirect",
                            "GitHub redirected the request; use the current URL.",
                            422,
                        )
                    if status >= 500:
                        raise httpx.HTTPStatusError(
                            "GitHub unavailable", request=response.request, response=response
                        )
                    if status != 200:
                        raise IngestionError("github_error", "GitHub rejected the request.")
                    if response.headers.get("Content-Encoding", "identity") != "identity":
                        raise IngestionError(
                            "invalid_github_response", "Unexpected response encoding."
                        )
                    body = bytearray()
                    # Do not aggregate reads: a slow stream must reach the deadline
                    # check even when it has not filled a 64 KiB buffer.
                    for chunk in response.iter_bytes():
                        self.transferred_bytes += len(chunk)
                        if self.transferred_bytes > self.settings.max_total_bytes:
                            raise IngestionError(
                                "total_byte_budget", "Download byte budget reached.", 422
                            )
                        if self.clock() >= self.deadline:
                            raise IngestionError(
                                "time_budget", "Ingestion time budget reached.", 422
                            )
                        if len(body) + len(chunk) > limit:
                            raise IngestionError(
                                "response_budget", "GitHub response exceeded its byte budget.", 422
                            )
                        body.extend(chunk)
                    return bytes(body)
            except (httpx.TransportError, httpx.HTTPStatusError):
                if attempt == self.settings.github_retries:
                    raise IngestionError(
                        "github_unavailable", "GitHub is temporarily unavailable; retry later.", 503
                    ) from None
                delay = 0.25 * 2**attempt
                if self.clock() + delay >= self.deadline:
                    raise IngestionError(
                        "time_budget", "Ingestion time budget reached.", 422
                    ) from None
                self.sleep(delay)
        raise AssertionError("Unreachable retry state")

    def _json(self, path: str) -> dict:
        try:
            result = json.loads(self._request(path))
            if not isinstance(result, dict):
                raise ValueError
            return result
        except (ValueError, RecursionError):
            raise IngestionError(
                "invalid_github_response", "GitHub returned invalid metadata."
            ) from None

    def resolve_repository(self, ref: RepositoryRef) -> ResolvedRepository:
        try:
            metadata = MetadataResponse.model_validate(self._json(ref.api_path))
            if (metadata.owner.login.casefold(), metadata.name.casefold()) != (ref.owner, ref.name):
                raise IngestionError(
                    "repository_identity_changed",
                    "GitHub repository identity does not match the URL.",
                    422,
                )
            # A shared server token must not make private source public via our API.
            if metadata.private:
                raise IngestionError(
                    "private_repository", "Only public repositories are supported in Phase 1.", 403
                )
            branch = quote(metadata.default_branch, safe="")
            commit = CommitResponse.model_validate(self._json(f"{ref.api_path}/commits/{branch}"))
            return ResolvedRepository(ref, metadata.id, commit.sha, commit.commit.tree.sha)
        except ValidationError:
            raise IngestionError(
                "invalid_github_response", "GitHub returned invalid metadata."
            ) from None

    def get_tree(self, repository: ResolvedRepository) -> TreeResponse:
        try:
            tree = TreeResponse.model_validate(
                self._json(f"{repository.ref.api_path}/git/trees/{repository.tree_sha}?recursive=1")
            )
            if tree.sha != repository.tree_sha:
                raise ValueError
            paths = [entry.path for entry in tree.tree]
            if len(paths) != len(set(paths)):
                raise ValueError
            return tree
        except (ValidationError, ValueError):
            raise IngestionError(
                "invalid_github_response", "GitHub returned an invalid tree."
            ) from None

    def get_blob(self, ref: RepositoryRef, sha: str, size: int) -> bytes:
        if not re.fullmatch(SHA, sha):
            raise IngestionError("invalid_github_response", "Invalid blob identifier.")
        body = self._request(f"{ref.api_path}/git/blobs/{sha}", raw=True, limit=max(size, 1))
        digest = hashlib.sha1(f"blob {len(body)}\0".encode() + body).hexdigest()
        if len(body) != size or digest != sha:
            raise IngestionError("blob_integrity", "Blob content does not match the pinned tree.")
        return body
