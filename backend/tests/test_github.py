import hashlib

import httpx
import pytest

from app.core.config import Settings
from app.core.errors import IngestionError
from app.services.github.client import GitHubClient, ResolvedRepository
from app.services.github.urls import parse_repository_url


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/o/r",
        "https://gitlab.com/o/r",
        "https://github.com.evil/o/r",
        "https://github.com@localhost/o/r",
        "https://github.com:443/o/r",
        "https://github.com/o",
        "https://github.com/o/r/tree/main",
        "https://github.com/o/..",
        "https://github.com/o/%2e%2e",
        "https://github.com/o/r?q=1",
        "https://github.com/o/r#x",
        "https://github.com/o/r?",
        "https://github.com/o/r\n",
        "https://github.com/o/\\r",
        " https://github.com/o/r",
        "https://github.com/o/.git",
        "https://github.com/o//r",
        "https://github.com/o/r//",
    ],
)
def test_url_rejects_ambiguous_or_external_targets(url):
    with pytest.raises(IngestionError, match="HTTPS GitHub"):
        parse_repository_url(url)


def test_url_normalization():
    ref = parse_repository_url("https://GitHub.com/Owner/Some_Repo.git/")
    assert ref.canonical_url == "https://github.com/owner/some_repo"


def make_client(handler, **settings):
    return GitHubClient(
        Settings(_env_file=None, **settings),
        httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=lambda _: None,
    )


def test_resolution_pins_commit_tree_and_blob_and_ignores_provider_urls():
    body = b"hello\r\n"
    sha = hashlib.sha1(f"blob {len(body)}\0".encode() + body).hexdigest()
    paths = []

    def handler(request):
        assert request.url.host == "api.github.com"
        paths.append(request.url.raw_path.decode())
        if request.url.path == "/repos/o/r":
            return httpx.Response(
                200,
                json={
                    "id": 1,
                    "name": "r",
                    "owner": {"login": "o"},
                    "private": False,
                    "default_branch": "release/v1",
                    "url": "http://localhost/secret",
                },
            )
        if "/commits/" in request.url.path:
            return httpx.Response(
                200, json={"sha": "a" * 40, "commit": {"tree": {"sha": "b" * 40}}}
            )
        if "/trees/" in request.url.path:
            return httpx.Response(200, json={"sha": "b" * 40, "tree": [], "truncated": True})
        return httpx.Response(200, content=body)

    github = make_client(handler)
    ref = parse_repository_url("https://github.com/o/r")
    resolved = github.resolve_repository(ref)
    assert resolved.commit_sha == "a" * 40
    assert github.get_tree(resolved).truncated
    assert github.get_blob(ref, sha, len(body)) == body
    assert paths[1] == "/repos/o/r/commits/release%2Fv1"
    assert paths[2] == f"/repos/o/r/git/trees/{'b' * 40}?recursive=1"


@pytest.mark.parametrize(
    ("status", "headers", "code"),
    [
        (404, {}, "repository_unavailable"),
        (403, {}, "github_access_denied"),
        (401, {}, "github_access_denied"),
        (409, {}, "empty_repository"),
        (429, {}, "github_rate_limited"),
        (403, {"X-RateLimit-Remaining": "0"}, "github_rate_limited"),
        (403, {"Retry-After": "60"}, "github_rate_limited"),
        (301, {"Location": "http://localhost/secret"}, "github_redirect"),
    ],
)
def test_provider_failures_are_clear_and_do_not_follow_redirects(status, headers, code):
    github = make_client(lambda _: httpx.Response(status, headers=headers, text="secret body"))
    with pytest.raises(IngestionError) as error:
        github.resolve_repository(parse_repository_url("https://github.com/o/r"))
    assert error.value.code == code
    assert "secret body" not in str(error.value)
    assert github.request_count == 1


