from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://repoproof:repoproof@localhost:5432/repoproof"
    )
    github_token: SecretStr = SecretStr("")
    github_timeout_seconds: float = Field(default=10, gt=0, le=30)
    github_retries: int = Field(default=2, ge=0, le=3)
    max_file_bytes: int = Field(default=512_000, gt=0, le=5_000_000)
    max_total_bytes: int = Field(default=10_000_000, gt=0, le=50_000_000)
    max_files: int = Field(default=500, gt=0, le=5000)
    max_tree_entries: int = Field(default=10_000, gt=0, le=100_000)
    max_api_requests: int = Field(default=550, ge=3, le=10_000)
    max_response_bytes: int = Field(default=8_000_000, gt=0, le=25_000_000)
    max_ingestion_seconds: float = Field(default=60, gt=0, le=300)
    excluded_directories: tuple[str, ...] = (
        ".git",
        "node_modules",
        "vendor",
        ".venv",
        "venv",
        "__pycache__",
        "dist",
        "build",
        "target",
        "coverage",
        ".next",
        ".terraform",
    )
    excluded_globs: tuple[str, ...] = ("*.min.js", "*.min.css", "*.map", "*.pyc")
