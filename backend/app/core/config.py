from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://repoproof:repoproof@localhost:5432/repoproof"
    )
    analysis_submissions_per_minute: int = Field(default=20, ge=1, le=1000)
    analysis_max_pending_jobs: int = Field(default=100, ge=1, le=10000)
    worker_lease_seconds: int = Field(default=60, ge=10, le=600)
    worker_heartbeat_seconds: float = Field(default=10, ge=0.1, le=60)
    worker_poll_seconds: float = Field(default=2, ge=0.1, le=60)
    worker_max_attempts: int = Field(default=3, ge=1, le=5)
    worker_retry_seconds: int = Field(default=5, ge=1, le=60)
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
    embedding_model_dir: Path = Path(".models")
    embedding_threads: int = Field(default=2, ge=1, le=8)
    embedding_batch_size: int = Field(default=16, ge=1, le=64)
    chunk_max_lines: int = Field(default=60, ge=1, le=200)
    chunk_overlap_lines: int = Field(default=5, ge=0, le=100)
    chunk_max_chars: int = Field(default=3000, ge=1, le=12_000)
    chunk_max_tokens: int = Field(default=256, ge=2, le=256)
    max_index_chunks: int = Field(default=5000, ge=1, le=20_000)
    max_index_seconds: float = Field(default=120, gt=0, le=300)
    matching_min_similarity: float = Field(default=0.15, ge=0, le=1)
    max_matching_seconds: float = Field(default=90, gt=0, le=300)
    assessment_timeout_seconds: float = Field(default=600, gt=0, le=600)
    assessment_max_source_chars: int = Field(default=12000, ge=1000, le=20000)
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = Field(default="qwen2.5-coder:7b", min_length=1, max_length=200)
    ollama_timeout_seconds: float = Field(default=600, gt=0, le=600)
    ollama_context_tokens: int = Field(default=32768, ge=4096, le=32768)
    ollama_output_tokens: int = Field(default=4096, ge=128, le=8192)
    ollama_max_response_bytes: int = Field(default=262144, ge=1024, le=1_048_576)

    @model_validator(mode="after")
    def validate_configuration(self):
        if self.worker_heartbeat_seconds * 3 > self.worker_lease_seconds:
            raise ValueError("Worker lease must allow at least three heartbeat intervals")
        if self.chunk_overlap_lines >= self.chunk_max_lines:
            raise ValueError("CHUNK_OVERLAP_LINES must be smaller than CHUNK_MAX_LINES")
        url = urlsplit(self.ollama_base_url)
        if url.port is not None and not 1 <= url.port <= 65535:
            raise ValueError("OLLAMA_BASE_URL has an invalid port")
        if (
            url.scheme not in {"http", "https"}
            or url.hostname not in {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or url.path not in {"", "/"}
        ):
            raise ValueError("OLLAMA_BASE_URL must be a local Ollama endpoint")
        if self.ollama_output_tokens + 2048 >= self.ollama_context_tokens:
            raise ValueError("Ollama context must leave room for the prompt and output")
        return self
