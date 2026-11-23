from itertools import pairwise

import pytest
from pydantic import ValidationError

from app.services.indexing.chunking import ChunkingConfig, ChunkingError, iter_chunks
from app.services.ingestion.content import line_count, source_lines


def count_tokens(text):
    return len(text.split()) + 2


@pytest.mark.parametrize(
    "text",
    [
        "",
        "one",
        "one\n",
        "\n",
        "first\r\nsecond\r\n",
        "a\u2028b\n日本語\nlast",
        "\ufeffone\r\n\r\nthree\r\n",
        "a\n\n\n\n",
    ],
)
def test_chunks_reconstruct_exact_source_and_never_invent_lines(text):
    config = ChunkingConfig(max_lines=2, overlap_lines=1)
    chunks = list(iter_chunks(text, config, count_tokens))
    reconstructed = {}
    for chunk in chunks:
        assert chunk.content == source_lines(text, chunk.start_line, chunk.end_line)
        for line in range(chunk.start_line, chunk.end_line + 1):
            reconstructed[line] = source_lines(text, line, line)
    assert list(sorted(reconstructed)) == list(range(1, line_count(text) + 1))
    assert "".join(reconstructed[i] for i in sorted(reconstructed)) == text


def test_overlap_is_consistent_and_always_makes_progress():
    text = "".join(f"line {i}\n" for i in range(20))
    config = ChunkingConfig(max_lines=6, overlap_lines=5, max_tokens=6)
    chunks = list(iter_chunks(text, config, count_tokens))
    assert chunks[-1].end_line == 20
    assert all(a.start_line < b.start_line for a, b in pairwise(chunks))
    for a, b in pairwise(chunks):
        if b.start_line <= a.end_line:
            assert source_lines(text, b.start_line, a.end_line) in a.content
            assert source_lines(text, b.start_line, a.end_line) in b.content


def test_blank_line_boundary_is_preferred_without_changing_source():
    config = ChunkingConfig(max_lines=5, overlap_lines=0)
    chunks = list(iter_chunks("one\ntwo\n\nfour\nfive\nsix\n", config, count_tokens))
    assert chunks[0].end_line == 3
    assert chunks[0].content == "one\ntwo\n\n"


def test_overlap_is_dropped_when_it_would_only_repeat_previous_source():
    config = ChunkingConfig(max_lines=6, overlap_lines=5, max_chars=6)
    text = "a\nb\n\n12345\n"
    chunks = list(iter_chunks(text, config, count_tokens))
    assert [(c.start_line, c.end_line) for c in chunks] == [(1, 3), (4, 4)]
    assert all(a.end_line < b.end_line for a, b in pairwise(chunks))
    assert "".join(chunk.content for chunk in chunks) == text


@pytest.mark.parametrize("text", ["longer than budget\n", "ok\nline has far too many words\n"])
def test_single_lines_over_a_budget_fail_explicitly(text):
    config = ChunkingConfig(max_lines=5, overlap_lines=0, max_chars=15, max_tokens=4)
    with pytest.raises(ChunkingError, match="line_budget"):
        list(iter_chunks(text, config, count_tokens))


def test_token_limit_is_checked_with_the_supplied_tokenizer():
    config = ChunkingConfig(max_lines=10, overlap_lines=0, max_tokens=5)
    chunks = list(iter_chunks("one two\nthree four\nfive\n", config, count_tokens))
    assert [chunk.content for chunk in chunks] == ["one two\n", "three four\nfive\n"]
    assert all(chunk.token_count <= 5 for chunk in chunks)


@pytest.mark.parametrize("overlap", [3, 4])
def test_invalid_overlap_is_rejected(overlap):
    with pytest.raises(ValidationError):
        ChunkingConfig(max_lines=3, overlap_lines=overlap)
