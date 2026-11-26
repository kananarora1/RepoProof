import json
import re
from dataclasses import dataclass, field
from threading import Lock
from time import monotonic
from typing import Protocol

import httpx

from app.core.config import Settings


@dataclass
class GenerationResult:
    content: str
    metadata: dict = field(default_factory=dict)


class GenerationError(Exception):
    def __init__(self, code: str, message: str, metadata: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.metadata = code, message, metadata or {}


class RequirementProvider(Protocol):
    def generate(
        self, system: str, user: str, schema: dict, *, deadline: float | None = None
    ) -> GenerationResult: ...


class OllamaProvider:
    """Local-only, bounded HTTP boundary. Never pulls models or executes model tools."""

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.transport = transport
        self._lock = Lock()

    def generate(
        self, system: str, user: str, schema: dict, *, deadline: float | None = None
    ) -> GenerationResult:
        if not self._lock.acquire(blocking=False):
            raise GenerationError("llm_busy", "Another local extraction is running; retry later.")
        metadata = {"provider": "ollama", "requested_model": self.settings.ollama_model}
        try:
            return self._generate(system, user, schema, metadata, deadline)
        except GenerationError as exc:
            exc.metadata = {**metadata, **exc.metadata}
            raise
        finally:
            self._lock.release()

    def _generate(
        self, system: str, user: str, schema: dict, metadata: dict, deadline: float | None
    ) -> GenerationResult:
        settings = self.settings
        # UTF-8 bytes conservatively bound byte-level tokens; reserve framing overhead.
        required_context = len((system + user).encode()) + settings.ollama_output_tokens + 2048
        if required_context > settings.ollama_context_tokens:
            raise GenerationError(
                "llm_context_budget", "Description exceeds the local model context budget."
            )
        # Keep the configured ceiling while avoiding a large unused KV cache on short JDs.
        context_tokens = min(
            settings.ollama_context_tokens, ((required_context + 4095) // 4096) * 4096
        )
        metadata["context_tokens"] = context_tokens
        deadline = min(
            deadline if deadline is not None else float("inf"),
            monotonic() + settings.ollama_timeout_seconds,
        )
        with httpx.Client(
            base_url=settings.ollama_base_url.rstrip("/"),
            transport=self.transport,
            follow_redirects=False,
            trust_env=False,
        ) as client:

            def request(method: str, path: str, payload=None):
                # Retry metadata/connectivity checks once; never repeat generation after dispatch.
                for attempt in range(2 if method == "GET" else 1):
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise GenerationError(
                            "llm_timeout", "Local extraction exceeded its time budget."
                        )
                    try:
                        with client.stream(
                            method, path, json=payload, timeout=remaining
                        ) as response:
                            if (
                                response.status_code in {502, 503, 504}
                                and method == "GET"
                                and attempt == 0
                            ):
                                continue
                            if response.status_code != 200:
                                raise GenerationError(
                                    "llm_http_error",
                                    "Ollama rejected the request; check model and context limits.",
                                )
                            body = bytearray()
                            for chunk in response.iter_bytes():
                                body.extend(chunk)
                                if len(body) > settings.ollama_max_response_bytes:
                                    raise GenerationError(
                                        "llm_response_too_large",
                                        "Local model response exceeded its byte budget.",
                                    )
                                if monotonic() > deadline:
                                    raise GenerationError(
                                        "llm_timeout", "Local extraction exceeded its time budget."
                                    )
                            value = json.loads(body)
                            if not isinstance(value, dict):
                                raise ValueError
                            return value
                    except httpx.TimeoutException:
                        raise GenerationError(
                            "llm_timeout", "Local extraction exceeded its time budget."
                        ) from None
                    except httpx.TransportError:
                        if method == "GET" and attempt == 0:
                            continue
                        raise GenerationError(
                            "llm_unavailable", "Local Ollama is unavailable; start it and retry."
                        ) from None
                    except (ValueError, UnicodeError, RecursionError):
                        raise GenerationError(
                            "llm_invalid_response", "Local Ollama returned an invalid response."
                        ) from None
                raise GenerationError("llm_unavailable", "Local Ollama is unavailable.")

            def local_model():
                models = request("GET", "/api/tags").get("models")
                if not isinstance(models, list):
                    raise GenerationError(
                        "llm_invalid_response", "Local Ollama returned invalid model metadata."
                    )
                model = next(
                    (
                        m
                        for m in models
                        if isinstance(m, dict) and m.get("name") == settings.ollama_model
                    ),
                    None,
                )
                if model is None:
                    raise GenerationError(
                        "llm_model_missing", "Configured model is not installed locally."
                    )
                details = model.get("details")
                if (
                    not isinstance(details, dict)
                    or details.get("format") != "gguf"
                    or type(model.get("size")) is not int
                    or model["size"] <= 0
                    or model.get("remote_host")
                    or model.get("remote_model")
                    or not isinstance(model.get("digest"), str)
                    or re.fullmatch(r"[0-9a-f]{64}", model["digest"]) is None
                ):
                    raise GenerationError(
                        "llm_model_not_local",
                        "A local GGUF model is required; cloud models are disabled.",
                    )
                return model

            version = request("GET", "/api/version").get("version")
            if not isinstance(version, str) or not version or len(version) > 100 or "\0" in version:
                raise GenerationError(
                    "llm_invalid_response", "Ollama returned invalid version metadata."
                )
            metadata["server_version"] = version
            model = local_model()
            metadata.update({"model": model["name"], "model_digest": model["digest"]})
            metadata["generation_requests"] = 1
            result = request(
                "POST",
                "/api/chat",
                {
                    "model": settings.ollama_model,
                    "stream": False,
                    "format": schema,
                    "truncate": False,
                    "shift": False,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    "options": {
                        "temperature": 0,
                        "seed": 0,
                        "num_ctx": context_tokens,
                        "num_predict": settings.ollama_output_tokens,
                    },
                    "keep_alive": "5m",
                },
            )
            for key in ("prompt_eval_count", "eval_count", "total_duration"):
                value = result.get(key)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    metadata[key] = value
            message = result.get("message")
            if result.get("done") is not True or result.get("done_reason") != "stop":
                raise GenerationError(
                    "llm_incomplete_output", "Local model did not finish its response."
                )
            if (
                result.get("model") != settings.ollama_model
                or not isinstance(message, dict)
                or message.get("role") != "assistant"
                or message.get("tool_calls")
                or not isinstance(message.get("content"), str)
                or not message["content"].strip()
            ):
                raise GenerationError(
                    "llm_invalid_response", "Local model returned an unsupported response."
                )
            if local_model()["digest"] != model["digest"]:
                raise GenerationError(
                    "llm_model_changed", "Local model changed during extraction; retry."
                )
            return GenerationResult(message["content"], metadata)