@pytest.mark.parametrize("failure", ["server", "timeout"])
def test_transient_failures_retry_with_a_bound(failure):
    def handler(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("sensitive information", request=request)
        return httpx.Response(503)

    github = make_client(handler)
    with pytest.raises(IngestionError) as error:
        github.resolve_repository(parse_repository_url("https://github.com/o/r"))
    assert error.value.code == "github_unavailable"
    assert github.request_count == 3


def test_retry_recovers_and_response_bytes_are_bounded():
    calls = []

    def handler(_):
        calls.append(1)
        return httpx.Response(503) if len(calls) == 1 else httpx.Response(200, content=b"x" * 20)

    github = make_client(handler, max_response_bytes=10)
    with pytest.raises(IngestionError) as error:
        github.resolve_repository(parse_repository_url("https://github.com/o/r"))
    assert error.value.code == "response_budget"
    assert len(calls) == 2


@pytest.mark.parametrize(
    "payload",
    [
        {
            "id": 1,
            "name": "other",
            "owner": {"login": "o"},
            "private": False,
            "default_branch": "main",
        },
        {"id": 1, "name": "r", "owner": {"login": "o"}, "private": True, "default_branch": "main"},
        {"id": 1},
    ],
)
def test_renamed_private_and_malformed_repositories_are_rejected(payload):
    github = make_client(lambda _: httpx.Response(200, json=payload))
    with pytest.raises(IngestionError):
        github.resolve_repository(parse_repository_url("https://github.com/o/r"))
    assert github.request_count == 1


def test_blob_hash_mismatch_is_rejected():
    github = make_client(lambda _: httpx.Response(200, content=b"bad"))
    with pytest.raises(IngestionError) as error:
        github.get_blob(parse_repository_url("https://github.com/o/r"), "a" * 40, 3)
    assert error.value.code == "blob_integrity"


def test_successful_retry_uses_bounded_backoff():
    sleeps = []
    calls = []

    def handler(_):
        calls.append(1)
        return httpx.Response(503) if len(calls) == 1 else httpx.Response(200, content=b"")

    github = make_client(handler)
    github.sleep = sleeps.append
    empty_sha = hashlib.sha1(b"blob 0\0").hexdigest()
    assert github.get_blob(parse_repository_url("https://github.com/o/r"), empty_sha, 0) == b""
    assert sleeps == [0.25]
    assert github.request_count == 2


@pytest.mark.parametrize("kind", ["wrong_tree", "duplicate_paths", "malformed_json"])
def test_invalid_trees_fail_without_substituting_content(kind):
    entry = {"path": "file", "sha": "c" * 40, "mode": "100644", "type": "blob", "size": 1}
    payload = {
        "sha": ("d" if kind == "wrong_tree" else "b") * 40,
        "truncated": False,
        "tree": [entry, entry] if kind == "duplicate_paths" else [],
    }
    response = (
        httpx.Response(200, content=b"not json")
        if kind == "malformed_json"
        else (httpx.Response(200, json=payload))
    )
    github = make_client(lambda _: response)
    repository = ResolvedRepository(
        parse_repository_url("https://github.com/o/r"), 1, "a" * 40, "b" * 40
    )
    with pytest.raises(IngestionError) as error:
        github.get_tree(repository)
    assert error.value.code == "invalid_github_response"


def test_deadline_and_total_download_budget_are_enforced():
    github = make_client(lambda _: httpx.Response(200, content=b"x" * 20), max_total_bytes=10)
    with pytest.raises(IngestionError) as error:
        github.get_blob(parse_repository_url("https://github.com/o/r"), "a" * 40, 20)
    assert error.value.code == "total_byte_budget"

    github.clock = lambda: github.deadline
    with pytest.raises(IngestionError) as error:
        github.resolve_repository(parse_repository_url("https://github.com/o/r"))
    assert error.value.code == "time_budget"
    assert github.request_count == 1


def test_request_budget_includes_retries():
    github = make_client(lambda _: httpx.Response(503), max_api_requests=3, github_retries=3)
    with pytest.raises(IngestionError) as error:
        github.resolve_repository(parse_repository_url("https://github.com/o/r"))
    assert error.value.code == "request_budget"
    assert github.request_count == 3


def test_deadline_is_checked_without_buffering_slow_transport_reads():
    now = [0.0]
    reads = []

    class SlowStream(httpx.SyncByteStream):
        def __iter__(self):
            for index in range(3):
                if index == 2:
                    pytest.fail("Reading must stop when the previous chunk reaches the deadline")
                now[0] = float(index)
                reads.append(index)
                yield b"x"

    http = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=SlowStream()))
    )
    github = GitHubClient(
        Settings(_env_file=None, max_ingestion_seconds=1), http, clock=lambda: now[0]
    )
    with pytest.raises(IngestionError) as error:
        github.get_blob(parse_repository_url("https://github.com/o/r"), "a" * 40, 10)
    assert error.value.code == "time_budget"
    assert reads == [0, 1]
