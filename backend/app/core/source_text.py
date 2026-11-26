from dataclasses import dataclass

SOURCE_TEXT_VERSION = "unicode-lines-v1"


@dataclass(frozen=True)
class SourceLine:
    number: int
    text: str
    start_char: int


def source_lines(text: str) -> list[SourceLine]:
    """Recognize common pasted line separators while retaining original offsets."""
    result = []
    offset = 0
    for number, raw in enumerate(text.splitlines(keepends=True), start=1):
        # splitlines recognizes CRLF, CR, LF, Unicode separators and page breaks.
        line = raw.removesuffix("\r\n")
        if line == raw and raw[-1:] in {
            "\r",
            "\n",
            "\v",
            "\f",
            "\x1c",
            "\x1d",
            "\x1e",
            "\x85",
            "\u2028",
            "\u2029",
        }:
            line = raw[:-1]
        if line.strip():
            result.append(SourceLine(number, line, offset))
        offset += len(raw)
    return result
