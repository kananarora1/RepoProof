import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.core.errors import IngestionError


@dataclass(frozen=True)
class RepositoryRef:
    owner: str
    name: str

    @property
    def canonical_url(self) -> str:
        return f"https://github.com/{self.owner}/{self.name}"

    @property
    def api_path(self) -> str:
        return f"/repos/{self.owner}/{self.name}"


def parse_repository_url(value: str) -> RepositoryRef:
    error = IngestionError(
        "invalid_repository_url", "Use an HTTPS GitHub URL with only an owner and repository.", 422
    )
    if value != value.strip() or any(ord(c) < 33 or ord(c) == 127 for c in value):
        raise error
    try:
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or url.netloc.lower() != "github.com"
            or url.query
            or url.fragment
            or "?" in value
            or "#" in value
        ):
            raise error
    except ValueError:
        raise error from None
    parts = url.path.removesuffix("/").split("/")
    if len(parts) != 3 or parts[0]:
        raise error
    owner, name = parts[1], parts[2].removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", owner):
        raise error
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name) or name in {".", ".."}:
        raise error
    return RepositoryRef(owner=owner.lower(), name=name.lower())
