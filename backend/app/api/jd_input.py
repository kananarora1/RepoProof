"""Decode JD transport formats before validating the shared Pydantic contract."""

import codecs
import json
from email.message import Message

from fastapi import Request
from pydantic import ValidationError

from app.core.errors import IngestionError
from app.core.http import MAX_REQUEST_BYTES
from app.schemas.requirements import ExtractionRequest

JD_REQUEST_BODY = {
    "requestBody": {
        "required": True,
        "description": (
            "Paste the original JD directly using text/plain. JSON clients can instead send "
            "a job_description string; raw line breaks and tabs in that string are accepted."
        ),
        "content": {
            "text/plain": {
                "schema": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 8000,
                    "example": 'Required:\nBuild APIs using C++ or C#.\nUse ".NET" and SQL.',
                }
            },
            "application/json": {"schema": ExtractionRequest.model_json_schema()},
        },
    }
}


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def reject_constant(value: str):
    raise ValueError("Nonstandard JSON constant")


def decode_jd_body(body: bytes, content_type: str | None) -> ExtractionRequest:
    """Normalize the envelope, never guess at or rewrite the JD's wording."""
    if len(body) > MAX_REQUEST_BYTES:
        raise IngestionError("request_too_large", "Request body exceeds its byte limit.", 413)
    content_type = content_type or "application/json"
    media_type = content_type.partition(";")[0].strip().lower()
    is_json = media_type == "application/json" or (
        media_type.startswith("application/") and media_type.endswith("+json")
    )
    if media_type != "text/plain" and not is_json:
        raise IngestionError(
            "unsupported_media_type", "Use text/plain or application/json for a JD.", 415
        )
    header = Message()
    header["content-type"] = content_type
    charset = header.get_content_charset() or "utf-8"
    try:
        if codecs.lookup(charset).name not in {"utf-8", "utf-8-sig"}:
            raise LookupError
    except LookupError:
        raise IngestionError(
            "unsupported_encoding", "Encode the JD request as UTF-8.", 415
        ) from None
    try:
        # A UTF-8 byte-order marker is transport metadata, not JD wording.
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise IngestionError(
            "invalid_encoding", "Request contains invalid UTF-8 bytes.", 422
        ) from None
    if is_json:
        try:
            # The only relaxed JSON syntax is raw control characters inside strings.
            # Shape/Unicode/control validation below still applies; no eval or regex repair.
            payload = json.loads(
                text, strict=False, object_pairs_hook=unique_object, parse_constant=reject_constant
            )
            if not isinstance(payload, dict):
                raise ValueError("A JD JSON envelope must be an object")
        except (ValueError, RecursionError):
            raise IngestionError(
                "invalid_json",
                "Could not read a JD JSON object. Use text/plain for unescaped quotes "
                "or backslashes, or send a JSON object with a job_description string.",
                422,
            ) from None
    else:
        payload = {"job_description": text}
    try:
        return ExtractionRequest.model_validate(payload)
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_context=False)
        if any(
            error["type"] in {"string_too_long", "string_too_short", "value_error"}
            for error in errors
        ):
            message = (
                "JD must contain nonblank text within 8,000 characters, 24,000 UTF-8 bytes "
                "and 128 nonblank lines. Unsupported control characters are not allowed."
            )
        else:
            message = "Supply exactly one string field named job_description, or use text/plain."
        raise IngestionError("invalid_job_description", message, 422) from None


async def read_jd_request(request: Request) -> ExtractionRequest:
    # The global RequestSizeLimit bounds the stream before this dependency runs.
    return decode_jd_body(await request.body(), request.headers.get("content-type"))
