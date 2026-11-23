import fnmatch
import re
import unicodedata

from app.core.config import Settings
from app.services.github.client import TreeEntry


def is_safe_path(path: str) -> bool:
    # No extraction occurs, but reject paths that would be unsafe to cite or reuse.
    return (
        bool(path)
        and "\\" not in path
        and ":" not in path
        and not any(unicodedata.category(c).startswith("C") for c in path)
        and len(path.encode("utf-8")) <= 4096
        and all(part not in {"", ".", ".."} for part in path.split("/"))
    )


def skip_reason(entry: TreeEntry, settings: Settings) -> str | None:
    if not is_safe_path(entry.path):
        return "unsafe_path"
    if entry.mode == "120000":
        return "symlink"
    if entry.type == "commit" or entry.mode == "160000":
        return "submodule"
    if entry.type != "blob" or entry.mode not in {"100644", "100755"}:
        return "unsupported_entry"
    parts = entry.path.split("/")
    if any(part in settings.excluded_directories for part in parts[:-1]):
        return "excluded_directory"
    if any(fnmatch.fnmatchcase(entry.path, pattern) for pattern in settings.excluded_globs):
        return "excluded_pattern"
    name = parts[-1].lower()
    if (
        name == ".env"
        or name.startswith(".env.")
        and name not in {".env.example", ".env.sample"}
        or name in {"id_rsa", "id_dsa", "id_ed25519", "credentials", ".netrc", ".npmrc", ".pypirc"}
        or name.endswith((".pem", ".key", ".p12", ".pfx"))
        or any(part.lower() in {".aws", ".ssh"} for part in parts[:-1])
    ):
        return "sensitive_path"
    if entry.size is None:
        return "missing_size"
    if entry.size > settings.max_file_bytes:
        return "file_byte_budget"
    return None


def decode_text(data: bytes) -> tuple[str | None, str | None]:
    if b"\0" in data:
        return None, "binary_content"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, "unreadable_encoding"
    if any(ord(c) < 32 and c not in "\t\r\n\f" or ord(c) == 127 for c in text):
        return None, "binary_content"
    if text.startswith("version https://git-lfs.github.com/spec/v1\n"):
        return None, "git_lfs_pointer"
    return text, None


def line_count(text: str) -> int:
    # GitHub's source lines use LF, not Python splitlines()'s Unicode separators.
    return text.count("\n") + int(bool(text) and not text.endswith("\n"))


def source_lines(text: str, start: int, end: int) -> str:
    """Return a 1-based inclusive range without normalizing CRLF or a final newline."""
    if start < 1 or end < start or end > line_count(text):
        raise ValueError("Source line range does not exist")
    lines = text.split("\n")
    return "".join(
        lines[index] + ("\n" if index < len(lines) - 1 else "") for index in range(start - 1, end)
    )


def is_generated(text: str) -> bool:
    # A conservative generic convention; no programming language list.
    header = "\n".join(text.split("\n", 5)[:5]).lower()
    return bool(re.search(r"(?:@generated|generated (?:file|code)).*do not edit", header))
