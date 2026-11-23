import pytest

from app.core.config import Settings
from app.schemas.ingestion import SnapshotStatus
from app.services.github.urls import parse_repository_url
from app.services.ingestion.content import decode_text, line_count, source_lines
from app.services.ingestion.service import ingest_repository

REF = parse_repository_url("https://github.com/o/r")


def run_ingestion(repository_client, files, **kwargs):
    github, requests = repository_client(files, **kwargs)
    result = ingest_repository(REF, github, github.settings)
    return result, requests


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("app/main.py", b"print('hello')\n"),
        ("src/Main.java", b"class Main {}\n"),
        ("web/App.tsx", b"export const App = () => <div />;\n"),
        ("cmd/main.go", b"package main\n"),
        ("src/main.rs", b"fn main() {}\n"),
        ("new/unfamiliar.xyz", b"an unknown language\n"),
        ("Dockerfile", b"FROM scratch\n"),
        (".github/workflows/ci.yml", b"name: ci\n"),
        ("schema.sql", b"CREATE TABLE example (id INT);\n"),
        ("README", "Readable 日本語\n".encode()),
        ("empty", b""),
    ],
)
def test_text_is_accepted_without_a_language_allowlist(repository_client, path, body):
    result, _ = run_ingestion(repository_client, {path: body})
    assert result.status == SnapshotStatus.COMPLETED
    assert result.repository.commit_sha == "a" * 40
    assert result.contents[path].encode() == body
    assert result.files[0].line_count == line_count(body.decode())
    assert result.files[0].content_hash is not None


def test_mixed_monorepo_preserves_paths_and_exact_newlines(repository_client):
    files = {
        "api/Main.java": b"first\r\nsecond\r\n",
        "ui/index.ts": b"one\ntwo",
        "other/unknown.lang": "alpha\u2028beta\n".encode(),
    }
    result, _ = run_ingestion(repository_client, files)
    assert result.coverage.accepted_files == 3
    assert result.coverage.accepted_bytes == sum(map(len, files.values()))
    for file in result.files:
        assert (
            source_lines(result.contents[file.path], 1, file.line_count).encode()
            == files[file.path]
        )
    assert source_lines(result.contents["api/Main.java"], 2, 2) == "second\r\n"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (b"abc\0def", "binary_content"),
        (b"\xff\xfe", "unreadable_encoding"),
        (b"\x01abc", "binary_content"),
        (b"version https://git-lfs.github.com/spec/v1\noid sha256:abc\n", "git_lfs_pointer"),
    ],
)
def test_non_source_bytes_are_reported(repository_client, body, reason):
    result, _ = run_ingestion(repository_client, {"file": body})
    assert result.status == SnapshotStatus.LIMITED
    assert result.files[0].reason == reason
    assert result.coverage.skipped_files == 1
    assert not result.contents


@pytest.mark.parametrize(
    "path",
    [
        "../escape",
        "/absolute",
        "a/../b",
        "a//b",
        "a/./b",
        "a\\b",
        "C:/file",
        "bad\nname",
        "hidden\u202ename",
    ],
)
def test_unsafe_paths_are_never_fetched(repository_client, path):
    result, requests = run_ingestion(repository_client, {path: b"ignored"})
    assert result.files[0].reason == "unsafe_path"
    assert len(requests) == 3


def test_links_submodules_and_unknown_modes_are_not_followed(repository_client):
    entries = [
        {"path": "link", "sha": "c" * 40, "type": "blob", "mode": "120000", "size": 1},
        {"path": "submodule", "sha": "d" * 40, "type": "commit", "mode": "160000"},
        {"path": "weird", "sha": "e" * 40, "type": "blob", "mode": "777777"},
    ]
    result, requests = run_ingestion(repository_client, {}, entries=entries)
    assert {f.reason for f in result.files} == {"symlink", "submodule", "unsupported_entry"}
    assert len(requests) == 3


def test_malformed_unicode_in_tree_is_a_controlled_failure(repository_client):
    result, requests = run_ingestion(repository_client, {"invalid\ud800": b"ignored"})
    assert result.status == SnapshotStatus.FAILED
    assert result.coverage.warnings == ["invalid_github_response"]
    assert len(requests) == 3


def test_exclusions_are_configurable_and_sensitive_files_are_skipped(repository_client):
    settings = Settings(
        _env_file=None, excluded_directories=("custom",), excluded_globs=("*.generated",)
    )
    files = {
        "custom/code.any": b"code",
        "file.generated": b"x",
        ".env": b"secret",
        ".aws/config": b"secret",
        "id_rsa": b"secret",
        ".env.example": b"placeholder",
        "node_modules/included": b"explicitly included",
    }
    result, requests = run_ingestion(repository_client, files, settings=settings)
    assert set(result.contents) == {".env.example", "node_modules/included"}
    assert len(requests) == 5
    assert result.policy["excluded_directories"] == ["custom"]


