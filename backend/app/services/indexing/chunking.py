from collections.abc import Callable, Iterator
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ChunkingConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_lines: int = Field(default=60, ge=1, le=200)
    overlap_lines: int = Field(default=5, ge=0, le=100)
    max_chars: int = Field(default=3000, ge=1, le=12_000)
    max_tokens: int = Field(default=256, ge=2, le=8192)

    @model_validator(mode="after")
    def validate_overlap(self):
        if self.overlap_lines >= self.max_lines:
            raise ValueError("overlap_lines must be smaller than max_lines")
        return self


@dataclass(frozen=True)
class TextChunk:
    start_line: int
    end_line: int
    content: str
    token_count: int


class ChunkingError(ValueError):
    """A file cannot be represented as whole lines within the configured bounds."""


def source_line_list(text: str) -> list[str]:
    parts = text.split("\n")
    return [part + "\n" for part in parts[:-1]] + ([parts[-1]] if parts[-1] else [])


def iter_chunks(
    text: str, config: ChunkingConfig, count_tokens: Callable[[str], int]
) -> Iterator[TextChunk]:
    """Yield exact source ranges; callers discard a file if a later line fails.

    The token counter includes model-specific special tokens. No source text is
    trimmed, normalized, or split in the middle of a source line.
    """
    lines = source_line_list(text)
    start = 0
    previous_end = 0
    while start < len(lines):
        end = start
        content = ""
        tokens = 0
        while end < min(start + config.max_lines, len(lines)):
            candidate = content + lines[end]
            if len(candidate) > config.max_chars:
                break
            candidate_tokens = count_tokens(candidate)
            if candidate_tokens > config.max_tokens:
                break
            content, tokens = candidate, candidate_tokens
            end += 1
        if end == start:
            raise ChunkingError("line_budget")
        if end <= previous_end:
            # Overlap is optional: do not spend the budget repeating old context
            # when the next source line needs the entire available window.
            start = previous_end
            continue
        if end < len(lines):
            # Prefer paragraph boundaries in the latter half of the available window.
            boundaries = [
                i + 1 for i in range(start, end) if not lines[i].strip() and i + 1 > previous_end
            ]
            if boundaries and boundaries[-1] >= start + max(1, (end - start) // 2):
                end = boundaries[-1]
                content = "".join(lines[start:end])
                tokens = count_tokens(content)
        yield TextChunk(start + 1, end, content, tokens)
        previous_end = end
        if end == len(lines):
            return
        start = max(start + 1, end - config.overlap_lines)
