import json

import pytest

from app.core.config import Settings
from app.services.requirements.provider import GenerationError, GenerationResult
from app.services.requirements.service import extract_requirements
from tests.test_requirement_validation import candidate


class FakeProvider:
    def __init__(self, payload=None, error=None):
        self.payload = payload or {
            "requirements": [candidate("Python", terms=["Python"])],
            "ignored": [],
        }
        self.error = error
        self.calls = []

    def generate(self, system, user, schema, *, deadline=None):
        self.calls.append((system, user, schema))
        if self.error:
            raise self.error
        return GenerationResult(
            json.dumps(self.payload), {"provider": "fake", "model_digest": "a" * 64}
        )


def test_service_preserves_input_and_uses_versioned_prompt_without_repository_data():
    provider = FakeProvider()
    result = extract_requirements("Python", Settings(_env_file=None), provider)
    assert result.status == "completed"
    assert result.job_description == "Python"
    assert result.requirements[0].technical_concepts == ["python"]
    assert result.configuration["prompt_version"] == "jd-requirements-v2"
    assert len(result.configuration["prompt_hash"]) == 64
    assert json.loads(provider.calls[0][1]) == {"source_lines": [{"line": 1, "text": "Python"}]}


@pytest.mark.parametrize("failure", ["provider", "schema", "grounding", "empty"])
def test_failed_extractions_preserve_source_without_false_success(failure):
    provider = FakeProvider()
    if failure == "provider":
        provider.error = GenerationError("llm_timeout", "Local extraction timed out.")
    elif failure == "schema":
        provider.payload = {"requirements": [{"invented": "PRIVATE"}], "ignored": []}
    elif failure == "grounding":
        provider.payload["requirements"][0]["sources"][0]["quote"] = "PRIVATE"
    else:
        provider.payload = {"requirements": [], "ignored": []}
    result = extract_requirements("Python", Settings(_env_file=None), provider)
    assert result.status == "failed"
    assert result.error
    assert result.requirements == []
    assert result.coverage.unassigned[0].quote == "Python"
    assert "PRIVATE" not in result.model_dump_json()
