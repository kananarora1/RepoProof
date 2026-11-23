import logging
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.main import create_app


def test_health_and_safe_request_ids(caplog):
    with caplog.at_level(logging.INFO, logger="repoproof.requests"):
        client = TestClient(create_app(Settings(_env_file=None)))
        response = client.get("/health", headers={"X-Request-ID": "untrusted-value"})
    assert response.json() == {"status": "ok"}
    UUID(response.headers["X-Request-ID"])
    assert "untrusted-value" not in caplog.text
    assert response.headers["X-Request-ID"] in caplog.text


def test_secrets_are_redacted_and_budgets_validated():
    settings = Settings(github_token="a-sensitive-token", _env_file=None)
    assert "a-sensitive-token" not in repr(settings)
    with pytest.raises(ValidationError):
        Settings(max_file_bytes=0, _env_file=None)


def test_invalid_combined_settings_do_not_expose_raw_credentials():
    with pytest.raises(ValidationError) as error:
        Settings(
            github_token="sensitive-startup-token",
            chunk_max_lines=1,
            chunk_overlap_lines=2,
            _env_file=None,
        )
    assert "sensitive-startup-token" not in str(error.value)
