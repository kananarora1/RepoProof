import json
from time import monotonic

import httpx
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services.requirements.provider import GenerationError, OllamaProvider

MODEL = "qwen2.5-coder:7b"
DIGEST = "a" * 64


def provider(handler=None, **settings):
    settings.setdefault("ollama_base_url", "http://127.0.0.1:11434")
    settings.setdefault("ollama_model", MODEL)
    calls = []

    def respond(request):
        calls.append(request)
        if handler:
            custom = handler(request, calls)
            if custom is not None:
                return custom
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.14"})
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": MODEL, "digest": DIGEST, "size": 10, "details": {"format": "gguf"}}
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "model": MODEL,
                "done": True,
                "done_reason": "stop",
                "message": {"role": "assistant", "content": '{"requirements":[],"ignored":[]}'},
                "prompt_eval_count": 100,
                "eval_count": 10,
            },
        )

    return OllamaProvider(Settings(_env_file=None, **settings), httpx.MockTransport(respond)), calls


def test_structured_local_request_is_bounded_and_records_actual_model():
    instance, calls = provider()
    result = instance.generate("system", "user", {"type": "object"})
    payload = json.loads(next(r.content for r in calls if r.method == "POST"))
    assert payload["format"] == {"type": "object"}
    assert payload["stream"] is payload["truncate"] is payload["shift"] is False
    assert "tools" not in payload
    assert payload["options"]["temperature"] == 0
    assert all(r.url.host == "127.0.0.1" for r in calls)
    assert result.metadata["model_digest"] == DIGEST
    assert result.metadata["prompt_eval_count"] == 100
    assert result.metadata["generation_requests"] == 1


def test_expired_shared_deadline_prevents_another_generation():
    instance, calls = provider()
    with pytest.raises(GenerationError) as error:
        instance.generate("system", "user", {}, deadline=monotonic() - 1)
    assert error.value.code == "llm_timeout"
    assert calls == []


def test_total_generation_budget_has_a_finite_ten_minute_ceiling():
    assert Settings(_env_file=None, ollama_timeout_seconds=600).ollama_timeout_seconds == 600
    for timeout in [0, -1, 601, float("inf"), float("nan")]:
        with pytest.raises(ValidationError):
            Settings(_env_file=None, ollama_timeout_seconds=timeout)


@pytest.mark.parametrize(
    "size,ceiling,allocation", [(10, 32768, 8192), (9000, 32768, 16384), (3000, 10000, 10000)]
)
def test_context_allocation_fits_bounded_prompt_without_reserving_unused_ceiling(
    size, ceiling, allocation
):
    instance, calls = provider(ollama_context_tokens=ceiling)
    result = instance.generate("x" * size, "", {})
    payload = json.loads(next(r.content for r in calls if r.method == "POST"))
    assert payload["options"]["num_ctx"] == allocation
    assert result.metadata["context_tokens"] == allocation


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com",
        "http://127.0.0.1.evil.test",
        "http://user:pass@localhost:11434",
        "http://@localhost:11434",
        "http://localhost:11434/other",
        "file:///tmp/model",
        "http://localhost:invalid",
        "http://localhost:0",
    ],
)
def test_remote_or_credentialed_destinations_are_rejected(url):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, ollama_base_url=url)


@pytest.mark.parametrize(
    "kind,code",
    [
        ("redirect", "llm_http_error"),
        ("invalid", "llm_invalid_response"),
        ("large", "llm_response_too_large"),
        ("timeout", "llm_timeout"),
        ("truncated", "llm_incomplete_output"),
        ("tools", "llm_invalid_response"),
        ("cloud", "llm_model_not_local"),
        ("missing", "llm_model_missing"),
        ("drift", "llm_model_changed"),
        ("connection", "llm_unavailable"),
    ],
)
def test_unsafe_and_failed_provider_responses_are_predictable(kind, code):
    def handler(request, calls):
        if kind == "cloud" and request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": MODEL,
                            "size": 0,
                            "digest": DIGEST,
                            "remote_host": "https://ollama.com",
                            "details": {"format": "gguf"},
                        }
                    ]
                },
            )
        if kind == "missing" and request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        if kind == "drift" and len([r for r in calls if r.url.path == "/api/tags"]) == 2:
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": MODEL,
                            "size": 10,
                            "digest": "b" * 64,
                            "details": {"format": "gguf"},
                        }
                    ]
                },
            )
        if request.method != "POST":
            return None
        if kind == "redirect":
            return httpx.Response(307, headers={"location": "https://example.com"})
        if kind == "invalid":
            return httpx.Response(200, content="PRIVATE MODEL BODY")
        if kind == "large":
            return httpx.Response(200, content=b"x" * 1025)
        if kind == "timeout":
            raise httpx.ReadTimeout("PRIVATE MODEL BODY")
        if kind == "connection":
            raise httpx.ConnectError("PRIVATE MODEL BODY")
        if kind in {"truncated", "tools"}:
            return httpx.Response(
                200,
                json={
                    "model": MODEL,
                    "done": True,
                    "done_reason": "length" if kind == "truncated" else "stop",
                    "message": {"role": "assistant", "content": "{}", "tool_calls": [{}]},
                },
            )
        return None

    instance, calls = provider(handler, ollama_max_response_bytes=1024)
    with pytest.raises(GenerationError) as error:
        instance.generate("system", "user", {})
    assert error.value.code == code
    assert "PRIVATE" not in str(error.value)
    assert len([r for r in calls if r.method == "POST"]) <= 1
    assert not any(r.url.host == "example.com" for r in calls)


def test_only_connectivity_metadata_checks_retry():
    def handler(request, calls):
        if len(calls) == 1:
            raise httpx.ConnectError("unavailable")

    instance, calls = provider(handler)
    instance.generate("system", "user", {})
    assert len([r for r in calls if r.url.path == "/api/version"]) == 2


def test_busy_and_overbudget_requests_never_contact_model():
    instance, calls = provider()
    instance._lock.acquire()
    with pytest.raises(GenerationError, match="running"):
        instance.generate("system", "user", {})
    instance._lock.release()
    with pytest.raises(GenerationError) as error:
        instance.generate("x" * 32768, "", {})
    assert error.value.code == "llm_context_budget"
    assert not calls


def test_deadline_is_checked_at_each_transport_read(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr("app.services.requirements.provider.monotonic", lambda: clock[0])

    class SlowStream(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(10):
                clock[0] += 0.6
                yield b" "

    def handler(request, calls):
        if request.method == "POST":
            return httpx.Response(200, stream=SlowStream())

    instance, _ = provider(handler, ollama_timeout_seconds=1)
    with pytest.raises(GenerationError) as error:
        instance.generate("system", "user", {})
    assert error.value.code == "llm_timeout"
    assert clock[0] == 1.2