def test_generated_header_and_oversized_file_are_reported(repository_client):
    settings = Settings(_env_file=None, max_file_bytes=70)
    result, requests = run_ingestion(
        repository_client,
        {
            "auto": b"// @generated; DO NOT EDIT\nanything\n",
            "large": b"a" * 71,
        },
        settings=settings,
    )
    assert {f.reason for f in result.files} == {"generated_content", "file_byte_budget"}
    assert len(requests) == 4


def test_count_budget_does_not_silently_lose_discovered_files(repository_client):
    settings = Settings(_env_file=None, max_files=1)
    result, _ = run_ingestion(repository_client, {"b": b"two", "a": b"one"}, settings=settings)
    assert list(result.contents) == ["a"]
    assert result.coverage.discovered_files == 2
    assert result.coverage.unprocessed_files == 1
    assert result.files[1].reason == "file_count_budget"


def test_truncated_and_budgeted_trees_never_claim_complete_coverage(repository_client):
    settings = Settings(_env_file=None, max_tree_entries=1)
    result, _ = run_ingestion(
        repository_client, {"a": b"one", "b": b"two"}, settings=settings, truncated=True
    )
    assert result.status == SnapshotStatus.LIMITED
    assert not result.coverage.tree_complete
    assert result.coverage.entries_not_recorded == 1
    assert result.coverage.warnings == ["github_tree_truncated", "tree_entry_budget"]


def test_rate_limit_stops_subsequent_downloads_and_reports_failure(repository_client):
    result, requests = run_ingestion(repository_client, {"a": b"a", "b": b"b"}, blob_status=429)
    assert result.status == SnapshotStatus.FAILED
    assert [f.status for f in result.files] == ["failed", "unprocessed"]
    assert result.coverage.failed_files == 1
    assert result.coverage.unprocessed_files == 1
    assert len(requests) == 4


def test_individual_blob_failure_allows_other_files_to_be_inspected(repository_client):
    result, requests = run_ingestion(repository_client, {"a": b"a", "b": b"b"}, blob_status=404)
    assert result.status == SnapshotStatus.FAILED
    assert result.coverage.failed_files == 2
    assert len(requests) == 5


def test_request_budget_is_visible_in_coverage(repository_client):
    settings = Settings(_env_file=None, max_api_requests=3)
    result, requests = run_ingestion(repository_client, {"a": b"a"}, settings=settings)
    assert result.status == SnapshotStatus.FAILED
    assert result.files[0].reason == "request_budget"
    assert len(requests) == 3


def test_tree_response_byte_budget_is_a_failed_snapshot(repository_client):
    settings = Settings(_env_file=None, max_response_bytes=200)
    result, _ = run_ingestion(
        repository_client, {f"file{i}": b"a" for i in range(10)}, settings=settings
    )
    assert result.status == SnapshotStatus.FAILED
    assert result.coverage.warnings == ["response_budget"]
    assert not result.coverage.tree_complete


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("", 0),
        ("a", 1),
        ("a\n", 1),
        ("\n", 1),
        ("a\n\n", 2),
        ("a\r\nb", 2),
        ("a\u2028b\n", 1),
    ],
)
def test_source_line_semantics(text, count):
    assert line_count(text) == count
    if count:
        assert source_lines(text, 1, count) == text
    with pytest.raises(ValueError):
        source_lines(text, 0, 1)
    with pytest.raises(ValueError):
        source_lines(text, 1, count + 1)


def test_utf8_bom_is_preserved():
    text, reason = decode_text(b"\xef\xbb\xbfline\r\n")
    assert reason is None
    assert text.encode() == b"\xef\xbb\xbfline\r\n"


def test_blob_bytes_that_would_exceed_total_budget_are_not_downloaded(repository_client):
    # Discover the exact metadata overhead, then leave insufficient room for the file.
    initial, _ = run_ingestion(repository_client, {"source": b"a" * 100})
    budget = initial.coverage.transferred_bytes - 1
    result, requests = run_ingestion(
        repository_client,
        {"source": b"a" * 100},
        settings=Settings(_env_file=None, max_total_bytes=budget),
    )
    assert result.status == SnapshotStatus.LIMITED
    assert result.coverage.unprocessed_files == 1
    assert result.files[0].reason == "total_byte_budget"
    assert len(requests) == 3


def test_missing_blob_size_and_null_paths_are_controlled(repository_client):
    entry = {"path": "file", "sha": "c" * 40, "type": "blob", "mode": "100644"}
    result, requests = run_ingestion(repository_client, {}, entries=[entry])
    assert result.files[0].reason == "missing_size"
    assert len(requests) == 3
    result, _ = run_ingestion(repository_client, {"bad\0name": b"a"})
    assert result.status == SnapshotStatus.FAILED
    assert result.coverage.warnings == ["invalid_github_response"]
